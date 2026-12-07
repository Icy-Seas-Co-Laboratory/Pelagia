#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    ffi::OsString,
    fs::{self, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

use futures_util::StreamExt;
use reqwest::header::{AUTHORIZATION, CONTENT_TYPE};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{Manager, RunEvent, WebviewWindow};
use url::Url;

const CONTROL_OUTPUT_LIMIT: usize = 256 * 1024;
const API_RESPONSE_LIMIT: usize = 1024 * 1024;
const CONTROL_TIMEOUT: Duration = Duration::from_secs(45);
const SHORT_CONTROL_TIMEOUT: Duration = Duration::from_secs(12);

struct LifecycleGate(AtomicBool);

impl Default for LifecycleGate {
    fn default() -> Self {
        Self(AtomicBool::new(false))
    }
}

struct LifecycleLease<'a>(&'a AtomicBool);

impl Drop for LifecycleLease<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::Release);
    }
}

fn acquire_lifecycle_gate(gate: &LifecycleGate) -> Result<LifecycleLease<'_>, String> {
    gate.0
        .compare_exchange(false, true, Ordering::Acquire, Ordering::Relaxed)
        .map(|_| LifecycleLease(&gate.0))
        .map_err(|_| "Another desktop lifecycle operation is already in progress.".into())
}

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
enum RuntimeAction {
    Preflight,
    Start,
    Status,
    Drain,
    Stop,
    #[serde(rename = "force-stop")]
    ForceStop,
    Logs,
}

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(rename_all = "lowercase")]
enum ServiceAction {
    Render,
    Install,
    Uninstall,
}

#[derive(Debug, Serialize)]
struct RuntimeResponse {
    state: String,
    message: String,
    details: Value,
}

fn absolute_file(value: &str, label: &str) -> Result<PathBuf, String> {
    let path = Path::new(value);
    if !path.is_absolute() {
        return Err(format!("{label} must be an absolute path."));
    }
    if !path.is_file() {
        return Err(format!("{label} is not a readable regular file."));
    }
    path.canonicalize()
        .map_err(|_| format!("Could not resolve {label}."))
}

fn resolve_python(app: &tauri::AppHandle, supplied: Option<String>) -> Result<PathBuf, String> {
    if let Some(path) = supplied.filter(|value| !value.trim().is_empty()) {
        return absolute_file(path.trim(), "Python runtime");
    }
    if let Ok(resource_dir) = app.path().resource_dir() {
        let roots = [
            resource_dir.join("resources"),
            Path::new(env!("CARGO_MANIFEST_DIR")).join("resources"),
        ];
        for root in roots {
            if let Ok(bytes) = std::fs::read(root.join("runtime-manifest.json")) {
                if let Ok(manifest) = serde_json::from_slice::<Value>(&bytes) {
                    if let Some(relative) = manifest.get("python").and_then(Value::as_str) {
                        let path = Path::new(relative);
                        if !path.is_absolute()
                            && !path
                                .components()
                                .any(|part| matches!(part, std::path::Component::ParentDir))
                        {
                            let candidate = root.join(path);
                            if candidate.is_file() {
                                return candidate.canonicalize().map_err(|_| {
                                    "Could not resolve bundled Python runtime.".into()
                                });
                            }
                        }
                    }
                }
            }
            if !cfg!(debug_assertions) {
                break;
            }
        }
        let candidate = resource_dir
            .join("runtime")
            .join("bin")
            .join(if cfg!(windows) {
                "python.exe"
            } else {
                "python"
            });
        if candidate.is_file() {
            return candidate
                .canonicalize()
                .map_err(|_| "Could not resolve bundled Python runtime.".into());
        }
    }
    if let Ok(configured) = std::env::var("PELAGIA_DESKTOP_PYTHON") {
        return absolute_file(&configured, "PELAGIA_DESKTOP_PYTHON");
    }
    Err("Choose an absolute Python runtime in Configuration. Beta bundles look for runtime/bin/python beside the application resources.".into())
}

fn config_path(value: &str) -> Result<PathBuf, String> {
    absolute_file(value, "Runtime config")
}

fn optional_absolute_directory(value: Option<String>) -> Result<Option<PathBuf>, String> {
    match value.filter(|item| !item.trim().is_empty()) {
        Some(value) => {
            let path = Path::new(value.trim());
            if !path.is_absolute() {
                return Err("Runtime state directory must be an absolute path.".into());
            }
            if !path.is_dir() {
                return Err(
                    "Runtime state directory must already exist and be a directory.".into(),
                );
            }
            Ok(Some(path.canonicalize().map_err(|_| {
                "Could not resolve runtime state directory."
            })?))
        }
        None => Ok(None),
    }
}

