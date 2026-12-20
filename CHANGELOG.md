# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

### Added

- Skeletons and skeleton animations: joint indices and weights, skeleton,
  pose, skeleton animation, animation set and animator blocks. A skeleton
  becomes a glTF skin under an armature node, and every skeleton clip one
  animation that moves the joints. `info`, the web interface's timeline and
  `render --animation` know them too.
- AWD1 text files (Prefab3D 1.x, Away3D 3), which share the `.awd`
  extension, convert like binary files.
- Primitive blocks: planes, cubes, spheres, cylinders, cones, capsules and
  tori are built as triangles.
- `info` names the kind of every animation clip and the block types that
  were skipped.
- Web interface: open another folder from the page (**File › Open a
  folder**, <kbd>Ctrl</kbd> <kbd>O</kbd>), with a folder browser and the
  folders opened lately. A server that other machines can reach keeps to the
  folder it was started on.
- Web interface: choose the texture file of each channel for the open model,
  or leave a channel empty, and see the result in the view at once.
- Web interface: the `markers` and `exclude` options of `convert`.
- Web interface: a skeleton overlay (<kbd>B</kbd>), joints and markers in the
  outliner with their own icons, and branches that fold.
- Web interface: a link to another file (`#models/ship.awd`) opens it without
  reloading the page.
- A Blender add-on that imports `.awd` files: **File › Import › Away3D
  (.awd)** and drag and drop, with scale, texture, animation, marker and
  exclusion options. `awd2gltf addon install` puts it into Blender (4.2 or
  newer) and `awd2gltf addon zip` writes it as a file.
- `awd2gltf open` converts models and opens them in a Blender window, without
  writing anything next to them.
- Web interface: a **Render** tab that draws sprites of the open model with
  Blender: looks, renderer, frames, camera, animation clip, sprite sheet;
  progress and cancel while it runs, the frames played back and a zip
  download when it ends.
- Web interface: **Open in Blender**, and a button that installs the import
  add-on.
- `awd2gltf ui --blender` names the Blender the page uses, and `doctor` says
  whether the add-on is installed.
- A desktop application for Windows, macOS and Linux: the web interface in a
  window of its own with awd2gltf and its Python inside. It has the system's
  folder dialog, opens folders and files dropped on it and `.awd` files
  opened with it, and reopens the last folder.
- Web interface: **Show in folder** on converted files and rendered sprites
  opens the file manager there.
- `awd2gltf ui` takes a file and shows it in its folder, and `--embedded`
  runs the server for a program that shows the page itself.

### Fixed

- AWD 2.0 files whose streams carry other element types than their data
  (16-bit triangle indices marked as 32-bit, floats marked as something
  else) no longer fail with "triangle indices outside its vertices".
- `awd2gltf render` on an AWD file stopped with "origin must be one of keep,
  center, base": its `--origin` (the corner the marker coordinates count
  from) was taken for the model origin of `convert`.

### Security

- The desktop application builds on Tauri 2.13, whose Linux libraries use
  glib 0.22. glib 0.18 had an unsound string iterator
  ([GHSA-wrw7-89jp-8q8g](https://github.com/advisories/GHSA-wrw7-89jp-8q8g)).

## [1.0.0] - 2026-12-20

### Changed

- The project is now **awd2gltf**, a general tool for Away3D files. It used to
  be `do3d`, a pipeline for one game's assets. Everything game-specific is
  gone, and every command, option and module was redesigned.

### Added

- `awd2gltf convert`: AWD to GLB, glTF (separate `.bin` and textures) or OBJ,
  with vertex animations as morph targets, marker nodes, node exclusion and
  per-channel texture overrides.
- AWD 2.0/2.1 parsing with zlib and LZMA compression, 64-bit precision,
  per-block compression and known exporter quirks.
- Automatic texture lookup by file name for eight channels, and decoding of
  ATF formats 0–5.
- `awd2gltf render`: Blender turntable sprites with `studio`, `unlit` and
  `away3d` presets, shared crop boxes, sprite sheets and marker coordinates.
- `awd2gltf particles`: Away3D `.awp` particle effects rendered to frames
  without Blender, from loose files or `.zip` archives.
- `awd2gltf info`, `awd2gltf textures` and `awd2gltf doctor`.
- `awd2gltf convert --scale`, `--origin`, `--recompute-normals`,
  `--double-sided`, `--unlit` and `--max-texture-size`, and the matching
  `ConvertOptions` fields.
- `awd2gltf ui [DIR]`: a local workspace in the browser. A file list, a 3D
  view with shading modes, overlays and an animation timeline, a texture
  viewer with channel views, an outliner to hide objects, every export option
  with a live preview, batch conversion, a command palette, keyboard shortcuts
  and dark and light themes. It works offline.
- A Python API, documentation and a test suite that builds its own files,
  with an 80% coverage gate in CI.
- A generated demo model in `docs/images/demo/` and a release workflow that
  publishes to PyPI through trusted publishing.

[Unreleased]: https://github.com/Nosvemos/awd2gltf/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/Nosvemos/awd2gltf/releases/tag/v1.0.0
