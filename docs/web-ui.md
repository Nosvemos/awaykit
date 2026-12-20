# Web interface

```bash
awd2gltf ui                 # the current folder
awd2gltf ui path/to/assets  # another folder
```

![The awd2gltf web interface with a model selected](images/web-ui.jpg)

`awd2gltf ui` starts a small local web server (Python standard library only)
and opens `http://localhost:8765` in your browser. The page is a workspace for
one job: pick a file, look at it closely, choose how it should be exported,
convert it.

## The workspace

The window has three panels with a menu bar above and a status bar below. Drag
the edges between panels to resize them; <kbd>[</kbd> and <kbd>]</kbd> hide the
side panels. In a window narrower than 760 pixels the panels are shown one at a
time, with a switch at the top.

**Files** (left). The `.awd` models and the textures (`.atf`, `.png`, `.jpg`)
under the folder, on two tabs and grouped by subfolder. Search matches every
word against the path; <kbd>/</kbd> jumps to the search box and the arrow keys
open the previous or next file. The button at the bottom converts every listed
model (or every ATF texture), or only the ones that match the search.

**Viewport** (centre). A model opens in a 3D view: drag to orbit, scroll to
zoom, right-drag to pan. The bar above it holds

- the shading: **Textured** (as it will be exported), **Solid**, **Wire** and
  **Normals**;
- **View**: look from the front, back, left, right, top or bottom, frame the
  model, switch between perspective and orthographic, start a turntable;
- overlays: floor grid, axis lines, axis gizmo, statistics, bounding box, back
  faces;
- light strength and angle, field of view and the backdrop;
- a button that saves the view as a PNG.

A model with vertex or skeleton animations gets a timeline under the view: pick a clip,
play it, drag through its frames, change the speed, loop.

A texture opens in a viewer with zoom and pan, a switch for the channels (RGBA,
RGB, or red, green, blue and alpha on their own), 3 × 3 tiling to check seams
and a choice of backdrop.

**Outliner and properties** (right). The outliner is the tree of objects in the
model. Click an object to select it (a box marks it in the view) and click its
eye to hide it. Below it are three tabs:

- **Export**: the format and the options in the table below, the **Convert**
  button and, after a conversion, the files that were written with a download
  link. Conversions with more than one file download as a zip.
- **Object**: the selected object's size, transform and materials, or the
  totals of the whole model when nothing is selected.
- **File**: the AWD version and compression, the textures that were found for
  each channel, the materials and anything in the file that is not converted.