fn absolute_directory_for_create(value: &str, label: &str) -> Result<PathBuf, String> {
    let path = Path::new(value.trim());
    if !path.is_absolute() {
        return Err(format!("{label} must be an absolute path."));
    }
    std::fs::create_dir_all(path).map_err(|error| format!("Could not create {label}: {error}"))?;
    if !path.is_dir() {
        return Err(format!("{label} is not a directory."));
    }
    path.canonicalize()
        .map_err(|_| format!("Could not resolve {label}."))
}

fn trusted_window(window: &WebviewWindow) -> Result<(), String> {
    if window.label() != "main" {
        return Err(
            "Desktop lifecycle commands are available only to the bundled administration window."
                .into(),
        );
    }
    Ok(())
}

fn runtime_args(config: &Path, state_directory: Option<&Path>, command: &str) -> Vec<OsString> {
    let mut args = vec![
        "-m".into(),
        "Pelagia.desktop".into(),
        "--config".into(),
        config.as_os_str().to_owned(),
        "--json".into(),
    ];
    if let Some(path) = state_directory {
        args.extend(["--state-directory".into(), path.as_os_str().to_owned()]);
    }
    args.push(command.into());
    args
}

fn service_args(config: &Path, action: ServiceAction) -> Vec<OsString> {
    let command = match action {
        ServiceAction::Render => "render",
        ServiceAction::Install => "install",
        ServiceAction::Uninstall => "uninstall",
    };
    vec![
        "-m".into(),
        "Pelagia.desktop.service".into(),
        "--config".into(),
        config.as_os_str().to_owned(),
        "--label".into(),
        "org.icyseas.pelagia-server".into(),
        command.into(),
    ]
}

#[derive(Debug)]
struct BoundedBytes {
    bytes: Vec<u8>,
    truncated: bool,
}

fn read_bounded(mut reader: impl Read + Send + 'static, limit: usize) -> BoundedBytes {
    let mut bytes = Vec::new();
    let mut buffer = [0_u8; 8192];
    let mut truncated = false;
    loop {
        let count = match reader.read(&mut buffer) {
            Ok(0) | Err(_) => break,
            Ok(count) => count,
        };
        let remaining = limit.saturating_sub(bytes.len());
        let copied = remaining.min(count);
        bytes.extend_from_slice(&buffer[..copied]);
        truncated |= copied < count;
    }
    BoundedBytes { bytes, truncated }
}

#[derive(Debug)]
struct ControlOutput {
    status: std::process::ExitStatus,
    stdout: BoundedBytes,
    stderr: BoundedBytes,
}

fn run_control_process(
    python: PathBuf,
    args: Vec<OsString>,
    timeout: Duration,
) -> Result<ControlOutput, String> {
    let mut command = Command::new(python);
    command
        .args(args)
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env("PYTHONNOUSERSITE", "1")
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME")
        .env_remove("VIRTUAL_ENV")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    let mut child = command
        .spawn()
        .map_err(|error| format!("Could not run the Pelagia desktop runtime: {error}"))?;
    let stdout = child
        .stdout
        .take()
        .ok_or("Could not capture desktop runtime output.")?;
    let stderr = child
        .stderr
        .take()
        .ok_or("Could not capture desktop runtime diagnostics.")?;
    let (sender, receiver) = mpsc::channel();
    let stdout_sender = sender.clone();
    thread::spawn(move || {
        let _ = stdout_sender.send((true, read_bounded(stdout, CONTROL_OUTPUT_LIMIT)));
    });
    thread::spawn(move || {
        let _ = sender.send((false, read_bounded(stderr, CONTROL_OUTPUT_LIMIT)));
    });
    let deadline = Instant::now() + timeout;
    let status = loop {
        if let Some(status) = child
            .try_wait()
            .map_err(|error| format!("Could not inspect desktop runtime process: {error}"))?
        {
            break status;
        }
        if Instant::now() >= deadline {
            // This child is only the short-lived control process. Its detached
            // runtime children retain their own identity and are never killed here.
            let _ = child.kill();
            let _ = child.wait();
            return Err("Desktop runtime control command timed out; the local runtime was not forcibly stopped.".into());
        }
        thread::sleep(Duration::from_millis(25));
    };
    let mut captured_stdout = None;
    let mut captured_stderr = None;
    for _ in 0..2 {
        let (is_stdout, bytes) = receiver.recv_timeout(Duration::from_secs(2)).map_err(|_| {
            "Desktop runtime output did not close after the control command exited."
        })?;
        if is_stdout {
            captured_stdout = Some(bytes);
        } else {
            captured_stderr = Some(bytes);
        }
    }
    Ok(ControlOutput {
        status,
        stdout: captured_stdout.ok_or("Missing desktop runtime output.")?,
        stderr: captured_stderr.ok_or("Missing desktop runtime diagnostics.")?,
    })
}

