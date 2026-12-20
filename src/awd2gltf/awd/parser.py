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
23 MeshInstance, 31 SkyBox, 41 Light, 42 Camera, 43 TextureProjector,
51 LightPicker, 81 Material, 82 BitmapTexture, 83 CubeTexture, 91 effect
method, 92 shadow method, 101/102/103 skeleton, pose and skeleton animation,
111/112 vertex pose/animation clips, 113 AnimationSet, 121 UV animation,
122 Animator, 253 Command and 255 Metadata. Anything else, and any block of
the scene's extras (lights, cameras, sky boxes, methods, UV animations) that
cannot be read, is passed over and counted in :attr:`Scene.skipped`.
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
    BLEND_MODES,
    CUBE_FACES,
    Camera,
    CubeTexture,
    Geometry,
    Joint,
    Light,
    LightPicker,
    Material,
    Method,
    Node,
    Scene,
    Skeleton,
    SkeletonClip,
    SkyBox,
    SubGeometry,
    Texture,
    TextureProjector,
    UVClip,
    VertexClip,
)

MAGIC = b"AWD"
HEADER_SIZE = 12
BLOCK_HEADER_SIZE = 11
#: the most a file's compressed data may unpack to: far above any real model,
#: and a stop for a small file that would otherwise fill the memory
MAX_UNPACKED = 1 << 30


def _unpack(data: bytes, packer: str) -> bytes:
    """Inflate zlib or LZMA data, refusing more than :data:`MAX_UNPACKED` bytes."""
    try:
        if packer == "zlib":
            stream = zlib.decompressobj()
        else:
            stream = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE)
        out = stream.decompress(data, MAX_UNPACKED + 1)
    except (zlib.error, lzma.LZMAError, EOFError) as exc:
        raise AwdError(f"corrupt {packer} data: {exc}") from exc
    except MemoryError:
        raise AwdError(f"the {packer} data asks for more memory than there is") from None
    if len(out) > MAX_UNPACKED:
        raise AwdError(f"the {packer} data unpacks to more than "
                       f"{MAX_UNPACKED >> 20} MiB: not a model")
    if not stream.eof:
        raise AwdError(f"corrupt {packer} data: it ends early")
    return out

COMPRESSION_NAMES = {0: "none", 1: "zlib", 2: "lzma"}

# block types
T_GEOMETRY = 1
T_PRIMITIVE = 11
T_CONTAINER = 22
T_MESH = 23
T_SKYBOX = 31
T_LIGHT = 41
T_CAMERA = 42
T_PROJECTOR = 43
T_LIGHT_PICKER = 51
T_MATERIAL = 81
T_TEXTURE = 82
T_CUBE_TEXTURE = 83
T_METHOD = 91
T_SHADOW_METHOD = 92
T_SKELETON = 101
T_SKELETON_POSE = 102
T_SKELETON_CLIP = 103
T_POSE = 111
T_CLIP = 112
T_ANIMATION_SET = 113
T_UV_CLIP = 121
T_ANIMATOR = 122
T_COMMAND = 253
T_NAMESPACE = 254
T_METADATA = 255

# geometry stream types
S_POSITIONS, S_INDICES, S_UVS, S_NORMALS = 1, 2, 3, 4
S_JOINT_INDICES, S_JOINT_WEIGHTS = 6, 7

#: animator types
ANIMATOR_SKELETON, ANIMATOR_VERTEX = 1, 2

#: camera lens types
LENS_PERSPECTIVE, LENS_ORTHOGRAPHIC, LENS_OFF_CENTRE = 5001, 5002, 5003

#: method types that stand for a shared block, and those this library uses
METHOD_SHARED, METHOD_SHARED_SHADOW = 999, 998
METHOD_LIGHT_MAP_DIFFUSE, METHOD_LIGHT_MAP = 54, 404
METHOD_COLOR_TRANSFORM, METHOD_ALPHA_MASK = 402, 407
BLEND_MULTIPLY = 10

