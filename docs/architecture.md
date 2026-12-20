# How it works

```
            ┌────────────┐     ┌──────────────┐     ┌────────────┐
 .awd ────▶ │ awd.parser │ ──▶ │ build        │ ──▶ │ gltf / obj │ ──▶ .glb .gltf .obj
            │  → Scene   │     │  → Model     │     │  writers   │
            └────────────┘     │ (glTF space) │     └────────────┘
                               │              │     ┌────────────┐
 .atf .png ───────────────────▶│  textures    │ ──▶ │ render     │ ──▶ frames, sheet,
                               └──────────────┘     │ + Blender  │     points.json
                                                    └────────────┘
 .awp .zip ──▶ particles.awp ──▶ particles.simulate ─────────────────▶ frames, sheet
```

Each stage has one job, and the stages share plain data classes:

1. **Parse** — `awd/parser.py` reads the bytes into an `awd.Scene`: nodes,
   geometries, materials, textures, lights, cameras, sky boxes and clips,
   exactly as Away3D stores them (left-handed, Away3D matrices). It knows
   nothing about glTF.
2. **Build** — `build.py` turns a `Scene` into a `Model`: the axis conversion,
   triangle winding, materials as metallic-roughness PBR, textures found and
   decoded (`textures.py`, `atf/`), vertex clips as morph targets, skeletons
   as skins with one animation for each skeleton clip, lights, cameras, the
   sky box and UV clips as texture transforms. This is the only module that
   knows how Away3D concepts map to glTF ones.
3. **Write** — `gltf.py` and `obj.py` serialise a `Model`. They make no
   decisions of their own, so every output format shows the same result.
4. **Render** — `render.py` writes the model to a temporary GLB and runs
   `blender/render_turntable.py` inside Blender. The script sets up the camera,
   lights and materials, renders the frames and reports marker positions;
   Python then crops the frames, writes the sprite sheet and the points file.

`convert.py` chains steps 1–3 for one file; `describe.py` builds the `info`
reports; `cli.py` and `server.py` are thin front ends over the same
functions.

## Package layout

```
src/awd2gltf/
├── awd/                  AWD2 parser and its data model
│   ├── model.py          Scene, Node, Geometry, Material, Texture, clips, Skeleton
│   ├── parser.py         AWD2 bytes → Scene
│   ├── text.py           AWD1 text → Scene
│   └── primitives.py     planes, cubes, spheres, ... as triangles
├── atf/
│   ├── decoder.py        ATF → RGBA pixels (DXT1/DXT5, LZMA, JPEG-XR)
│   ├── blocks.py         ETC1, ETC2 and PVRTC blocks
│   └── dds.py            ATF → DDS, with the DXT blocks as they are
├── textures.py           texture lookup by file name, channel repacking
├── pictures.py           writing pictures as PNG, WebP, JPEG or TGA
├── build.py              Scene → Model (the Away3D → glTF mapping)
├── gltf.py               Model → .glb / .gltf
├── obj.py                Model → .obj + .mtl
├── convert.py            one-call conversion, output paths, input expansion
├── describe.py           `info` reports
├── render.py             render options and presets, cropping, sheets
├── blender/
│   ├── __init__.py       finding and running Blender, opening models in it
│   ├── extension.py      packing and installing the import add-on
│   ├── importer/         the add-on: runs inside Blender, calls awd2gltf
│   ├── open_model.py     runs inside Blender: loads converted models
│   └── render_turntable.py   runs inside Blender (bpy only)
├── particles/
│   ├── awp.py            AWP JSON → Effect, value samplers
│   └── simulate.py       particle simulation and 2D compositing
├── cli.py                the `awd2gltf` command
├── server.py             the `awd2gltf ui` HTTP server
├── jobs.py               long work the server does in the background (renders)
├── web/                  the built web interface (made from frontend/, committed)
└── errors.py             exception hierarchy
```

The web interface is the one part that is not Python. Its source is a React
app in `frontend/` (Vite, TypeScript, Tailwind CSS, shadcn/ui, three.js);
`npm run build` there writes the page into `src/awd2gltf/web/`, which is
committed and shipped in the package. `server.py` serves those files and a
small JSON API; the page builds its 3D view from the same GLB the converter
writes, with the same options.

The desktop application in `desktop/` adds a window around that page: a
Tauri shell in Rust that starts the Python program, packed with PyInstaller,
as a local server and shows what it serves. See [desktop.md](desktop.md).

## Design notes

- **Pure Python, few dependencies.** numpy for geometry, Pillow for images,
  imagecodecs for JPEG-XR. Blender is optional and only used for rendering, in
  a separate process.
- **Errors are values the user can act on.** Every problem caused by input
  raises a subclass of `Awd2GltfError` with a one-line message naming the file;
  the CLI prints it without a traceback and moves on to the next input.
- **No silent guessing.** Where real files disagree with the specification
  (letters as version numbers, padding bytes in clips, property lists outside
  their length), the parser accepts the known variants explicitly and rejects
  anything else.
- **Deterministic output.** The particle simulation uses a seeded random
  generator; the writers produce byte-identical files for the same input.
- **Tests without assets.** `tests/builders.py` builds AWD, ATF and AWP files
  in memory, so the suite needs no third-party files and runs in seconds. The
  tests that need Blender are skipped when Blender is not installed.