fn control_error(command: &str, output: &ControlOutput) -> String {
    let response = serde_json::from_slice::<Value>(&output.stderr.bytes)
        .or_else(|_| serde_json::from_slice::<Value>(&output.stdout.bytes))
        .ok();
    let detail = response
        .as_ref()
        .and_then(|value| value.get("message").or_else(|| value.get("error")))
        .and_then(Value::as_str)
        .map(str::to_owned)
        .or_else(|| {
            let diagnostics = String::from_utf8_lossy(&output.stderr.bytes);
            let diagnostics = diagnostics.trim();
            (!diagnostics.is_empty()).then(|| diagnostics.to_owned())
        });
    let suffix = if output.stderr.truncated || output.stdout.truncated {
        " (diagnostics truncated)"
    } else {
        ""
    };
    detail.unwrap_or_else(|| {
        format!(
            "Desktop runtime {command} failed with {}.{suffix}",
            output.status
        )
    })
}

fn atomic_create_json(path: &Path, document: &[u8]) -> Result<(), String> {
    let parent = path
        .parent()
        .ok_or("Runtime config has no parent directory.")?;
    if !parent.is_dir() {
        return Err("Runtime config parent directory must already exist.".into());
    }
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| "System clock is before Unix epoch.")?
        .as_nanos();
    let temporary = parent.join(format!(
        ".{}.{}.{}.tmp",
        path.file_name()
            .and_then(|name| name.to_str())
            .unwrap_or("runtime"),
        std::process::id(),
        stamp
    ));
    let result = (|| -> Result<(), String> {
        let mut file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temporary)
            .map_err(|error| format!("Could not create temporary runtime config: {error}"))?;
        file.write_all(document)
            .and_then(|_| file.write_all(b"\n"))
            .and_then(|_| file.sync_all())
            .map_err(|error| format!("Could not write runtime config: {error}"))?;
        fs::hard_link(&temporary, path).map_err(|error| {
            if path.exists() {
                "Runtime config already exists; creation never overwrites a configuration.".into()
            } else {
                format!("Could not install runtime config atomically: {error}")
            }
        })?;
        Ok(())
    })();
    let _ = fs::remove_file(&temporary);
    result
}

#[tauri::command]
async fn runtime_action(
    window: WebviewWindow,
    app: tauri::AppHandle,
    gate: tauri::State<'_, LifecycleGate>,
    action: RuntimeAction,
    python: Option<String>,
    config: String,
    state_directory: Option<String>,
) -> Result<RuntimeResponse, String> {
    trusted_window(&window)?;
    let _lease = acquire_lifecycle_gate(&gate)?;
    execute_runtime(&app, action, python, config, state_directory).await
}

async fn execute_runtime(
    app: &tauri::AppHandle,
    action: RuntimeAction,
    python: Option<String>,
    config: String,
    state_directory: Option<String>,
) -> Result<RuntimeResponse, String> {
    let config = config_path(&config)?;
    let state_directory = optional_absolute_directory(state_directory)?;
    let python = resolve_python(&app, python)?;
    let command = match action {
        RuntimeAction::Preflight => "preflight",
        RuntimeAction::Start => "start",
        RuntimeAction::Status => "status",
        RuntimeAction::Drain => "drain",
        RuntimeAction::Stop | RuntimeAction::ForceStop => "stop",
        RuntimeAction::Logs => "logs",
    };
    let timeout = if matches!(action, RuntimeAction::Start) {
        Duration::from_secs(120)
    } else if matches!(action, RuntimeAction::Stop) {
        Duration::from_secs(85)
    } else if matches!(
        action,
        RuntimeAction::Preflight | RuntimeAction::Status | RuntimeAction::Logs
    ) {
        SHORT_CONTROL_TIMEOUT
    } else {
        CONTROL_TIMEOUT
    };
    let mut args = runtime_args(&config, state_directory.as_deref(), command);
    if matches!(action, RuntimeAction::ForceStop) {
        args.extend(["--force".into(), "--drain-seconds".into(), "0".into()]);
    }
    let output =
        tauri::async_runtime::spawn_blocking(move || run_control_process(python, args, timeout))
            .await
            .map_err(|error| format!("Desktop runtime task failed: {error}"))??;
    if output.stdout.truncated {
        return Err("Desktop runtime status exceeded the 256 KiB safety limit.".into());
    }
    if !output.status.success() {
        return Err(control_error(command, &output));
    }
    let stdout = String::from_utf8(output.stdout.bytes)
        .map_err(|_| "The desktop runtime returned non-UTF-8 status output.".to_string())?;
    let details: Value = serde_json::from_str(&stdout)
        .map_err(|_| "Desktop runtime returned invalid JSON status output.".to_string())?;
    let state = details
        .get("state")
        .and_then(Value::as_str)
        .unwrap_or("unknown")
        .to_string();
    let message = details
        .get("message")
        .and_then(Value::as_str)
        .unwrap_or("Runtime command completed.")
        .to_string();
    Ok(RuntimeResponse {
        state,
        message,
        details,
    })
}

