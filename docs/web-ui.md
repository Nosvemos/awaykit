# Web interface

```bash
awaykit ui                 # the current folder
awaykit ui path/to/assets  # another folder
```

![The awaykit web interface with a model selected](images/web-ui.jpg)

`awaykit ui` starts a small local web server (Python standard library only)
and opens `http://localhost:8765` in your browser. The page is a workspace for
one job: pick a file, look at it closely, choose how it should be exported,
convert it.

## The workspace

The window has three panels with a menu bar above and a status bar below. Drag
the edges between panels to resize them; <kbd>[</kbd> and <kbd>]</kbd> hide the
side panels. In a window narrower than 760 pixels the panels are shown one at a
time, with a switch at the top.

**Open a folder.** The page starts on the folder the command was given.
**File › Open a folder** (<kbd>Ctrl</kbd> <kbd>O</kbd>), the folder path in
the status bar and the button on the start screen open another one: browse
from your home folder, the drives or a folder opened lately, or paste a path.
The path of a file opens its folder and shows the file. Converted files then
go to `awaykit-out/` inside the new folder, unless the command named an
output folder with `-o`. While every listed file is being converted, or every
listed effect drawn, another folder is not opened: stop that, or wait for it
to end.

**Files** (left). The `.awd` models, the textures (`.atf`, `.png`, `.jpg`)
and the particle effects (`.awp`, or a `.zip` that holds one) under the
folder, on three tabs and grouped by subfolder. Search matches every word
against the path; <kbd>/</kbd> jumps to the search box and the arrow keys
open the previous or next file. A texture is listed with a small picture of
itself; the button beside the sort order shows the textures as a grid of
larger pictures instead, where an ATF file carries a mark. The button at the
bottom converts every listed
model (or every ATF texture), or only the ones that match the search. On the
effects tab it draws the frames of every listed effect instead.

**Viewport** (centre). A model opens in a 3D view: drag to orbit, scroll to
zoom, right-drag to pan. The bar above it holds

- the shading: **Textured** (as it will be exported), **Solid**, **Wire** and
  **Normals**;
- **View**: look from the front, back, left, right, top or bottom, frame the
  model, switch between perspective and orthographic, start a turntable;
- overlays: floor grid, axis lines, axis gizmo, statistics, bounding box,
  skeleton (a dot on every joint, and a line to the joint it hangs from),
  back faces, and line drawings where the file's lights and cameras stand;
- light strength and angle, field of view and the backdrop;
- a button that saves the view as a PNG.

A file that brings its own scene is shown with it. Its lights light the
model instead of the view's own light (**Lights of the scene** in the overlay
menu switches back), its sky box is drawn behind the model (**Sky box**), and
**View** lists its cameras: choose one, or **Look through this camera** on
the **Object** tab, to stand where it stands. Away3D's light strengths have
no unit, so the view shows them as Away3D would, not as a physically based
renderer reads the exported number. Materials are drawn with their blend
mode: additive, multiplied or screened ones look as they did in Away3D.

A model with vertex, skeleton or UV animations gets a timeline under the
view: pick a clip, play it, drag through its frames, change the speed, loop.

A texture opens in a viewer with zoom and pan, a switch for the channels (RGBA,
RGB, or red, green, blue and alpha on their own), 3 × 3 tiling to check seams
and a choice of backdrop.

![The textures of a folder as a grid of pictures, with an ATF texture open](images/web-ui-textures.jpg)

