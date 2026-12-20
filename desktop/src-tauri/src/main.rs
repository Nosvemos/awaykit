//! The awd2gltf desktop application.
//!
//! It starts the Python program as a local server (see `backend`), shows the
//! server's page in one window and gives the page what a browser cannot: the
//! system's folder dialog, files dropped on the window, files opened with the
//! application, links that open in the system's browser and, on macOS,
//! downloads that are saved.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod backend;

use std::collections::HashMap;
use std::ffi::OsString;
use std::hash::{DefaultHasher, Hash, Hasher};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use tauri::webview::DownloadEvent;
use tauri::{
    AppHandle, DragDropEvent, Manager, RunEvent, State, Url, Webview, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_opener::OpenerExt;

const WINDOW: &str = "main";

#[derive(Default)]
struct Shell {
    backend: Mutex<Option<backend::Backend>>,
    /// A folder or file the page should show next: dropped on the window, or
    /// opened with the application.
    opened: Mutex<Option<PathBuf>>,
    /// Why the server did not start, for the starting screen to show.
    problem: Mutex<Option<String>>,
    /// Where the downloads that are under way are being saved, by their address.
    downloads: Mutex<HashMap<u64, PathBuf>>,
}

/// The system's folder dialog. `None` when it was closed without a choice.
#[tauri::command]
async fn pick_folder(window: WebviewWindow, start: Option<String>) -> Option<String> {
    let mut dialog = window.dialog().file().set_title("Open a folder").set_parent(&window);
    if let Some(start) = start.filter(|folder| Path::new(folder).is_dir()) {
        dialog = dialog.set_directory(start);
    }
    let folder = dialog.blocking_pick_folder()?.into_path().ok()?;
    Some(folder.to_string_lossy().into_owned())
}

/// Open a web address in the system's browser.
#[tauri::command]
fn open_external(app: AppHandle, url: String) -> Result<(), String> {
    let address = Url::parse(&url).map_err(|error| error.to_string())?;
    if !matches!(address.scheme(), "http" | "https") {
        return Err("only web addresses open in the browser".into());
    }
    app.opener().open_url(address.as_str(), None::<&str>).map_err(|error| error.to_string())
}

/// The path the page should show next, once.
#[tauri::command]
fn take_opened(shell: State<Shell>) -> Option<String> {
    let path = shell.opened.lock().ok()?.take()?;
    Some(path.to_string_lossy().into_owned())
}

/// Why the server did not start, if it did not. The starting screen asks.
#[tauri::command]
fn startup_problem(shell: State<Shell>) -> Option<String> {
    shell.problem.lock().ok()?.clone()
}

/// Keep a path for the page and tell it that one is waiting. A page that is
/// still loading asks for it when it is ready.
fn offer(app: &AppHandle, path: PathBuf) {
    if let Ok(mut opened) = app.state::<Shell>().opened.lock() {
        *opened = Some(path);
    }
    if let Some(window) = app.get_webview_window(WINDOW) {
        let _ = window.eval("window.dispatchEvent(new Event('awd2gltf:open'))");
    }
}

/// The first argument that names something on disk. The arguments are taken
/// as the system gives them: a name need not be Unicode.
fn named_path(args: impl IntoIterator<Item = OsString>, folder: Option<&Path>) -> Option<PathBuf> {
    args.into_iter()
        .filter(|arg| arg.as_encoded_bytes().first() != Some(&b'-'))
        .map(PathBuf::from)
        .map(|path| match folder {
            Some(folder) if path.is_relative() => folder.join(path),
            _ => path,
        })
        .find(|path| path.exists())
}

/// The window shows the starting screen and the server's page, nothing else.
fn may_show(url: &Url) -> bool {
    match url.scheme() {
        "tauri" | "about" => true,
        "http" | "https" => matches!(url.host_str(), Some("127.0.0.1" | "tauri.localhost")),
        _ => false,
    }
}

/// What the window may save: a file of the server's page, or one the page made.
fn may_save(url: &Url) -> bool {
    match url.scheme() {
        "data" => true,
        "blob" => Url::parse(url.path()).is_ok_and(|inner| may_show(&inner)),
        _ => may_show(url),
    }
}

/// A short name for the address of a download: a picture the page made is
/// its whole content as an address.
fn download_key(url: &Url) -> u64 {
    let mut hasher = DefaultHasher::new();
    url.as_str().hash(&mut hasher);
    hasher.finish()
}

/// Save what the page downloads in the Downloads folder and tell the page
/// when it is there. The web view of macOS drops a download that nothing
/// takes, so the window takes them there; the other systems save them
/// themselves and are left to.
fn save_download(webview: Webview, event: DownloadEvent<'_>) -> bool {
    let shell = webview.state::<Shell>();
    match event {
        DownloadEvent::Requested { url, destination } => {
            if !may_save(&url) {
                return false;
            }
            // The destination is already a free name in the Downloads folder.
            if let Ok(mut downloads) = shell.downloads.lock() {
                downloads.insert(download_key(&url), destination.clone());
            }
            true
        }
        DownloadEvent::Finished { url, path, success } => {
            let kept = shell.downloads.lock().ok().and_then(|mut downloads| downloads.remove(&download_key(&url)));
            // macOS does not say where the file went: it is where it was sent.
            let path = path.or(kept).map(|path| path.to_string_lossy().into_owned());
            let detail = serde_json::json!({ "path": path, "saved": success });
            let _ = webview.eval(format!(
                "window.dispatchEvent(new CustomEvent('awd2gltf:download', {{ detail: {detail} }}))"
            ));
            true
        }
        _ => true,
    }
}

/// Start the server and send the window to its page, or tell the starting
/// screen why there is none.
fn launch(app: AppHandle, start: Option<PathBuf>) {
    let bundled = app.path().resource_dir().ok().map(|folder| folder.join("backend"));
    let started = backend::start(bundled.as_deref(), start.as_deref());
    let Some(window) = app.get_webview_window(WINDOW) else {
        if let Ok(backend) = started {
            backend.stop(); // the window was closed meanwhile
        }
        return;
    };
    match started {
        Ok(backend) => {
            let url = Url::parse(&backend.url);
            if let Ok(mut running) = app.state::<Shell>().backend.lock() {
                *running = Some(backend);
            }
            if let Ok(url) = url {
                let _ = window.navigate(url);
            }
        }
        Err(reason) => {
            if let Ok(mut problem) = app.state::<Shell>().problem.lock() {
                *problem = Some(reason);
            }
            // A starting screen that has not loaded yet asks when it has.
            let _ = window.eval("window.dispatchEvent(new Event('awd2gltf:failed'))");
        }
    }
}

fn main() {
    let app = tauri::Builder::default()
        // Starting the application again shows the window that is already
        // there, with the file it was started on.
        .plugin(tauri_plugin_single_instance::init(|app, args, folder| {
            if let Some(window) = app.get_webview_window(WINDOW) {
                let _ = window.unminimize();
                let _ = window.show();
                let _ = window.set_focus();
            }
            // The plugin hands the arguments over as text, with what is not Unicode replaced.
            let args = args.into_iter().skip(1).map(OsString::from);
            if let Some(path) = named_path(args, Some(Path::new(&folder))) {
                offer(app, path);
            }
        }))
        .plugin(tauri_plugin_window_state::Builder::default().build())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(Shell::default())
        .invoke_handler(tauri::generate_handler![pick_folder, open_external, take_opened, startup_problem])
        .setup(|app| {
            let mut window = WebviewWindowBuilder::new(app, WINDOW, WebviewUrl::App("index.html".into()))
                .title("awd2gltf")
                .inner_size(1360.0, 860.0)
                .min_inner_size(760.0, 520.0)
                .center() // the first time; later it returns to where it was left
                .on_navigation(may_show);
            if cfg!(target_os = "macos") {
                window = window.on_download(save_download);
            }
            let window = window.build()?;
            // On a screen smaller than the window, fill the screen rather than
            // hang over its edges.
            if let (Ok(Some(monitor)), Ok(size)) = (window.current_monitor(), window.outer_size()) {
                let room = monitor.work_area().size;
                if size.width > room.width || size.height > room.height {
                    let _ = window.maximize();
                }
            }
            let handle = app.handle().clone();
            window.on_window_event(move |event| {
                if let WindowEvent::DragDrop(DragDropEvent::Drop { paths, .. }) = event {
                    if let Some(path) = paths.first() {
                        offer(&handle, path.clone());
                    }
                }
            });
            let handle = app.handle().clone();
            // Not `args`, which stops the application on an argument that is not Unicode.
            let start = named_path(std::env::args_os().skip(1), None);
            std::thread::spawn(move || launch(handle, start));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("the application could not start");

    app.run(|app, event| match event {
        RunEvent::Exit => {
            let running = app.state::<Shell>().backend.lock().ok().and_then(|mut slot| slot.take());
            if let Some(backend) = running {
                backend.stop();
            }
        }
        // macOS hands over files opened with the application this way.
        #[cfg(target_os = "macos")]
        RunEvent::Opened { urls } => {
            if let Some(path) = urls.iter().find_map(|url| url.to_file_path().ok()) {
                offer(app, path);
            }
        }
        _ => {}
    });
}