fn approved_api_base(value: &str) -> Result<Url, String> {
    let mut url = Url::parse(value.trim()).map_err(|_| "API URL is invalid.".to_string())?;
    if !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err("API URL cannot contain credentials, queries, or fragments.".into());
    }
    let host = url.host_str().unwrap_or_default();
    let loopback = matches!(host, "127.0.0.1" | "localhost" | "::1" | "[::1]");
    if url.scheme() != "https" && !(url.scheme() == "http" && loopback) {
        return Err("API URL must use HTTPS or loopback HTTP.".into());
    }
    if url.path().is_empty() {
        url.set_path("/");
    }
    Ok(url)
}

fn endpoint(base: &Url, suffix: &str) -> Result<Url, String> {
    let mut base = base.clone();
    let prefix = base.path().trim_end_matches('/');
    base.set_path(&format!("{prefix}{suffix}"));
    base.set_query(None);
    base.set_fragment(None);
    Ok(base)
}

async fn read_api_json(response: reqwest::Response) -> Result<Value, String> {
    if response
        .content_length()
        .is_some_and(|length| length > API_RESPONSE_LIMIT as u64)
    {
        return Err("Worker API response exceeded the 1 MiB safety limit.".into());
    }
    let mut bytes = Vec::new();
    let mut stream = response.bytes_stream();
    while let Some(chunk) = stream.next().await {
        let chunk =
            chunk.map_err(|error| format!("Could not read worker API response: {error}"))?;
        if bytes.len().saturating_add(chunk.len()) > API_RESPONSE_LIMIT {
            return Err("Worker API response exceeded the 1 MiB safety limit.".into());
        }
        bytes.extend_from_slice(&chunk);
    }
    serde_json::from_slice(&bytes)
        .map_err(|_| "The API returned an unreadable response.".to_string())
}

#[tauri::command]
async fn worker_action(
    window: WebviewWindow,
    api_url: String,
    token: String,
    action: String,
    profile: Option<String>,
    worker_id: Option<String>,
    request_id: Option<String>,
) -> Result<Value, String> {
    trusted_window(&window)?;
    if token.trim().is_empty() {
        return Err("Enter a current system-administrator bearer token to control workers.".into());
    }
    let base = approved_api_base(&api_url)?;
    let client = reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_secs(5))
        .timeout(Duration::from_secs(15))
        .build()
        .map_err(|error| format!("Could not create secure API client: {error}"))?;
    let authorization = format!("Bearer {}", token.trim());
    let response = match action.as_str() {
        "list" => {
            client
                .get(endpoint(&base, "/v2/administration/workers")?)
                .header(AUTHORIZATION, authorization)
                .send()
                .await
        }
        "start" => {
            let profile = profile.ok_or("Worker profile is required.")?;
            if !matches!(profile.as_str(), "cpu" | "ml") {
                return Err("Worker profile must be cpu or ml.".into());
            }
            let generated = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_err(|_| "System clock is before Unix epoch.")?
                .as_nanos();
            let request_id = request_id.unwrap_or_else(|| format!("desktop-{profile}-{generated}"));
            if request_id.is_empty()
                || request_id.len() > 128
                || request_id.chars().any(char::is_control)
            {
                return Err("Worker request identity is invalid.".into());
            }
            client
                .post(endpoint(&base, "/v2/administration/workers/start")?)
                .header(AUTHORIZATION, authorization)
                .header(CONTENT_TYPE, "application/json")
                .json(&json!({"profile": profile, "request_id": request_id}))
                .send()
                .await
        }
        "stop" => {
            let worker_id = worker_id.ok_or("Worker identifier is required.")?;
            if worker_id.len() > 256 || worker_id.chars().any(char::is_control) {
                return Err("Worker identifier is invalid.".into());
            }
            client
                .post(endpoint(
                    &base,
                    &format!(
                        "/v2/administration/workers/{}/stop",
                        urlencoding::encode(&worker_id)
                    ),
                )?)
                .header(AUTHORIZATION, authorization)
                .header(CONTENT_TYPE, "application/json")
                .json(&json!({"reason": "Requested from Pelagia Server desktop"}))
                .send()
                .await
        }
        _ => return Err("Unsupported worker operation.".into()),
    }
    .map_err(|error| format!("Could not contact the worker API: {error}"))?;
    let status = response.status();
    let response_body = read_api_json(response).await?;
    if !status.is_success() {
        let detail = response_body
            .get("detail")
            .and_then(Value::as_str)
            .unwrap_or("Worker API request failed.");
        return Err(format!("Worker API returned {}: {detail}", status));
    }
    if action == "list" {
        return Ok(
            json!({"workers": response_body.get("workers").cloned().unwrap_or_else(|| json!([]))}),
        );
    }
    Ok(json!({"workers": [response_body.get("worker").cloned().unwrap_or(response_body)] }))
}

