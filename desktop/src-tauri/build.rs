fn main() {
    // The things the page may ask the application for. Naming them here
    // makes them permissions, which `capabilities/main.json` then grants.
    let commands = tauri_build::AppManifest::new().commands(&["pick_folder", "open_external", "take_opened", "startup_problem"]);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(commands))
        .expect("failed to run tauri-build");
}
