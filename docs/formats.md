# File formats

Notes on the three Away3D-era formats `awd2gltf` reads, as implemented. They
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
end of the file. A file that starts with `//Ge` is a Prefab3D text export that
uses the same extension; it is recognised and rejected with a clear message.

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
| 22   | Container           | a transform node                                     |
| 23   | MeshInstance        | a node that draws a geometry with materials          |
| 81   | Material            | colour or texture material with its properties       |
| 82   | BitmapTexture       | an external URL or embedded image bytes              |
| 111  | VertexPose          | a one-frame vertex animation                         |
| 112  | VertexClip          | a vertex animation                                   |
| 254  | Namespace           | ignored                                              |
| 255  | Metadata            | exporter name and version                            |

Every other type (skeletons, skeletal animation, lights, cameras, primitives,
shading methods, ...) is skipped and counted; `awd2gltf info` lists them.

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
| other       | skipped (tangents, joint weights, ...) |

Data types: `1`–`3` signed 8/16/32-bit, `4`–`6` unsigned 8/16/32-bit,
`7` float32, `8` float64. Some exporters leave the sub-geometry's property
list out of its length; the parser accepts that layout too.

**Nodes** (types 22 and 23): `u32 parent id`, a 3×4 matrix (column-major
rotation/scale then translation, float32 or float64), name; mesh instances add
`u32 geometry id`, `u16` material count and the material ids.

**Vertex clips** (types 111 and 112): name, `u32` geometry id, `u16` frame
count (112 only), `u16` sub-geometry count, the stream types, properties
(key `1`: looping), then per frame a `u16` duration in milliseconds and, per
sub-geometry, a `u32` length and the vertex positions. Some exporters write
one extra byte after each duration; the parser detects that layout.

### Coordinate system

Away3D is left-handed with Y up; glTF is right-handed with Y up. `awd2gltf`
mirrors the Z axis (`F = diag(1, 1, -1)`): positions and normals become `F·v`,
node matrices `F·M·F`, and the triangle winding is reversed so front faces
stay in front. UVs are unchanged; both put the texture origin top-left.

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
layout, u24 BE in the old one.

### Formats

| Format | Name             | Blocks of the first mip level                                   |
|-------:|------------------|-----------------------------------------------------------------|
| 0      | RGB              | a JPEG-XR image                                                 |
| 1      | RGBA             | a JPEG-XR image                                                 |
| 2      | compressed DXT1  | LZMA colour indices, JPEG-XR colour endpoints                   |
| 3      | raw DXT1         | plain BC1 data                                                  |
| 4      | compressed DXT5  | LZMA alpha indices, JPEG-XR alpha endpoints, LZMA colour indices, JPEG-XR colour endpoints |
| 5      | raw DXT5         | plain BC3 data                                                  |

The compressed formats split the DXT data instead of storing interleaved BC
blocks. The colour endpoints are a JPEG-XR image of two stacked planes (top:
first colour of every 4×4 block, bottom: second colour), stored as full
RGB888. `awd2gltf` interpolates those endpoints directly, without rounding
them to RGB565, which gives slightly better quality than a GPU would. The LZMA
blocks are raw LZMA streams.

Only the first (largest) mip level is decoded. Cube maps and the mobile
ETC1/ETC2/PVRTC variants in the other blocks are not supported.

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
      "property": {...},         // per-particle start values: position, time offset, ...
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

Supported animation nodes: time, velocity, acceleration, position, scale,
segmented scale, colour, initial colour, segmented colour, rotational
velocity, rotate-to-heading, orbit, oscillator, Bézier curve, sprite sheet and
UV animation. Particles are camera-facing billboards; the effect is simulated
in 3D and drawn from the front with the layer's blend mode (`add` for additive,
anything else alpha-blended).
