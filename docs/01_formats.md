# Binary Format Findings

> This file was derived from hexdump + decompress experiments performed on the actual files,
> before the parsers were written. The implemented behaviour is authoritative:
> `do3d/awd/parser.py` (AWD2) and `do3d/atf/decoder.py` (ATF, whose module docstring documents
> the format 2 DXT1 + LZMA + JPEG-XR layout). See also `03_roadmap.md`, Phases 1–2.

## AWD (`meshes/*.awd`)

DarkOrbit uses the Away3D engine → the files are in **AWD2** format,
an "AWDc" variant with a (usually) zlib-compressed body.

### Header (12 byte)
```
offset  bytes              meaning
0x00    41 57 44 63        magic "AWDc" (the parser checks only "AWD"; byte 3 is
                           'c' here, or the version major in a standard "AWD\x02")
0x04    01                 version
0x05    e0 00              flags (uint16) — not used by the parser
0x07    01                 compression: 0 = none, 1 = zlib (2 = LZMA is rejected)
0x08    51 ca 01 00        stored body length (uint32 LE) = 117329 — the size of the
                           body as it is on disk (compressed size), NOT the inflated size
0x0C    78 da ...          body: zlib deflate stream, or the raw block list when
                           compression = 0
```

With compression 0 (e.g. `plague-minion`, `plague-mothership`) the body is the raw
block list; the parser honours the stored length when it fits in the file and
otherwise reads to the end of the file. With compression 1 the length is not
needed: `zlib.decompress(data[12:])` inflates the whole remainder.

### Verified behavior (cubikon.awd)
- File size: 117341 byte = 12-byte header + 117329-byte stored body.
- `zlib.decompress(data[12:])` → **226821 byte** decompressed body.
- Start of decompressed body: `01 00 00 00 00 ff 00 46 ...`
- ASCII inside: `AwayBuilder`, `1.0.0` → generator metadata block present.

### Body = AWD2 block list
AWD2 block structure (each block, 11-byte header, little-endian):
```
uint32  block id
uint8   namespace
uint8   type        (1 = TriangleGeometry, 23 = MeshInstance, 81 = Material,
                     112 = vertex-animation clip, 113 = AnimationSet, 122 = Animator,
                     254 = Namespace, 255 = Metadata)
uint8   flags       bit 0 (0x01) = matrices stored as float64 instead of float32
uint32  length
bytes   data[length]
```
The flag matters for MeshInstance blocks: their 3x4 transform is 12 × float32, or
12 × float64 when bit 0 is set. `kristallin`, `kristallon`, `lordakium`,
`lordakium-boss` and `cbs-construction` store their scene nodes with float64
matrices; reading them as float32 misaligns the instance name and geometry id.

The parser reads these blocks in order and:
- **Geometry blocks** → vertex/index/uv/normal streams.
- **Container/SceneGraph blocks** → nodes named `main`, `engine_*`, `laserpoint_*` + transform matrices.
- **Material/Texture blocks** → which mesh uses which texture (name matching
  is already consistent with the texture file names: `cubikon_diffuse_512` etc.).

> Note: The full AWD2 block type table will be taken from the Away3D AWD2 specification. The
> critical block types for us are: geometry in namespace 0, scene-graph container, mesh instance.

## ATF (`textures/*.atf`)

Adobe Texture Format — a GPU-friendly compressed texture container.

### Header (cubikon_diffuse_512.atf, new-style header)
```
offset  bytes              meaning
0x00    41 54 46           magic "ATF"
0x03    00 00 00           reserved
0x06    ff                 0xFF marks the new header
0x07    02                 version
0x08    00 01 f7 90        file length (uint32 BE)
0x0C    02                 format (bit 7 = cubemap; here 2 = compressed DXT1)
0x0D    09 09              width / height as log2 (512 x 512)
0x0F    0a                 mip count
0x10    00 00 b2 d8 ...    first data block: UI32 BE length + payload
```
Old-style header (byte 6 ≠ 0xFF): a UI24 BE length at 0x03, the same four
format/width/height/mip fields at 0x06, and data blocks prefixed with a **UI24**
BE length instead of UI32.

### Known facts
- Formats decoded by `do3d/atf/decoder.py` (mip 0 only):
  - 0 / 1 — raw RGB / RGBA, one JPEG-XR image per block;
  - 2 — compressed DXT1: block 0 = raw LZMA colour indices, block 1 = JPEG-XR
    colour endpoints (this is what the DarkOrbit textures use);
  - 3 — raw DXT1: the first block is plain BC1 data;
  - 4 — compressed DXT5: alpha indices (LZMA), alpha endpoints (JPEG-XR), colour
    indices (LZMA), colour endpoints (JPEG-XR);
  - 5 — raw DXT5: the first block is plain BC3 data.
  Any other format is rejected with an `ATFError`.
- The compressed formats store the DXT data split into **LZMA** (indices) and
  **JPEG-XR** (endpoints) blocks rather than as standard interleaved BC blocks.
- The `textures/temp_lzma_*.bin` files → indicate that in a previous session an attempt was made
  to extract the **LZMA block** inside the ATF (LZMA compression present).
- `cubikon_diffuse_512.png` already exists → the reference output of a manual ATF2PNG conversion
  (can be used as a comparison sample for decoder verification). *(Later deleted; the decoder was
  verified visually instead — see `03_roadmap.md`, Phase 1.)*

### Decode chain (implemented)
```
.atf → header parse (new/old) → format + size + block list (UI32 or UI24 lengths)
     → mip 0: LZMA/JPEG-XR decompress (formats 0-2, 4) or raw BC blocks (3, 5)
     → DXT/BC decode → RGBA pixel
     → write .png with PIL
```

### Cleanup
`textures/temp_lzma_*.bin` (5 files) were leftover temporary experiment artifacts. They have
since been deleted; the decoder works entirely in memory (see `05_open_questions.md`).
