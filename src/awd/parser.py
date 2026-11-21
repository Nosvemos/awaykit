"""AWD2 (Away3D) parser for DarkOrbit '.awd' assets.

File layout (verified empirically on the DarkOrbit asset set):
    bytes 0-2 : magic 'AWD'
    byte 3    : 'c' (DarkOrbit 'AWDc' variant) or version-major (standard 'AWD\\x02')
    byte 7    : compression (0 = none, 1 = zlib; 2 = LZMA is not supported)
    byte 8    : body length as stored on disk (u32 LE) -- the *compressed* size
    byte 12   : body (zlib deflate stream, or raw) -> AWD2 block list

Block header (little-endian, 11 bytes):
    u32 id, u8 namespace, u8 type, u8 flags, u32 length, then `length` data bytes.
Block flags bit 0 (0x01) = matrices stored as float64 instead of float32.

Block types: 1=TriangleGeometry, 23=MeshInstance (scene node), 81=Material,
112=vertex-anim clip, 113=AnimationSet, 122=Animator, 254=Namespace, 255=Metadata.

TriangleGeometry stream types: 1=positions, 2=indices, 3=UVs, 4=normals.
Stream value types (ftype): 5=uint16, 6=uint32, 7=float32, 8=float64.

MeshInstance layout: u32 parent_id, 12x f32|f64 transform (3x4 column-major),
str16 name, u32 geometry_id, u16 material_count, u32 material_id[count], (trailing).
"""
from __future__ import annotations

import struct
import zlib
from collections.abc import Iterator

from .model import AnimationClip, Geometry, Material, MeshInstance, Scene, SubMesh

MAGIC = b"AWD"
HEADER_LEN = 12

# compression byte (header offset 7)
C_NONE = 0
C_ZLIB = 1

# block flag: matrices use float64 ("accuracy matrix" in the AWD2 spec)
F_MATRIX_F64 = 0x01

# AWD2 block type ids
T_GEOMETRY = 1
T_MESH_INSTANCE = 23
T_MATERIAL = 81
T_ANIM_CLIP = 112

# TriangleGeometry stream ids
S_POSITIONS = 1
S_INDICES = 2
S_UVS = 3
S_NORMALS = 4

# stream value type -> (struct code, byte size)
_FTYPE = {5: ("H", 2), 6: ("I", 4), 7: ("f", 4), 8: ("d", 8)}


class _Reader:
    """Little-endian cursor over a bytes buffer.

    Every read is bounds-checked: running past the end raises ValueError
    instead of returning a silently truncated value.
    """

    def __init__(self, buf: bytes, pos: int = 0):
        self.buf = buf
        self.pos = pos

    def _take(self, n: int) -> int:
        """Advance by n bytes and return the start offset."""
        start = self.pos
        if n < 0 or start + n > len(self.buf):
            raise ValueError(f"truncated data: need {n} bytes at offset {start}, "
                             f"have {len(self.buf) - start}")
        self.pos = start + n
        return start

    def u8(self) -> int:
        return self.buf[self._take(1)]

    def u16(self) -> int:
        return struct.unpack_from("<H", self.buf, self._take(2))[0]

    def u32(self) -> int:
        return struct.unpack_from("<I", self.buf, self._take(4))[0]

    def f32(self, n: int) -> list[float]:
        return list(struct.unpack_from(f"<{n}f", self.buf, self._take(4 * n)))

    def f64(self, n: int) -> list[float]:
        return list(struct.unpack_from(f"<{n}d", self.buf, self._take(8 * n)))

    def str16(self) -> str:
        n = self.u16()
        start = self._take(n)
        return self.buf[start:start + n].decode("utf-8", "replace").rstrip("\x00")

    def raw(self, n: int) -> bytes:
        start = self._take(n)
        return self.buf[start:start + n]


def decompress(raw: bytes) -> bytes:
    """Strip the 12-byte header and return the (inflated) AWD2 block body."""
    if raw[:3] != MAGIC:
        raise ValueError(f"not an AWD file (magic={raw[:4]!r})")
    if len(raw) < HEADER_LEN:
        raise ValueError(f"truncated AWD header ({len(raw)} bytes, need {HEADER_LEN})")
    compression = raw[7]
    if compression == C_NONE:
        # header u32 at +8 is the stored body length; honour it if it is sane
        body_len = struct.unpack_from("<I", raw, 8)[0]
        end = HEADER_LEN + body_len
        return raw[HEADER_LEN:end] if end <= len(raw) else raw[HEADER_LEN:]
    if compression != C_ZLIB:
        raise ValueError(f"unsupported compression {compression} (expected 0=none or 1=zlib)")
    try:
        return zlib.decompress(raw[HEADER_LEN:])
    except zlib.error as exc:
        raise ValueError(f"corrupt AWD zlib body: {exc}") from exc