<kbd>Ctrl</kbd> <kbd>K</kbd> opens a search over every file and command.
**File › Settings** (<kbd>Ctrl</kbd> <kbd>,</kbd>) holds the theme (dark, light
or the system's), the viewport and texture viewer defaults and the export
options in one place. Settings are kept in the browser.

## Export options

The 3D view is built with the same options as the export, so what you see is
what is written.

| Option                    | Default  | Meaning                                                   |
|---------------------------|----------|-----------------------------------------------------------|
| Format                    | GLB      | `.glb` (one file), `.gltf` (with a `.bin` and PNG textures beside it) or `.obj` (with an `.mtl`; no animations). |
| Scale                     | 1×       | Multiplies the size of the model. AWD has no unit; glTF means metres. |
| Origin                    | Keep     | Keep the file's origin, or move the model so the origin is at its centre or at the middle of its base. |
| Recompute normals         | off      | Replace the file's normals with smooth ones computed from the triangles. |
| Leave out hidden objects  | on       | Objects hidden in the outliner are not exported.          |
| Find textures by file name | on      | Look for `<name>_<channel>.<ext>` files next to the model and in the `-t` folders. |
| Double-sided              | off      | Mark every material as double-sided. glTF only.           |
| Unlit                     | off      | Write shadeless materials (`KHR_materials_unlit`). glTF only. |
| Texture size              | Original | Shrink textures whose longer side is above the limit.     |
| Animations                | all      | Leave all animations out, or untick single clips.         |

ATF textures convert to PNG at full size, with transparency kept.

Converted files are saved in `awd2gltf-out/` inside the folder (change it with
`-o`), in the same subfolders as their sources: `models/ship.awd` becomes
`awd2gltf-out/models/ship.glb`. glTF and OBJ write several files, so each
model gets a folder of its own: `awd2gltf-out/models/ship/ship.gltf`.

## Keyboard

<kbd>?</kbd> lists every shortcut in the page.

| Keys                                         | Action                              |
|----------------------------------------------|-------------------------------------|
| <kbd>Ctrl</kbd> <kbd>K</kbd>                 | Search files and commands           |
| <kbd>/</kbd>                                 | Search the file list                |
| <kbd>↑</kbd> <kbd>↓</kbd>                    | Previous or next file               |
| <kbd>Ctrl</kbd> <kbd>Enter</kbd>             | Convert the open file               |
| <kbd>Ctrl</kbd> <kbd>Shift</kbd> <kbd>Enter</kbd> | Convert every listed file      |
| <kbd>F</kbd>                                 | Frame the model                     |
| <kbd>1</kbd> <kbd>3</kbd> <kbd>7</kbd>       | Front, right, top view (with <kbd>Shift</kbd>: back, left, bottom) |
| <kbd>5</kbd>                                 | Perspective or orthographic         |
| <kbd>Z</kbd>                                 | Next shading mode                   |
| <kbd>G</kbd>, <kbd>T</kbd>                   | Floor grid, turntable               |
| <kbd>H</kbd>, <kbd>Alt</kbd> <kbd>H</kbd>    | Hide the selected object, show every object |
| <kbd>Space</kbd>, <kbd>Home</kbd>            | Play or pause, back to the start    |
| <kbd>[</kbd>, <kbd>]</kbd>                   | File list, outliner and properties  |

## Command options

| Option          | Default             | Meaning                               |
|-----------------|---------------------|---------------------------------------|
| `DIR`           | current folder      | Folder whose files are shown          |
| `-o DIR`        | `DIR/awd2gltf-out`  | Folder for converted files            |
| `-t DIR`        | none                | Extra texture folder (repeatable)     |
| `--host`        | `127.0.0.1`         | Address to listen on                  |
| `--port`        | `8765`              | Port to listen on                     |
| `--no-browser`  | off                 | Do not open a browser                 |

The page works offline: its scripts, styles and fonts ship inside the Python
package and nothing is loaded from another host.

## Security

The server is meant for your own machine:

- It listens on `127.0.0.1` only, unless you pass another `--host`.
- It serves files from the shown folder and the output folder only; paths that
  leave them are refused.
- Requests must carry a local `Host` header, which blocks DNS rebinding.
- Requests that write files (`POST`) must be same-origin JSON, which a
  foreign web page cannot send without a CORS preflight that the server does
  not grant.

There is no authentication. Do not expose the server on a shared network.

## HTTP API

The page talks to a small JSON API, which scripts can use too:

| Method and path                    | Purpose                                                |
|------------------------------------|--------------------------------------------------------|
| `GET /api/state`                   | Version, the two folders and the output formats        |
| `GET /api/files?kind=&q=&limit=`   | Listed files (`kind`: `model`, `texture` or empty for both) and counts |
| `GET /api/info?path=`              | The `awd2gltf info --json` report of a file            |
| `GET /api/preview?path=[&options]` | A GLB of a model, for previews                         |
| `GET /api/image?path=`             | A texture as PNG                                       |
| `GET /api/file?path=[&download=1]` | A file from the shown folder or the output folder      |
| `GET /api/archive?path=&path=`     | Converted files as one zip                             |
| `POST /api/convert`                | Convert a file and return what was written             |

Paths are relative to the shown folder; converted files are addressed as
`@out/...`.

`POST /api/convert` takes `{"path": "models/ship.awd", "format": "glb"}`.
`format` is `glb` (default), `gltf` or `obj` for models and `png` for ATF
textures. Models also accept:

| Key                 | Type            | Default  | Meaning                                    |
|---------------------|-----------------|----------|--------------------------------------------|
| `animations`        | boolean         | `true`   | `false` leaves animations out              |
| `clips`             | list of names   | all      | Keep only the named animation clips        |
| `skip_nodes`        | list of names   | none     | Objects to leave out, with their children  |
| `textures`          | boolean         | `true`   | Look for textures by file name             |
| `scale`             | number above 0  | `1`      | Uniform scale                              |
| `origin`            | text            | `"keep"` | `"keep"`, `"center"` or `"base"`           |
| `recompute_normals` | boolean         | `false`  | Compute smooth normals                     |
| `double_sided`      | boolean         | `false`  | Double-sided materials                     |
| `unlit`             | boolean         | `false`  | `KHR_materials_unlit` materials            |
| `max_texture_size`  | whole number    | `0`      | Longest texture side in pixels, 0 for no limit |

`GET /api/preview` takes `textures`, `scale`, `origin`, `recompute_normals`,
`double_sided`, `unlit` and `max_texture_size` as query parameters, with `1`
and `0` for the booleans. A value that cannot be used answers with status 400
and `{"error": "..."}`.

The answer to a conversion lists the written files, their folder, a summary
and any warnings:

```json
{
  "files": [{"path": "@out/models/ship.glb", "name": "ship.glb", "size": 48213}],
  "folder": "/home/me/assets/awd2gltf-out/models",
  "summary": {"meshes": 3, "vertices": 1840, "triangles": 2912, "materials": 2,
              "textures": 2, "animations": ["idle"]},
  "warnings": []
}
```

## Working on the page

The page is a React app in [`frontend/`](../frontend) (Vite, TypeScript,
Tailwind CSS, shadcn/ui components, three.js for the 3D view). Its build is
committed in `src/awd2gltf/web/`, so installing or running awd2gltf never needs
Node.

```bash
awd2gltf ui path/to/assets --no-browser   # the API, on port 8765
cd frontend
npm ci
npm run dev        # the page with hot reload; /api goes to port 8765
npm run lint
npm run build      # type-checks, then writes src/awd2gltf/web/
```

Commit the rebuilt `src/awd2gltf/web/` together with the source change.