#: blocks a scene can do without: one that cannot be read is passed over
OPTIONAL = frozenset({T_SKYBOX, T_LIGHT, T_CAMERA, T_PROJECTOR, T_LIGHT_PICKER,
                      T_CUBE_TEXTURE, T_METHOD, T_SHADOW_METHOD, T_UV_CLIP, T_COMMAND})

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
    if compression == 0:
        body = payload[:body_len] if body_len <= len(payload) else payload
    elif compression in (1, 2):
        body = _unpack(payload, "zlib" if compression == 1 else "lzma")
    else:
        raise AwdError(f"unknown compression type {compression}")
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
                data = _unpack(data, "lzma" if flags & 0x10 else "zlib")
            except AwdError as exc:
                raise AwdError(f"block {block_id}: {exc}") from exc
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
    known = -1
    for pad in (0, 1):
        r.pos = start
        try:
            read = []
            for _ in range(count):
                read.append((r.u32(), r.u16()))
                r.take(pad)
        except AwdError:
            continue
        # the layout that names the most poses the file has: a clip with one
        # pose missing still fits its own layout far better than the other
        found = sum(pose in poses for pose, _ in read)
        if found > known:
            frames, known = read, found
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


def _method_values(props: dict[int, bytes]) -> dict[int, float | int | bool]:
    """The properties of a method: block ids, numbers, counts, colours, switches."""
    values: dict[int, float | int | bool] = {}
    for key in props:
        if 100 < key < 200:
            values[key] = _prop_float(props, key, 0.0)
        elif 700 < key < 800:
            values[key] = _prop_bool(props, key, False)
        elif key < 700 and (number := _prop_uint(props, key)) is not None:
            values[key] = number
    return values


def _parse_methods(r: _Reader, count: int) -> list[Method]:
    """``u16 type, properties, attributes`` for each method of a material."""
    methods = []
    for _ in range(count):
        kind = r.u16()
        methods.append(Method(kind=kind, values=_method_values(r.properties())))
        r.skip_properties()
    return methods


def _parse_shared_method(data: bytes, shadow: bool) -> Method:
    """``name, [u32 light,] u16 type, properties``: an effect or shadow method block."""
    r = _Reader(data)
    name = r.string()
    light = r.u32() if shadow else None
    kind = r.u16()
    return Method(kind=kind, name=name, values=_method_values(r.properties()), light_id=light)


def _parse_material(block_id: int, data: bytes) -> Material:
    r = _Reader(data)
    name = r.string()
    kind = r.u8()
    method_count = r.u8()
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
    blend = _prop_uint(p, 9, 0)
    mat.blend_mode = BLEND_MODES[blend] if blend < len(BLEND_MODES) else "normal"
    mat.light_picker_id = _prop_uint(p, 22) or None
    try:
        mat.methods = _parse_methods(r, method_count)
    except AwdError:  # the material itself is whole without its methods
        mat.methods = []
    return mat


def _apply_methods(scene: Scene) -> None:
    """Use what a PBR material can show of each material's methods: a light
    map, an alpha mask and a colour transform. Shared methods are resolved."""
    for mat in scene.materials.values():
        resolved = []
        for method in mat.methods:
            if method.kind in (METHOD_SHARED, METHOD_SHARED_SHADOW):
                method = scene.methods.get(int(method.values.get(1, 0)), method)
            resolved.append(method)
            texture = int(method.values.get(1, 0))
            if method.kind in (METHOD_LIGHT_MAP, METHOD_LIGHT_MAP_DIFFUSE):
                if (texture in scene.textures
                        and method.values.get(401, BLEND_MULTIPLY) == BLEND_MULTIPLY):
                    mat.textures.setdefault("ambient", texture)
            elif method.kind == METHOD_ALPHA_MASK:
                if texture in scene.textures:
                    mat.textures.setdefault("alpha", texture)
            elif method.kind == METHOD_COLOR_TRANSFORM:
                tint = tuple(float(method.values.get(key, 1.0)) for key in (102, 103, 104, 101))
                if all(np.isfinite(tint)):
                    mat.tint = tint
        mat.methods = resolved


