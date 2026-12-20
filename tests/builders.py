"""Build synthetic AWD, ATF and particle-effect files for the tests.

The suite never needs real game or project assets: every file it reads is
generated here from a few lines of Python.
"""
from __future__ import annotations

import json
import lzma
import struct
import zlib

import numpy as np

# --- AWD --------------------------------------------------------------------

#: shape numbers of the primitive block
PLANE, CUBE, SPHERE, CYLINDER, CONE, CAPSULE, TORUS = range(1, 8)


def string(text: str) -> bytes:
    data = text.encode("utf-8")
    return struct.pack("<H", len(data)) + data


def properties(props: dict[int, bytes] | None = None) -> bytes:
    body = b"".join(struct.pack("<HI", key, len(value)) + value
                    for key, value in (props or {}).items())
    return struct.pack("<I", len(body)) + body


def stream(stype: int, ftype: int, payload: bytes) -> bytes:
    return struct.pack("<BBI", stype, ftype, len(payload)) + payload


def matrix(translation=(0.0, 0.0, 0.0), scale: float = 1.0) -> list[float]:
    """A 4x3 Away3D matrix (column by column, translation last)."""
    return [scale, 0, 0, 0, scale, 0, 0, 0, scale, *translation]


class AwdBuilder:
    """Collects blocks and writes an AWD2 file.

    Every ``add_*`` method returns the new block's id, so blocks can refer to
    each other the way real files do.
    """

    def __init__(self) -> None:
        self.blocks: list[bytes] = []

    def block(self, btype: int, data: bytes, flags: int = 0) -> int:
        block_id = len(self.blocks) + 1
        self.blocks.append(struct.pack("<IBBBI", block_id, 0, btype, flags, len(data)) + data)
        return block_id

    def geometry(self, name: str, positions, indices, uvs=None, normals=None,
                 props: dict[int, bytes] | None = None, wide: bool = False,
                 extra_subs: int = 0, joints=None, weights=None,
                 number_type: int | None = None, index_type: int = 5) -> int:
        """``number_type`` and ``index_type`` are the element types written in
        the stream headers; the data itself does not change with them."""
        fmt, ftype = ("d", 8) if wide else ("f", 7)
        ftype = number_type or ftype
        positions = list(np.asarray(positions, dtype=float).ravel())
        streams = stream(1, ftype, struct.pack(f"<{len(positions)}{fmt}", *positions))
        streams += stream(2, index_type, struct.pack(f"<{len(indices)}H", *indices))
        if joints is not None:  # real files call these floats, and write 16-bit numbers
            joints = [int(j) for j in np.asarray(joints).ravel()]
            streams += stream(6, 7, struct.pack(f"<{len(joints)}H", *joints))
        if weights is not None:
            weights = list(np.asarray(weights, dtype=float).ravel())
            streams += stream(7, 7, struct.pack(f"<{len(weights)}f", *weights))
        if uvs is not None:
            uvs = list(np.asarray(uvs, dtype=float).ravel())
            streams += stream(3, 7, struct.pack(f"<{len(uvs)}f", *uvs))
        if normals is not None:
            normals = list(np.asarray(normals, dtype=float).ravel())
            streams += stream(4, 7, struct.pack(f"<{len(normals)}f", *normals))
        sub = properties() + streams
        subs = (struct.pack("<I", len(sub)) + sub) * (1 + extra_subs)
        data = string(name) + struct.pack("<H", 1 + extra_subs) + properties(props) + subs
        return self.block(1, data, flags=0x2 if wide else 0)

    def container(self, name: str, parent: int = 0, transform=None) -> int:
        data = struct.pack("<I", parent) + struct.pack("<12f", *(transform or matrix()))
        return self.block(22, data + string(name))

    def mesh(self, name: str, geometry: int, materials=(), parent: int = 0,
             transform=None) -> int:
        data = struct.pack("<I", parent) + struct.pack("<12f", *(transform or matrix()))
        data += string(name) + struct.pack("<IH", geometry, len(materials))
        data += b"".join(struct.pack("<I", m) for m in materials)
        return self.block(23, data + properties() + properties())

    def material(self, name: str, color: int | None = None, diffuse: int | None = None,
                 props: dict[int, bytes] | None = None, methods=()) -> int:
        """``methods`` is a list of (type, properties) pairs."""
        props = dict(props or {})
        if diffuse is not None:
            props[2] = struct.pack("<I", diffuse)
        if color is not None:
            props[1] = struct.pack("<I", color)
        kind = 2 if diffuse is not None else 1
        data = string(name) + bytes([kind, len(methods)]) + properties(props)
        for method, values in methods:
            data += struct.pack("<H", method) + properties(values) + properties()
        return self.block(81, data + properties())

    def light(self, name: str, kind: int = 1, parent: int = 0, transform=None,
              props: dict[int, bytes] | None = None, wide: bool = False) -> int:
        """A point light (``kind`` 1) or a directional light (2)."""
        data = struct.pack("<I", parent)
        data += struct.pack("<12d" if wide else "<12f", *(transform or matrix()))
        data += string(name) + bytes([kind]) + properties(props) + properties()
        return self.block(41, data, flags=0x1 if wide else 0)

    def camera(self, name: str, lens: int = 5001, parent: int = 0, transform=None,
               lens_props: dict[int, bytes] | None = None,
               props: dict[int, bytes] | None = None, active: bool = False) -> int:
        """A camera; ``lens`` is 5001 perspective, 5002 orthographic, 5003 off-centre."""
        data = struct.pack("<I", parent) + struct.pack("<12f", *(transform or matrix()))
        data += string(name) + bytes([active]) + struct.pack("<HH", 1, lens)
        return self.block(42, data + properties(lens_props) + properties(props) + properties())

    def projector(self, name: str, texture: int, parent: int = 0, transform=None,
                  aspect: float = 1.0, fov: float = 45.0) -> int:
        data = struct.pack("<I", parent) + struct.pack("<12f", *(transform or matrix()))
        data += string(name) + struct.pack("<Iff", texture, aspect, fov)
        return self.block(43, data + properties() + properties())

    def light_picker(self, name: str, lights) -> int:
        data = string(name) + struct.pack("<H", len(lights))
        return self.block(51, data + struct.pack(f"<{len(lights)}I", *lights) + properties())

    def cube_texture(self, name: str, urls=None, images=None) -> int:
        """Six faces (+X, -X, +Y, -Y, +Z, -Z): file names, or image bytes."""
        faces = [u.encode() for u in urls] if urls is not None else list(images)
        data = bytes([0 if urls is not None else 1]) + string(name)
        data += b"".join(struct.pack("<I", len(face)) + face for face in faces)
        return self.block(83, data + properties() + properties())

    def sky_box(self, name: str, cube_texture: int) -> int:
        data = string(name) + struct.pack("<I", cube_texture)
        return self.block(31, data + properties() + properties())

    def method(self, name: str, kind: int, props: dict[int, bytes] | None = None) -> int:
        """An effect method that materials share (through their method 999)."""
        data = string(name) + struct.pack("<H", kind) + properties(props)
        return self.block(91, data + properties() + properties())

    def shadow_method(self, name: str, light: int, kind: int = 1101,
                      props: dict[int, bytes] | None = None) -> int:
        data = string(name) + struct.pack("<IH", light, kind) + properties(props)
        return self.block(92, data + properties() + properties())

    def uv_clip(self, name: str, frames, durations=None) -> int:
        """A UV animation: ``frames`` is a list of (a, b, c, d, tx, ty)."""
        durations = durations or [100] * len(frames)
        data = string(name) + struct.pack("<H", len(frames)) + properties()
        for frame, duration in zip(frames, durations):
            data += struct.pack("<6fH", *frame, duration)
        return self.block(121, data + properties())

    def command(self, name: str, target: int, parent: int = 0, transform=None,
                kind: int = 1) -> int:
        """Command 1 puts ``target`` (a light) under ``parent`` at ``transform``."""
        data = b"\0" + struct.pack("<I", parent)
        data += struct.pack("<12f", *(transform or matrix())) + string(name)
        data += struct.pack("<HH", 1, kind) + properties({1: struct.pack("<I", target)})
        return self.block(253, data + properties() + properties())

    def texture(self, name: str, url: str | None = None, data: bytes | None = None) -> int:
        payload = url.encode() if url is not None else data or b""
        body = string(name) + bytes([0 if url is not None else 1])
        return self.block(82, body + struct.pack("<I", len(payload)) + payload)

    def clip(self, name: str, geometry: int, frames, durations=None, looping=True,
             pad: int = 0) -> int:
        """A vertex animation: ``frames`` is a list of (n, 3) position arrays."""
        durations = durations or [100] * len(frames)
        data = string(name) + struct.pack("<IHH", geometry, len(frames), 1)
        data += struct.pack("<HH", 1, 1)  # one stream type: positions
        data += properties({1: bytes([1 if looping else 0])})
        for duration, frame in zip(durations, frames):
            values = list(np.asarray(frame, dtype=float).ravel())
            data += struct.pack("<H", duration) + bytes(pad)
            data += struct.pack("<I", len(values) * 4) + struct.pack(f"<{len(values)}f", *values)
        return self.block(112, data + properties())

    def primitive(self, name: str, kind: int, numbers: dict[int, float] | None = None,
                  counts: dict[int, int] | None = None,
                  flags: dict[int, bool] | None = None) -> int:
        """A built-in shape: sizes (101-103), segment counts (301-303), flags (701-703)."""
        props = {key: struct.pack("<f", value) for key, value in (numbers or {}).items()}
        props.update({key: struct.pack("<H", value) for key, value in (counts or {}).items()})
        props.update({key: bytes([value]) for key, value in (flags or {}).items()})
        return self.block(11, string(name) + bytes([kind]) + properties(props) + properties())

    def skeleton(self, name: str, joints) -> int:
        """``joints`` is a list of (name, parent index or -1, inverse bind matrix)."""
        data = string(name) + struct.pack("<H", len(joints)) + properties()
        for index, (joint, parent, inverse_bind) in enumerate(joints):
            data += struct.pack("<HH", index + 1, parent + 1) + string(joint)
            data += struct.pack("<12f", *inverse_bind) + properties() + properties()
        return self.block(101, data + properties())

    def skeleton_pose(self, name: str, matrices) -> int:
        """One matrix for each joint, relative to its parent; None leaves a joint out."""
        data = string(name) + struct.pack("<H", len(matrices)) + properties()
        for values in matrices:
            data += b"\0" if values is None else b"\1" + struct.pack("<12f", *values)
        return self.block(102, data + properties())

    def skeleton_clip(self, name: str, poses, durations=None, looping: bool = True,
                      stitch: bool = False, pad: int = 0) -> int:
        durations = durations or [100] * len(poses)
        props = {1: bytes([looping]), 2: bytes([stitch])}
        data = string(name) + struct.pack("<H", len(poses)) + properties(props)
        for pose, duration in zip(poses, durations):
            data += struct.pack("<IH", pose, duration) + bytes(pad)
        return self.block(103, data + properties())

    def animation_set(self, name: str, clips) -> int:
        data = string(name) + struct.pack("<H", len(clips)) + properties()
        return self.block(113, data + struct.pack(f"<{len(clips)}I", *clips) + properties())

    def animator(self, name: str, animation_set: int, meshes, skeleton: int | None = None,
                 kind: int = 1) -> int:
        props = {} if skeleton is None else {1: struct.pack("<I", skeleton)}
        data = string(name) + struct.pack("<H", kind) + properties(props)
        data += struct.pack("<IH", animation_set, len(meshes))
        data += struct.pack(f"<{len(meshes)}I", *meshes)
        # the state it starts in, whether it starts by itself, attributes twice
        return self.block(122, data + struct.pack("<HB", 0, 1) + properties() + properties())

    def metadata(self, encoder: str, generator: str | None = None) -> int:
        props = {2: encoder.encode()}
        if generator:
            props[4] = generator.encode()
        return self.block(255, properties(props))

    def unknown(self, btype: int = 41) -> int:
        return self.block(btype, b"\0" * 8)

    def build(self, compression: int = 1, version: tuple[int, int] = (2, 1),
              flags: int = 0) -> bytes:
        body = b"".join(self.blocks)
        if compression == 1:
            payload = zlib.compress(body)
        elif compression == 2:
            payload = lzma.compress(body, format=lzma.FORMAT_ALONE)
        else:
            payload = body
        header = b"AWD" + bytes(version) + struct.pack("<HBI", flags, compression, len(body))
        return header + payload


