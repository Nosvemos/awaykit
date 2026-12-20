# Command line reference

```
awd2gltf [--version] COMMAND [options] ...
```

`python -m awd2gltf` works the same way when the `awd2gltf` script is not on
`PATH`.

Conventions shared by all commands:

- An input can be a file or a folder. Folders are searched for files of the
  right kind; add `-r/--recursive` to include subfolders.
- `--json` prints one JSON report to stdout instead of the human-readable
  progress lines. `-q/--quiet` prints errors only.
- A failing input does not stop the run. The exit status is `0` when every
  input succeeded, `1` when at least one failed and `2` for usage errors
  (unknown options, invalid values).

---

## `convert`

```
awd2gltf convert INPUT [INPUT ...] [-o PATH] [-f {glb,gltf,obj}] [-r]
```

Converts AWD models to:

| Format | Output                                                                            |
|--------|-----------------------------------------------------------------------------------|
| `glb`  | one binary glTF file with geometry, textures and animations inside (default)      |
| `gltf` | `name.gltf` + `name.bin` + textures (PNG unless `--texture-format` says otherwise), all next to each other |
| `obj`  | `name.obj` + `name.mtl` + textures; static geometry only: no animations, lights or cameras |

Lights, cameras, the sky box and UV animations of a file go into `glb` and
`gltf` output; [formats.md](formats.md#blocks) says how each is written. The
six images of a sky box are inside a `glb` and beside a `gltf`, as
`name_sky_posx.png`, `name_sky_negx.png` and so on.

`-o` is either a file (`-o ship.glb`, one input only; the extension also picks
the format) or a folder (`-o out/`). Without `-o`, results are written next to
each input.

Nothing that was read is written over, and no two results share a name:

- Textures beside a `gltf` or `obj` are named after the output file
  (`ship_base_color.png`, or `ship_hull_base_color.png` for a material
  `hull`). One that would take the name of a source picture gets `_2`.
- Two inputs of one name that go into one folder (`convert -r a b -o out`
  with a `ship.awd` in both) become `ship` and `ship_2`, with a warning.
  `render`, `particles` and `textures` do the same, and so do the six
  pictures a cube map is written as.

**Texture options**

| Option                     | Meaning                                                          |
|----------------------------|------------------------------------------------------------------|
| `-t DIR`, `--textures-dir` | Extra folder to search for textures. Repeatable. The model's own folder is always searched first. |
| `--texture CHANNEL=FILE`   | Use `FILE` for one channel, e.g. `--texture diffuse=red.png`. `CHANNEL=none` drops the channel. |
| `--no-texture-search`      | Use only textures the AWD file links itself.                     |

Channels: `diffuse`, `normal`, `specular`, `emissive` (alias `glow`),
`ambient` (alias `ao`), `alpha`, `metallic`, `roughness`. See the README for
the file names that are recognised.

A texture an AWD file links by an address is looked for in the model's folder
and the texture folders, and nowhere else: an address with a drive, a leading
slash or `..` (`C:\art\hull.png`, `../hull.png`) counts by its file name,
`hull.png`. Name the folder it is in with `-t`.

**Scene options**

| Option               | Meaning                                                                  |
|----------------------|--------------------------------------------------------------------------|
| `--markers PREFIX`   | Nodes whose name starts with `PREFIX` become empty nodes (attachment points) instead of meshes. Comma separated or repeatable. |
| `--exclude PATTERN`  | Leave out nodes whose name matches a glob (`shadow*`) or contains the text, with their children. |
| `--clip NAME`        | Export only this animation clip. Repeatable.                             |
| `--no-animations`    | Export static geometry only.                                             |

**Model options**

| Option                      | Meaning                                                           |
|-----------------------------|-------------------------------------------------------------------|
| `--scale FACTOR`            | Scale the model, e.g. `0.01` for centimetres to metres. AWD has no unit; glTF means metres. |
| `--origin keep\|center\|base` | Keep the file's origin (default), or move the model so the origin is at the centre of its bounding box or at the middle of its base. |
| `--recompute-normals`       | Replace the file's normals with smooth ones computed from the triangles. |
| `--double-sided`            | Make every material double-sided.                                 |
| `--unlit`                   | Write shadeless materials (`KHR_materials_unlit`).                |
| `--max-texture-size PIXELS` | Shrink textures whose longer side is larger than this.            |
| `--texture-format FORMAT`   | How textures are stored: `png` (default), `webp` or `jpeg` (or `jpg`). |
| `--texture-quality 1-100`   | Quality of WebP and JPEG textures (default 90). 100 makes WebP lossless. |

PNG keeps every pixel and is read by every program. **WebP** makes a model
much smaller (a ship with four 512-pixel textures: 0.89 MB as PNG, 0.37 MB
as WebP); glTF needs the `EXT_texture_webp` extension for it, which Blender,
three.js and Babylon.js read and some older viewers do not, and an OBJ
material cannot use it. **JPEG** is read everywhere but has no transparency,
so a texture with transparent pixels stays PNG.

A value that cannot be used (`--scale 0`) is a usage error: nothing is
converted and the exit status is 2.

Examples:

```bash
awd2gltf convert ship.awd                       # ship.glb next to the input
awd2gltf convert models/ -r -o out/ -f gltf     # a whole tree
awd2gltf convert ship.awd -o ship.obj           # OBJ + MTL
awd2gltf convert ship.awd -t ../textures --texture specular=none
awd2gltf convert ship.awd --markers engine_,laser_ --exclude "*_lod1"
awd2gltf convert ship.awd --scale 0.01 --origin base --max-texture-size 1024
awd2gltf convert ship.awd --texture-format webp   # a much smaller .glb
```

## `info`

```
awd2gltf info INPUT [--json] [-t DIR]
```

Describes one file:

- **AWD**: version, compression, counts, bounds, the node tree, materials
  (with their blend mode and shading methods) and the textures that would be
  used, lights, cameras, sky boxes, animation clips, skipped block types and
  metadata (exporter name and version).
- **ATF**: format, size, mip levels, whether it is a cube map and which block
  kinds (DXT, PVRTC, ETC1, ETC2) it carries.
- **AWP / ZIP**: the effect's layers, textures, particle counts and duration,
  and any node that is not simulated.

## `textures`

```
awd2gltf textures INPUT [INPUT ...] [-o DIR] [-r] [-f FORMAT] [--quality N] [--mip N] [--cross]
```

Decodes ATF textures to pictures: PNG unless another format is asked for.
Without `-o`, each picture is written next to its ATF file.

| Option                 | Meaning                                                  |
|------------------------|----------------------------------------------------------|
| `-f`, `--format`       | `png` (default), `webp`, `jpeg` (or `jpg`), `tga` or `dds` |
| `--quality 1-100`      | Quality of WebP and JPEG pictures (default 90). 100 makes WebP lossless. |
| `--mip N`              | Decode mip level `N` instead of the largest one (0 is the largest, each level after it half the size) |
| `--cross`              | Write a cube map as one picture of the unfolded cube     |

A cube map becomes six files, `name_negx.png`, `name_posx.png`, `name_negy.png`,
`name_posy.png`, `name_negz.png` and `name_posz.png`, unless `--cross` is given.

JPEG has no alpha channel: a texture's transparency is dropped.

**DDS** is the format for taking a texture to another engine. The DXT blocks
of the ATF file go into the DDS file as they are, with every mip level, so
nothing is decoded and encoded again and no quality is lost; a cube map
becomes a DDS cube map in one file. A file without DXT blocks (plain RGB and
RGBA, or only ETC and PVRTC data) is decoded and written as 32-bit pixels,
with its mip levels. With `--mip N` the file holds that level alone. A file
with a damaged mip level is not written short of it: the error names the
level, and `--mip N` still takes out one that is whole.

```bash
awd2gltf textures textures/ -o dds/ -f dds        # DXT1/DXT5 with mip levels
awd2gltf textures hull.atf -f webp --quality 80
```

## `render`

```
awd2gltf render INPUT [INPUT ...] [-o DIR] [-p {studio,unlit,away3d}] [options]
```

Renders turntable sprite frames with Blender. Inputs can be AWD models or any
`.glb`/`.gltf` file. Takes every `convert` texture and scene option, plus many
camera, light and output options; see [rendering.md](rendering.md).

## `particles`

```
awd2gltf particles INPUT [INPUT ...] [-o DIR] [--frames N] [--resolution PX]
                   [--margin M] [--duration SECONDS] [--elevation DEGREES]
                   [--crop] [--padding PX] [--sheet-columns N]
                   [--animated {gif,apng,webp}] [--fps N] [--no-loop]
                   [--matte COLOUR] [--effect NAME] [-t DIR]
```

Simulates Away3D particle effects and draws them to PNG frames, and to one
animated picture when asked. Inputs are
`.awp` files or `.zip` archives that hold an effect and its textures. When an
archive holds several effects, `--effect` picks one, by its name (`fire`) or,
when two folders hold an effect of that name, by its whole name in the archive
(`b/fire.awp`). Without `--effect` the effect named like the archive is used;
an archive with several effects and none named like it is refused, with the
names it holds.

| Option             | Default | Meaning                                         |
|--------------------|---------|-------------------------------------------------|
| `--frames`         | 30      | Frames across the effect's duration             |
| `--resolution`     | 256     | Frame width and height in pixels                |
| `--margin`         | 1.2     | Framing around the effect (>1 zooms out)        |
| `--duration`       | all of it | Draw only this many seconds from the effect's start |
| `--elevation`      | 45      | Degrees the camera stands above the front view, -90 to 90: 0 is the front, 90 looks straight down |
| `--crop`           | off     | Crop all frames to the same tight box           |
| `--padding`        | 4       | Pixels kept around the cropped box              |
| `--sheet-columns`  | —       | Also write a sprite sheet with this many columns |
| `--animated`       | —       | Also write the frames as one animated picture: `gif`, `apng` or `webp` |
| `--fps`            | the effect's own | Frames a second of the animated picture, 0.1 to 100 |
| `--loop`/`--no-loop` | on    | Play the animated picture forever, or once      |
| `--matte`          | —       | A colour behind the animated picture, like `#000000`, in place of a clear background |

Without `--fps` the animated picture runs as long as the effect does: 30
frames of an effect that lasts one second play at 30 frames a second. It is
named `<effect>_anim.gif` (`.png` for APNG, `.webp` for WebP) and sits beside
the frames. See [rendering.md](rendering.md#animated-pictures) for which
format suits what.

Effect textures are found by file name inside the archive, next to the effect
and in `-t` folders. A texture that is missing, or that cannot be read, is
drawn as a soft white dot and reported as a warning. The meshes that some
layers use in place of a plane are looked for in the same places.

The effect is seen from 45 degrees above its front, and its frames cover its
whole length: up to its `end` event or, in a file without one, as long as its
layers last. Layers that are drawn differently from what the effect asks for
are named in warnings: a mesh, sphere, box or cylinder drawn as a flat sprite
of its size, a layer that is edge-on from the camera, particles smaller than a
pixel, an effect longer than 20 seconds. [formats.md](formats.md#how-an-effect-is-drawn)
says how each of these is drawn. `--elevation` moves the camera, and
`--duration` draws only the first seconds of a long effect.

An option that cannot be used is refused before anything is written. Frames
are written one at a time, so their number is not limited by memory; a sprite
sheet or an animated picture is put together in memory and may hold at most
268 million pixels in all (1,000 frames of 512 x 512).

## `ui`

```
awd2gltf ui [DIR] [-o DIR] [-t DIR] [--host HOST] [--port PORT] [--no-browser]
            [--blender EXE] [--embedded]
```

Serves a web page for the files in `DIR` (default: the current folder) on
`http://localhost:8765` and opens it in a browser: browse, inspect models and
textures, set the export options, convert, render sprites and open models in
Blender. `DIR` may also be a file: the page then shows its folder with that
file open. See [web-ui.md](web-ui.md).

`--embedded` is for a program that shows the page itself, as the [desktop
application](desktop.md) does. The server then opens no browser, starts
without a folder when `DIR` is left out, prints one line of JSON with its
address and nothing else, and stops when its standard input closes:

```
$ awd2gltf ui --embedded --port 0
{"awd2gltf": "1.0.0", "url": "http://127.0.0.1:51724/", "port": 51724}
```

## `open`

```
awd2gltf open INPUT... [-r] [--blender EXE] [convert options]
```

Converts the models and opens them in one Blender window. Nothing is written
next to the files: Blender reads a temporary copy and removes it. Inputs are
`.awd`, `.glb` and `.gltf` files, or folders of `.awd` files. The texture,
scene and model options of [`convert`](#convert) apply. See
[blender.md](blender.md).

## `addon`

```
awd2gltf addon install [--blender EXE]
awd2gltf addon zip [-o PATH]
```

`install` puts the AWD import add-on into Blender (4.2 or newer) and turns it
on: **File › Import › Away3D (.awd)**, and `.awd` files dropped into Blender's
window. `zip` writes the add-on as a file to install by hand, into the current
folder or to `PATH` (a folder, or a name ending in `.zip`). The add-on calls
the awd2gltf installation that made it. See [blender.md](blender.md).

## `doctor`

Prints the versions of Python, numpy, Pillow and imagecodecs, where Blender
was found (or why not) and whether the import add-on is installed in it. Use
it first when something does not work.

## Environment variables

| Variable  | Meaning                                                  |
|-----------|----------------------------------------------------------|
| `BLENDER` | Path to the Blender executable, used when `--blender` is not given |