def _iter_blocks(body: bytes) -> Iterator[tuple[int, int, int, bytes]]:
    """Yield (block_id, type, flags, data_bytes) for each AWD2 block."""
    off = 0
    n = len(body)
    while off + 11 <= n:
        block_id = struct.unpack_from("<I", body, off)[0]
        btype = body[off + 5]
        flags = body[off + 6]
        length = struct.unpack_from("<I", body, off + 7)[0]
        data_off = off + 11
        if data_off + length > n:
            raise ValueError(f"block at {off} length {length} overruns body")
        yield block_id, btype, flags, body[data_off:data_off + length]
        off = data_off + length


def _parse_geometry(data: bytes) -> Geometry:
    r = _Reader(data)
    name = r.str16()
    num_subs = r.u16()
    # NOTE: never write `r.pos += r.u32()` — Python reads r.pos before u32()
    # advances it, silently discarding the 4-byte read. Use an explicit temp.
    geom_prop_len = r.u32()
    r._take(geom_prop_len)  # geometry-level properties: skipped

    geo = Geometry(name=name)
    for _ in range(num_subs):
        sub_len = r.u32()
        sub_end = r.pos + sub_len
        if sub_end > len(data):
            raise ValueError(f"sub-geometry length {sub_len} at offset {r.pos} "
                             f"overruns geometry block ({len(data)} bytes)")
        sub_prop_len = r.u32()
        r._take(sub_prop_len)  # sub-geometry properties: skipped

        positions: list[float] = []
        indices: list[int] = []
        uvs: list[float] = []
        normals: list[float] = []

        while r.pos < sub_end:
            stream_type = r.u8()
            ftype = r.u8()
            slen = r.u32()
            if ftype not in _FTYPE:
                r._take(slen)
                continue
            fmt, size = _FTYPE[ftype]
            count = slen // size
            values = list(struct.unpack_from(f"<{count}{fmt}", r.buf, r._take(slen)))
            if stream_type == S_POSITIONS:
                positions = values
                geo.pos_ftype = ftype
            elif stream_type == S_INDICES:
                indices = values
            elif stream_type == S_UVS:
                uvs = values
            elif stream_type == S_NORMALS:
                normals = values

        geo.subs.append(SubMesh(positions=positions, indices=indices,
                                uvs=uvs, normals=normals))
        r.pos = sub_end  # user attributes after streams: skipped
    return geo


def _parse_material(data: bytes) -> Material:
    r = _Reader(data)
    name = r.str16()
    mat_type = r.u16()
    props: dict[int, bytes] = {}
    prop_len = r.u32()
    end = r.pos + prop_len
    while r.pos < end:
        key = r.u16()
        props[key] = r.raw(r.u32())
    return Material(name=name, type=mat_type, props=props)


def _parse_instance(data: bytes, flags: int = 0) -> MeshInstance:
    r = _Reader(data)
    parent_id = r.u32()
    # 3x4 matrix precision follows the block's matrix-accuracy flag; reading a
    # float64 matrix as float32 misaligns name/geometry id (kristallin, lordakium,
    # cbs-construction ship their scene nodes this way).
    matrix = r.f64(12) if flags & F_MATRIX_F64 else r.f32(12)
    name = r.str16()
    geometry_id = r.u32()
    mat_count = r.u16()
    material_ids = [r.u32() for _ in range(mat_count)]
    return MeshInstance(name=name, matrix=matrix, geometry_id=geometry_id,
                        material_ids=material_ids, parent_id=parent_id)


