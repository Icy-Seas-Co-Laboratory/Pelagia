#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Serialize};
use serde_json::{json, Value};
use std::{
    io::{BufRead, BufReader, Write},
    path::{Component, Path, PathBuf},
    process::{Child, ChildStdin, ChildStdout, Command, Stdio},
    sync::{Arc, Mutex},
};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_dialog::{DialogExt, FilePath};

struct ServiceProcess {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

#[derive(Clone)]
struct AccessGrant {
    path: PathBuf,
    descendants: bool,
}

#[derive(Serialize)]
struct SelectedPath {
    path: String,
}

#[derive(Serialize)]
struct SelectedPaths {
    paths: Vec<String>,
}

#[derive(Default)]
struct RegistryState {
    service: Mutex<Option<ServiceProcess>>,
    permitted_paths: Mutex<Vec<AccessGrant>>,
}

impl RegistryState {
    fn permit_existing(&self, path: PathBuf, descendants: bool) -> Result<String, String> {
        let path = path.canonicalize().map_err(|_| "Could not resolve the selected path.".to_string())?;
        self.permitted_paths.lock().map_err(|_| "Registry state is unavailable.".to_string())?.push(AccessGrant { path: path.clone(), descendants });
        Ok(path.to_string_lossy().into_owned())
    }

    fn permit_new_file(&self, path: PathBuf) -> Result<String, String> {
        let parent = path.parent().ok_or("The selected location has no parent directory.")?.canonicalize().map_err(|_| "Could not resolve the selected location.")?;
        let path = parent.join(path.file_name().ok_or("The selected location has no filename.")?);
        self.permitted_paths.lock().map_err(|_| "Registry state is unavailable.".to_string())?.push(AccessGrant { path: path.clone(), descendants: false });
        Ok(path.to_string_lossy().into_owned())
    }

    fn permits(&self, path: &Path) -> Result<bool, String> {
        let canonical = canonical_or_existing_parent(path)?;
        let permitted = self.permitted_paths.lock().map_err(|_| "Registry state is unavailable.".to_string())?;
        Ok(permitted.iter().any(|grant| canonical == grant.path || (grant.descendants && canonical.starts_with(&grant.path))))
    }
}

/// Resolve an existing location, or reconstruct a missing location from its
/// nearest canonical parent. This prevents a caller from escaping an exact
/// save grant with lexical `..` components.
fn canonical_or_existing_parent(path: &Path) -> Result<PathBuf, String> {
    if !path.is_absolute() {
        return Err("Registry paths must be absolute.".into());
    }
    if path.components().any(|component| matches!(component, Component::ParentDir)) {
        return Err("Registry paths cannot contain parent-directory components.".into());
    }
    let mut candidate = path;
    let mut missing = Vec::new();
    while !candidate.exists() {
        let name = candidate.file_name().ok_or("Could not resolve the selected path.")?;
        missing.push(name.to_os_string());
        candidate = candidate.parent().ok_or("Could not resolve the selected path.")?;
    }
    let mut resolved = candidate.canonicalize().map_err(|_| "Could not resolve the selected path.".to_string())?;
    for name in missing.iter().rev() {
        resolved.push(name);
    }
    Ok(resolved)
}

fn service_command(app: &AppHandle) -> Result<Command, String> {
    let mut command = if cfg!(debug_assertions) {
        let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let python = root.join(if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        });
        if !python.is_file() {
            return Err("The managed Python environment is unavailable. Run ./scripts/pelagia_env sync dev.".into());
        }
        let mut value = Command::new(python);
        value.arg(root.join("apps/pelagic-registry/service/pelagic_registry_service.py"));
        value
    } else {
        let resources = app.path().resource_dir().map_err(|_| "Could not locate Registry resources.".to_string())?;
        let program = resources.join("service/pelagic-registry-service").join(if cfg!(windows) { "pelagic-registry-service.exe" } else { "pelagic-registry-service" });
        if !program.is_file() {
            return Err("The bundled Registry service is unavailable.".into());
        }
        Command::new(program)
    };
    let history = app.path().app_local_data_dir().map_err(|_| "Could not locate Registry checkpoint storage.".to_string())?.join("history");
    command.env("PELAGIC_REGISTRY_HISTORY_DIR", history);
    command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::inherit());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    Ok(command)
}

