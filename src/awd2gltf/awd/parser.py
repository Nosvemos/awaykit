"""Parser for Away3D AWD files (``.awd``).

AWD2 is binary and described below. AWD1 is text and is read by
:mod:`awd2gltf.awd.text`; :func:`parse` accepts both.

AWD2 file layout::

    0   'AWD'            magic
    3   u8  major        2 for standard files; some exporters write a letter
    4   u8  minor
    5   u16 flags        v2.1: 0x2/0x4/0x8 = float64 matrices/geometry/properties
    7   u8  compression  0 none, 1 zlib (deflate), 2 LZMA
    8   u32 body length
    12  body             a sequence of blocks

Each block is ``u32 id, u8 namespace, u8 type, u8 flags, u32 length`` followed by
``length`` bytes. Block flags 0x1/0x2/0x4 switch matrices, geometry and
properties to float64; 0x8 marks a compressed block (0x10: LZMA, else zlib).

Supported block types: 1 TriangleGeometry, 11 Primitive, 22 Container,
23 MeshInstance, 81 Material, 82 BitmapTexture, 101/102/103 skeleton, pose and
skeleton animation, 111/112 vertex pose/animation clips, 113 AnimationSet,
122 Animator and 255 Metadata. Everything else (lights, cameras, ...) is read
past and counted in :attr:`Scene.skipped`.
"""
from __future__ import annotations

import lzma
import os
import struct
import zlib
from collections.abc import Iterator

import numpy as np

from ..errors import AwdError
from . import primitives
from .model import (
    Geometry,
    Joint,
    Material,
    Node,
    Scene,
    Skeleton,
    SkeletonClip,
    SubGeometry,
    Texture,
    VertexClip,
)

MAGIC = b"AWD"
HEADER_SIZE = 12
BLOCK_HEADER_SIZE = 11

COMPRESSION_NAMES = {0: "none", 1: "zlib", 2: "lzma"}

# block types
T_GEOMETRY = 1
T_PRIMITIVE = 11
T_CONTAINER = 22
T_MESH = 23
T_MATERIAL = 81
T_TEXTURE = 82
T_SKELETON = 101
T_SKELETON_POSE = 102
T_SKELETON_CLIP = 103
T_POSE = 111
T_CLIP = 112
T_ANIMATION_SET = 113
T_ANIMATOR = 122
T_NAMESPACE = 254
T_METADATA = 255

# geometry stream types
S_POSITIONS, S_INDICES, S_UVS, S_NORMALS = 1, 2, 3, 4
S_JOINT_INDICES, S_JOINT_WEIGHTS = 6, 7

#: animator types
ANIMATOR_SKELETON, ANIMATOR_VERTEX = 1, 2

# stream element types -> numpy dtype
_DTYPES = {1: "<i1", 2: "<i2", 3: "<i4", 4: "<u1", 5: "<u2", 6: "<u4",
           7: "<f4", 8: "<f8"}

#: Prefab3D's text exporter also uses the .awd extension.
PREFAB3D_PREFIX = b"//Ge"


class _Reader:
    """Bounds-checked little-endian cursor."""

    __slots__ = ("buf", "end", "pos")

    def __init__(self, buf: bytes, pos: int = 0, end: int | None = None):
        self.buf = buf
        self.pos = pos
        self.end = len(buf) if end is None else end

    def take(self, n: int) -> int:
        start = self.pos
        if n < 0 or start + n > self.end:
            raise AwdError(f"truncated data: need {n} bytes at offset {start}, "
                           f"have {self.end - start}")
        self.pos = start + n
        return start

    def u8(self) -> int:
        return self.buf[self.take(1)]

    def u16(self) -> int:
        return struct.unpack_from("<H", self.buf, self.take(2))[0]

    def u32(self) -> int:
        return struct.unpack_from("<I", self.buf, self.take(4))[0]

    def floats(self, n: int, wide: bool) -> list[float]:
        size = 8 if wide else 4
        return list(struct.unpack_from(f"<{n}{'d' if wide else 'f'}",
                                       self.buf, self.take(n * size)))

    def bytes(self, n: int) -> bytes:
        start = self.take(n)
        return bytes(self.buf[start:start + n])

    def string(self) -> str:
        return self.bytes(self.u16()).decode("utf-8", "replace").rstrip("\x00")

    def array(self, nbytes: int, dtype: str) -> np.ndarray:
        start = self.take(nbytes)
        size = np.dtype(dtype).itemsize
        count = nbytes // size
        return np.frombuffer(self.buf, dtype=dtype, count=count, offset=start).copy()

    def properties(self) -> dict[int, bytes]:
        """A property list: ``u32 length`` then ``(u16 key, u32 len, data)*``."""
        length = self.u32()
        end = self.pos + length
        if end > self.end:
            raise AwdError(f"property list overruns its block (offset {self.pos})")
        props: dict[int, bytes] = {}
        while self.pos + 6 <= end:
            key = self.u16()
            size = self.u32()
            if self.pos + size > end:
                break
            props[key] = self.bytes(size)
        self.pos = end
        return props

    def skip_properties(self) -> None:
        self.take(self.u32())