#[tauri::command]
async fn service_action(
    window: WebviewWindow,
    app: tauri::AppHandle,
    gate: tauri::State<'_, LifecycleGate>,
    action: ServiceAction,
    python: Option<String>,
    config: String,
) -> Result<Value, String> {
    trusted_window(&window)?;
    let _lease = acquire_lifecycle_gate(&gate)?;
    let config = config_path(&config)?;
    let python = resolve_python(&app, python)?;
    let args = service_args(&config, action);
    let output = tauri::async_runtime::spawn_blocking(move || {
        run_control_process(python, args, CONTROL_TIMEOUT)
    })
    .await
    .map_err(|error| format!("Desktop service task failed: {error}"))??;
    if !output.status.success() {
        return Err(control_error("service operation", &output));
    }
    if output.stdout.truncated {
        return Err("Desktop service response exceeded the 256 KiB safety limit.".into());
    }
    serde_json::from_slice(&output.stdout.bytes)
        .map_err(|_| "Desktop service returned invalid JSON status output.".to_string())
}

#[tauri::command]
async fn open_log_directory(
    window: WebviewWindow,
    app: tauri::AppHandle,
    gate: tauri::State<'_, LifecycleGate>,
    python: Option<String>,
    config: String,
    state_directory: Option<String>,
) -> Result<(), String> {
    trusted_window(&window)?;
    let _lease = acquire_lifecycle_gate(&gate)?;
    let response =
        execute_runtime(&app, RuntimeAction::Logs, python, config, state_directory).await?;
    let directory = response
        .details
        .get("log_directory")
        .and_then(Value::as_str)
        .ok_or("Desktop runtime did not report a log directory.")?;
    let directory = Path::new(directory);
    if !directory.is_absolute() || !directory.is_dir() {
        return Err("The runtime log directory is not available yet.".into());
    }
    tauri_plugin_opener::open_path(directory, None::<&str>)
        .map_err(|error| format!("Could not open runtime logs: {error}"))
}

#[tauri::command]
async fn write_runtime_config(
    window: WebviewWindow,
    app: tauri::AppHandle,
    python: Option<String>,
    config: String,
    state_directory: String,
    pelagia_config: String,
) -> Result<Value, String> {
    trusted_window(&window)?;
    let config_path = Path::new(config.trim());
    if !config_path.is_absolute() {
        return Err("Runtime config must be an absolute path.".into());
    }
    if config_path.exists() {
        return Err(
            "Runtime config already exists; creation never overwrites a configuration.".into(),
        );
    }
    let parent = config_path
        .parent()
        .ok_or("Runtime config has no parent directory.")?;
    if !parent.is_dir() {
        return Err("Runtime config parent directory must already exist.".into());
    }
    let python = resolve_python(&app, python)?;
    let pelagia_config = absolute_file(&pelagia_config, "Pelagia service configuration")?;
    let state_directory =
        absolute_directory_for_create(&state_directory, "Runtime state directory")?;
    let document = json!({
      "version": 1,
      "state_directory": state_directory,
      "pelagia_config": pelagia_config,
      "python": python,
      "api": { "host": "127.0.0.1", "port": 8000, "enabled": true },
      "workers": [],
      "skerry": { "mode": "external" }
    });
    let rendered = serde_json::to_vec_pretty(&document)
        .map_err(|error| format!("Could not encode runtime configuration: {error}"))?;
    atomic_create_json(config_path, &rendered)?;
    Ok(json!({"config": config_path, "stateDirectory": state_directory}))
}