fn service<'a>(app: &AppHandle, state: &'a RegistryState) -> Result<std::sync::MutexGuard<'a, Option<ServiceProcess>>, String> {
    let mut state_guard = state.service.lock().map_err(|_| "Registry service state is unavailable.".to_string())?;
    let restart = state_guard.as_mut().map(|entry| entry.child.try_wait().ok().flatten().is_some()).unwrap_or(true);
    if restart {
        let mut child = service_command(app)?.spawn().map_err(|error| format!("Could not start the Registry service: {error}"))?;
        let stdin = child.stdin.take().ok_or("Registry service stdin is unavailable.")?;
        let stdout = child.stdout.take().ok_or("Registry service stdout is unavailable.")?;
        *state_guard = Some(ServiceProcess { child, stdin, stdout: BufReader::new(stdout) });
    }
    Ok(state_guard)
}

fn validate_paths(state: &RegistryState, params: &Value) -> Result<(), String> {
    let params = params.as_object().ok_or("Registry request params must be an object.")?;
    // Service methods accept only these top-level location fields. Do not walk
    // arbitrary metadata, where strings named `path` are scientific metadata.
    for key in ["path", "destination", "project_path", "source_path", "destination_path"] {
        if let Some(value) = params.get(key) {
            let candidate = value.as_str().ok_or_else(|| format!("{key} must be a string path."))?;
            if !state.permits(Path::new(candidate))? {
                return Err("Choose files and folders through Pelagic Registry before using them.".into());
            }
        }
    }
    if let Some(value) = params.get("source_paths") {
        let paths = value.as_array().ok_or("source_paths must be an array of file paths.")?;
        if paths.is_empty() {
            return Err("source_paths must include at least one file path.".into());
        }
        for value in paths {
            let candidate = value.as_str().ok_or("source_paths must contain only string paths.")?;
            if !state.permits(Path::new(candidate))? {
                return Err("Choose image files through Pelagic Registry before importing them.".into());
            }
        }
    }
    if let Some(value) = params.get("document_path") {
        let candidate = value.as_str().ok_or("document_path must be a string path.")?;
        if !state.permits(Path::new(candidate))? {
            return Err("Choose the metadata document through Pelagic Registry before importing it.".into());
        }
    }
    Ok(())
}

fn registry_call_blocking(app: &AppHandle, state: &RegistryState, request: Value) -> Result<Value, String> {
    let method = request.get("method").and_then(Value::as_str).filter(|value| !value.trim().is_empty()).ok_or("Registry request requires a method.")?;
    let params = request.get("params").cloned().unwrap_or_else(|| json!({}));
    if !params.is_object() { return Err("Registry request params must be an object.".into()); }
    validate_paths(&state, &params)?;
    let mut process = service(app, state)?;
    let process = process.as_mut().ok_or("Registry service is unavailable.")?;
    let line = serde_json::to_string(&json!({"method": method, "params": params})).map_err(|_| "Could not encode Registry request.".to_string())?;
    process.stdin.write_all(line.as_bytes()).and_then(|_| process.stdin.write_all(b"\n")).and_then(|_| process.stdin.flush()).map_err(|_| "Registry service stopped while handling the request.".to_string())?;
    let mut response = String::new();
    process.stdout.read_line(&mut response).map_err(|_| "Registry service returned no response.".to_string())?;
    let response: Value = serde_json::from_str(&response).map_err(|_| "Registry service returned malformed data.".to_string())?;
    if let Some(error) = response.get("error").and_then(Value::as_str) { return Err(error.to_string()); }
    response.get("result").cloned().ok_or("Registry service response had no result.".into())
}

#[tauri::command]
async fn registry_call(app: AppHandle, state: State<'_, Arc<RegistryState>>, request: Value) -> Result<Value, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || registry_call_blocking(&app, &state, request))
        .await
        .map_err(|_| "Registry service request could not be completed.".to_string())?
}

fn selected_path(path: Option<FilePath>, state: &RegistryState, descendants: bool) -> Result<Option<SelectedPath>, String> {
    let Some(path) = path else { return Ok(None); };
    let path = path.as_path().ok_or("The selected location is not a local path.")?;
    Ok(Some(SelectedPath { path: state.permit_existing(path.to_path_buf(), descendants)? }))
}

