fn main() {
    println!("cargo:rerun-if-changed=permissions/client.toml");
    let attributes = tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().permissions_path_pattern("./permissions/client.toml"),
    );
    tauri_build::try_build(attributes).expect("failed to build Pelagia Client Tauri context");
}
