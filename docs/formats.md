# File formats

Notes on the Away3D-era formats `awd2gltf` reads, as implemented. They
complement the official Away3D documentation, which is incomplete in places,
with what real files contain. All multi-byte AWD values are little-endian; ATF
uses big-endian.

## AWD2 (`.awd`)

AWD2 is Away3D's binary scene format: a 12-byte header followed by a list of
blocks.

### Header

| Offset | Type  | Meaning                                                              |
|-------:|-------|----------------------------------------------------------------------|
| 0      | 3 B   | Magic `AWD`                                                          |
| 3      | u8    | Major version: `2` in standard files. Some exporters write a letter here (`c`), which is treated as version 2. |
| 4      | u8    | Minor version (`0` or `1`)                                           |
| 5      | u16   | Flags. In 2.1: `0x2` float64 matrices, `0x4` float64 geometry, `0x8` float64 properties |
| 7      | u8    | Body compression: `0` none, `1` zlib (deflate), `2` LZMA             |
| 8      | u32   | Body length as stored (the compressed size when compressed)          |
| 12     | …     | Body                                                                 |

An uncompressed body whose stored length does not fit the file is read to the
end of the file. A file that starts with `//Ge` is not AWD2 at all but the
older text format with the same extension; see [AWD1](#awd1-text-awd) below.

### Blocks

```
u32  id          referenced by other blocks
u8   namespace
u8   type
u8   flags       0x1/0x2/0x4: float64 matrices / geometry / properties
                 0x8: the block data is compressed (0x10: LZMA, else zlib)
u32  length
...  data
```

| Type | Block               | Read as                                              |
|-----:|---------------------|------------------------------------------------------|
| 1    | TriangleGeometry    | one geometry with one or more sub-geometries         |
| 11   | Primitive           | a geometry built from a shape and its sizes          |
| 22   | Container           | a transform node                                     |
| 23   | MeshInstance        | a node that draws a geometry with materials          |
| 31   | SkyBox              | a cube texture drawn behind everything               |
| 41   | Light               | a point light or a directional light                 |
| 42   | Camera              | a perspective or an orthographic camera              |
| 43   | TextureProjector    | a named place, with its texture and field of view    |
| 51   | LightPicker         | the lights that reach the materials using it         |
| 81   | Material            | colour or texture material with its properties       |
| 82   | BitmapTexture       | an external URL or embedded image bytes              |
| 83   | CubeTexture         | six URLs or six embedded images                      |
| 91   | SharedMethod        | an effect method that materials share                |
| 92   | ShadowMapMethod     | a shadow method and the light it belongs to          |
| 101  | Skeleton            | joints with their parents and inverse bind matrices  |
| 102  | SkeletonPose        | one transform for each joint                         |
| 103  | SkeletonAnimation   | a list of poses with their durations                 |
| 111  | VertexPose          | a one-frame vertex animation                         |
| 112  | VertexClip          | a vertex animation                                   |
| 113  | AnimationSet        | the clips that belong together                       |
| 121  | UVAnimation         | a texture that slides, turns and stretches           |
| 122  | Animator            | ties an animation set and a skeleton to meshes       |
| 253  | Command             | puts a light or a projector under a parent           |
| 254  | Namespace           | ignored                                              |
| 255  | Metadata            | exporter name and version                            |

Every other type is skipped and counted; `awd2gltf info` lists them by name.
The same happens to a block of types 31 to 92, 121 or 253 that cannot be
read: a model never fails to convert because of a light or a sky box.

**Properties** are a `u32` byte length followed by `u16 key, u32 length,
data` records. Keys are per block type, e.g. material key `1` = colour,
`2` = diffuse texture id, `3` = normal texture, `7` = both sides, `10` = alpha,
`11` = alpha blending, `12` = alpha threshold, `18` = specular strength,
`19` = gloss, `21` = specular texture.

**Geometry** (type 1): name, `u16` sub-geometry count and properties (keys
`1`/`2` scale the UVs). Each sub-geometry is a `u32` length, its own
properties and a list of streams `u8 type, u8 data type, u32 length, data`:

| Stream type | Content                         |
|------------:|---------------------------------|
| 1           | positions, xyz                  |
| 2           | triangle indices                |
| 3           | UVs                             |
| 4           | normals                         |
| 6           | joint indices, a fixed number for each vertex |
| 7           | joint weights, one for each joint index       |
| other       | skipped (tangents, ...)         |

Data types: `1`–`3` signed 8/16/32-bit, `4`–`6` unsigned 8/16/32-bit,
`7` float32, `8` float64. Real files do not keep to them, so the parser
treats the type as a hint: positions, UVs, normals and weights are read as
floats in the geometry's precision whatever the type says, joint indices are
always 16-bit, and triangle indices marked as 32-bit are read as 16-bit when
only that reading stays inside the vertices (AWD 2.0 files do this). Some
exporters leave the sub-geometry's property list out of its length; the
parser accepts that layout too.

**Primitives** (type 11): name, `u8` shape, properties. The shapes are `1`
plane, `2` cube, `3` sphere, `4` cylinder, `5` cone, `6` capsule and `7`
torus. Property keys `101`–`103` are sizes (width, height and depth, or
radius and height), `301`–`303` segment counts and `701`–`703` switches
(Y up, closed ends, both sides). Missing properties take Away3D's defaults:
a 100-unit box, a radius of 50. A capsule's height is its straight part, so
the whole shape is the height plus two radii. `awd2gltf` builds the triangles
itself; a mesh instance uses the block like any other geometry.

**Nodes** (types 22 and 23): `u32 parent id`, a 3×4 matrix (column-major
rotation/scale then translation, float32 or float64), name; mesh instances add
`u32 geometry id`, `u16` material count and the material ids.

**Vertex clips** (types 111 and 112): name, `u32` geometry id, `u16` frame
count (112 only), `u16` sub-geometry count, the stream types, properties
(key `1`: looping), then per frame a `u16` duration in milliseconds and, per
sub-geometry, a `u32` length and the vertex positions. Some exporters write
one extra byte after each duration; the parser detects that layout.

**Skeletons** (type 101): name, `u16` joint count, properties, then for each
joint a `u16` id, a `u16` parent (the parent's index plus one, `0` for a
root), name, the 3×4 inverse bind matrix, properties and attributes. A
**pose** (type 102) is a name, `u16` joint count, properties and, for each
joint, a `u8` flag followed by a 3×4 matrix when the flag is set: the joint's
transform relative to its parent. A **skeleton animation** (type 103) is a
name, `u16` frame count, properties (key `1`: looping, key `2`: the last
frame runs into the first) and, for each frame, a `u32` pose id and a `u16`
duration in milliseconds, again sometimes with one extra byte.

An **animation set** (type 113) lists clip ids: name, `u16` count,
properties, the `u32` ids. An **animator** (type 122) connects everything:
name, `u16` kind (`1` skeleton, `2` vertex), properties (key `1`: the
skeleton id), `u32` animation set id, `u16` mesh count and the `u32` mesh
ids. Files without an animator are linked by what fits: a mesh with joint
weights gets the skeleton that has enough joints for it.

**Lights** (type 41): `u32 parent id`, a 3×4 matrix, name, `u8` kind (`1`
point, `2` directional) and properties: `1` radius, `2` fall-off distance,
`3` colour, `4` specular strength, `5` diffuse strength, `7` ambient colour,
`8` ambient strength, `9` casts shadows, `21`–`23` the direction of a
directional light. A **light picker** (type 51) is a name, a `u16` count and
that many `u32` light ids; a material names its picker in property `22`. A
**command** (type 253) with command number `1` moves a light or a texture
projector: `u8` flag, `u32` parent id, a 3×4 matrix, name, `u16` command
count, `u16` command number and properties (key `1`: the object).

A light becomes a `KHR_lights_punctual` light on a node of its own. Away3D's
strengths have no unit (1 lights a surface fully), so the diffuse strength is
written as the light's `intensity` as it is, and the fall-off distance of a
point light as its `range`. A program that reads the number as lux or candela
shows the scene far too dark; the web interface and the Blender add-on
translate it. What glTF has no place for is kept in the node's extras:

```json
"extras": {"awd2gltf_light": {"diffuse": 2.0, "specular": 1.0, "ambient": 0.0,
                              "ambientColor": [1, 1, 1], "castsShadows": false,
                              "radius": 200.0, "fallOff": 600.0}}
```

A material that uses a light picker lists the names of its lights in its
extras, as `awd2gltf_lights`.

**Cameras** (type 42): `u32 parent id`, a 3×4 matrix, name, `u8` active,
`u16` lens count, `u16` lens kind, the properties of the lens and those of
the camera (`101` near, `102` far). The lens is `5001` perspective (`101`:
vertical field of view in degrees), `5002` orthographic (`101`: height of
the view) or `5003` off-centre orthographic (`101`–`104`: left, right,
bottom, top). Each becomes a glTF camera; an off-centre view is written as
a centred one seen from the middle of its bounds, and the camera a file
marks as active has `"awd2gltf_active": true` in its extras.

A **texture projector** (type 43) is `u32 parent id`, a 3×4 matrix, name,
`u32` texture id, `f32` aspect ratio and `f32` field of view. glTF cannot
project a texture, so it becomes an empty node with those values in
`awd2gltf_projector`.

Lights, cameras and projectors look along their +Z axis in Away3D and along
−Z in glTF, which the change of coordinate system below brings about by
itself.

**Cube textures** (type 83): `u8` kind (`0` URLs, `1` embedded images), name
and six times a `u32` length with its data, in the order +X, −X, +Y, −Y,
+Z, −Z. A **sky box** (type 31) is a name and the `u32` id of its cube
texture. glTF has no sky box, so the six images are written as textures and
named in the scene's extras, already turned for a right-handed cube map:

```json
"extras": {"awd2gltf_skybox": {"name": "sky", "textures": [1, 2, 3, 4, 5, 6]}}
```

The textures are in the order +X, −X, +Y, −Y, +Z, −Z of glTF space and laid
out as WebGL and OpenGL expect cube map faces. Only the first sky box whose
images are all found is written.

**Materials** carry more than their colour: property `9` is the blend mode
(`1` add, `10` multiply, `13` screen, ...), written as `awd2gltf_blend` in
the material's extras when it is not `normal`, and after the properties
comes a list of shading methods, `u16 kind, properties, attributes` each.
Methods `999` and `998` stand for a **shared method** block (type 91:
name, `u16` kind, properties) or a **shadow method** block (type 92: name,
`u32` light id, `u16` kind, properties). Three kinds change the converted
material: a light map (`54`, `404`) that multiplies becomes the occlusion
texture, an alpha mask (`407`) the alpha of the base colour, and a colour
transform (`402`) multiplies the base colour. `awd2gltf info` names the
others (rim light, fog, environment map, the shadow kinds, ...); a PBR
material has no place for them.

**UV animations** (type 121): name, `u16` frame count, properties and, for
each frame, six `f32` (a 2D matrix `a, b, c, d, tx, ty`) and a `u16`
duration in milliseconds. Away3D reads a frame as an offset `(tx, ty)`, a
scale (the lengths of `(a, b)` and `(c, d)`) and a rotation (the angle of
`(a, b)`), and turns and stretches the texture about its middle. A clip
becomes one glTF animation of the `KHR_texture_transform` of the base colour
texture, through `KHR_animation_pointer`; the offset is corrected because
that extension turns a texture about its corner. A clip moves the materials
of the meshes its animator names, or every textured material when no
animator names it.

### Coordinate system

Away3D is left-handed with Y up; glTF is right-handed with Y up. `awd2gltf`
mirrors the Z axis (`F = diag(1, 1, -1)`): positions and normals become `F·v`,
node matrices `F·M·F`, and the triangle winding is reversed so front faces
stay in front. UVs are unchanged; both put the texture origin top-left.

## AWD1 text (`.awd`)

The format of Prefab3D 1.x and Away3D 3: plain text with the same extension,
starting with a `//Generated by ...` comment. It holds meshes, containers
and the names of texture images, and no animations. Sections open with a line
that starts with `#`:

```
#v:1.2                      format version
#f:2                        2: objects name a texture image
#t:mesh                     mesh, scene (with containers) or bsp (a level)
#m                          the texture images of a level, one a line
#o                          objects, two lines each
0,1,0,0,0,0,1,0,0,0,0,1,0   id, then a 3×4 matrix, row by row
hull,0,0,0,-1,false,...     name, pivot x y z, container (-1: none),
                            drawn from both sides, ..., texture image (13th)
#d                          geometry, three or four lines for each object
v:a.1819/-6.1110/59.692,... vertices, x/y/z
u:0.1c19/0.8,...            texture coordinates, u/v
f:1,0,2,1,0,2,...           faces: three vertices and their three coordinates
m:0,0,1,...                 levels: the image of the #m section for each face
#c                          containers, one line each
#end of file
```

An object with a texture image, or drawn from both sides, gets a material;
objects that share an image share the material. A level becomes one mesh
with a part for each image its faces use. Its `#b` and `#l` sections hold the
tree Away3D uses to decide what is visible, which a converted model does not
need.

Numbers in the `v:` and `u:` lines are packed: leading zeros are kept as
they are and the digits after them are hexadecimal, standing for the decimal
digits, so `17.02ee` reads `23.0750`. Face numbers are plain hexadecimal.

A face names its vertices and its texture coordinates separately, so the
reader makes one vertex for each pair that occurs. Texture coordinates count
from the bottom of the image and the first two corners of every face are
swapped; both are turned around while reading, so a text file gives the same
scene as its binary counterpart. Normals are computed, since the file has
none.

## ATF (`.atf`)

Adobe Texture Format, the GPU texture container of Stage3D.

### Header

Two layouts exist. Newer files have `0xFF` at offset 6:

| Offset | New layout                          | Old layout                |
|-------:|-------------------------------------|---------------------------|
| 0      | `ATF`                               | `ATF`                     |
| 3      | reserved                            | u24 BE length             |
| 6      | `0xFF`                              | format                    |
| 7      | u8 version                          | log2 width                |
| 8      | u32 BE length                       | log2 height               |
| 9      |                                     | mip count                 |
| 12     | format (bit 7 = cube map)           |                           |
| 13     | log2 width                          |                           |
| 14     | log2 height                         |                           |
| 15     | mip count                           |                           |

The image data follows as length-prefixed blocks: u32 BE lengths in the new
layout, u24 BE in the old one. Width and height are powers of two, stored as
their exponents, 12 (4096 pixels) at most.

### Formats

A compressed file holds its picture up to four times over, once for every
family of graphics hardware: DXT (desktop), PVRTC (iOS), ETC1 (Android) and,
from version 3, ETC2. A file made for one of them leaves the blocks of the
others empty. `awd2gltf` decodes whichever it finds, in that order.

| Format | Name                  | Blocks of one mip level                                    |
|-------:|-----------------------|------------------------------------------------------------|
| 0      | RGB                   | a JPEG-XR image                                            |
| 1      | RGBA                  | a JPEG-XR image                                            |
| 2, 12  | compressed            | DXT1 as LZMA indices + JPEG-XR colours, then PVRTC, ETC1 (and ETC2), each as two LZMA blocks + a JPEG-XR image |
| 3      | compressed, raw       | plain DXT1, PVRTC, ETC1 (and ETC2) data                    |
| 4, 13  | compressed with alpha | DXT5 as two LZMA + JPEG-XR pairs (alpha, colour), then the others |
| 5      | compressed with alpha, raw | plain DXT5, PVRTC, ETC1 (and ETC2) data               |

The packed formats split the blocks instead of storing them whole. For DXT
the colour endpoints are a JPEG-XR image of two stacked planes (top: first
colour of every 4×4 block, bottom: second colour), a pixel for a block, in
5-6-5 bits; ETC1 and PVRTC keep theirs the same way in 5-5-5 bits. The LZMA
blocks are raw LZMA streams. ETC1 has no alpha: a file with alpha stores a
second ETC1 picture whose brightness is the alpha, and ETC2 pairs each
colour block with an alpha block. PVRTC without alpha leaves out the bits
that say whether a block's colours are opaque: they all are. A PVRTC level
is never stored smaller than 8×8; a smaller one is the top left corner of
that picture.

**Mip levels.** A file holds its picture at several sizes, largest first,
each half the size of the one before. The largest level that holds data is
decoded unless another one is asked for (`textures --mip N`); files made for
streaming may leave their largest levels empty.

**Cube maps** (bit 7 of the format byte) hold six faces, each with all its
levels, in the order −X, +X, −Y, +Y, −Z, +Z. They convert to six PNG files
(`sky_negx.png`, `sky_posx.png`, ...) or, with `textures --cross`, to one
picture of the unfolded cube.

One form is not decoded: ETC2 packed with LZMA + JPEG-XR. It matters only
for a file that carries nothing else; plain ETC2 blocks and every form of
DXT, ETC1 and PVRTC are read. How the encoder splits an ETC2 block into its
streams is not published: neither the format description nor the open part
of Adobe's tools has it.

A DXT1 block has four colours when its first colour, read as one 16-bit
number, is the larger one: the two it stores and two between them, a third
of the way from either. Otherwise it has three, the third half way between
the two, and a fourth choice that is transparent black. Packed blocks follow
the same rule: the colours in the JPEG-XR picture are in the order the
encoder gave them. In real files about one packed block in twenty-five has
the smaller colour first, and one in four when blocks of a single colour are
counted. The encoder does not use the fourth choice in such a block (it
appears nowhere in the 12,500 files this was checked against), and formats 2
and 12 have no alpha, so `awd2gltf` reads it as opaque black there; in a
plain file (format 3) it is transparent. A DDS file (`textures --format
dds`) gets the blocks exactly as the file has them, so a graphics card shows
the pixels the PNG has, but for that fourth choice, which it shows
transparent. The colour half of a DXT5 block always has four colours,
whatever their order.

**Limits.** A side is at most 4096 pixels (log2 of 12), and a file whose
header gives more is refused. So is a JPEG-XR picture that is not the size
its level needs, or has more than 8 bits a channel: the size is read from
the picture's own header before anything is decoded, since a few hundred
bytes can claim a picture of gigabytes. The size of the LZMA dictionary is
in the file as well; no more of it is set up than the level can fill.

The decoder was checked against the sample files of the Starling and Away3D
projects, which carry the same picture once for every codec: all levels of
DXT1 and DXT5 (plain and packed), PVRTC and ETC1 (plain and packed, with and
without alpha), plain ETC2 with alpha, and a cube map. The tests themselves
use files made for them.

## AWP (`.awp`)

Away3D particle effects, as saved by the Away3D particle editor: plain JSON,
often shipped in a `.zip` together with its textures.

```json
{
  "animationDatas": [            // one entry per particle layer
    {
      "name": "sparks",
      "material": {"id": "TextureMaterialSubParser",
                   "data": {"url": "spark.png", "blendMode": "add"}},
      "geometry": {"id": "SingleGeometrySubParser",
                   "data": {"num": 40, "shape": {"id": "PlaneShapeSubParser",
                                                 "data": {"width": 16, "height": 16}}}},
      "property": {...},         // where the layer sits: position, rotation, scale,
                                 // and its own play speed and time offset
      "nodes": [                 // animation nodes
        {"id": "ParticleTimeNodeSubParser", "data": {...}},
        {"id": "ParticleVelocityNodeSubParser", "data": {...}}
      ]
    }
  ],
  "particleEvents": [...]        // timeline, e.g. when the effect ends
}
```

Values are "sub-parsers" too: constants, random ranges, curves, 3D shapes
(sphere, cylinder) and per-axis composites. They are sampled once per particle
with a seeded random generator, so renders are repeatable.

Every animation node of Away3D's particle editor is known: time, velocity,
acceleration, position, scale, segmented scale, colour, initial colour,
segmented colour, rotational velocity, rotate-to-heading, rotate-to-position,
orbit, oscillator, Bézier curve, sprite sheet, UV animation, billboard and
follow. The follow node ties particles to an object that moves while the
application runs, so it changes nothing in an effect played on its own.
`awd2gltf info` names any other node a file uses.

A file that is not an effect, or that holds a value of the wrong kind, is
refused with a message that names the layer.

### How an effect is drawn

The effect is simulated in 3D: x to the right, y up, z away from the viewer.
Each layer is placed as its `property` says: scaled, turned about x, then y,
then z, and moved. That goes for where its particles are and how they move, not
only for where the layer starts.

A particle without a billboard node is a flat quad in its layer. Turning or
scaling the layer turns and scales the quad with it, and a quad seen from its
side gets narrower, down to nothing when it is seen edge-on. A particle with a
billboard node always faces the camera: of its layer only the scale and the
position reach it, and rotate-to-heading turns it in the picture towards where
it is going. A billboard with an axis only turns about that axis.

The camera looks at the effect from 45 degrees above the front view unless
another elevation is asked for (0 is the front, 90 straight down). Effects are
made to be seen at a slant: many layers lie flat on the ground and others stand
upright, and from 45 degrees both show. A layer that is edge-on from where the
camera stands is not drawn, and a warning says so.

A particle is usually a plane. The other shapes of the editor are a mesh from
a file (`ExternalShapeSubParser`), a sphere, a box and a cylinder. They are not
drawn as meshes: each particle is one flat sprite with the layer's texture, as
large as the shape. For a mesh that is the box around its points, read from the
AWD or OBJ file of that name in the archive, next to the effect or in a texture
folder; a flat mesh keeps the plane it lies in. A ring therefore shows as the
rectangle around it. A warning names every layer drawn this way, and a mesh
that is not found is drawn as a 10 x 10 sprite.

The picture is fitted to everything the effect reaches in any of the frames,
the corners of turned sprites included. A sprite thinner than a pixel is drawn
one pixel thick and as much fainter as it is thinner, so one scaled down to
nothing leaves no mark; a layer whose particles are that small gets a warning,
because a larger picture shows them. A sprite larger than the picture is cut
off at its edges. A texture that is missing or cannot be read is a warning,
and a soft white dot is drawn in its place. Layers are drawn with their blend
mode: `add` for additive, anything else alpha-blended.

### How long an effect is

The `end` event of `particleEvents` says when the effect is over. Many files
have none. Their length is then the longest of their layers: the latest time
a particle of the layer is born, plus the longest a particle lives, plus the
longest pause for a layer that loops with one (`usesLooping` and `usesDelay`).
That is one whole burst, or one round of a loop. It is counted in the
effect's time, so a layer's `timeOffset` is taken off and the rest is divided
by its `playSpeed`. A layer whose particles never end (no `usesDuration`)
gives no length, and an effect that gets none from any layer lasts one second.

A length worked out this way can be long, for a loop with a slow round. An
effect longer than 20 seconds gets a warning that says how long it is, and the
frames can be spread over its first seconds only (`duration`).

At most 20,000 particles of a layer and 100,000 of an effect are drawn, with a
warning; effects made with the editor stay far below that.