def _parse_texture(block_id: int, data: bytes) -> Texture:
    r = _Reader(data)
    name = r.string()
    kind = r.u8()
    payload = r.bytes(r.u32())
    if kind == 0:
        return Texture(id=block_id, name=name,
                       url=payload.decode("utf-8", "replace").rstrip("\x00"))
    return Texture(id=block_id, name=name, data=payload)


def _parse_cube_texture(block_id: int, data: bytes) -> CubeTexture:
    """``u8 kind, name`` and six times ``u32 length`` + a URL or an image."""
    r = _Reader(data)
    kind = r.u8()
    cube = CubeTexture(id=block_id, name=r.string())
    for face in CUBE_FACES:
        payload = r.bytes(r.u32())
        label = f"{cube.name}_{face}" if cube.name else face
        if kind == 0:
            cube.faces.append(Texture(id=block_id, name=label,
                                      url=payload.decode("utf-8", "replace").rstrip("\x00")))
        else:
            cube.faces.append(Texture(id=block_id, name=label, data=payload))
    return cube


def _parse_sky_box(block_id: int, data: bytes) -> SkyBox:
    r = _Reader(data)
    name = r.string()
    return SkyBox(id=block_id, name=name, cube_texture_id=r.u32())


def _aim(direction: tuple[float, float, float], position: np.ndarray) -> np.ndarray:
    """A transform at ``position`` whose +Z axis points along ``direction``."""
    forward = np.asarray(direction, dtype=np.float64)
    length = np.linalg.norm(forward)
    if not np.isfinite(length) or length < 1e-12:
        forward, length = np.array([0.0, -1.0, 1.0]), np.sqrt(2.0)
    forward = forward / length
    up = np.array([0.0, 1.0, 0.0]) if abs(forward[1]) < 0.999 else np.array([0.0, 0.0, -1.0])
    right = np.cross(up, forward)
    right /= np.linalg.norm(right)
    m = np.eye(4, dtype=np.float64)
    m[:3, 0], m[:3, 1], m[:3, 2] = right, np.cross(forward, right), forward
    m[:3, 3] = position
    return m


def _parse_light(block_id: int, data: bytes, wide: bool) -> Light | None:
    """``u32 parent, matrix, name, u8 kind, properties``."""
    r = _Reader(data)
    parent = r.u32()
    matrix = _matrix(r.floats(12, wide))
    name = r.string()
    kind = r.u8()
    if kind not in (1, 2):
        return None
    p = r.properties()
    light = Light(id=block_id, name=name, parent_id=parent, matrix=matrix,
                  kind="point" if kind == 1 else "directional",
                  radius=_prop_float(p, 1, 90000.0), fall_off=_prop_float(p, 2, 100000.0),
                  color=_prop_uint(p, 3, 0xFFFFFF) & 0xFFFFFF,
                  specular=_prop_float(p, 4, 1.0), diffuse=_prop_float(p, 5, 1.0),
                  ambient_color=_prop_uint(p, 7, 0xFFFFFF) & 0xFFFFFF,
                  ambient=_prop_float(p, 8, 0.0),
                  casts_shadows=bool(_prop_uint(p, 9, 0)))
    if light.kind == "directional":
        # Away3D aims a directional light by its direction, not by its matrix
        light.direction = (_prop_float(p, 21, 0.0), _prop_float(p, 22, -1.0),
                           _prop_float(p, 23, 1.0))
        light.matrix = _aim(light.direction, matrix[:3, 3])
    return light