#: a unit quad in the XY plane (two triangles), with UVs
QUAD_POSITIONS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
QUAD_INDICES = [0, 1, 2, 0, 2, 3]
QUAD_UVS = [(0, 1), (1, 1), (1, 0), (0, 0)]


def quad_file(name: str = "quad", animated: bool = False, compression: int = 1) -> bytes:
    """A small but complete model: one textured quad, optionally animated."""
    awd = AwdBuilder()
    awd.metadata("tests", "builders.py")
    geo = awd.geometry(f"{name}_geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    mat = awd.material(f"{name}_mat", color=0xFF8000)
    awd.mesh(name, geo, [mat], transform=matrix((0, 0, 5)))
    if animated:
        moved = np.asarray(QUAD_POSITIONS, dtype=float) + (0, 0, 1)
        awd.clip("idle", geo, [QUAD_POSITIONS, moved, QUAD_POSITIONS])
    return awd.build(compression=compression)


# --- particle effects ---------------------------------------------------------


def arm_file(animator: bool = True, pad: int = 0, looping: bool = False,
             stitch: bool = False) -> bytes:
    """The quad as a two-jointed arm: ``shoulder`` holds the left edge and
    ``elbow``, three units behind it, the right one. ``wave`` lifts the elbow."""
    awd = AwdBuilder()
    geo = awd.geometry("arm_geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS,
                       joints=[0, 1, 1, 0], weights=[1, 1, 1, 1])
    mesh = awd.mesh("arm", geo, transform=matrix((0, 0, 5)))
    skeleton = awd.skeleton("rig", [("shoulder", -1, matrix()),
                                    ("elbow", 0, matrix((-1, 0, -3)))])
    rest = awd.skeleton_pose("rest", [matrix(), matrix((1, 0, 3))])
    up = awd.skeleton_pose("up", [matrix(), matrix((1, 2, 3))])
    clip = awd.skeleton_clip("wave", [rest, up, rest], durations=[100, 200, 100],
                             looping=looping, stitch=stitch, pad=pad)
    if animator:
        clips = awd.animation_set("moves", [clip])
        awd.animator("arm_animator", clips, [mesh], skeleton=skeleton)
    return awd.build()


def pack_number(value: float) -> str:
    """A number the way AWD1 text files write it: leading zeros as they are,
    the digits after them in hexadecimal (``23.075`` is ``17.04b``)."""
    sign = "-" if value < 0 else ""
    whole, _, fraction = f"{abs(value):.4f}".rstrip("0").rstrip(".").partition(".")

    def pack(digits: str) -> str:
        rest = digits.lstrip("0")
        return digits[:len(digits) - len(rest)] + (f"{int(rest):x}" if rest else "")

    return sign + ".".join(pack(part) for part in (whole, fraction) if part)


def text_file(objects=None, containers=(), tail: str = "", images=None) -> bytes:
    """An AWD1 text file. ``objects`` is a list of dicts with ``name`` and,
    optionally, ``positions``, ``uvs``, ``faces`` (six numbers a face),
    ``translation``, ``container``, ``both_sides``, ``image`` (the file then
    names texture images) and ``materials`` (an image of ``images`` for each
    face, which makes the file a level)."""
    if objects is None:
        objects = [{"name": "quad", "positions": QUAD_POSITIONS, "uvs": QUAD_UVS,
                    "faces": [(1, 0, 2, 1, 0, 2), (2, 0, 3, 2, 0, 3)]}]
    with_images = any("image" in item for item in objects)
    kind = "bsp" if images else "scene" if containers else "mesh"
    lines = ["//Generated by Prefab3D 2.143, Thu Mar 28 2024. www.closier.nl/prefab",
             "#v:1.2", f"#f:{2 if with_images else 1}", f"#t:{kind}"]
    if images:
        lines += ["#m", *images]
    lines.append("#o")

    def matrix_line(index, translation):
        x, y, z = translation
        return f"{index},1,0,0,{x},0,1,0,{y},0,0,1,{z}"

    for index, item in enumerate(objects):
        lines.append(matrix_line(index, item.get("translation", (0, 0, 0))))
        both_sides = "true" if item.get("both_sides") else "false"
        lines.append(f"{item['name']},0,0,0,{item.get('container', -1)},"
                     f"{both_sides},false,false,false,0,0,0"
                     + (f",{item.get('image', '')}" if with_images else ""))
    lines.append("#d")
    for item in objects:
        if "positions" not in item:
            continue
        lines.append("v:" + ",".join("/".join(pack_number(v) for v in point)
                                     for point in item["positions"]))
        lines.append("u:" + ",".join("/".join(pack_number(v) for v in uv)
                                     for uv in item.get("uvs", ())))
        lines.append("f:" + ",".join(f"{n:x}" for face in item["faces"] for n in face))
        if "materials" in item:
            lines.append("m:" + ",".join(str(n) for n in item["materials"]))
    lines.append("#c")
    for index, (name, translation) in enumerate(containers):
        lines.append(matrix_line(index, translation) + f",{name}")
    lines.append("#end of file")
    return ("\n".join(lines) + "\n" + tail).encode()


def effect_json(texture: str = "spark.png", count: int = 3, lifetime: float = 0.8,
                duration: float = 1.0, velocity: tuple[float, float, float] | None = None) -> str:
    """A minimal ``.awp`` particle effect: one layer of ``count`` additive quads.

    They stay where they are, so every frame is the same, unless ``velocity`` moves them.
    """
    moving = [] if velocity is None else [{
        "id": "ParticleVelocityNodeSubParser",
        "data": {"velocity": {"id": "ThreeDConstValueSubParser",
                              "data": dict(zip("xyz", velocity))}}}]
    layer = {
        "data": {
            "name": "sparks",
            "material": {"id": "TextureMaterialSubParser",
                         "data": {"url": texture, "blendMode": "add"}},
            "geometry": {"data": {"assembler": {
                "id": "SingleGeometrySubParser",
                "data": {"shape": {"id": "PlaneShapeSubParser",
                                   "data": {"width": 50, "height": 40}},
                         "num": count}}}},
            "nodes": [{"id": "ParticleTimeNodeSubParser",
                       "data": {"duration": {"id": "OneDConstValueSubParser",
                                             "data": {"value": lifetime}}}}, *moving],
        },
        "property": {"id": "InstancePropertySubParser",
                     "data": {"playSpeed": {"id": "OneDConstValueSubParser",
                                            "data": {"value": 1}}}},
    }
    return json.dumps({
        "particleEvents": [{"name": "end", "occurTime": str(duration)}],
        "animationDatas": [layer],
    })


def one(value: float) -> dict:
    """A number of an effect file that is always ``value``."""
    return {"id": "OneDConstValueSubParser", "data": {"value": value}}


def three(x: float, y: float, z: float) -> dict:
    """A point or a direction of an effect file that is always the same."""
    return {"id": "ThreeDConstValueSubParser", "data": {"x": x, "y": y, "z": z}}


def effect_node(kind: str, **data) -> dict:
    """A node of a layer: ``effect_node("Velocity", velocity=three(1, 0, 0))``."""
    return {"id": f"Particle{kind}NodeSubParser", "data": data}


def effect_layer(name: str = "layer", *, texture: str = "spark.png", count: int = 1,
                 shape: dict | None = None, nodes: tuple = (), time: dict | None = None,
                 position: tuple | None = None, rotation: tuple | None = None,
                 scale: tuple | None = None, blend: str = "add", play_speed: float = 1,
                 time_offset: float | None = None) -> dict:
    """One layer of an effect, as the ``animationDatas`` list of the file holds it.

    Without ``shape`` its particles are 20 x 20 planes; without ``time`` they
    are there from the start and never end. ``position``, ``rotation``
    (degrees) and ``scale`` place the whole layer.
    """
    shape = shape or {"id": "PlaneShapeSubParser", "data": {"width": 20, "height": 20}}
    placed = {"playSpeed": one(play_speed)}
    for key, value in (("position", position), ("rotation", rotation), ("scale", scale)):
        if value is not None:
            placed[key] = three(*value)
    if time_offset is not None:
        placed["timeOffset"] = one(time_offset)
    return {
        "data": {
            "name": name,
            "material": {"id": "TextureMaterialSubParser",
                         "data": {"url": texture, "blendMode": blend}},
            "geometry": {"data": {"assembler": {
                "id": "SingleGeometrySubParser", "data": {"shape": shape, "num": count}}}},
            "nodes": [effect_node("Time", **(time or {})), *nodes],
        },
        "property": {"id": "InstancePropertySubParser", "data": placed},
    }


def effect_document(*layers: dict, end: float | None = None) -> str:
    """An ``.awp`` effect of these layers; ``end`` is the time of its ``end`` event, if any."""
    events = [] if end is None else [{"name": "end", "occurTime": end}]
    return json.dumps({"particleEvents": events, "animationDatas": list(layers)})


# --- ATF --------------------------------------------------------------------

def lzma_raw_block(data: bytes) -> bytes:
    """Mirror the ATF raw-LZMA framing the decoder expects: props + dict + stream."""
    lc, lp, pb = 3, 0, 2
    props = pb * 45 + lp * 9 + lc            # 0x5d
    dict_size = 1 << 16
    filt = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size,
             "lc": lc, "lp": lp, "pb": pb}]
    comp = lzma.compress(data, format=lzma.FORMAT_RAW, filters=filt)
    return bytes([props]) + struct.pack("<I", dict_size) + comp


