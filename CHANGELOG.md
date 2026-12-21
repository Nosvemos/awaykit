# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/).

## [Unreleased]

## [2.1.0] - 2026-12-21

### Added

- Web interface: every texture in the file list is shown with a small picture
  of itself, and the list can be switched to a grid of larger pictures, where
  an ATF file carries a mark. The choice is kept, and is also under
  **Settings › Files**.

### Changed

- Web interface: the folder paths in the status bar, under the convert and
  render buttons and in the list of recent folders are written with `~` for
  the home folder, which leaves room for more of a long path. The full path
  is in the tooltip.
- Web interface: the shading and channel switches above the view are as wide
  as their labels need, not squeezed.

### Fixed

- The description on PyPI shows its pictures, and its links lead to the files
  of the version in the repository. In 2.0.0 the pictures were missing there
  and the links to the guides led nowhere.

## [2.0.0] - 2026-12-20

### Added

- `render --animated` and `particles --animated`: the frames also as one
  animated picture, a GIF, an APNG or an animated WebP, with `--fps`,
  `--no-loop` and `--matte` for a colour behind it. An effect plays at its
  own speed unless `--fps` says otherwise. In Python: the `animated` options
  of `RenderOptions` and `particles.render`, and `awaykit.animated.write`
  for any list of pictures.
- Web interface: an **Animated picture** choice for rendered models and
  effects, with its speed, loop and background, and a download of the file.
- Web interface: **Draw all effects…** draws the frames of every listed
  effect, or of the ones that match the search, as the batch conversion does
  for models and textures.
- `textures --format`: ATF textures as WebP, JPEG, TGA or DDS as well as PNG,
  with `--quality` for WebP and JPEG. A DDS file gets the DXT blocks of the
  ATF file as they are, with every mip level, and a cube map stays one file;
  textures without DXT blocks are written as 32-bit pixels.
- `convert --texture-format webp|jpeg` and `--texture-quality`: smaller
  models. WebP textures use glTF's `EXT_texture_webp`; a texture with
  transparent pixels stays PNG when JPEG is asked for.
- Blender: a file's sky box becomes the world of the scene, in the import
  add-on (an option) and in `awaykit open`.
- Web interface: particle effects. A third tab lists the `.awp` effects of
  the folder and the archives that hold one. An effect plays in the view,
  shows its layers and textures, and its frames are drawn as PNG files or a
  sprite sheet from the page, with progress and a download.
- Web interface: the format of converted ATF textures (PNG, WebP, JPEG, TGA
  or DDS) and of the textures inside converted models (PNG, WebP or JPEG),
  each with a quality.
- Desktop application: it is offered for `.atf` and `.awp` files as well as
  `.awd` files.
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
  exclusion options. `awaykit addon install` puts it into Blender (4.2 or
  newer) and `awaykit addon zip` writes it as a file.
- `awaykit open` converts models and opens them in a Blender window, without
  writing anything next to them.
- Web interface: a **Render** tab that draws sprites of the open model with
  Blender: looks, renderer, frames, camera, animation clip, sprite sheet;
  progress and cancel while it runs, the frames played back and a zip
  download when it ends.
- Web interface: **Open in Blender**, and a button that installs the import
  add-on.
- `awaykit ui --blender` names the Blender the page uses, and `doctor` says
  whether the add-on is installed.
- A desktop application for Windows, macOS and Linux: the web interface in a
  window of its own with awaykit and its Python inside. It has the system's
  folder dialog, opens folders and files dropped on it and `.awd` files
  opened with it, and reopens the last folder.
- Web interface: **Show in folder** on converted files and rendered sprites
  opens the file manager there.
- `awaykit ui` takes a file and shows it in its folder, and `--embedded`
  runs the server for a program that shows the page itself.
- Lights: point and directional lights become `KHR_lights_punctual` lights,
  with Away3D's own values (specular and ambient strength, radius, fall-off,
  shadows) in the node's extras. Light pickers are read, so every material
  names the lights that reach it, and commands that move a light are
  followed.
- Cameras: perspective, orthographic and off-centre orthographic lenses
  become glTF cameras; the file's active camera is marked.
- Sky boxes and cube textures: the six images are written, turned for a
  right-handed cube map, and named in the scene's extras.
- UV animations become `KHR_texture_transform` animations of the base colour
  texture (`KHR_animation_pointer`), one glTF animation per clip.
- Materials keep their blend mode and their shading methods: a light map
  becomes the occlusion texture, an alpha mask the alpha, a colour transform
  tints the base colour. Shared method and shadow method blocks are read,
  and texture projectors become named empty nodes.
- A light, camera, sky box, method or UV animation block that cannot be read
  is counted and skipped instead of failing the file.
- ATF: ETC1, ETC2 and PVRTC textures, cube maps and any mip level.
  `awaykit textures` has `--mip N` and `--cross`, a cube map converts to six
  PNG files, and a file whose largest levels are empty decodes from the
  first level that holds data. `info` lists the block kinds a file carries.
- AWD1 text files: the texture image an object names, objects drawn from
  both sides, and levels (`#t:bsp`) with a texture image for each face.
