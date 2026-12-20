# Desktop application

The desktop application is the [web interface](web-ui.md) in a window of its
own, with awd2gltf and its Python packed inside. Nothing else has to be
installed: no Python, no browser, no command line. Blender is still needed
for rendering sprites and for **Open in Blender**, as everywhere else.

## Installing it

Installers are attached to each [release](https://github.com/Nosvemos/awd2gltf/releases):

| System  | File                         | Notes                                              |
|---------|------------------------------|----------------------------------------------------|
| Windows | `awd2gltf_x.y.z_x64-setup.exe` | Installs for the current user, no administrator rights needed |
| macOS   | `awd2gltf_x.y.z_aarch64.dmg`   | Apple silicon                                      |
| Linux   | `.AppImage` or `.deb`        | Needs WebKitGTK 4.1, which the `.deb` asks for     |

The installers are not signed. Windows SmartScreen and macOS Gatekeeper warn
about that the first time: choose **More info › Run anyway** on Windows, and
right-click the application and choose **Open** on macOS.

The Windows build is the one that is tried by hand before a release. The
macOS and Linux builds come out of the same sources in CI; please [open an
issue](https://github.com/Nosvemos/awd2gltf/issues) if one misbehaves.

## What it adds to the page

- It starts without a folder and asks for one; later it reopens the folder
  that was open last.
- **File › Open a folder** (<kbd>Ctrl</kbd> <kbd>O</kbd>) shows the system's
  folder dialog.
- A folder or a file dropped on the window is opened. So is a model
  (`.awd`), a texture (`.atf`) or a particle effect (`.awp`) opened with the
  application: the installer offers awd2gltf for these file types, and a
  second start hands its file to the window that is already open.
- **Show in folder** on converted files and rendered sprites opens the file
  manager there.
- Links to other sites open in the system's browser.
- On macOS, where a window does not save downloads by itself, the
  application saves them in the Downloads folder and the page says where
  the file went. On Windows and Linux the web view saves them itself.
- The window remembers its size and place.

Everything else is the web interface: see [web-ui.md](web-ui.md) for the
workspace, the export options, the keyboard and rendering.

## How it is put together

```
desktop/
├── splash/             the screen shown while the backend starts
├── backend/            packs awd2gltf with PyInstaller
│   ├── main.py         what the packed program runs: the command line
│   ├── awd2gltf-backend.spec
│   ├── build.py        runs PyInstaller and tries the result
│   └── icon.py         draws the application icon
└── src-tauri/          the window: a Tauri 2 application in Rust
    ├── src/main.rs     window, folder dialog, drops, files opened with it, downloads
    ├── src/backend.rs  starting and stopping the backend
    ├── capabilities/   what the page may ask the application for
    └── tauri.conf.json
```

The application starts the packed program as `awd2gltf-backend ui --embedded`
(see [`ui`](cli.md#ui)), reads the address it prints and shows that page. The
backend listens on `127.0.0.1` only, on port 47810 when that is free (the
page keeps its settings under its address). When the window closes, the
application closes the backend's standard input; the backend stops its
renders and leaves, and is ended after a few seconds if it does not.

The page may ask the application for four things and nothing more: the folder
dialog, opening a web address in the system's browser, the path that was
dropped or opened, and why starting failed. The window refuses to show any
other site.

The packed program is the whole command line, so the Blender add-on that the
application installs calls it for conversions, and a terminal can too:

```
"C:\Users\you\AppData\Local\awd2gltf\backend\awd2gltf-backend.exe" convert ship.awd
```

## Building it

You need [Rust](https://rustup.rs/) 1.93 or newer, Node 22.12 or newer and a
Python with awd2gltf's dependencies and PyInstaller. On Linux also the
[packages Tauri lists](https://tauri.app/start/prerequisites/#linux)
(WebKitGTK 4.1 and friends).

```bash
pip install . pyinstaller
cd desktop
npm ci
npm run build       # packs the backend, then builds the application and its installer
```

The installer lands in `desktop/src-tauri/target/release/bundle/`. `npm run
backend` packs the backend alone and tries it: it must serve the page, stop
when told and decode a JPEG XR texture.

While working on the application, `npm run dev` starts it without packing
anything: a development build runs `python -m awd2gltf` from the checkout.
Set `AWD2GLTF_BACKEND` to the path of another program to run that instead.
The page is the committed build in `src/awd2gltf/web/`; rebuild it in
`frontend/` to see a change.

The version is written in `desktop/package.json`,
`desktop/src-tauri/Cargo.toml` and `desktop/src-tauri/tauri.conf.json`; a test
checks that they match the Python package.