def _parse_clip(data: bytes, geometries: dict[int, Geometry]) -> AnimationClip:
    """Decode a vertex (pose) animation clip into per-frame positions.

    Layout (verified across assets): str16 name, frame count at offset +4 (u16),
    then `num_frames` blocks each prefixed with a u32 stream length L. L equals
    vc*12 (positions only) or vc*24 (positions+normals) for the target geometry
    whose vertex count vc matches; the first vc*3 floats are the positions.
    Clips that match no geometry are returned undecoded (`raw` = block bytes).
    """
    r = _Reader(data)
    name = r.str16()
    if r.pos + 6 > len(data):
        return AnimationClip(name=name, raw=data)
    num_frames = struct.unpack_from("<H", data, r.pos + 4)[0]

    # A length value "is present" if it occurs at any offset 0..len-5. bytes.find
    # over data[:-1] is that exact range, without a per-offset Python loop.
    search_end = len(data) - 1

    def present(value: int) -> bool:
        return data.find(struct.pack("<I", value), 0, search_end) >= 0

    target_vc = target_gid = stream_len = None
    target_ftype = 7
    for gid, geo in geometries.items():
        vc = geo.vertex_count
        if vc:
            # a frame must hold at least vc*3 position values of the geometry's type
            min_len = vc * 3 * (8 if geo.pos_ftype == 8 else 4)
            possible_lens = [sz for sz in (vc * 12, vc * 24, vc * 48) if sz >= min_len]
            found = [sz for sz in possible_lens if present(sz)]
            if found:
                target_vc, target_gid = vc, gid
                stream_len = found[0]
                target_ftype = geo.pos_ftype
                break
    if not target_vc:
        return AnimationClip(name=name, raw=data)

    pos_floats = target_vc * 3
    fmt_char = "d" if target_ftype == 8 else "f"
    marker = struct.pack("<I", stream_len)
    frames, i = [], r.pos
    while len(frames) < num_frames:
        i = data.find(marker, i)
        if i < 0 or i + 4 + stream_len > len(data):
            break
        frames.append(list(struct.unpack_from(f"<{pos_floats}{fmt_char}", data, i + 4)))
        i += 4 + stream_len
    return AnimationClip(name=name, raw=b"", frames=frames, geometry_id=target_gid)


_IDENTITY12 = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]


def _clean_name(geom_name: str) -> str:
    """Turn a geometry name like 'kristallin_geom' into a node name 'kristallin'."""
    return geom_name[:-5] if geom_name.endswith("_geom") else geom_name


def parse(raw: bytes, source: str = "<bytes>") -> Scene:
    """Parse raw .awd file bytes into a Scene.

    Raises ValueError for non-AWD, unsupported or malformed/truncated input.
    """
    body = decompress(raw)
    scene = Scene(source=source)
    clip_blocks: list[tuple[int, bytes]] = []
    for block_id, btype, flags, data in _iter_blocks(body):
        try:
            if btype == T_GEOMETRY:
                scene.geometries[block_id] = _parse_geometry(data)
            elif btype == T_MATERIAL:
                scene.materials[block_id] = _parse_material(data)
            elif btype == T_MESH_INSTANCE:
                scene.instances.append(_parse_instance(data, flags))
            elif btype == T_ANIM_CLIP:
                clip_blocks.append((block_id, data))
            # metadata / namespace / animation-set / animator: ignored
        except (ValueError, struct.error, IndexError) as exc:
            raise ValueError(f"{source}: malformed block {block_id} (type {btype}): {exc}") from exc

    # clips are decoded after all geometries are known (they target one by vc)
    for block_id, data in clip_blocks:
        try:
            scene.clips.append(_parse_clip(data, scene.geometries))
        except (ValueError, struct.error) as exc:
            raise ValueError(f"{source}: malformed clip block {block_id}: {exc}") from exc

    # Defensive: drop instances whose geometry reference doesn't resolve, then
    # synthesize one per orphan geometry so every geometry is still emitted
    # with a sensible name.
    scene.instances = [i for i in scene.instances if i.geometry_id in scene.geometries]
    referenced_geo = {i.geometry_id for i in scene.instances}
    referenced_mat = {m for i in scene.instances for m in i.material_ids}

    # Synthetic instances inherit the main body's transform, not identity: instance
    # matrices carry a per-model scale (e.g. sibelon's 0.01), so an identity
    # matrix would leave an orphan geometry ~100x too large and misaligned.
    main = max((i for i in scene.instances if not i.is_point),
               key=lambda i: scene.geometries[i.geometry_id].vertex_count, default=None)
    ref_matrix = list(main.matrix) if main else list(_IDENTITY12)

    # Orphan geometries sometimes carry their node name only on a sibling, unused
    # 'null~<name>' material block (no instance was exported). Pair them by nearest
    # block id so e.g. protegit's engine_0 keeps its name instead of 'geometry'.
    spare = sorted(mid for mid, m in scene.materials.items()
                   if mid not in referenced_mat and m.name.startswith("null~"))
    for gid in sorted(g for g in scene.geometries if g not in referenced_geo):
        name = _clean_name(scene.geometries[gid].name)
        material_ids: list[int] = []
        if name in ("", "geometry") and spare:
            mid = min(spare, key=lambda m: abs(m - gid))
            spare.remove(mid)
            name = scene.materials[mid].name[len("null~"):]
            material_ids = [mid]
        scene.instances.append(MeshInstance(
            name=name, matrix=list(ref_matrix), geometry_id=gid,
            material_ids=material_ids))
    return scene


def parse_file(path: str) -> Scene:
    """Read and parse an .awd file from disk (see `parse`)."""
    with open(path, "rb") as f:
        return parse(f.read(), source=path)