def jxr_packed(picture: np.ndarray, bits: int) -> bytes:
    """A JPEG-XR picture that packs each pixel into 16 bits, as ATF keeps block colours.

    ``picture`` holds red, green and blue as 5-bit values when ``bits`` is 555,
    and as 5, 6 and 5 bits when it is 565. imagecodecs writes no such picture
    itself, so an 8-bit one is relabelled: the stream is the same but for the
    middle of the range (128 in 8 bits, 16 in 5, 32 in 6) and the channel order.
    """
    import imagecodecs
    values = picture[..., ::-1].astype(np.int32)
    if bits == 565:
        values = values * (2, 1, 2) + 96
        guid, depth = "24c3dd6f034efe4bb1853d77768dc90a", 10
    else:
        values = values + 112
        guid, depth = "24c3dd6f034efe4bb1853d77768dc909", 8
    out = bytearray(imagecodecs.jpegxr_encode(values.astype(np.uint8)))
    at = struct.unpack_from("<I", out, 4)[0]
    tags = {}
    for entry in range(at + 2, at + 2 + 12 * struct.unpack_from("<H", out, at)[0], 12):
        tag, _, _, value = struct.unpack_from("<HHII", out, entry)
        tags[tag] = value
    out[tags[0xBC01]:tags[0xBC01] + 16] = bytes.fromhex(guid)       # the pixel format
    start = tags[0xBCC0]                                             # the picture itself
    out[start + 11] = (out[start + 11] & 0xF0) | depth
    return bytes(out)