def _prop_uint(props: dict[int, bytes], key: int, default: int | None = None) -> int | None:
    raw = props.get(key)
    if raw is None or len(raw) not in (1, 2, 4):
        return default
    return int.from_bytes(raw, "little")


def _prop_float(props: dict[int, bytes], key: int, default: float) -> float:
    raw = props.get(key)
    if raw is not None and len(raw) == 4:
        return struct.unpack("<f", raw)[0]
    if raw is not None and len(raw) == 8:
        return struct.unpack("<d", raw)[0]
    return default


def _prop_bool(props: dict[int, bytes], key: int, default: bool) -> bool:
    raw = props.get(key)
    return bool(raw[0]) if raw else default


def _prop_str(props: dict[int, bytes], key: int) -> str | None:
    raw = props.get(key)
    if raw is None:
        return None
    # AWDSTRING values may or may not carry their own u16 length prefix
    if len(raw) >= 2 and struct.unpack_from("<H", raw)[0] == len(raw) - 2:
        raw = raw[2:]
    return raw.decode("utf-8", "replace").rstrip("\x00")


def _matrix(values: list[float]) -> np.ndarray:
    """Away3D stores a 4x3 matrix column by column (last column = translation)."""
    m = np.eye(4, dtype=np.float64)
    m[:3, 0] = values[0:3]
    m[:3, 1] = values[3:6]
    m[:3, 2] = values[6:9]
    m[:3, 3] = values[9:12]
    if not np.all(np.isfinite(m)):
        return np.eye(4, dtype=np.float64)
    return m


class _Precision:
    __slots__ = ("geometry", "matrix", "props")

    def __init__(self, matrix: bool, geometry: bool, props: bool):
        self.matrix, self.geometry, self.props = matrix, geometry, props


def is_prefab3d_text(head: bytes) -> bool:
    return head[:4] == PREFAB3D_PREFIX


def sniff(path: str | os.PathLike) -> str:
    """Return ``'awd'``, ``'prefab3d'`` or ``'unknown'`` from a file's first bytes."""
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return "unknown"
    if head[:3] == MAGIC:
        return "awd"
    if is_prefab3d_text(head):
        return "prefab3d"
    return "unknown"


def _header(raw: bytes) -> tuple[tuple[int, int], int, int, bytes]:
    if raw[:3] != MAGIC:
        raise AwdError(f"not an AWD file (starts with {raw[:4]!r})")
    if len(raw) < HEADER_SIZE:
        raise AwdError(f"truncated AWD header ({len(raw)} bytes)")
    version = (raw[3], raw[4])
    flags = struct.unpack_from("<H", raw, 5)[0]
    compression = raw[7]
    body_len = struct.unpack_from("<I", raw, 8)[0]
    payload = raw[HEADER_SIZE:]
    try:
        if compression == 0:
            body = payload[:body_len] if body_len <= len(payload) else payload
        elif compression == 1:
            body = zlib.decompress(payload)
        elif compression == 2:
            body = lzma.decompress(payload, format=lzma.FORMAT_ALONE)
        else:
            raise AwdError(f"unknown compression type {compression}")
    except (zlib.error, lzma.LZMAError, EOFError) as exc:
        name = COMPRESSION_NAMES.get(compression, str(compression))
        raise AwdError(f"corrupt {name} body: {exc}") from exc
    return version, flags, compression, body


