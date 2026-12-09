#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod downloads;

use serde::{Deserialize, Serialize};

use std::{
    fs,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    time::{Duration, Instant},
};
use tauri::{
    ipc::CapabilityBuilder,
    menu::{Menu, MenuItem, Submenu},
    webview::DownloadEvent,
    Manager, WebviewUrl, WebviewWindowBuilder,
};
use tauri_plugin_opener::OpenerExt;

fn is_workspace_download(target: &url::Url, origin: &url::Origin) -> bool {
    if &target.origin() != origin {
        return false;
    }
    if target.scheme() == "blob" {
        return true;
    }
    target.scheme() == "http"
        && (target.path().starts_with("/api/")
            || (target.path().starts_with("/help/") && target.path().ends_with("/source")))
}

fn private_directory(path: &Path) -> std::io::Result<()> {
    let mut builder = fs::DirBuilder::new();
    builder.recursive(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder.create(path)
}

fn reserve_download(root: &Path, suggested: &Path) -> Option<PathBuf> {
    let filename = suggested.file_name()?;
    // A private directory per request preserves the original filename while
    // preventing simultaneous exports from choosing the same destination.
    for _ in 0..4 {
        let directory = root.join(secret().ok()?);
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        match builder.create(&directory) {
            Ok(()) => return Some(directory.join(filename)),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(_) => return None,
        }
    }
    None
}

#[derive(Clone, Serialize, Deserialize)]
struct Preferences {
    api: String,
    #[serde(default)]
    recent: Vec<String>,
    #[serde(skip)]
    is_fresh: bool,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct PreferencesResponse {
    api: String,
    recent: Vec<String>,
    is_fresh: bool,
}

impl From<Preferences> for PreferencesResponse {
    fn from(preferences: Preferences) -> Self {
        Self {
            api: preferences.api,
            recent: preferences.recent,
            is_fresh: preferences.is_fresh,
        }
    }
}
impl Default for Preferences {
    fn default() -> Self {
        Self {
            api: "http://127.0.0.1:8000".into(),
            recent: vec![],
            is_fresh: true,
        }
    }
}

#[derive(Default)]
struct ClientState {
    child: Mutex<Option<Child>>,
}
impl ClientState {
    fn stop(&self) {
        if let Ok(mut slot) = self.child.lock() {
            if let Some(mut child) = slot.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}
impl Drop for ClientState {
    fn drop(&mut self) {
        self.stop();
    }
}

fn validate_api(value: &str) -> Result<String, String> {
    let parsed = url::Url::parse(value).map_err(|_| "Enter an absolute API URL.".to_string())?;
    if !(parsed.scheme() == "https" || parsed.scheme() == "http")
        || parsed.host_str().is_none()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.query().is_some()
        || parsed.fragment().is_some()
    {
        return Err(
            "Use HTTP or HTTPS API URLs without credentials, queries, or fragments.".into(),
        );
    }
    Ok(parsed.as_str().trim_end_matches('/').to_string())
}

const DEFAULT_DISCOVERY_URL: &str = "https://pelagia.studio/discovery.json";
const DISCOVERY_TIMEOUT: Duration = Duration::from_secs(3);
const DISCOVERY_BODY_LIMIT: usize = 128 * 1024;
const DISCOVERY_INSTANCE_LIMIT: usize = 100;

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct DiscoveryResponse {
    enabled: bool,
    name: Option<String>,
    description: Option<String>,
    instances: Vec<DiscoveryInstance>,
    rejected: usize,
}

#[derive(Clone, Serialize, PartialEq, Eq)]
struct DiscoveryInstance {
    name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    description: Option<String>,
    url: String,
    access: Vec<String>,
    default: bool,
}

#[derive(Deserialize)]
struct RawDiscoveryDocument {
    schema_version: u32,
    name: String,
    #[serde(default)]
    description: Option<String>,
    instances: Vec<RawDiscoveryInstance>,
}

#[derive(Deserialize)]
struct RawDiscoveryInstance {
    name: String,
    #[serde(default)]
    description: Option<String>,
    url: String,
    #[serde(default)]
    access: Vec<String>,
    #[serde(default)]
    default: bool,
}

fn short_text(
    value: String,
    field: &str,
    limit: usize,
    required: bool,
) -> Result<Option<String>, String> {
    let value = value.trim().to_string();
    if value.is_empty() {
        return if required {
            Err(format!("Discovery {field} is required."))
        } else {
            Ok(None)
        };
    }
    if value.chars().count() > limit || value.chars().any(char::is_control) {
        return Err(format!("Discovery {field} is invalid."));
    }
    Ok(Some(value))
}

fn optional_text(
    value: Option<String>,
    field: &str,
    limit: usize,
) -> Result<Option<String>, String> {
    match value {
        Some(value) => short_text(value, field, limit, false),
        None => Ok(None),
    }
}

fn parse_discovery_instance(instance: RawDiscoveryInstance) -> Result<DiscoveryInstance, String> {
    let name = short_text(instance.name, "server name", 64, true)?.expect("required server name");
    if instance.url.chars().count() > 400 {
        return Err("Discovery server URL is invalid.".into());
    }
    let url = validate_api(instance.url.trim())
        .map_err(|_| "Discovery server URL is invalid.".to_string())?;
    if instance.access.len() > 4 {
        return Err("Discovery server access hints are invalid.".into());
    }
    let mut access = Vec::with_capacity(instance.access.len());
    for hint in instance.access {
        let hint = hint.trim().to_ascii_lowercase();
        if !matches!(hint.as_str(), "public" | "vpn" | "lan" | "localhost")
            || access.contains(&hint)
        {
            return Err("Discovery server access hints are invalid.".into());
        }
        access.push(hint);
    }
    Ok(DiscoveryInstance {
        name,
        description: optional_text(instance.description, "server description", 1000)?,
        url,
        access,
        default: instance.default,
    })
}

fn parse_discovery_document(bytes: &[u8]) -> Result<DiscoveryResponse, String> {
    let document: RawDiscoveryDocument = serde_json::from_slice(bytes)
        .map_err(|_| "The discovery document is not valid JSON.".to_string())?;
    if document.schema_version != 1 {
        return Err("The discovery document uses an unsupported schema version.".into());
    }
    if document.instances.len() > DISCOVERY_INSTANCE_LIMIT {
        return Err("The discovery document lists too many servers.".into());
    }
    let name = short_text(document.name, "name", 128, true)?.expect("required name");
    let description = optional_text(document.description, "description", 1000)?;
    let mut instances = Vec::with_capacity(document.instances.len());
    let mut rejected = 0;
    for instance in document.instances {
        match parse_discovery_instance(instance) {
            Ok(instance) => instances.push(instance),
            Err(_) => rejected += 1,
        }
    }
    Ok(DiscoveryResponse {
        enabled: true,
        name: Some(name),
        description,
        instances,
        rejected,
    })
}

fn discovery_url() -> Result<Option<url::Url>, String> {
    let value = std::env::var("PELAGIA_DISCOVERY_URL")
        .unwrap_or_else(|_| DEFAULT_DISCOVERY_URL.to_string());
    if value.trim().is_empty() {
        return Ok(None);
    }
    parse_discovery_url(value.trim()).map(Some)
}

fn parse_discovery_url(value: &str) -> Result<url::Url, String> {
    let url = url::Url::parse(value)
        .map_err(|_| "The configured discovery URL is invalid.".to_string())?;
    if url.scheme() != "https"
        || !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err("The configured discovery URL is invalid.".into());
    }
    Ok(url)
}

async fn fetch_discovery(url: url::Url) -> Result<DiscoveryResponse, String> {
    let client = reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(DISCOVERY_TIMEOUT)
        .timeout(DISCOVERY_TIMEOUT)
        .build()
        .map_err(|error| format!("Could not create discovery client: {error}"))?;
    let mut response =
        client.get(url).send().await.map_err(|_| {
            "Server discovery is unavailable. Enter an address manually.".to_string()
        })?;
    if !response.status().is_success() {
        return Err("Server discovery is unavailable. Enter an address manually.".into());
    }
    if response
        .content_length()
        .is_some_and(|length| length > DISCOVERY_BODY_LIMIT as u64)
    {
        return Err("The discovery document is too large.".into());
    }
    let mut bytes = Vec::new();
    while let Some(chunk) = response
        .chunk()
        .await
        .map_err(|_| "Could not read the discovery document.".to_string())?
    {
        if bytes.len().saturating_add(chunk.len()) > DISCOVERY_BODY_LIMIT {
            return Err("The discovery document is too large.".into());
        }
        bytes.extend_from_slice(&chunk);
    }
    parse_discovery_document(&bytes)
}

fn preference_path(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    let directory = app.path().app_config_dir().map_err(|e| e.to_string())?;
    fs::create_dir_all(&directory).map_err(|e| e.to_string())?;
    Ok(directory.join("connection.json"))
}

fn save_preferences(path: &Path, preferences: &Preferences) -> Result<(), String> {
    let directory = path.parent().ok_or("Preferences directory is missing.")?;
    let mut temporary = tempfile::NamedTempFile::new_in(directory).map_err(|e| e.to_string())?;
    serde_json::to_writer_pretty(&mut temporary, preferences).map_err(|e| e.to_string())?;
    temporary.as_file().sync_all().map_err(|e| e.to_string())?;
    temporary.persist(path).map_err(|e| e.to_string())?;
    Ok(())
}

#[tauri::command]
fn client_preferences(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
) -> Result<PreferencesResponse, String> {
    if window.label() != "settings" {
        return Err("Connection commands are restricted to the bundled settings window.".into());
    }
    let path = preference_path(&app)?;
    if !path.exists() {
        return Ok(Preferences::default().into());
    }
    let preferences: Preferences =
        serde_json::from_slice(&fs::read(path).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
    validate_api(&preferences.api)?;
    Ok(preferences.into())
}

#[tauri::command]
async fn discover_servers(window: tauri::WebviewWindow) -> Result<DiscoveryResponse, String> {
    if window.label() != "settings" {
        return Err("Connection commands are restricted to the bundled settings window.".into());
    }
    let Some(url) = discovery_url()? else {
        return Ok(DiscoveryResponse {
            enabled: false,
            name: None,
            description: None,
            instances: vec![],
            rejected: 0,
        });
    };
    fetch_discovery(url).await
}

fn secret() -> Result<String, String> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).map_err(|e| e.to_string())?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

fn ready(port: u16, host: &str, secret: &str) -> bool {
    let address = ([127, 0, 0, 1], port).into();
    let Ok(mut connection) = TcpStream::connect_timeout(&address, Duration::from_millis(150))
    else {
        return false;
    };
    let _ = connection.set_read_timeout(Some(Duration::from_millis(200)));
    let _ = connection.set_write_timeout(Some(Duration::from_millis(200)));
    let request = format!("GET /desktop/ready HTTP/1.1\r\nHost: {host}:{port}\r\nX-Pelagia-Desktop-Session: {secret}\r\nConnection: close\r\n\r\n");
    if connection.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut output = String::new();
    connection.take(4096).read_to_string(&mut output).is_ok()
        && output.starts_with("HTTP/1.1 200")
        && output.ends_with("ready")
}

fn launch_bridge(app: &tauri::AppHandle, api: &str) -> Result<(Child, String), String> {
    let resources = app
        .path()
        .resource_dir()
        .map_err(|e| e.to_string())?
        .join("resources");
    let development = Path::new(env!("CARGO_MANIFEST_DIR")).join("resources");
    let root = if resources.join("desktop-entry.mjs").is_file() {
        resources
    } else if cfg!(debug_assertions) {
        development
    } else {
        resources
    };
    let node = root.join(if cfg!(windows) { "node.exe" } else { "node" });
    let entry = root.join("desktop-entry.mjs");
    if !node.is_file() || !entry.is_file() {
        return Err("The packaged UI runtime is missing. Run npm run desktop:client:prepare before development, or reinstall this application.".into());
    }
    let listener = TcpListener::bind(("127.0.0.1", 0)).map_err(|e| e.to_string())?;
    let port = listener.local_addr().map_err(|e| e.to_string())?.port();
    let token = secret()?;
    // Host cookies do not isolate ports. Give every WebView session its own
    // localhost host as well as a nonce, while the listener stays loopback-only.
    let host = format!("pelagia-{}.localhost", &token[..24]);
    let origin = format!("http://{host}:{port}");
    let logs = app.path().app_log_dir().map_err(|e| e.to_string())?;
    fs::create_dir_all(&logs).map_err(|e| e.to_string())?;
    let log = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(logs.join("workspace.log"))
        .map_err(|e| e.to_string())?;
    let mut command = Command::new(&node);
    command
        .arg(&entry)
        .current_dir(&root)
        .env("HOST", "127.0.0.1")
        .env("PORT", port.to_string())
        .env("ORIGIN", &origin)
        .env("PELAGIA_DESKTOP_SECRET", &token)
        .env("PELAGIA_DESKTOP_API", api)
        .env(
            "PELAGIA_SERVER_DIRECTORY",
            "[{\"name\":\"Selected Pelagia server\",\"url\":\"/api\"}]",
        )
        .env("BODY_SIZE_LIMIT", "Infinity")
        .env("NODE_ENV", "production")
        .env_remove("NODE_OPTIONS")
        .env_remove("NODE_PATH")
        .stdin(Stdio::null())
        .stdout(Stdio::from(log.try_clone().map_err(|e| e.to_string())?))
        .stderr(Stdio::from(log));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    drop(listener);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    let mut child = command
        .spawn()
        .map_err(|e| format!("Could not start the UI runtime: {e}"))?;
    let deadline = Instant::now() + Duration::from_secs(30);
    loop {
        if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
            return Err(format!(
                "The UI runtime exited ({status}). See workspace.log in the application logs."
            ));
        }
        if ready(port, &host, &token) {
            return Ok((child, format!("{origin}/desktop/bootstrap?token={token}")));
        }
        if Instant::now() >= deadline {
            let _ = child.kill();
            let _ = child.wait();
            return Err("UI runtime startup timed out. See workspace.log.".into());
        }
        std::thread::sleep(Duration::from_millis(80));
    }
}

#[tauri::command]
async fn connect(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    api: String,
) -> Result<(), String> {
    if window.label() != "settings" {
        return Err("Connection commands are restricted to the bundled settings window.".into());
    }
    let api = validate_api(&api)?;
    let application = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let state = application.state::<ClientState>();
        // Serialize reconnects; close the old view before its private server exits.
        let mut slot = state.child.lock().map_err(|e| e.to_string())?;
        application
            .state::<downloads::DownloadManager>()
            .deactivate();
        if let Some(window) = application.get_webview_window("workspace") {
            window.destroy().map_err(|e| e.to_string())?;
        }
        if let Some(mut child) = slot.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        let path = preference_path(&application)?;
        let previous: Preferences = fs::read(&path)
            .ok()
            .and_then(|bytes| serde_json::from_slice(&bytes).ok())
            .unwrap_or_default();
        let mut recent = vec![api.clone()];
        for endpoint in previous
            .recent
            .into_iter()
            .chain(std::iter::once(previous.api))
        {
            if recent.len() < 20 && validate_api(&endpoint).is_ok() && !recent.contains(&endpoint) {
                recent.push(endpoint);
            }
        }
        // Store the selected address before creating resources. A failed write
        // cannot leave a live workspace behind a reported connection failure.
        save_preferences(
            &path,
            &Preferences {
                api: api.clone(),
                recent,
                is_fresh: false,
            },
        )?;
        let download_root = application
            .path()
            .app_data_dir()
            .map_err(|e| e.to_string())?
            .join("downloads");
        private_directory(&download_root)
            .map_err(|e| format!("Could not prepare the download folder: {e}"))?;
        let (mut child, address) = launch_bridge(&application, &api)?;
        let start = match url::Url::parse(&address) {
            Ok(url) => url,
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(error.to_string());
            }
        };
        let allowed_origin = start.origin();
        let origin = allowed_origin.ascii_serialization();
        let epoch = match secret() {
            Ok(epoch) => epoch,
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(error);
            }
        };
        let capability = CapabilityBuilder::new(format!("workspace-download-{}", &epoch[..24]))
            .remote(origin.clone())
            .local(false)
            .window("workspace")
            .permission("allow-download-begin")
            .permission("allow-download-write")
            .permission("allow-download-finish")
            .permission("allow-download-abort");
        if let Err(error) = application.add_capability(capability) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!(
                "Could not authorize the private workspace: {error}"
            ));
        }
        if let Err(error) = application
            .state::<downloads::DownloadManager>()
            .activate(origin, epoch.clone())
        {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
        let download_origin = allowed_origin.clone();
        let links = application.clone();
        let result =
            WebviewWindowBuilder::new(&application, "workspace", WebviewUrl::External(start))
                .title("Pelagia Client")
                .inner_size(1440.0, 940.0)
                .min_inner_size(390.0, 500.0)
                .on_navigation(move |target| target.origin() == allowed_origin)
                .on_download(move |_, event| match event {
                    DownloadEvent::Requested { url, destination } => {
                        if !is_workspace_download(&url, &download_origin) {
                            return false;
                        }
                        let Some(path) = reserve_download(&download_root, destination) else {
                            return false;
                        };
                        *destination = path;
                        true
                    }
                    _ => true,
                })
                .on_new_window(move |target, _| {
                    // External guides open in the system browser, which does not
                    // share the private WebView's loopback cookie jar.
                    if target.scheme() == "https"
                        && target.username().is_empty()
                        && target.password().is_none()
                    {
                        let _ = links.opener().open_url(target.as_str(), None::<&str>);
                    }
                    tauri::webview::NewWindowResponse::Deny
                })
                .build();
        if let Err(error) = result {
            application
                .state::<downloads::DownloadManager>()
                .deactivate_epoch(&epoch);
            let _ = child.kill();
            let _ = child.wait();
            return Err(error.to_string());
        }
        *slot = Some(child);
        if let Some(settings) = application.get_webview_window("settings") {
            let _ = settings.hide();
        }
        Ok(())
    })
    .await
    .map_err(|e| e.to_string())?
}