A particle effect plays in the view as it is simulated: pause it, drag
through its frames, and choose a dark, light or checkered backdrop. See
[Particle effects](#particle-effects) below.

![A particle effect playing in the view, with the options for its frames](images/web-ui-effects.jpg)

**Outliner and properties** (right). The outliner is the tree of objects in the
model: meshes, groups, markers, lights, cameras and the joints of a skeleton,
each with its own icon. Click an object to select it (a box marks it in the view; a joint or a
marker gets a small set of axes) and click its eye to hide it. Branches fold
with the arrow before their name; a skeleton starts folded. Below it are four
tabs:

- **Export**: the format and the options in the table below, the **Convert**
  button and, after a conversion, the files that were written with a download
  link. Conversions with more than one file download as a zip.
- **Object**: the selected object's size, transform and materials, what a
  light or a camera is set to, or the totals of the whole model when nothing
  is selected.
- **Render**: sprites of the model, drawn by Blender. See
  [Rendering and Blender](#rendering-and-blender) below.
- **File**: the AWD version and compression, the textures that were found for
  each channel, the materials with their blend mode and shading methods, the
  lights, cameras and sky box, and anything in the file that is not converted.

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
| Markers                   | none     | Objects whose name starts with one of these are written as empty nodes: a place on the model (a gun mount, an engine), not a shape. Names are separated by commas. |
| Leave out                 | none     | Objects whose name matches one of these patterns are not written, nor are their children. `*` stands for any text. |
| Leave out hidden objects  | on       | Objects hidden in the outliner are not exported.          |
| Find textures by file name | on      | Look for `<name>_<channel>.<ext>` files next to the model and in the `-t` folders. |
| Double-sided              | off      | Mark every material as double-sided. glTF only.           |
| Unlit                     | off      | Write shadeless materials (`KHR_materials_unlit`). glTF only. |
| Texture size              | Original | Shrink textures whose longer side is above the limit.     |
| Texture format            | PNG      | PNG, WebP (much smaller; needs a viewer that knows `EXT_texture_webp`, as Blender, three.js and Babylon.js do) or JPEG (opaque textures only; a transparent one stays PNG). OBJ takes PNG or JPEG. |
| Texture quality           | 90       | Quality of WebP and JPEG textures, 1 to 100. WebP at 100 is lossless. |
| Textures                  | found    | The image of each channel (diffuse, normal, specular, emissive, ambient, alpha, metallic, roughness). Choose another file from the folder, or no texture at all, for the open model. |
| Animations                | all      | Leave all animations out, or untick single clips.         |

The view is rebuilt as you change these, so it shows what will be written.
Texture choices belong to the open model and are forgotten when you open
another file.

ATF textures convert at full size to PNG, WebP, JPEG, TGA or DDS: choose
the format on the texture's **Export** tab, with a quality for WebP and JPEG.
PNG, WebP and TGA keep transparency; JPEG does not. A cube map converts to
six files, one for each face, in a folder named after it, or to one DDS
file. See
[`awaykit textures`](cli.md#textures) for what each format holds.

Converted files are saved in `awaykit-out/` inside the folder (change it with
`-o`), in the same subfolders as their sources: `models/ship.awd` becomes
`awaykit-out/models/ship.glb`. glTF and OBJ write several files, so each
model gets a folder of its own: `awaykit-out/models/ship/ship.gltf`.

## Keyboard

<kbd>?</kbd> lists every shortcut in the page.

| Keys                                         | Action                              |
|----------------------------------------------|-------------------------------------|
| <kbd>Ctrl</kbd> <kbd>K</kbd>                 | Search files and commands           |
| <kbd>Ctrl</kbd> <kbd>O</kbd>                 | Open a folder                       |
| <kbd>/</kbd>                                 | Search the file list                |
| <kbd>↑</kbd> <kbd>↓</kbd>                    | Previous or next file               |
| <kbd>Ctrl</kbd> <kbd>Enter</kbd>             | Convert the open file, or draw the frames of the open effect |
| <kbd>Ctrl</kbd> <kbd>Shift</kbd> <kbd>Enter</kbd> | Convert every listed file, or draw every listed effect |
| <kbd>F</kbd>                                 | Frame the model, or fit the texture to the view |
| <kbd>1</kbd> <kbd>3</kbd> <kbd>7</kbd>       | Front, right, top view (with <kbd>Shift</kbd>: back, left, bottom) |
| <kbd>5</kbd>                                 | Perspective or orthographic         |
| <kbd>Z</kbd>                                 | Next shading mode                   |
| <kbd>G</kbd>, <kbd>B</kbd>, <kbd>T</kbd>     | Floor grid, skeleton, turntable     |
| <kbd>H</kbd>, <kbd>Alt</kbd> <kbd>H</kbd>    | Hide the selected object, show every object |
| <kbd>Space</kbd>, <kbd>Home</kbd>            | Play or pause, back to the start    |
| <kbd>[</kbd>, <kbd>]</kbd>                   | File list, outliner and properties  |

## Rendering and Blender

The **Render** tab needs [Blender](https://www.blender.org/) 4.2 or newer on
the machine that runs `awaykit ui`. It is looked for as the `render` command
does; `--blender` names another one. When none is found the tab says so, with
a button to look again after installing it.

**Sprites.** Choose a look (**Studio**, **Unlit** or **Away3D**, the presets
of [`awaykit render`](rendering.md)), the renderer and its samples, the number
of frames and their size, the animation clip the model plays while it turns,
the camera, and what is written: cropped frames, a sprite sheet, an animated
picture (GIF, APNG or WebP, with its speed, whether it loops and the colour
behind it) and the Blender scene. **Render** starts Blender in the background. The bar shows the frame
being drawn and can cancel the render; the status bar shows it too, so you can
go on working on other files. One render runs at a time, and it survives a
reload of the page.

The model is rendered as the page shows it: with the export options, without
the objects hidden in the outliner and with the textures chosen on the Export
tab. When the render ends, its frames play at the top of the tab, with a
download of everything as a zip. The files are in the output folder, in
`<model>_render/` next to where the converted model goes.

**Open in Blender** (also in the **File** menu) converts the model to a
temporary file and opens it in a Blender window, to go on working on it there.

**Install the import add-on** puts *Away3D (.awd)* into Blender's own
**File › Import** menu, so Blender opens `.awd` files without this page. It
changes your Blender setup, so it only happens when you press the button. See
[blender.md](blender.md).

Opening Blender and installing the add-on are for the machine the server runs
on: a server started with a `--host` that other machines can reach renders,
but refuses both. The same goes for **Show in folder** on converted files and
rendered sprites, which opens the file manager; such a server offers **Copy
folder path** instead.

## Particle effects

The **Effects** tab of the file list holds Away3D particle effects. Opening
one plays it in the view, drawn by awaykit itself: no Blender is needed.
The right panel has two tabs:

- **Frames**: the number of frames one run of the effect is cut into, their
  size, the height of the camera above the front of the effect (45 degrees;
  90 looks straight down), whether the whole effect is drawn or only its
  first seconds, and the margin around the particles (above 1 leaves room, below 1
  comes closer). **Crop to the effect** trims every frame to what the
  particles cover, with a padding; **Sprite sheet** also writes all frames
  into one picture, and **Animated picture** writes them as one GIF, APNG or
  WebP file that plays by itself: at the speed of the effect or one you set,
  looping or once, over a clear, black or white background. **Render** draws
  the frames as PNG files with a clear background into `<effect>_frames/` in
  the output folder. The bar shows the
  frame being drawn and can cancel it; the frames then play at the top of the
  tab, with a download of everything as a zip.
- **File**: how long the effect runs, and its layers with their particle
  count, blend mode and texture. A texture that was not found is named
  (its particles are drawn as soft white dots), and so is anything in the
  effect that the simulation does not know.

**Draw all effects…** at the bottom of the list (or the ones that match the
search) draws every effect with the options of the Frames tab, one after the
other, with a count of the ones done and a list of the ones that failed. An
archive that holds several effects has every one of them drawn, into a folder
named after the archive. Two files that hold an effect of the same name write
to the same folder; the second one is reported, since its frames replace the
first's. It cannot start while a render runs.

An archive with more than one effect shows a list to choose from. Textures
are looked for as [`awaykit particles`](cli.md#particles) does, by file
name: in the archive, next to the effect, in the shown folder and its
`textures/`, and in the `-t` folders.

## Command options

| Option          | Default             | Meaning                               |
|-----------------|---------------------|---------------------------------------|
| `DIR`           | current folder      | Folder whose files are shown, or a file to open in its folder |
| `-o DIR`        | `DIR/awaykit-out`   | Folder for converted files            |
| `-t DIR`        | none                | Extra texture folder (repeatable)     |
| `--host`        | `127.0.0.1`         | Address to listen on                  |
| `--port`        | `8765`              | Port to listen on                     |
| `--no-browser`  | off                 | Do not open a browser                 |
| `--blender EXE` | auto-detect         | The Blender to render and open with   |
| `--embedded`    | off                 | For a program that shows the page itself: see [cli.md](cli.md#ui) |

The page works offline: its scripts, styles and fonts ship inside the Python
package and nothing is loaded from another host.

## Security

The server is meant for your own machine:

- It listens on `127.0.0.1` only, unless you pass another `--host`.
- It serves files from the shown folder and the output folder only; paths that
  leave them are refused.
- While it listens on this machine only, the page may list the folders of the
  machine and show another one, as any program you run can. With a `--host`
  that other machines can reach, the server keeps to the folder it was started
  on and refuses to browse or open another.
- Requests must carry a local `Host` header, which blocks DNS rebinding.
- Requests that write files (`POST`) must be same-origin JSON, which a
  foreign web page cannot send without a CORS preflight that the server does
  not grant.

There is no authentication. Do not expose the server on a shared network.

## HTTP API

The page talks to a small JSON API, which scripts can use too:

| Method and path                    | Purpose                                                |
|------------------------------------|--------------------------------------------------------|
| `GET /api/state`                   | Version, the two folders, the home folder, the output formats, the texture channels and whether another folder can be opened |
| `GET /api/browse?path=`            | The folders inside a folder of this machine (the shown folder when `path` is empty), with its parent and a few starting places |
| `POST /api/open`                   | Show another folder: `{"path": "/absolute/folder"}`. The path of a file opens its folder and returns the file in `select` |
| `GET /api/files?kind=&q=&limit=&offset=[&refresh=1]` | Listed files (`kind`: `model`, `texture`, `effect` or empty for all) and counts; see below |
| `GET /api/info?path=[&effect=]`    | The `awaykit info --json` report of a file; `effect` names one effect of an archive |
| `GET /api/preview?path=[&options]` | A GLB of a model, for previews                         |
| `GET /api/image?path=`             | A texture as PNG                                       |
| `GET /api/thumbnail?path=[&size=]` | A texture as a PNG at most `size` pixels wide and high (64; 16 to 256) |
| `GET /api/file?path=[&download=1]` | A file from the shown folder or the output folder      |
| `GET /api/archive?path=&path=`     | Converted files as one zip                             |
| `GET /api/archive?folder=`         | Every file of a folder of results (`@out/...`) as one zip |
| `POST /api/convert`                | Convert a file and return what was written             |
| `GET /api/blender[?refresh=1]`     | Whether Blender was found, its version, whether the add-on is installed, and the render presets with their values |
| `POST /api/render`                 | Start a sprite render and return its job               |
| `GET /api/effect?path=[&options]`  | The frames of a particle effect as one PNG, for previews |
| `POST /api/effect/render`          | Draw the frames of a particle effect and return the job |
| `GET /api/jobs`                    | The latest jobs, oldest first                          |
| `GET /api/job?id=`                 | One job: its state, progress and result                |
| `POST /api/job/cancel`             | Stop a running job: `{"id": "..."}`                    |
| `POST /api/blender/open`           | Open a model in a Blender window; takes the keys of a conversion |
| `POST /api/blender/addon`          | Install the import add-on into Blender                 |
| `POST /api/reveal`                 | Show a file or folder in the file manager: `{"path": "@out/models/ship.glb"}` |

Paths are relative to the shown folder; converted files are addressed as
`@out/...`.

`GET /api/files` answers with `files`, the files of `kind` whose path holds
every word of `q`; `total`, how many of those there are; `counts`, the
files `q` matches by kind (`model`, `texture`, `effect`, and `atf` for the
textures that can be converted); and `all`, the same counts for the whole
folder, whatever `q` is. One answer holds at most `limit` files (500 unless
given, never more than 5000): `offset` leaves out that many from the start,
so a longer list is read a part at a time until `total` files have come. The
server keeps its list of the folder for ten seconds; `refresh=1` makes it
read the folder again first.

`POST /api/convert` takes `{"path": "models/ship.awd", "format": "glb"}`.
`format` is `glb` (default), `gltf` or `obj` for models. For ATF textures
it is `png` (default), `webp`, `jpeg`, `tga` or `dds`, with `quality`
(1-100, default 90) for WebP and JPEG. Models also accept:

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
| `texture_format`    | text            | `"png"`  | `"png"`, `"webp"` or `"jpeg"`              |
| `texture_quality`   | whole number    | `90`     | Quality of WebP and JPEG textures, 1-100   |
| `markers`           | list of names   | none     | Name prefixes of the objects written as empty marker nodes |
| `exclude`           | list of patterns | none    | Objects to leave out by name, `*` for any text |
| `texture_overrides` | object          | none     | A file for a channel, as `{"diffuse": "textures/hull.png"}`; `null` leaves the channel empty |

`GET /api/preview` takes `textures`, `scale`, `origin`, `recompute_normals`,
`double_sided`, `unlit` and `max_texture_size` as query parameters, with `1`
and `0` for the booleans. `marker` and `exclude` may be repeated, and
`tex.<channel>=<file>` chooses a texture (an empty value leaves the channel
empty). A value that cannot be used answers with status 400 and
`{"error": "..."}`.

The answer to a conversion lists the written files, their folder, a summary
and any warnings:

```json
{
  "files": [{"path": "@out/models/ship.glb", "name": "ship.glb", "size": 48213}],
  "folder": "/home/me/assets/awaykit-out/models",
  "summary": {"meshes": 3, "vertices": 1840, "triangles": 2912, "materials": 2,
              "textures": 2, "animations": ["idle"]},
  "warnings": []
}
```

`POST /api/render` takes the path and the model keys of a conversion, plus
`preset` (`studio`, `unlit` or `away3d`) and `render`, an object of
[render options](rendering.md#options) under the names the Python API uses:

```json
{"path": "models/ship.awd", "preset": "away3d",
 "render": {"frames": 32, "resolution": 256, "sheet_columns": 8, "animation": "idle"}}
```

It answers at once with a job, which `GET /api/job?id=` reports on until its
`state` is no longer `running`:

```json
{
  "id": "3f9c1a2b7d4e", "kind": "render", "path": "models/ship.awd",
  "state": "done", "done": 32, "total": 32, "message": "frame 32 of 32",
  "warnings": [], "error": null, "seconds": 18.4,
  "result": {
    "folder": "/home/me/assets/awaykit-out/models/ship_render",
    "ref": "@out/models/ship_render", "name": "ship",
    "frames": ["@out/models/ship_render/ship_0001.png", "..."],
    "size": [212, 180], "sheet": "@out/models/ship_render/ship_sheet.png",
    "animated": null, "fps": 12, "points": null, "blend": null
  }
}
```

`state` is `running`, `done`, `failed` (with `error`) or `cancelled`. A second
render while one runs answers with status 409, as does opening another folder.

`GET /api/effect` takes `frames` (1-120, default 32), `resolution` (32-512,
default 256), `margin`, `duration` (seconds from the effect's start; left
out, all of it), `elevation` (degrees the camera stands above the front view,
default 45) and, for an archive, `effect`. The answer is one PNG
with the frames in rows, left to right. Its `X-Effect` header describes it:

```json
{"frames": 32, "size": 256, "columns": 6, "duration": 1.0, "warnings": []}
```

`POST /api/effect/render` writes the frames as files, as
[`awaykit particles`](cli.md#particles) does, and answers with a job like
the one above (its `result` has `points` and `blend` set to `null`):

```json
{"path": "fx/explosion.awp", "frames": 30, "resolution": 256, "margin": 1.2,
 "duration": 2.0, "elevation": 45, "crop": true, "padding": 4, "sheet_columns": 6}
```

`frames` goes up to 1000 and `resolution` up to 4096 here; `sheet_columns`
of 0 writes no sprite sheet, and `effect` names one effect of an archive.
`animated` (`"gif"`, `"apng"` or `"webp"`) also writes an animated picture,
with `fps` (the effect's own speed when left out), `loop` and `matte` as the
command has them; the same four keys go into `render` of `/api/render`. The
result's `animated` is the picture's reference and `fps` the speed the
frames play at.

## Working on the page

The page is a React app in [`frontend/`](../frontend) (Vite, TypeScript,
Tailwind CSS, shadcn/ui components, three.js for the 3D view). Its build is
committed in `src/awaykit/web/`, so installing or running awaykit never needs
Node.

```bash
awaykit ui path/to/assets --no-browser   # the API, on port 8765
cd frontend
npm ci
npm run dev        # the page with hot reload; /api goes to port 8765
npm run lint
npm run build      # type-checks, then writes src/awaykit/web/
npm run check-bundle   # after a build: is the committed page the built one?
```

Commit the rebuilt `src/awaykit/web/` together with the source change. CI
builds the page again and fails when the committed one is not what the
sources make.
