//! The part of awd2gltf that reads files: the Python program, started as a
//! local server that this application shows in its window.

use std::io::{BufRead, BufReader, Read};
use std::net::TcpListener;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

/// The page keeps its settings under its address, so the address must be the
/// same every time the application starts.
const PORT: u16 = 47810;
/// A first start can be slow: a virus scanner reads every packed file once.
const STARTUP: Duration = Duration::from_secs(60);
/// How long the server gets to stop a running render and leave.
const GOODBYE: Duration = Duration::from_secs(8);

pub struct Backend {
    child: Child,
    pub url: String,
}

impl Backend {
    /// Ask the server to stop, and end it if it does not.
    pub fn stop(mut self) {
        drop(self.child.stdin.take()); // its closed input tells it to leave
        let deadline = Instant::now() + GOODBYE;
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            std::thread::sleep(Duration::from_millis(40));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The command that runs awd2gltf, without its arguments.
///
/// `AWD2GLTF_BACKEND` names one for testing. An installed application carries
/// its own in `bundled`. A development build runs the Python sources of this
/// checkout; anything else falls back to an `awd2gltf` on `PATH`.
fn program(bundled: Option<&Path>) -> Command {
    if let Some(custom) = std::env::var_os("AWD2GLTF_BACKEND") {
        return Command::new(custom);
    }
    let name = if cfg!(windows) { "awd2gltf-backend.exe" } else { "awd2gltf-backend" };
    if let Some(packed) = bundled.map(|folder| folder.join(name)).filter(|file| file.is_file()) {
        return Command::new(packed);
    }
    if cfg!(debug_assertions) {
        let mut python = Command::new(if cfg!(windows) { "python" } else { "python3" });
        python
            .args(["-m", "awd2gltf"])
            .env("PYTHONPATH", concat!(env!("CARGO_MANIFEST_DIR"), "/../../src"));
        return python;
    }
    Command::new("awd2gltf")
}

/// Our port, or 0 (any free one) when another program keeps it.
fn port() -> u16 {
    // A server that was just closed may need a moment to let go of it.
    for _ in 0..25 {
        if TcpListener::bind(("127.0.0.1", PORT)).is_ok() {
            return PORT;
        }
        std::thread::sleep(Duration::from_millis(120));
    }
    0
}

/// Start the server, on `open` (a folder, or a file to show) when given, and
/// wait for its address.
pub fn start(bundled: Option<&Path>, open: Option<&Path>) -> Result<Backend, String> {
    let mut command = program(bundled);
    command.arg("ui");
    if let Some(path) = open {
        command.arg(path);
    }
    command
        .args(["--embedded", "--host", "127.0.0.1", "--port", &port().to_string()])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW: no console flashes up
    }
    let name = command.get_program().to_string_lossy().into_owned();
    let mut child = command.spawn().map_err(|error| format!("cannot start {name}: {error}"))?;

    // What the server complains about, to show when it does not come up.
    let complaints = Arc::new(Mutex::new(String::new()));
    if let Some(mut stderr) = child.stderr.take() {
        let complaints = Arc::clone(&complaints);
        std::thread::spawn(move || {
            let mut chunk = [0u8; 2048];
            while let Ok(read @ 1..) = stderr.read(&mut chunk) {
                if let Ok(mut text) = complaints.lock() {
                    text.push_str(&String::from_utf8_lossy(&chunk[..read]));
                    if text.len() > 6000 {
                        let cut = text.char_indices().map(|(at, _)| at).find(|at| *at >= text.len() - 4000);
                        *text = text.split_off(cut.unwrap_or(0));
                    }
                }
            }
        });
    }

    // Its first line of output is its address.
    let (hello, heard) = mpsc::channel();
    if let Some(stdout) = child.stdout.take() {
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            let mut line = String::new();
            let _ = reader.read_line(&mut line);
            let _ = hello.send(line);
            let _ = std::io::copy(&mut reader, &mut std::io::sink());
        });
    }
    let line = heard.recv_timeout(STARTUP).unwrap_or_default();
    let url = serde_json::from_str::<serde_json::Value>(&line)
        .ok()
        .and_then(|said| said.get("url").and_then(|url| url.as_str()).map(str::to_owned));
    match url {
        Some(url) => Ok(Backend { child, url }),
        None => {
            let _ = child.kill();
            let _ = child.wait();
            std::thread::sleep(Duration::from_millis(150)); // let the last complaint arrive
            let said = complaints.lock().map(|text| text.trim().to_owned()).unwrap_or_default();
            Err(if said.is_empty() { format!("{name} did not answer") } else { said })
        }
    }
}