fn app_context() -> tauri::Context<tauri::Wry> {
    tauri::generate_context!()
}

fn main() {
    let app = tauri::Builder::default()
        .manage(ClientState::default())
        .manage(downloads::DownloadManager::default())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app
                .get_webview_window("workspace")
                .or_else(|| app.get_webview_window("settings"))
            {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .invoke_handler(tauri::generate_handler![
            client_preferences,
            discover_servers,
            connect,
            downloads::download_begin,
            downloads::download_write,
            downloads::download_finish,
            downloads::download_abort
        ])
        .setup(|app| {
            let connection =
                MenuItem::with_id(app, "connection", "Connection…", true, Some("CmdOrCtrl+,"))?;
            let quit = MenuItem::with_id(
                app,
                "quit",
                "Quit Pelagia Client",
                true,
                Some("CmdOrCtrl+Q"),
            )?;
            let downloads =
                MenuItem::with_id(app, "downloads", "Open Downloads", true, None::<&str>)?;
            let menu = Menu::default(app.handle())?;
            menu.append(&Submenu::with_items(
                app,
                "Connection",
                true,
                &[&connection, &downloads, &quit],
            )?)?;
            app.set_menu(menu)?;
            app.on_menu_event(|app, event| match event.id.as_ref() {
                "connection" => {
                    if let Some(window) = app.get_webview_window("settings") {
                        let _ = window.show();
                        let _ = window.set_focus();
                    }
                }
                "quit" => app.exit(0),
                "downloads" => {
                    if let Ok(root) = app.path().app_data_dir() {
                        let downloads = root.join("downloads");
                        if private_directory(&downloads).is_ok() {
                            let _ = app
                                .opener()
                                .open_path(downloads.to_string_lossy(), None::<&str>);
                        }
                    }
                }
                _ => (),
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if window.label() == "settings"
                    && window
                        .app_handle()
                        .get_webview_window("workspace")
                        .is_some()
                {
                    api.prevent_close();
                    let _ = window.hide();
                } else {
                    window.app_handle().exit(0);
                }
            }
        })
        .build(app_context())
        .expect("Could not initialize Pelagia Client");
    app.run(|app, event| {
        if let tauri::RunEvent::Exit = event {
            app.state::<downloads::DownloadManager>().deactivate();
            app.state::<ClientState>().stop();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    const APP_PERMISSIONS: &[(&str, &str)] = &[
        ("allow-client-preferences", "client_preferences"),
        ("allow-discover-servers", "discover_servers"),
        ("allow-connect", "connect"),
        ("allow-download-begin", "download_begin"),
        ("allow-download-write", "download_write"),
        ("allow-download-finish", "download_finish"),
        ("allow-download-abort", "download_abort"),
    ];

    #[test]
    fn generated_context_resolves_private_download_capability() {
        let mut context = app_context();
        let capability = CapabilityBuilder::new("test-workspace-download")
            .remote("http://pelagia-test.localhost:40123".to_string())
            .local(false)
            .window("workspace")
            .permission("allow-download-begin")
            .permission("allow-download-write")
            .permission("allow-download-finish")
            .permission("allow-download-abort");
        context
            .runtime_authority_mut()
            .add_capability(capability)
            .expect("compiled app ACL must resolve runtime download permissions");
    }

    #[test]
    fn generated_app_manifest_contains_only_reviewed_commands() {
        let manifests: serde_json::Value =
            serde_json::from_str(include_str!("../gen/schemas/acl-manifests.json")).unwrap();
        let app = &manifests["__app-acl__"];
        assert!(app["default_permission"].is_null());
        let permissions = app["permissions"].as_object().unwrap();
        assert_eq!(permissions.len(), APP_PERMISSIONS.len());
        for (permission, command) in APP_PERMISSIONS {
            assert_eq!(
                permissions[*permission]["commands"]["allow"],
                serde_json::json!([command])
            );
        }

        let settings: serde_json::Value =
            serde_json::from_str(include_str!("../capabilities/settings.json")).unwrap();
        assert_eq!(settings["windows"], serde_json::json!(["settings"]));
        assert_eq!(
            settings["permissions"],
            serde_json::json!([
                "core:default",
                "allow-client-preferences",
                "allow-discover-servers",
                "allow-connect"
            ])
        );
    }

    #[test]
    fn api_endpoint_policy() {
        assert_eq!(
            validate_api("https://example.org/api/").unwrap(),
            "https://example.org/api"
        );
        assert!(validate_api("http://127.0.0.1:8000").is_ok());
        assert!(validate_api("http://[::1]:8000").is_ok());
        assert!(validate_api("http://pelagia-vpn.internal:8000/api").is_ok());
        for invalid in [
            "https://user:password@example.org",
            "https://example.org?secret=x",
            "file:///tmp/data",
            "/api",
        ] {
            assert!(validate_api(invalid).is_err(), "{invalid}");
        }
    }

    #[test]
    fn discovery_document_filters_to_the_public_connection_fields() {
        let response = parse_discovery_document(
            br#"{
              "schema_version": 1,
              "name": "Icy Seas Pelagia Network",
              "description": " Known servers ",
              "instances": [{
                "name": "Demo",
                "description": " Public datasets ",
                "url": "http://pelagia-vpn.internal:8000/api/",
                "access": ["public", "vpn"],
                "default": true,
                "credentials": {"username": "must-not-escape"}
              }]
            }"#,
        )
        .unwrap();
        assert!(response.enabled);
        assert_eq!(response.name.as_deref(), Some("Icy Seas Pelagia Network"));
        assert_eq!(response.instances.len(), 1);
        assert_eq!(
            response.instances[0].url,
            "http://pelagia-vpn.internal:8000/api"
        );
        assert_eq!(response.instances[0].access, ["public", "vpn"]);
        let json = serde_json::to_string(&response).unwrap();
        assert!(!json.contains("must-not-escape"));
    }

    #[test]
    fn discovery_document_rejects_invalid_or_unbounded_entries() {
        assert!(parse_discovery_document(
            br#"{"schema_version":2,"name":"Network","instances":[]}"#
        )
        .is_err());
        let filtered = parse_discovery_document(br#"{"schema_version":1,"name":"Network","instances":[{"name":"Unsafe","url":"https://user:password@example.org"},{"name":"Valid","url":"https://example.org/api"}]}"#).unwrap();
        assert_eq!(filtered.instances.len(), 1);
        assert_eq!(filtered.rejected, 1);
        let instances = (0..DISCOVERY_INSTANCE_LIMIT + 1)
            .map(|index| serde_json::json!({"name": format!("Server {index}"), "url": "https://example.org/api"}))
            .collect::<Vec<_>>();
        let document =
            serde_json::json!({"schema_version": 1, "name": "Network", "instances": instances});
        assert!(parse_discovery_document(document.to_string().as_bytes()).is_err());
    }

    #[test]
    fn discovery_source_is_https_and_has_no_request_components() {
        assert!(parse_discovery_url("https://pelagia.studio/discovery.json").is_ok());
        for invalid in [
            "http://pelagia.studio/discovery.json",
            "https://user:password@pelagia.studio/discovery.json",
            "https://pelagia.studio/discovery.json?override=true",
            "file:///tmp/discovery.json",
        ] {
            assert!(parse_discovery_url(invalid).is_err(), "{invalid}");
        }
    }

    #[test]
    fn preferences_mark_only_an_absent_file_as_fresh() {
        assert!(Preferences::default().is_fresh);
        let saved: Preferences =
            serde_json::from_str(r#"{"api":"https://example.org/api","recent":[]}"#).unwrap();
        assert!(!saved.is_fresh);
        assert!(!serde_json::to_string(&Preferences::default())
            .unwrap()
            .contains("is_fresh"));
        let response: PreferencesResponse = Preferences::default().into();
        assert!(serde_json::to_string(&response)
            .unwrap()
            .contains("isFresh"));
    }
    #[test]
    fn secrets_are_random_and_sufficient() {
        let a = secret().unwrap();
        assert_eq!(a.len(), 64);
        assert_ne!(a, secret().unwrap());
    }
    #[test]
    fn workspace_downloads_require_the_private_origin() {
        let origin = url::Url::parse("http://pelagia-private.localhost:4000/")
            .unwrap()
            .origin();
        for target in [
            "http://pelagia-private.localhost:4000/api/exports/id/download",
            "http://pelagia-private.localhost:4000/help/review/source",
            "blob:http://pelagia-private.localhost:4000/fixture",
        ] {
            assert!(is_workspace_download(
                &url::Url::parse(target).unwrap(),
                &origin
            ));
        }
        for target in [
            "http://other.localhost:4000/api/exports/id/download",
            "http://pelagia-private.localhost:4001/api/exports/id/download",
            "http://pelagia-private.localhost:4000/desktop-bootstrap",
            "blob:https://example.org/fixture",
            "data:text/plain,fixture",
        ] {
            assert!(!is_workspace_download(
                &url::Url::parse(target).unwrap(),
                &origin
            ));
        }
    }
    #[test]
    fn simultaneous_downloads_keep_distinct_destinations() {
        let root = tempfile::tempdir().unwrap();
        let suggested = Path::new("archive.zip");
        let first = reserve_download(root.path(), suggested).unwrap();
        let second = reserve_download(root.path(), suggested).unwrap();
        assert_ne!(first, second);
        assert_eq!(first.file_name().unwrap(), "archive.zip");
        assert_eq!(second.file_name().unwrap(), "archive.zip");
        assert!(first.parent().unwrap().is_dir());
        assert!(!first.exists());
    }
}