- Particle effects: the rotate-to-position node, and the billboard and
  follow nodes are accepted. `info` names the nodes of an effect that are
  not simulated.
- `info` lists lights, cameras, sky boxes, texture projectors, UV animations
  and each material's blend mode and methods.
- Web interface: the scene's own lights light the model, its sky box is
  drawn behind it, lights and cameras are marked in the view and listed in
  the outliner, **View** looks through a camera of the file, UV animations
  play in the timeline and materials are drawn with their blend mode.
- Blender add-on and `awaykit open`: light strengths are translated into
  Blender's units, and the file's active camera becomes the scene's camera.

### Changed

- **The project is called awaykit.** It was `awd2gltf`, a name for one of the
  things it does: it also reads ATF textures and AWP particle effects, draws
  effects, renders sprites and comes as a desktop application. The package to
  install and to import is `awaykit`, the command is `awaykit`, the error
  every other error derives from is `AwaykitError`, and the folder the web
  interface writes into is `awaykit-out`. The commands, their options and the
  rest of the Python API keep their names. To move, `pip uninstall awd2gltf`
  and `pip install awaykit`. The name `awd2gltf` stays on PyPI: its version
  2.0.0 installs awaykit and passes the `awd2gltf` command and the old import
  names on to it, with a warning that says where they went, and keeps
  `awd2gltf.errors.Awd2GltfError` as a name for `AwaykitError`.
  The web interface does not treat a folder named `awd2gltf-out` as its own
  any more, so one left in a workspace is listed like any other folder.
- The pictures written beside a `.gltf` or `.obj` file are named after that
  file, as its `.bin` and `.mtl` are: `-o red.gltf` writes
  `red_base_color.png`. They were named after the model inside the AWD file,
  so two conversions of one model into one folder shared their pictures.
- Two inputs of one name written into one folder (`convert -r a b -o out`
  with a `ship.awd` in both) are both kept: the later one is written as
  `ship_2`, with a warning. The same holds for `render`, `particles` and
  `textures`. The later one replaced the earlier one without a word.
- Particle effects are seen from 45 degrees above their front, where they
  were seen from the front: the layers of an effect are now placed as the
  file turns and scales them, and many lie flat. `particles --elevation`,
  `elevation=` of `particles.render`, and **Height** in the web interface
  set another angle.
- A particle effect without an `end` event lasts as long as its layers do,
  where it lasted one second: most effects are longer now, and their frames
  cover all of it. `particles --duration`, `duration=` and **Whole effect**
  in the web interface draw only the first seconds; an effect longer than 20
  seconds is pointed out.
- `render --fov` is the vertical angle of the camera, as it says. An angle of
  35 degrees came out as 23.7, so models are now about two thirds of their
  former size in the picture, and none is cut off at the edge.
- `particles --frames`, `--resolution`, `--margin`, `--padding` and
  `--sheet-columns`, `textures --mip` and `ui --port` refuse a number out of
  range as a usage error (exit code 2) instead of failing later.

### Fixed

- Particle effects: the scale, rotation and position of a layer were left
  out, so layers sat on top of each other, unturned and at the wrong size.
- Particle effects: particles of a mesh, sphere, box or cylinder were drawn
  as a sprite of a made-up size. They are a flat sprite of the shape's own
  size, with a warning that says so.
- Particle effects: a sprite larger than the picture was left out or drawn
  only in part, a particle scaled down to nothing still left a mark, a
  texture that was missing was a hard square, and a colour cycle left its
  two colours.
- Particle effects: an effect or a texture that cannot be read is an error
  or a warning that names it, not a traceback, and an option that cannot be
  used is refused before anything is written.
- Particle effects: `--effect` takes the whole name of an effect in an
  archive (`b/fire.awp`) when two folders hold one of that name.
- Particle effects: the frames are written one at a time instead of all
  being held in memory, and an effect of more particles than can be drawn
  (100,000) is refused.
- An animated picture or a sprite sheet of more than 268 million pixels is
  refused before the frames are drawn, instead of running out of memory.
- Two renders into one folder no longer trip over each other's temporary
  files.
- Web interface: the six faces of a cube map are written into a folder of
  the cube map's name. Beside the other pictures, `sky_negx.png` was also
  what a texture named `sky_negx.atf` converts to, and one replaced the
  other.
- Web interface: the preview of an effect shows every warning a render of it
  gives, not only its missing textures.
- Blender add-on: **File › Import** imported the last file again without
  showing the file browser.
- `blender.open_models` takes paths given as text, and leaves no temporary
  folder behind when a model cannot be converted.
- ATF: PVRTC packed with LZMA + JPEG-XR in a texture without alpha came out
  as coloured noise. Such a file does not store which block colours are
  opaque, since all of them are.
- ATF: mip levels 4 pixels wide or narrower of a packed texture (DXT, ETC1 or
  PVRTC) had wrong colours, different from one run to the next. Their block
  colours are a picture one pixel wide, of which the JPEG-XR library returns
  only the first row; `textures --mip N` showed it, the largest level did not.
