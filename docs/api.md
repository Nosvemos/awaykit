# Python API

Everything the command line does is available from Python. The modules below
are the supported API; names that start with an underscore are internal.

```python
import awd2gltf
print(awd2gltf.__version__)
```

## Converting

```python
from awd2gltf.build import ConvertOptions
from awd2gltf.convert import convert

result = convert("ship.awd", "out/ship.glb", options=ConvertOptions(
    texture_dirs=["textures"],          # extra folders searched for textures
    texture_overrides={"specular": None, "diffuse": "red.png"},
    markers=("engine_",),               # nodes exported as empty attachment points
    exclude=("shadow*",),               # nodes left out
    skip_nodes=(),                      # exact node names left out
    clips=(),                           # animation clips to keep (empty = all)
    animations=True,
    scale=1.0,                          # uniform scale (AWD has no unit)
    origin="keep",                      # or "center", "base"
    recompute_normals=False,            # smooth normals from the triangles
    double_sided=False,                 # every material double-sided
    unlit=False,                        # KHR_materials_unlit materials
    max_texture_size=0,                 # longest texture side in pixels (0 = no limit)
    texture_format="png",               # or "webp" (smaller) or "jpeg"
    texture_quality=90,                 # of WebP and JPEG, 1-100 (100: lossless WebP)
))
result.files       # every file written, the main output first
result.warnings    # e.g. textures that were not found
result.summary()   # the JSON report `awd2gltf convert --json` prints
```

An option that cannot be used (a scale of 0, an unknown origin) raises
`OptionError`; `ConvertOptions.check()` runs the same check without converting.

`convert(source, output=None, fmt=None, options=None)` picks the format from
`fmt` (`"glb"`, `"gltf"` or `"obj"`), else from the output's extension, else
GLB. `output` may be a folder.

The steps can also be run one at a time:

```python
from awd2gltf import awd
from awd2gltf.build import build_model
from awd2gltf.gltf import write_glb, write_gltf
from awd2gltf.obj import write_obj

scene = awd.read("ship.awd")                 # parse
model = build_model(scene, "ship.awd")      # convert to glTF space, find textures
write_glb(model, "ship.glb")                 # write
```

## Reading AWD files

```python
from awd2gltf import awd

scene = awd.read("ship.awd")          # or awd.parse(raw_bytes)
scene.version, scene.compression       # (2, 1), "zlib"
scene.metadata                         # {"encoder": ..., "generator": ...}
scene.vertex_count, scene.triangle_count
scene.bounds()                         # (min xyz, max xyz) in Away3D space

for node in scene.nodes:               # containers and mesh instances, in file order
    print(node.name, node.parent_id, node.is_mesh, scene.world_matrix(node))
for root in scene.roots():
    ...
scene.geometries                       # id -> Geometry with SubGeometry streams
scene.materials                        # id -> Material (colour, textures, alpha, ...)
scene.textures                         # id -> Texture (url or embedded data)
scene.clips                            # VertexClip: name, frames, durations, looping
scene.skeletons                        # id -> Skeleton with its joints
scene.skeleton_clips                   # SkeletonClip: name, poses, durations, looping
scene.lights                           # Light: kind, colour, strengths, radius, matrix
scene.cameras                          # Camera: projection, fov or height, near, far, active
scene.projectors                       # TextureProjector: texture, aspect ratio, fov
scene.light_pickers                    # id -> LightPicker with the ids of its lights
scene.cube_textures                    # id -> CubeTexture with six faces
scene.sky_boxes                        # SkyBox: name and its cube texture
scene.uv_clips                         # UVClip: name, frames, durations, the meshes it moves
scene.skipped                          # block type -> count of blocks not read

awd.sniff("ship.awd")                  # "awd", "prefab3d" (the AWD1 text format) or "unknown"
```

The scene keeps Away3D's own conventions (left-handed, Y up). `build_model`
does the conversion to glTF's right-handed space; see
[architecture.md](architecture.md).

## Textures