def _parse_camera(block_id: int, data: bytes, wide: bool) -> Camera | None:
    """``u32 parent, matrix, name, u8 active, u16 lenses, u16 lens type``, then
    the properties of the lens and those of the camera."""
    r = _Reader(data)
    parent = r.u32()
    matrix = _matrix(r.floats(12, wide))
    name = r.string()
    active = bool(r.u8())
    r.u16()
    lens = r.u16()
    p = r.properties()
    camera = Camera(id=block_id, name=name, parent_id=parent, matrix=matrix, active=active)
    if lens == LENS_PERSPECTIVE:
        camera.fov = _prop_float(p, 101, 60.0)
    elif lens == LENS_ORTHOGRAPHIC:
        camera.projection = "orthographic"
        camera.height = _prop_float(p, 101, 500.0)
    elif lens == LENS_OFF_CENTRE:
        camera.projection = "orthographic"
        camera.bounds = (_prop_float(p, 101, -400.0), _prop_float(p, 102, 400.0),
                         _prop_float(p, 103, -300.0), _prop_float(p, 104, 300.0))
        camera.height = camera.bounds[3] - camera.bounds[2]
    else:
        return None
    p = r.properties()
    camera.near = _prop_float(p, 101, 20.0)
    camera.far = _prop_float(p, 102, 3000.0)
    return camera


def _parse_projector(block_id: int, data: bytes, wide: bool) -> TextureProjector:
    """``u32 parent, matrix, name, u32 texture, f32 aspect ratio, f32 field of view``."""
    r = _Reader(data)
    parent = r.u32()
    matrix = _matrix(r.floats(12, wide))
    name = r.string()
    texture = r.u32()
    aspect, fov = r.floats(2, False)
    return TextureProjector(id=block_id, name=name, parent_id=parent, matrix=matrix,
                            texture_id=texture, aspect_ratio=aspect, fov=fov)


def _parse_light_picker(block_id: int, data: bytes) -> LightPicker:
    r = _Reader(data)
    name = r.string()
    return LightPicker(id=block_id, name=name, light_ids=[r.u32() for _ in range(r.u16())])


def _parse_uv_clip(block_id: int, data: bytes) -> UVClip | None:
    """``name, u16 frames, properties`` and then, for each frame, six float32
    (a 2D matrix: a, b, c, d, tx, ty) and ``u16 duration``."""
    r = _Reader(data)
    clip = UVClip(id=block_id, name=r.string())
    count = r.u16()
    r.skip_properties()
    for _ in range(count):
        frame = r.floats(6, False)
        duration = r.u16()
        if all(np.isfinite(frame)):
            clip.frames.append(tuple(frame))
            clip.durations.append(duration)
    return clip if clip.frames else None


def _parse_command(data: bytes, wide: bool) -> tuple[int, int, np.ndarray] | None:
    """``u8 flag, u32 parent, matrix, name, u16 commands, u16 type, properties``.

    Command 1 puts an object (a light or a projector) under a parent, at a
    place. Returns the object, the parent and the matrix.
    """
    r = _Reader(data)
    r.u8()
    parent = r.u32()
    matrix = _matrix(r.floats(12, wide))
    r.string()
    r.u16()
    kind = r.u16()
    target = _prop_uint(r.properties(), 1, 0)
    return (target, parent, matrix) if kind == 1 and target else None


def _run_commands(scene: Scene, commands: list[tuple[int, int, np.ndarray]]) -> None:
    placed = {obj.id: obj for obj in (*scene.lights, *scene.projectors)}
    for target, parent, matrix in commands:
        obj = placed.get(target)
        if obj is None:
            continue
        obj.parent_id = parent
        if isinstance(obj, Light) and obj.kind == "directional":
            obj.matrix = _aim(obj.direction, matrix[:3, 3])
        else:
            obj.matrix = matrix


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


