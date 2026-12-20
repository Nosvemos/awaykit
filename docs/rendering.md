# Rendering sprites

`awd2gltf render` turns a 3D model into 2D sprite frames: a camera circles the
model (or the model turns in front of it) and Blender renders one transparent
PNG per step. That is the classic way to make sprites for 2D and isometric
games, and a quick way to preview a model.

```bash
awd2gltf render ship.awd                                   # 36 frames, 512 px, studio look
awd2gltf render ship.awd -p away3d --frames 32 --resolution 256
awd2gltf render ship.awd --animation idle --frames 16 --degrees 0   # animation, fixed view
awd2gltf render models/ -r -o sprites/ --sheet-columns 8
```

Blender runs in the background (`--background`), so nothing opens on screen.
It is found on `PATH`, in common install folders and in Steam; set `BLENDER`
or pass `--blender` to use a specific one. Inputs can be AWD files or any
`.glb`/`.gltf` model.

## Output

For an input `ship.awd` the output folder (default `ship_render/` next to the
input, or `-o DIR`) holds:

| File               | When                    | What                                             |
|--------------------|-------------------------|--------------------------------------------------|
| `ship_0001.png ...` | always                  | the frames, RGBA with a transparent background   |
| `ship_sheet.png`   | `--sheet-columns N`     | all frames in a grid, N per row                  |
| `ship_sheet.json`  | `--sheet-columns N`     | the sheet's layout: frame size and each frame's cell |
| `ship_anim.gif`    | `--animated gif`        | the frames as one animated picture (`.png` for `apng`, `.webp` for `webp`) |
| `ship_points.json` | the model has markers   | pixel positions of marker nodes, per frame       |
| `ship.blend`       | `--blend`               | the Blender scene, for tweaking by hand          |

Frames from an earlier run with the same name are removed first, so a folder
never mixes two runs.

With `--crop` (on by default) every frame is cropped to the same box, the
smallest one that holds the model in every frame, plus `--padding` pixels. All
frames therefore share one size and line up when played back.

### Marker points

Nodes selected with `--markers PREFIX` (for example `--markers engine_,gun_`)
are not drawn; instead their screen position is tracked in every frame:

```json
{
  "frames": 36,
  "size": [212, 180],
  "origin": "top-left",
  "points": {
    "engine_left":  [[40, 120], [42, 118], null, ...],
    "engine_right": [[170, 121], ...]
  }
}
```

Coordinates are in pixels of the (cropped) frames. `null` means the point is
outside the frame. `--origin bottom-left` flips the Y axis for engines that
count upwards.

## Presets

A preset sets many options at once; options given on the command line are
applied on top of it.

| Preset   | Look                                                                                  |
|----------|---------------------------------------------------------------------------------------|
| `studio` | Default. Physically based materials lit by a key light and an HDRI environment.       |
| `unlit`  | Flat texture colours, no lighting. Good for pixel art pipelines and masks.            |
| `away3d` | Away3D's own Blinn-Phong lighting: one coloured directional light, a tinted ambient term and specular highlights from the original textures, seen from a high three-quarter view through a narrow lens. Needs an AWD input. |

## Options

**Turntable**

| Option          | Default | Meaning                                                   |
|-----------------|---------|-----------------------------------------------------------|
| `--frames`      | 36      | Number of frames                                          |
| `--degrees`     | 360     | Rotation covered by all frames; `0` keeps the view fixed  |
| `--start-angle` | 0       | Model rotation in the first frame                         |
| `--animation`   | —       | Animation clip played across the frames                   |

**Camera**

| Option                | Default | Meaning                                              |
|-----------------------|---------|------------------------------------------------------|
| `--camera-elevation`  | 30      | Degrees above the horizon (90 = top-down)            |
| `--camera-azimuth`    | -90     | Degrees around the up axis (-90 = front)             |
| `--fov`               | 35      | Field of view in degrees, from the top of the frame to its bottom |
| `--orthographic`      | off     | Orthographic projection, e.g. for isometric sprites  |
| `--margin`            | 1.1     | Framing around the model (>1 zooms out). At 1 the sphere around the model touches the edge of the frame |
| `--distance`          | fit     | Fixed camera distance instead of fitting the model. Use it to keep the same scale across models. |

**Light and colour**