- ATF: PVRTC levels under 8 pixels took every other pixel of the 8×8 picture
  they are stored in, where the level is its top left corner.
- ATF: packed DXT textures were a little too dark, white coming out as 248
  of 255: their 5-6-5 bit colours are now spread over the whole range.
- AWD 2.0 files whose streams carry other element types than their data
  (16-bit triangle indices marked as 32-bit, floats marked as something
  else) no longer fail with "triangle indices outside its vertices".
- `awaykit render` on an AWD file stopped with "origin must be one of keep,
  center, base": its `--origin` (the corner the marker coordinates count
  from) was taken for the model origin of `convert`.
- ATF: about 2% of the pixels of a packed DXT1 texture (LZMA + JPEG-XR, the
  most common kind) had a colour of the wrong mix. A DXT1 block whose first
  colour is not the larger one has three colours and not four, and the file
  keeps that order; such blocks are now read as they are meant. A DDS file
  written from such a texture keeps the file's blocks as they are.
- ATF: a damaged file is refused with a clear error instead of taking
  gigabytes of memory or failing somewhere inside: a header that gives a
  size over 4096 pixels, a JPEG-XR picture of another size or bit depth
  than its mip level needs, and an LZMA dictionary size that is made up.
- `textures --format dds` reports a mip level that is damaged or cut off
  instead of writing a file with fewer levels.
- A damaged PNG or JPEG texture is reported as a texture that cannot be
  read, whatever went wrong inside it.
- A model can only name textures inside its own folder and the texture
  folders: an address with a drive, a leading slash or `..` counts by its
  file name alone. A file could make the converter read, and pack into its
  result, any picture of the computer.
- `textures`: the six faces of a cube map (`sky_negx.png`...) no longer
  replace the picture of another input that is called `sky_negx.atf`, and
  two cube maps of one name are both kept.
- Converting to `gltf` or `obj` beside the source could write over the
  model's own textures: a picture that would take the name of a file that
  was read now gets `_2`.
- OBJ: faces had the wrong texture coordinates after a mesh without any.
- AWD files that are damaged or odd convert to a valid file with a warning
  instead of an invalid one or a crash: a node that is its own ancestor, two
  objects of one block id, geometry without triangles (it becomes an empty
  node), positions, colours or light values that are not numbers, a mesh
  node scaled to nothing, and trees more than a thousand nodes deep.
- A marker (`--marker`) with children moved them along when it went to the
  middle of its mesh.
- A skeleton animation was cut at its first missing pose when its frames
  could be read in two ways.
- AWD: packed data that ends early, or that unpacks to more than 1 GiB, is
  reported as a damaged file. Text AWD files with a field that is no number
  are reported the same way.
- Command line: a file that cannot be written (a full disk, a file where the
  output folder should be) fails that input only, and `--json` still prints
  its report. `info --json` prints a failure as JSON too. `particles
  --effect` on a single `.awp` file and `open` without a model are errors.
- Web interface: converting every listed file stopped at 5,000 files; the
  rest were left out without a word. The list is now read a part at a time
  (`offset` of `/api/files`).
- Web interface: another folder cannot be opened while every listed file is
  being converted, which made the rest of them fail or converted files of
  the same name in the new folder. The page says why.
- Web interface: the command palette finds any file of the folder, not only
  the first 300 of the list.
- Web interface: a search that matches nothing says so, and the totals of
  the folder no longer shrink with the search (`all` of `/api/files`).
- Web interface: **Look for new files** reads the folder again at once
  (`refresh=1`) and says what it found; it used to answer from a list a few
  seconds old.
- Web interface: Convert (Ctrl+Enter) on an open particle effect draws its
  frames instead of doing nothing, and `F` fits a texture to the view.
- Web interface: in a narrow window the outcome of a conversion is shown as
  a message when the details are not on screen.
- Web interface: drawing every effect no longer gives up on the first
  answer of the server that does not arrive.
- Desktop application on macOS: downloads did nothing. They are saved in
  the Downloads folder and the page says where.
- Desktop application: a file name that is not valid Unicode, given as an
  argument, stopped it at the start.
- Web interface: the preview of a model or an effect follows a texture that
  is found by its name and changes, appears or goes away.
- Web interface: downloading a file whose name has letters beyond Latin-1
  (`gemi_şablon.png`) failed.
- `ui --host ::1` could not start, and `ui --host 0.0.0.0` refused every
  request that named the machine's address.
- Output files are written through a temporary file of their own, so two
  conversions into one folder at once cannot mix their files.

### Security

- Web interface: a page of another site, open in the same browser, could
  have the local server look up a folder or a network path of its choosing.
  Requests to the API that come from another site are now refused, whatever
  their method.
- Web interface: a web page or an SVG drawing among the served files was
  shown at the address of the interface itself, where its script could use
  the API. Such files are now only downloaded, and no served file runs
  scripts.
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

[Unreleased]: https://github.com/Nosvemos/awaykit/compare/v2.1.0...HEAD
[2.1.0]: https://github.com/Nosvemos/awaykit/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/Nosvemos/awaykit/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/Nosvemos/awaykit/releases/tag/v1.0.0