```python
from awd2gltf import atf, textures

image = atf.to_image(open("ship_diffuse.atf", "rb").read())   # PIL RGBA image
atf.atf_to_png("ship_diffuse.atf", "ship_diffuse.png")
atf.atf_to_png("ship_diffuse.atf", "small.png", mip=2)        # a quarter of the size
atf.info(raw)      # {"format": ..., "width": ..., "height": ..., "mipmaps": ..., "cubemap": ..., "codecs": [...]}

faces = atf.decode_faces(raw)          # a cube map: {"negx": RGBA array, "posx": ..., ...}
atf.cross(faces)                       # the six faces as one unfolded picture
atf.atf_to_face_pngs("sky.atf", "out/")   # sky_negx.png ... sky_posz.png

atf.atf_to_image("hull.atf", "hull.webp", quality=80)     # the suffix picks the format:
atf.atf_to_image("hull.atf", "hull.tga")                  # .png, .webp, .jpg or .tga
atf.atf_to_face_images("sky.atf", "out/", fmt="webp")
atf.atf_to_dds("hull.atf", "hull.dds")    # the file's own DXT blocks and mip levels
# {"width": 512, "height": 512, "levels": 10, "encoding": "DXT5"}

textures.find_textures("ship", [Path("models"), Path("textures")])
# {"diffuse": Path("textures/ship_diffuse_512.atf"), "normal": ...}
```

## Rendering

```python
from awd2gltf.render import RenderOptions, render

options = RenderOptions.preset("away3d", frames=32, resolution=256, sheet_columns=8)
result = render("ship.awd", "sprites/", options, progress=print)
result.frames, result.size, result.sheet, result.points
```

`animated="gif"` (or `"apng"`, `"webp"`) also writes the frames as one
animated picture, at `fps` frames a second (12 by default), played forever
unless `loop=False`, and over the colour `matte="#000000"` when one is
given; `result.animated` is its path. The same four options work in
`particles.render` below.

`render` needs Blender (see `awd2gltf doctor`); pass `blender_exe=` to choose
one. A `threading.Event` passed as `cancel=` stops a running render.

## Particle effects

```python
from awd2gltf import particles

particles.list_effects("effects.zip")       # effect names in an archive
result = particles.render("explosion.awp", "frames/", frames=30, resolution=256,
                          crop=True, sheet_columns=6)
```

`result.frames` are the written files, `result.sheet` the sprite sheet,
`result.animated` the animated picture (with `animated="gif"`) and
`result.warnings` what was drawn differently from what the effect asks for:
textures that were not found or could not be read, layers whose mesh is drawn
as a flat sprite, layers seen edge-on. `result.fps` is the
speed the frames play at: the one given as `fps=`, or the effect's own, its
frames over its duration. `effect=` names
one effect of an archive, `progress=` is called with the number of frames
drawn and the total after each frame, and a `threading.Event` passed as
`cancel=` stops the drawing.

`duration=` spreads the frames over that many seconds from the effect's start
in place of its whole length, which is the time of its `end` event or, without
one, the length of its layers ([formats.md](formats.md#how-long-an-effect-is)).
`elevation=` is how many degrees the camera stands above the front view: 45
unless given, 0 for the front, 90 for straight down.

A file that is not a readable effect raises `AwpError`, and an option that
cannot be used raises `OptionError` before anything is written.

`particles.Drawing` draws without writing files. Going through it gives the
frames as Pillow images, each drawn when it is asked for:

```python
source = particles.open_effect("effects.zip", "explosion")
source.effect.duration, source.effect.duration_from    # 2.5, "end" (or "layers", "default")
drawing = particles.Drawing(source.effect, source.find_texture, frames=30, resolution=256,
                            duration=1.0, elevation=90)
for picture in drawing:
    ...
drawing.warnings, drawing.missing
```

Any list of pictures becomes an animated one with `awd2gltf.animated`:

```python
from awd2gltf import animated

animated.write(result.frames, "explosion.webp", fps=24, loop=False)
animated.write(result.frames, "explosion.gif", matte="#101820")
```

The format comes from the file name (`.gif`, `.png` for APNG, `.webp`) or
from `fmt=`.

## Describing files

```python
from awd2gltf.describe import describe

describe("ship.awd")      # the dict that `awd2gltf info --json` prints
```

## Errors

Every error caused by input or options derives from
`awd2gltf.errors.Awd2GltfError`:

| Exception      | Raised when                                        |
|----------------|----------------------------------------------------|
| `AwdError`     | an AWD file is missing, truncated or corrupt       |
| `AtfError`     | an ATF (or other) texture cannot be decoded        |
| `AwpError`     | a particle effect cannot be read                   |
| `OptionError`  | an option has an invalid value                     |
| `BlenderError` | Blender is missing or a Blender run failed         |