def _tidy_graph(scene: Scene) -> None:
    """Make the scene graph a forest: one object for each id, and no loops.

    A damaged file can name one block id twice or make an object its own
    ancestor. Left alone, the first loses its place in the scene and the second
    hides a whole branch, so the repeated id is renumbered and the loop is cut.
    """
    objects = scene.objects
    seen: set[int] = set()
    fresh = -(1 << 40)
    repeated = 0
    for obj in objects:
        if obj.id in seen:
            obj.id, fresh, repeated = fresh, fresh - 1, repeated + 1
        seen.add(obj.id)
    if repeated:
        scene.warnings.append(f"{repeated} object{'s share' if repeated > 1 else ' shares'} "
                              "a block id with an earlier one")
    by_id = {obj.id: obj for obj in objects}
    for obj in objects:
        walked = {obj.id}
        current = by_id.get(obj.parent_id)
        while current is not None and current.id not in walked:
            walked.add(current.id)
            current = by_id.get(current.parent_id)
        if current is obj and obj.parent_id != obj.id:
            scene.warnings.append(f"'{obj.name}' is its own ancestor: placed at the top")
            obj.parent_id = obj.id      # an object that names itself is a root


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
        # an id no block can have, and never 0, which means "no parent"
        scene.nodes.append(Node(id=-(gid + 1), name=name or f"geometry_{gid}",
                                matrix=reference.copy(), geometry_id=gid,
                                material_ids=materials))


def _parse_extra(scene: Scene, block_id: int, btype: int, data: bytes, wide: _Precision,
                 commands: list[tuple[int, int, np.ndarray]]) -> bool:
    """Read one block of :data:`OPTIONAL`; ``False`` when it holds nothing usable."""
    if btype == T_LIGHT:
        light = _parse_light(block_id, data, wide.matrix)
        if light is None:
            return False
        scene.lights.append(light)
    elif btype == T_CAMERA:
        camera = _parse_camera(block_id, data, wide.matrix)
        if camera is None:
            return False
        scene.cameras.append(camera)
    elif btype == T_PROJECTOR:
        scene.projectors.append(_parse_projector(block_id, data, wide.matrix))
    elif btype == T_LIGHT_PICKER:
        scene.light_pickers[block_id] = _parse_light_picker(block_id, data)
    elif btype == T_CUBE_TEXTURE:
        scene.cube_textures[block_id] = _parse_cube_texture(block_id, data)
    elif btype == T_SKYBOX:
        scene.sky_boxes.append(_parse_sky_box(block_id, data))
    elif btype in (T_METHOD, T_SHADOW_METHOD):
        scene.methods[block_id] = _parse_shared_method(data, btype == T_SHADOW_METHOD)
    elif btype == T_UV_CLIP:
        clip = _parse_uv_clip(block_id, data)
        if clip is None:
            return False
        scene.uv_clips.append(clip)
    elif btype == T_COMMAND:
        command = _parse_command(data, wide.matrix)
        if command is None:
            return False
        commands.append(command)
    return True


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
    commands: list[tuple[int, int, np.ndarray]] = []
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
            elif btype in OPTIONAL:
                if not _parse_extra(scene, block_id, btype, data, wide, commands):
                    scene.skipped[btype] = scene.skipped.get(btype, 0) + 1
            elif btype != T_NAMESPACE:
                scene.skipped[btype] = scene.skipped.get(btype, 0) + 1
        except (AwdError, struct.error, ValueError, IndexError) as exc:
            if btype in OPTIONAL:  # the rest of the scene is still worth having
                scene.skipped[btype] = scene.skipped.get(btype, 0) + 1
                continue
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
    _run_commands(scene, commands)
    _apply_methods(scene)
    uv_clips = {clip.id: clip for clip in scene.uv_clips}
    for _kind, _skeleton, animation_set, meshes in animators:
        for clip_id in animation_sets.get(animation_set, ()):
            if clip_id in uv_clips:
                # each mesh once, in the order the file names them
                uv_clips[clip_id].mesh_ids = list(dict.fromkeys(
                    [*uv_clips[clip_id].mesh_ids, *meshes]))
    _tidy_graph(scene)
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