def atf_file(width: int, height: int, endpoints: np.ndarray,
             index_bytes: bytes, trailing_padding: int = 0) -> bytes:
    """Build a minimal new-header ATF (format 2 / DXT1) with the two blocks.

    ``trailing_padding`` appends zero bytes after the index stream, as some
    game textures do.
    """
    import imagecodecs
    log_w = width.bit_length() - 1
    log_h = height.bit_length() - 1
    # "ATF" + 9-byte preamble (data[6]=0xFF marks new header) + format/w/h/mips at 12
    header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 1, 0, 0]) + \
        bytes([2, log_w, log_h, 1])
    blk_idx = lzma_raw_block(index_bytes + bytes(trailing_padding))
    blk_ep = imagecodecs.jpegxr_encode(endpoints)
    body = struct.pack(">I", len(blk_idx)) + blk_idx + \
        struct.pack(">I", len(blk_ep)) + blk_ep
    return header + body


def atf_raw_file(fmt: int, width: int, height: int, payload: bytes,
                 new_header: bool = True) -> bytes:
    """ATF with one plain-DXT block (format 3 = DXT1, 5 = DXT5).

    New header: fields at offset 12, UI32 block length. Old header: fields at
    offset 6, UI24 block length.
    """
    fields = bytes([fmt, width.bit_length() - 1, height.bit_length() - 1, 1])
    if new_header:
        header = b"ATF" + bytes([0, 0, 0, 0xFF, 2, 0, 0, 0, 0]) + fields
        return header + struct.pack(">I", len(payload)) + payload
    header = b"ATF" + bytes([0, 0, 0]) + fields
    return header + len(payload).to_bytes(3, "big") + payload