fn selected_paths(paths: Option<Vec<FilePath>>, state: &RegistryState) -> Result<Option<SelectedPaths>, String> {
    let Some(paths) = paths else { return Ok(None); };
    let mut granted = Vec::with_capacity(paths.len());
    for path in paths {
        let path = path.as_path().ok_or("The selected location is not a local path.")?;
        granted.push(state.permit_existing(path.to_path_buf(), false)?);
    }
    Ok(Some(SelectedPaths { paths: granted }))
}

#[tauri::command]
async fn pick_dataset_file(app: AppHandle, state: State<'_, Arc<RegistryState>>, initial_path: Option<String>) -> Result<Option<SelectedPath>, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let mut dialog = app.dialog().file().add_filter("SQLite dataset", &["sqlite", "db", "sqlite3"]);
        if let Some(path) = initial_path.as_deref().map(Path::new) {
            if let Some(parent) = path.parent().filter(|path| path.is_dir()) {
                dialog = dialog.set_directory(parent);
            }
            if let Some(name) = path.file_name().and_then(|name| name.to_str()) {
                dialog = dialog.set_file_name(name);
            }
        }
        selected_path(dialog.blocking_pick_file(), &state, false)
    }).await.map_err(|_| "Dataset picker could not be completed.".to_string())?
}

#[tauri::command]
async fn pick_image_files(app: AppHandle, state: State<'_, Arc<RegistryState>>) -> Result<Option<SelectedPaths>, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        selected_paths(
            app.dialog().file().add_filter("ROI images", &["png", "jpg", "jpeg", "tif", "tiff"]).blocking_pick_files(),
            &state,
        )
    }).await.map_err(|_| "Image picker could not be completed.".to_string())?
}

#[tauri::command]
async fn pick_metadata_file(app: AppHandle, state: State<'_, Arc<RegistryState>>) -> Result<Option<SelectedPath>, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        selected_path(
            app.dialog().file().add_filter("Metadata document", &["toml", "json", "yaml", "yml"]).blocking_pick_file(),
            &state,
            false,
        )
    }).await.map_err(|_| "Metadata document picker could not be completed.".to_string())?
}

#[tauri::command]
async fn pick_directory(app: AppHandle, state: State<'_, Arc<RegistryState>>) -> Result<Option<SelectedPath>, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        selected_path(app.dialog().file().blocking_pick_folder(), &state, true)
    }).await.map_err(|_| "Folder picker could not be completed.".to_string())?
}

#[tauri::command]
async fn save_export_file(app: AppHandle, state: State<'_, Arc<RegistryState>>, suggested_name: Option<String>, preferences: Option<bool>, title: Option<String>, starting_directory: Option<String>) -> Result<Option<SelectedPath>, String> {
    let state = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let name = suggested_name.filter(|name| !name.trim().is_empty()).unwrap_or_else(|| "pelagic-registry-export.sqlite".into());
        let mut dialog = app.dialog().file().set_file_name(&name);
        if let Some(title) = title {
            dialog = dialog.set_title(title);
        }
        if let Some(directory) = starting_directory.as_deref().map(Path::new) {
            if state.permits(directory).unwrap_or(false) && directory.is_dir() {
                dialog = dialog.set_directory(directory);
            }
        }
        let path = if preferences.unwrap_or(false) {
            dialog.add_filter("Registry preferences", &["toml"]).blocking_save_file()
        } else {
            dialog.add_filter("SQLite dataset", &["sqlite"]).blocking_save_file()
        };
        // A save grant is exact. A later request cannot use it to write sibling files.
        let Some(path) = path else { return Ok(None); };
        let path = path.as_path().ok_or("The selected location is not a local path.")?.to_path_buf();
        Ok(Some(SelectedPath { path: state.permit_new_file(path)? }))
    }).await.map_err(|_| "Export location picker could not be completed.".to_string())?
}

fn main() {
    tauri::Builder::default()
        .manage(Arc::new(RegistryState::default()))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_single_instance::init(|app, _, _| { if let Some(window) = app.get_webview_window("main") { let _ = window.set_focus(); } }))
        .invoke_handler(tauri::generate_handler![registry_call, pick_dataset_file, pick_image_files, pick_metadata_file, pick_directory, save_export_file])
        .run(tauri::generate_context!())
        .expect("failed to run Pelagic Registry");
}