fn show_main(window: &WebviewWindow) {
    let _ = window.show();
    let _ = window.set_focus();
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                show_main(&window);
            }
        }))
        .plugin(tauri_plugin_opener::init())
        .manage(LifecycleGate::default())
        .invoke_handler(tauri::generate_handler![
            runtime_action,
            worker_action,
            service_action,
            open_log_directory,
            write_runtime_config
        ])
        .setup(|app| {
            let show = tauri::menu::MenuItem::with_id(
                app,
                "show",
                "Open Pelagia Server",
                true,
                None::<&str>,
            )?;
            let quit =
                tauri::menu::MenuItem::with_id(app, "quit", "Quit manager", true, None::<&str>)?;
            let menu = tauri::menu::Menu::with_items(app, &[&show, &quit])?;
            let icon = app
                .default_window_icon()
                .ok_or("Pelagia Server bundle has no tray icon.")?
                .clone();
            tauri::tray::TrayIconBuilder::with_id("pelagia-server")
                .icon(icon)
                .menu(&menu)
                .tooltip("Pelagia Server")
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "show" => {
                        if let Some(window) = app.get_webview_window("main") {
                            show_main(&window);
                        }
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Pelagia Server");
    app.run(|app, event| {
        if let RunEvent::WindowEvent {
            label,
            event: tauri::WindowEvent::CloseRequested { api, .. },
            ..
        } = event
        {
            if label == "main" {
                api.prevent_close();
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.hide();
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_https_and_loopback_but_not_remote_http() {
        assert!(approved_api_base("https://pelagia.example/api").is_ok());
        assert!(approved_api_base("http://127.0.0.1:8000").is_ok());
        assert!(approved_api_base("http://pelagia.example").is_err());
        assert!(approved_api_base("https://user:secret@pelagia.example").is_err());
    }

    #[test]
    fn retains_explicit_api_prefix() {
        let base = approved_api_base("https://pelagia.example/api").unwrap();
        assert_eq!(
            endpoint(&base, "/v2/administration/workers")
                .unwrap()
                .as_str(),
            "https://pelagia.example/api/v2/administration/workers"
        );
    }

    #[test]
    fn runtime_global_options_precede_subcommand() {
        let args = runtime_args(
            Path::new("/config.json"),
            Some(Path::new("/state")),
            "start",
        );
        assert_eq!(
            args,
            vec![
                "-m",
                "Pelagia.desktop",
                "--config",
                "/config.json",
                "--json",
                "--state-directory",
                "/state",
                "start"
            ]
        );
    }

    #[test]
    fn service_arguments_use_only_the_fixed_user_service_label() {
        assert_eq!(
            service_args(Path::new("/config.json"), ServiceAction::Install),
            vec![
                "-m",
                "Pelagia.desktop.service",
                "--config",
                "/config.json",
                "--label",
                "org.icyseas.pelagia-server",
                "install"
            ]
        );
    }

    #[test]
    fn bounded_reader_truncates_without_retaining_unbounded_output() {
        let output = read_bounded(std::io::Cursor::new(vec![b'x'; 32]), 8);
        assert_eq!(output.bytes, vec![b'x'; 8]);
        assert!(output.truncated);
    }

    #[test]
    fn atomic_config_creation_never_replaces_an_existing_file() {
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().join("runtime.json");
        atomic_create_json(&path, br#"{"version":1}"#).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), "{\"version\":1}\n");

        let error = atomic_create_json(&path, br#"{"version":2}"#).unwrap_err();
        assert!(error.contains("already exists"));
        assert_eq!(fs::read_to_string(&path).unwrap(), "{\"version\":1}\n");
    }

    #[cfg(unix)]
    #[test]
    fn control_process_deadline_kills_only_the_control_process() {
        let error = run_control_process(
            PathBuf::from("/bin/sh"),
            vec!["-c".into(), "sleep 2".into()],
            Duration::from_millis(20),
        )
        .unwrap_err();
        assert!(error.contains("timed out"));
    }
}