def dxt1_block(c0: int, c1: int, selectors) -> bytes:
    """One BC1 block: two RGB565 endpoints + 16 2-bit selectors (row-major)."""
    bits = sum((s & 3) << (2 * i) for i, s in enumerate(selectors))
    return struct.pack("<HHI", c0, c1, bits)


def dxt5_block(a0: int, a1: int, alpha_sel, c0: int, c1: int, color_sel) -> bytes:
    """One BC3 block: BC4 alpha (2 endpoints + 16 3-bit selectors) + BC1 colour."""
    abits = sum((s & 7) << (3 * i) for i, s in enumerate(alpha_sel))
    return bytes([a0, a1]) + abits.to_bytes(6, "little") + dxt1_block(c0, c1, color_sel)


def atf_blocks_file(fmt: int, width: int, height: int, levels: list[list[bytes]],
                    version: int = 2, cube: bool = False, new_header: bool = True) -> bytes:
    """ATF from ready-made blocks: one list of blocks for every mip level.

    A cube map takes the levels of its six faces one after the other.
    """
    mips = len(levels) // (6 if cube else 1)
    fields = bytes([fmt | (0x80 if cube else 0), width.bit_length() - 1,
                    height.bit_length() - 1, mips])
    out = b"ATF" + (bytes([0, 0, 0, 0xFF, version, 0, 0, 0, 0]) if new_header
                    else bytes([0, 0, 0])) + fields
    for level in levels:
        for block in level:
            out += len(block).to_bytes(4 if new_header else 3, "big") + block
    return out


def etc1_block(first, second=None, tables=(0, 0), flip: bool = False,
               selectors: bytes = bytes(4)) -> bytes:
    """One ETC1 block with a colour for each half, 4 bits a channel ("individual")."""
    second = first if second is None else second
    colours = bytes((a >> 4) << 4 | b >> 4 for a, b in zip(first, second, strict=True))
    return colours + bytes([tables[0] << 5 | tables[1] << 2 | int(flip)]) + selectors


def pvrtc_block(first, second=None, blend: int = 0) -> bytes:
    """One opaque PVRTC block: two colours of 5 bits a channel and 32 blend bits."""
    second = first if second is None else second
    one = 0x8000 | first[0] << 10 | first[1] << 5 | (first[2] & 0x1E)
    two = 0x8000 | second[0] << 10 | second[1] << 5 | second[2]
    return struct.pack("<IHH", blend, one, two)