def _blocks(body: bytes) -> Iterator[tuple[int, int, int, bytes]]:
    off, n = 0, len(body)
    while off + BLOCK_HEADER_SIZE <= n:
        block_id, _ns, btype, flags, length = struct.unpack_from("<IBBBI", body, off)
        start = off + BLOCK_HEADER_SIZE
        if start + length > n:
            raise AwdError(f"block {block_id} (type {btype}) at offset {off} "
                           f"claims {length} bytes but only {n - start} remain")
        data = body[start:start + length]
        if flags & 0x08:
            try:
                data = (lzma.decompress(data, format=lzma.FORMAT_ALONE)
                        if flags & 0x10 else zlib.decompress(data))
            except (zlib.error, lzma.LZMAError, EOFError) as exc:
                raise AwdError(f"block {block_id}: corrupt compressed data: {exc}") from exc
        yield block_id, btype, flags, data
        off = start + length


def _parse_geometry(block_id: int, data: bytes, wide: bool) -> Geometry:
    r = _Reader(data)
    name = r.string()
    count = r.u16()
    props = r.properties()
    scale_u = _prop_float(props, 1, 1.0)
    scale_v = _prop_float(props, 2, 1.0)
    geo = Geometry(id=block_id, name=name)
    for _ in range(count):
        size = r.u32()
        end = r.pos + size
        if end > len(data):
            raise AwdError(f"sub-geometry of {size} bytes overruns its block")
        props_size = r.u32()
        r.take(props_size)
        # Some exporters leave the property list out of the sub-geometry
        # length; accept a stream that ends exactly where that would put it.
        lenient_end = end + 4 + props_size
        streams: dict[int, np.ndarray] = {}
        narrow: np.ndarray | None = None
        while r.pos + 6 <= end:
            stype = r.u8()
            ftype = r.u8()
            slen = r.u32()
            if r.pos + slen > end:
                if r.pos + slen > lenient_end or lenient_end > len(data):
                    raise AwdError(f"geometry stream of {slen} bytes overruns "
                                   "its sub-geometry")
                end = lenient_end
            # The element type is a hint at best: AWD 2.0 numbers its types
            # differently, and Away3D ignores it. Like Away3D, read numbers
            # in the geometry's precision and joints as 16-bit.
            dtype = _DTYPES.get(ftype)
            if stype in (S_POSITIONS, S_UVS, S_NORMALS, S_JOINT_WEIGHTS):
                if dtype not in ("<f4", "<f8"):
                    dtype = "<f8" if wide else "<f4"
            elif stype == S_JOINT_INDICES or (stype == S_INDICES and dtype is None):
                dtype = "<u2"
            elif stype != S_INDICES:
                r.take(slen)
                continue
            if stype == S_INDICES and dtype == "<u4":
                narrow = np.frombuffer(data, dtype="<u2", count=slen // 2, offset=r.pos)
            streams[stype] = r.array(slen, dtype)
            if stype == S_POSITIONS and dtype == "<f8":
                geo.double_precision = True
        r.pos = end

        positions = streams.get(S_POSITIONS, np.zeros(0))
        n = len(positions) // 3
        positions = positions[:n * 3].astype(np.float64).reshape(n, 3)
        indices = streams.get(S_INDICES, np.zeros(0, np.uint32)).astype(np.int64)
        if narrow is not None and len(indices) and indices.max() >= n > narrow.max(initial=0):
            indices = narrow.astype(np.int64)  # 16-bit numbers marked as 32-bit
        indices = indices[:len(indices) // 3 * 3]
        if len(indices) and (indices.min() < 0 or indices.max() >= n):
            raise AwdError(f"geometry '{name}' has triangle indices outside its "
                           f"{n} vertices")
        uvs = streams.get(S_UVS)
        if uvs is not None and len(uvs) >= n * 2:
            uvs = uvs[:n * 2].astype(np.float64).reshape(n, 2)
            if scale_u != 1.0 or scale_v != 1.0:
                uvs = uvs * (scale_u, scale_v)
        else:
            uvs = None
        normals = streams.get(S_NORMALS)
        if normals is not None and len(normals) >= n * 3:
            normals = normals[:n * 3].astype(np.float64).reshape(n, 3)
        else:
            normals = None
        sub = SubGeometry(positions=positions, indices=indices.astype(np.uint32),
                          uvs=uvs, normals=normals)
        weights = streams.get(S_JOINT_WEIGHTS)
        joints = streams.get(S_JOINT_INDICES)
        per_vertex = len(weights) // n if weights is not None and n else 0
        if per_vertex and joints is not None and len(joints) >= n * per_vertex:
            sub.joint_indices = joints[:n * per_vertex].astype(np.int64).reshape(n, per_vertex)
            sub.joint_weights = np.nan_to_num(
                weights[:n * per_vertex].astype(np.float64)).reshape(n, per_vertex)
        geo.subs.append(sub)
    return geo


def _parse_primitive(block_id: int, data: bytes) -> Geometry | None:
    """A built-in shape: ``name, u8 shape, properties``."""
    r = _Reader(data)
    name = r.string()
    kind = r.u8()
    props = r.properties()
    numbers: dict[int, float] = {}
    flags: dict[int, bool] = {}
    for key in (101, 102, 103):
        if key in props:
            numbers[key] = _prop_float(props, key, 0.0)
    for key in (301, 302, 303):
        count = _prop_uint(props, key)
        if count is not None:
            numbers[key] = count
    for key in (701, 702, 703):
        if props.get(key):
            flags[key] = _prop_bool(props, key, False)
    return primitives.build(block_id, name, kind, numbers, flags)


def _parse_skeleton(block_id: int, data: bytes, wide: bool) -> Skeleton:
    """``name, u16 joints, properties`` and then, for each joint,
    ``u16 id, u16 parent + 1, name, inverse bind matrix, properties, attributes``."""
    r = _Reader(data)
    skeleton = Skeleton(id=block_id, name=r.string())
    count = r.u16()
    r.skip_properties()
    for index in range(count):
        r.u16()
        parent = r.u16() - 1
        name = r.string()
        inverse_bind = _matrix(r.floats(12, wide))
        r.skip_properties()
        r.skip_properties()
        if parent >= index:  # parents come first; anything else would loop
            parent = -1
        skeleton.joints.append(Joint(name=name or f"joint_{index}", parent=parent,
                                     inverse_bind=inverse_bind))
    return skeleton


def _parse_skeleton_pose(data: bytes, wide: bool) -> list[np.ndarray | None]:
    """``name, u16 joints, properties`` and then, for each joint, a flag and,
    when it is set, the joint's matrix relative to its parent."""
    r = _Reader(data)
    r.string()
    count = r.u16()
    r.skip_properties()
    return [_matrix(r.floats(12, wide)) if r.u8() else None for _ in range(count)]


def _parse_skeleton_clip(block_id: int, data: bytes,
                         poses: dict[int, list[np.ndarray | None]]) -> SkeletonClip | None:
    """``name, u16 frames, properties`` and then ``u32 pose block, u16 duration``
    for each frame. Some exporters add one byte to every frame."""
    r = _Reader(data)
    name = r.string()
    count = r.u16()
    props = r.properties()
    start = r.pos
    frames: list[tuple[int, int]] = []
    for pad in (0, 1):
        r.pos = start
        try:
            frames = []
            for _ in range(count):
                frames.append((r.u32(), r.u16()))
                r.take(pad)
        except AwdError:
            continue
        if all(pose in poses for pose, _ in frames):
            break
    clip = SkeletonClip(id=block_id, name=name, looping=_prop_bool(props, 1, True),
                        stitch=_prop_bool(props, 2, False))
    joints = None
    for pose, duration in frames:
        frame = poses.get(pose)
        if frame is None or (joints is not None and len(frame) != joints):
            continue
        joints = len(frame)
        clip.frames.append(frame)
        clip.durations.append(duration)
    return clip if clip.frames else None


def _parse_animation_set(data: bytes) -> list[int]:
    """``name, u16 count, properties, u32 animation block * count``."""
    r = _Reader(data)
    r.string()
    count = r.u16()
    r.skip_properties()
    return [r.u32() for _ in range(count)]


def _parse_animator(data: bytes) -> tuple[int, int | None, int, list[int]]:
    """``name, u16 type, properties, u32 animation set, u16 meshes, u32 mesh * n``.

    Returns the type, the skeleton block (property 1), the animation set and
    the meshes it drives.
    """
    r = _Reader(data)
    r.string()
    kind = r.u16()
    props = r.properties()
    animation_set = r.u32()
    meshes = [r.u32() for _ in range(r.u16())]
    return kind, _prop_uint(props, 1), animation_set, meshes


def _link_skeletons(scene: Scene, animation_sets: dict[int, list[int]],
                    animators: list[tuple[int, int | None, int, list[int]]]) -> None:
    """Say which skeleton each skinned mesh and each skeleton clip belongs to."""
    clips = {clip.id: clip for clip in scene.skeleton_clips}
    nodes = {node.id: node for node in scene.nodes}
    for kind, skeleton_id, animation_set, meshes in animators:
        if kind != ANIMATOR_SKELETON or skeleton_id not in scene.skeletons:
            continue
        for mesh_id in meshes:
            if mesh_id in nodes and nodes[mesh_id].is_mesh:
                nodes[mesh_id].skeleton_id = skeleton_id
        for clip_id in animation_sets.get(animation_set, ()):
            if clip_id in clips:
                clips[clip_id].skeleton_id = skeleton_id

    # Without an animator, match by size: a mesh takes the first skeleton with
    # enough joints for its vertices, a clip the first with as many joints.
    for node in scene.nodes:
        geo = scene.geometries.get(node.geometry_id) if node.is_mesh else None
        if geo is None:
            continue
        needed = max((int(s.joint_indices.max()) + 1 for s in geo.subs
                      if s.joint_indices is not None and s.joint_indices.size), default=0)
        if not needed:
            node.skeleton_id = None
            continue
        current = scene.skeletons.get(node.skeleton_id)
        if current is None or len(current.joints) < needed:
            node.skeleton_id = next((s.id for s in scene.skeletons.values()
                                     if len(s.joints) >= needed), None)
    for clip in scene.skeleton_clips:
        current = scene.skeletons.get(clip.skeleton_id)
        if current is None or len(current.joints) != clip.joint_count:
            clip.skeleton_id = next((s.id for s in scene.skeletons.values()
                                     if len(s.joints) == clip.joint_count), None)
    scene.skeleton_clips = [c for c in scene.skeleton_clips if c.skeleton_id is not None]


def _parse_node(block_id: int, data: bytes, wide: bool, mesh: bool) -> Node:
    r = _Reader(data)
    parent = r.u32()
    matrix = _matrix(r.floats(12, wide))
    name = r.string()
    node = Node(id=block_id, name=name, parent_id=parent, matrix=matrix)
    if mesh:
        node.geometry_id = r.u32()
        node.material_ids = [r.u32() for _ in range(r.u16())]
    return node


def _parse_material(block_id: int, data: bytes) -> Material:
    r = _Reader(data)
    name = r.string()
    kind = r.u8()
    r.u8()  # shading-method count; methods follow the property list
    p = r.properties()
    mat = Material(id=block_id, name=name, kind=kind)
    if kind == 1:
        mat.color = _prop_uint(p, 1, 0xCCCCCC)
    mat.alpha = _prop_float(p, 10, 1.0)
    mat.alpha_blending = _prop_bool(p, 11, False)
    mat.alpha_threshold = _prop_float(p, 12, 0.0)
    mat.repeat = _prop_bool(p, 13, False)
    mat.both_sides = _prop_bool(p, 7, False)
    mat.ambient = _prop_float(p, 15, 1.0)
    mat.ambient_color = _prop_uint(p, 16, 0xFFFFFF)
    mat.specular = _prop_float(p, 18, 1.0)
    mat.gloss = _prop_float(p, 19, 50.0)
    mat.specular_color = _prop_uint(p, 20, 0xFFFFFF)
    for key, channel in ((2, "diffuse"), (3, "normal"), (17, "ambient"), (21, "specular")):
        tex = _prop_uint(p, key)
        if tex:
            mat.textures[channel] = tex
    return mat


def _parse_texture(block_id: int, data: bytes) -> Texture:
    r = _Reader(data)
    name = r.string()
    kind = r.u8()
    payload = r.bytes(r.u32())
    if kind == 0:
        return Texture(id=block_id, name=name,
                       url=payload.decode("utf-8", "replace").rstrip("\x00"))
    return Texture(id=block_id, name=name, data=payload)


def _clip_frames(data: bytes, pos: int, frames: int, subs: list[SubGeometry],
                 sub_count: int, wide: bool, pad: int):
    """Read ``frames`` poses starting at ``pos``; ``None`` if they do not fit.

    Standard files store ``u16 duration`` and then, per sub-geometry,
    ``u32 length`` + data. Some exporters add one byte after the duration
    (``pad``); the caller tries both layouts.
    """
    r = _Reader(data, pos)
    durations, poses_per_frame = [], []
    try:
        for _ in range(frames):
            durations.append(r.u16())
            r.take(pad)
            poses = []
            for sub_index in range(sub_count):
                size = r.u32()
                start = r.take(size)
                if sub_index >= len(subs):
                    continue
                n = subs[sub_index].vertex_count
                if size < n * 3 * (8 if wide else 4):
                    return None
                values = np.frombuffer(data, dtype="<f8" if wide else "<f4",
                                       count=n * 3, offset=start)
                poses.append(values.astype(np.float64).reshape(n, 3))
            poses_per_frame.append(poses)
    except AwdError:
        return None
    if r.pos + 4 > len(data):  # user attributes follow the frames
        return None
    return durations, poses_per_frame


def _parse_clip(block_id: int, data: bytes, geometries: dict[int, Geometry],
                pose_only: bool) -> VertexClip | None:
    r = _Reader(data)
    name = r.string()
    geometry_id = r.u32()
    geo = geometries.get(geometry_id)
    if geo is None:
        return None
    frames = 1 if pose_only else r.u16()
    sub_count = r.u16()
    stream_types = [r.u16() for _ in range(r.u16())]
    props = r.properties()
    if stream_types[:1] != [S_POSITIONS]:
        return None
    for pad in (0, 1):
        result = _clip_frames(data, r.pos, frames, geo.subs, sub_count,
                              geo.double_precision, pad)
        if result is not None:
            break
    else:
        raise AwdError(f"cannot read the frames of animation '{name}'")
    durations, poses = result
    clip = VertexClip(id=block_id, name=name, geometry_id=geometry_id,
                      looping=_prop_bool(props, 1, True))
    for duration, frame in zip(durations, poses):
        if len(frame) == len(geo.subs):
            clip.durations.append(duration)
            clip.frames.append(frame)
    return clip if clip.frames else None


def _parse_metadata(data: bytes) -> dict[str, str]:
    props = _Reader(data).properties()
    out = {}
    for key, label in ((2, "encoder"), (3, "encoder_version"),
                       (4, "generator"), (5, "generator_version")):
        value = _prop_str(props, key)
        if value:
            out[label] = value
    return out


def _adopt_orphans(scene: Scene) -> None:
    """Give every geometry no mesh node references a node of its own.

    Some exporters write geometry without an instance. Such geometry is placed
    with the largest mesh's world transform, since per-model scale usually
    lives there, and takes its name from an unused ``null~<name>`` material
    when the geometry itself is unnamed.
    """
    used = {n.geometry_id for n in scene.nodes if n.is_mesh}
    orphans = [gid for gid in scene.geometries if gid not in used]
    if not orphans:
        return
    meshes = [n for n in scene.nodes if n.is_mesh]
    main = max(meshes, key=lambda n: scene.geometries[n.geometry_id].vertex_count,
               default=None)
    reference = scene.world_matrix(main) if main else np.eye(4)
    used_materials = {m for n in scene.nodes for m in n.material_ids}
    spare = sorted(mid for mid, m in scene.materials.items()
                   if mid not in used_materials and m.name.startswith("null~"))
    for gid in sorted(orphans):
        name = scene.geometries[gid].name.removesuffix("_geom")
        materials: list[int] = []
        if name in ("", "geometry") and spare:
            mid = min(spare, key=lambda m: abs(m - gid))
            spare.remove(mid)
            name = scene.materials[mid].name[len("null~"):]
            materials = [mid]
        scene.nodes.append(Node(id=-gid, name=name or f"geometry_{gid}",
                                matrix=reference.copy(), geometry_id=gid,
                                material_ids=materials))


def parse(raw: bytes, source: str = "<memory>", *, adopt_orphans: bool = True) -> Scene:
    """Parse the bytes of an AWD file, binary (AWD2) or text (AWD1).

    Raises :class:`~awd2gltf.errors.AwdError` for anything that is not a
    readable AWD file.
    """
    if is_prefab3d_text(raw):
        from .text import parse_text
        return parse_text(raw, source)
    version, flags, compression, body = _header(raw)
    standard = version == (2, 1)
    file_wide = _Precision(standard and bool(flags & 0x2), standard and bool(flags & 0x4),
                           standard and bool(flags & 0x8))
    scene = Scene(source=source, version=version,
                  compression=COMPRESSION_NAMES.get(compression, str(compression)))
    clips: list[tuple[int, int, bytes]] = []
    poses: dict[int, list[np.ndarray | None]] = {}
    skeleton_clips: list[tuple[int, bytes]] = []
    animation_sets: dict[int, list[int]] = {}
    animators: list[tuple[int, int | None, int, list[int]]] = []
    for block_id, btype, bflags, data in _blocks(body):
        wide = _Precision(file_wide.matrix or bool(bflags & 0x1),
                          file_wide.geometry or bool(bflags & 0x2),
                          file_wide.props or bool(bflags & 0x4))
        try:
            if btype == T_GEOMETRY:
                scene.geometries[block_id] = _parse_geometry(block_id, data, wide.geometry)
            elif btype in (T_CONTAINER, T_MESH):
                scene.nodes.append(_parse_node(block_id, data, wide.matrix, btype == T_MESH))
            elif btype == T_MATERIAL:
                scene.materials[block_id] = _parse_material(block_id, data)
            elif btype == T_TEXTURE:
                scene.textures[block_id] = _parse_texture(block_id, data)
            elif btype in (T_POSE, T_CLIP):
                clips.append((block_id, btype, data))
            elif btype == T_PRIMITIVE:
                shape = _parse_primitive(block_id, data)
                if shape is None:
                    scene.skipped[btype] = scene.skipped.get(btype, 0) + 1
                else:
                    scene.geometries[block_id] = shape
            elif btype == T_SKELETON:
                scene.skeletons[block_id] = _parse_skeleton(block_id, data, wide.matrix)
            elif btype == T_SKELETON_POSE:
                poses[block_id] = _parse_skeleton_pose(data, wide.matrix)
            elif btype == T_SKELETON_CLIP:
                skeleton_clips.append((block_id, data))
            elif btype == T_ANIMATION_SET:
                animation_sets[block_id] = _parse_animation_set(data)
            elif btype == T_ANIMATOR:
                animators.append(_parse_animator(data))
            elif btype == T_METADATA:
                scene.metadata.update(_parse_metadata(data))
            elif btype != T_NAMESPACE:
                scene.skipped[btype] = scene.skipped.get(btype, 0) + 1
        except (AwdError, struct.error, ValueError, IndexError) as exc:
            raise AwdError(f"{source}: block {block_id} (type {btype}): {exc}") from exc

    for block_id, btype, data in clips:
        try:
            clip = _parse_clip(block_id, data, scene.geometries, btype == T_POSE)
        except (AwdError, struct.error, ValueError) as exc:
            raise AwdError(f"{source}: animation block {block_id}: {exc}") from exc
        if clip is not None:
            scene.clips.append(clip)

    for block_id, data in skeleton_clips:
        try:
            skeleton_clip = _parse_skeleton_clip(block_id, data, poses)
        except (AwdError, struct.error, ValueError) as exc:
            raise AwdError(f"{source}: animation block {block_id}: {exc}") from exc
        if skeleton_clip is not None:
            scene.skeleton_clips.append(skeleton_clip)

    # drop mesh nodes whose geometry is missing; keep them as plain transforms
    for node in scene.nodes:
        if node.is_mesh and node.geometry_id not in scene.geometries:
            node.geometry_id = None
    _link_skeletons(scene, animation_sets, animators)
    if adopt_orphans:
        _adopt_orphans(scene)
    return scene


def read(path: str | os.PathLike, **kwargs) -> Scene:
    """Read and parse an AWD file from disk."""
    path = os.fspath(path)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        raise AwdError(f"cannot read {path}: {exc.strerror or exc}") from exc
    try:
        return parse(raw, source=path, **kwargs)
    except AwdError as exc:
        if str(exc).startswith(path):
            raise
        raise AwdError(f"{path}: {exc}") from exc