| Option                | Default        | Meaning                                       |
|-----------------------|----------------|-----------------------------------------------|
| `--light-elevation`   | 50             | Key light height in degrees                   |
| `--light-azimuth`     | -30            | Key light direction in degrees                |
| `--light-color`       | `#ffffff`      | Key light colour                              |
| `--light-strength`    | 3              | Key light strength                            |
| `--ambient-color`     | `#ffffff`      | Ambient colour (`away3d` shading)             |
| `--ambient-strength`  | 0.5            | Ambient strength (`away3d` shading)           |
| `--specular-strength` | 1              | Specular strength (`away3d` shading)          |
| `--emission-strength` | 1              | Strength of emissive (glow) maps              |
| `--hdri`              | `forest.exr`   | Environment: a Blender studio light name or an `.exr`/`.hdr` file; `none` turns it off |
| `--world-strength`    | 0.6            | Environment strength                          |
| `--world-color`       | `#ffffff`      | Environment tint                              |
| `--view-transform`    | `Standard`     | Blender colour management (`Standard`, `AgX`, `Filmic`, `Raw`, ...) |

**Rendering and output**

| Option              | Default    | Meaning                                              |
|---------------------|------------|------------------------------------------------------|
| `--resolution`      | 512        | Frame size in pixels before cropping                 |
| `--engine`          | `eevee`    | `eevee`, `cycles` or `workbench`                     |
| `--samples`         | 64         | Samples per pixel                                    |
| `--crop`/`--no-crop`| on         | Crop all frames to one shared box                    |
| `--padding`         | 4          | Pixels kept around the crop box                      |
| `--origin`          | `top-left` | Origin of marker coordinates                         |
| `--sheet-columns`   | —          | Also write a sprite sheet                            |
| `--animated`        | —          | Also write an animated picture: `gif`, `apng` or `webp` |
| `--fps`             | 12         | Frames a second of the animated picture, 0.1 to 100  |
| `--loop`/`--no-loop`| on         | Play the animated picture forever, or once           |
| `--matte`           | —          | A colour behind the animated picture, like `#000000` |
| `--blend`           | off        | Also save the `.blend` scene                         |
| `--hide TEXT`       | —          | Hide objects whose name contains `TEXT`. Repeatable. |

All `convert` texture and scene options (`-t`, `--texture`, `--markers`,
`--exclude`, ...) work here too.

## Animated pictures

`--animated` writes the frames once more as a single file that plays by
itself, for a preview, a wiki page or a chat message:

```bash
awd2gltf render ship.awd --frames 36 --animated webp --fps 18
awd2gltf particles explosion.awp --animated gif --matte "#000000"
```

| Format | File             | Good for                                                        |
|--------|------------------|-----------------------------------------------------------------|
| `gif`  | `ship_anim.gif`  | Plays everywhere. 256 colours, and a pixel is either clear or solid, so soft edges and glows look best with a `--matte` |
| `apng` | `ship_anim.png`  | Full colour and soft transparency, without loss. The largest file; browsers play it, some picture viewers show only the first frame |
| `webp` | `ship_anim.webp` | Full colour and soft transparency in the smallest file. Browsers play it |

The PNG frames are written as always; the animated picture is made from them.
`--fps` sets its speed. GIF counts time in hundredths of a second, so a speed
that does not fit is rounded frame by frame and the whole run keeps its
length. A GIF frame is shown for 20 ms at least, so a GIF does not go faster
than 50 frames a second. Frames that
are equal to the one before are stored once and shown for longer.

An animated picture and a sprite sheet are put together in memory, so the
frames that go into one may hold at most 268 million pixels in all: 1,000
frames of 512 x 512, or 64 of 2048 x 2048. With `--no-crop` more than that is
refused before the render starts. Cropped frames are smaller, by how much is
not known until they are drawn: if they are still too many, the frames are
kept and a warning says that the animated picture or the sheet was not
written.

## Tips

- **Same scale for a set of models:** pass the same `--distance` to every
  render, and `--no-crop` if the frames must also share one size.
- **Isometric sprites:** `--orthographic --camera-elevation 30
  --camera-azimuth -45`.
- **Faster previews:** `--engine workbench --resolution 256 --frames 8`.
- **Something looks wrong?** Render with `--blend` and open the saved scene in
  Blender to inspect it.
