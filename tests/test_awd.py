"""AWD2 parser tests on synthetic byte streams (no game assets needed)."""
import struct

import pytest

from do3d.awd import parse
from do3d.awd.parser import _Reader, decompress
from tests import synth

# a unit cube-ish geometry: 3 verts, 1 triangle, with UVs
POS = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
IDX = [0, 1, 2]
UV = [0.0, 0.0, 1.0, 0.0, 0.0, 1.0]
IDENT12 = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]


def _single_mesh_awd(magic=b"AWDc", geom_prop_len=0):
    blocks = (
        synth.geometry_block(1, "ship_geom", POS, IDX, UV, geom_prop_len)
        + synth.material_block(2, "ship_mat")
        + synth.instance_block(3, "ship", IDENT12, geom_id=1, material_ids=[2])
    )
    return synth.awd_file(blocks, magic)


def test_reader_basic():
    r = _Reader(struct.pack("<IHB", 7, 5, 9) + synth._str16("hi"))
    assert r.u32() == 7
    assert r.u16() == 5
    assert r.u8() == 9
    assert r.str16() == "hi"


def test_decompress_rejects_bad_magic():
    with pytest.raises(ValueError):
        decompress(b"XYZ" + b"\x00" * 20)


def test_parse_single_mesh():
    scene = parse(_single_mesh_awd())
    assert len(scene.instances) == 1
    inst = scene.instances[0]
    assert inst.name == "ship"
    geo = scene.geometry_for(inst)
    assert geo is not None
    assert geo.vertex_count == 3
    assert geo.triangle_count == 1
    sub = geo.subs[0]
    assert sub.positions == POS
    assert sub.indices == IDX
    assert sub.uvs == UV
    assert [m.name for m in scene.materials_for(inst)] == ["ship_mat"]


@pytest.mark.parametrize("magic", [b"AWDc", b"AWD\x02"])
def test_both_header_variants(magic):
    scene = parse(_single_mesh_awd(magic))
    assert scene.geometries[1].vertex_count == 3


def test_geometry_property_skip_regression():
    """Non-zero geometry property block must be skipped correctly.

    Guards the `r.pos += r.u32()` augmented-assignment bug, where the left side
    is read before u32() advances it, silently dropping the 4-byte length read.
    """
    scene = parse(_single_mesh_awd(geom_prop_len=12))
    assert scene.geometries[1].vertex_count == 3
    assert scene.geometries[1].subs[0].positions == POS


def test_vertex_clip_frames_parsed():
    pose_a = [0.0] * 9                         # 3 verts, flat
    pose_b = [1.0, 2.0, 3.0] + [0.0] * 6
    blocks = (
        synth.geometry_block(1, "ship_geom", POS, IDX, UV)
        + synth.instance_block(2, "ship", IDENT12, geom_id=1)
        + synth.vertex_clip_block(3, "idle", [pose_a, pose_b])
    )
    scene = parse(synth.awd_file(blocks))
    assert len(scene.clips) == 1
    clip = scene.clips[0]
    assert clip.name == "idle"
    assert clip.geometry_id == 1
    assert clip.frames == [pose_a, pose_b]


def test_float64_matrix_instance_resolves():
    """Block flag 0x01 => 12x float64 matrix. Reading it as float32 misaligned the
    name/geometry id (real assets: kristallin, lordakium, cbs-construction)."""
    mtx = [2.0, 0, 0, 0, 2.0, 0, 0, 0, 2.0, 26.5, -7.25, 2.125]
    blocks = (
        synth.geometry_block(1, "geometry", POS, IDX, UV)
        + synth.material_block(2, "rock_mat")
        + synth.instance_block(3, "rock", mtx, geom_id=1, material_ids=[2], matrix_f64=True)
    )
    scene = parse(synth.awd_file(blocks))
    assert len(scene.instances) == 1
    inst = scene.instances[0]
    assert inst.name == "rock"
    assert inst.matrix == mtx
    assert inst.material_ids == [2]


def test_float64_matrix_instance_with_material_list_does_not_crash():
    # cbs-construction regression: the f32 misread produced a bogus material
    # count that ran off the end of the block (struct.error)
    blocks = (
        synth.geometry_block(1, "g", POS, IDX, UV)
        + synth.instance_block(5, "cbs", [1.0] * 12, geom_id=1,
                               material_ids=[7, 8], matrix_f64=True)
    )
    scene = parse(synth.awd_file(blocks))
    assert [i.name for i in scene.instances] == ["cbs"]
    assert scene.instances[0].material_ids == [7, 8]


def test_uncompressed_body():
    """compression byte 0 = raw body (plague-minion / plague-mothership)."""
    blocks = (synth.geometry_block(1, "ship_geom", POS, IDX, UV)
              + synth.instance_block(2, "ship", IDENT12, geom_id=1))
    raw = synth.awd_file(blocks, compression=0)
    assert decompress(raw) == blocks
    scene = parse(raw)
    assert scene.instances[0].name == "ship"
    assert scene.geometries[1].subs[0].positions == POS


def test_uncompressed_body_honours_stored_length():
    blocks = synth.geometry_block(1, "g", POS, IDX, UV)
    raw = synth.awd_file(blocks, compression=0) + b"\xde\xad"   # trailing junk
    assert decompress(raw) == blocks


@pytest.mark.parametrize("raw, match", [
    (b"AWDc\x01", "truncated AWD header"),
    (b"AWDc" + bytes([1, 0, 0, 2]) + b"\x00" * 8, "unsupported compression 2"),
    (b"AWDc" + bytes([1, 0, 0, 1]) + b"\x00" * 4 + b"not zlib", "corrupt AWD zlib"),
])
def test_decompress_errors_are_value_errors(raw, match):
    with pytest.raises(ValueError, match=match):
        decompress(raw)


def test_block_overrun_rejected():
    blk = synth.geometry_block(1, "g", POS, IDX, UV)
    with pytest.raises(ValueError, match="overruns body"):
        parse(synth.awd_file(blk[:-3]))


def test_truncated_instance_block_is_value_error():
    inst = synth.instance_block(2, "ship", IDENT12, geom_id=1, material_ids=[9])
    # shrink the declared length *and* the data by 2 bytes: material id truncated
    data = inst[11:-2]
    bad = struct.pack("<I", 2) + bytes([0, 23, 0]) + struct.pack("<I", len(data)) + data
    with pytest.raises(ValueError, match=r"block 2 \(type 23\).*truncated"):
        parse(synth.awd_file(bad))


def test_subgeometry_overrun_is_value_error():
    blk = bytearray(synth.geometry_block(1, "g", POS, IDX, UV))
    # sub_len sits after: 11-byte block header + str16("g") + u16 num_subs + u32 prop len
    sub_len_off = 11 + 3 + 2 + 4
    struct.pack_into("<I", blk, sub_len_off, 10_000)
    with pytest.raises(ValueError, match="overruns geometry block"):
        parse(synth.awd_file(bytes(blk)))


def test_reader_bounds_checked():
    r = _Reader(b"\x01\x00\x00")
    with pytest.raises(ValueError, match="truncated"):
        r.u32()
    r = _Reader(struct.pack("<H", 10) + b"abc")      # str16 claims 10 bytes, has 3
    with pytest.raises(ValueError, match="truncated"):
        r.str16()
    r = _Reader(b"\x00" * 8)
    with pytest.raises(ValueError):
        r.raw(9)
    assert _Reader(struct.pack("<2d", 1.5, -2.0)).f64(2) == [1.5, -2.0]


def test_unknown_stream_ftype_skipped():
    # stream with an unknown value type (99) between positions and indices
    junk = bytes([9, 99]) + struct.pack("<I", 5) + b"\xff" * 5
    pos = bytes([1, 7]) + struct.pack("<I", 36) + struct.pack("<9f", *POS)
    idx = bytes([2, 5]) + struct.pack("<I", 6) + struct.pack("<3H", *IDX)
    sub = struct.pack("<I", 0) + pos + junk + idx
    data = synth._str16("g") + struct.pack("<HI", 1, 0) + struct.pack("<I", len(sub)) + sub
    scene = parse(synth.awd_file(synth._block(1, 1, data)))
    sub0 = scene.geometries[1].subs[0]
    assert sub0.positions == POS and sub0.indices == IDX


def test_vertex_clip_frames_with_padding_between():
    """Frames are located by their u32 length marker, skipping filler bytes."""
    pose_a = [0.0] * 9
    pose_b = [4.0, 5.0, 6.0] + [0.0] * 6
    L = 36
    clip = (synth._str16("open") + b"\x00" * 4 + struct.pack("<H", 2)
            + struct.pack("<I", L) + struct.pack("<9f", *pose_a)
            + b"\x01\x02\x03"                                   # filler
            + struct.pack("<I", L) + struct.pack("<9f", *pose_b))
    blocks = (synth.geometry_block(1, "g", POS, IDX, UV)
              + synth.instance_block(2, "ship", IDENT12, geom_id=1)
              + synth._block(3, 112, clip))
    scene = parse(synth.awd_file(blocks))
    assert scene.clips[0].frames == [pose_a, pose_b]


def test_vertex_clip_respects_frame_count():
    poses = [[float(k)] * 9 for k in range(3)]
    raw = synth.vertex_clip_block(3, "idle", poses)
    # patch the frame count down to 2: only two frames must be decoded
    data = bytearray(raw[11:])
    struct.pack_into("<H", data, 2 + len("idle") + 4, 2)
    blocks = (synth.geometry_block(1, "g", POS, IDX, UV)
              + synth.instance_block(2, "ship", IDENT12, geom_id=1)
              + synth._block(3, 112, bytes(data)))
    assert parse(synth.awd_file(blocks)).clips[0].frames == poses[:2]


def test_vertex_clip_unmatched_kept_raw():
    blocks = (synth.geometry_block(1, "g", POS, IDX, UV)
              + synth.instance_block(2, "ship", IDENT12, geom_id=1)
              + synth.vertex_clip_block(3, "idle", [[0.0] * 12]))   # 4 verts != 3
    clip = parse(synth.awd_file(blocks)).clips[0]
    assert clip.frames == [] and clip.geometry_id == -1 and clip.raw


def test_vertex_clip_float32_lengths_ignored_for_float64_geometry():
    """A vc*12 marker can't hold vc*3 doubles: it must not be chosen (it used to
    over-read and raise struct.error when the clip block ended early)."""
    blocks = (synth.geometry_block(1, "g", POS, IDX, UV, pos_ftype=8)
              + synth.instance_block(2, "ship", IDENT12, geom_id=1)
              + synth.vertex_clip_block(3, "idle", [[0.0] * 9]))   # f32 frames, L=36
    scene = parse(synth.awd_file(blocks))
    assert scene.geometries[1].pos_ftype == 8
    assert scene.geometries[1].subs[0].positions == POS
    assert scene.clips[0].frames == []


def test_vertex_clip_float64_geometry():
    pose = [float(k) for k in range(9)]
    clip = (synth._str16("idle") + b"\x00" * 4 + struct.pack("<H", 1)
            + struct.pack("<I", 72) + struct.pack("<9d", *pose))
    blocks = (synth.geometry_block(1, "g", POS, IDX, UV, pos_ftype=8)
              + synth.instance_block(2, "ship", IDENT12, geom_id=1)
              + synth._block(3, 112, clip))
    assert parse(synth.awd_file(blocks)).clips[0].frames == [pose]


def test_orphan_geometry_inherits_main_transform():
    scaled = [0.01, 0, 0, 0, 0.01, 0, 0, 0, 0.01, 1, 2, 3]
    blocks = (synth.geometry_block(1, "ship_geom", POS, IDX, UV)
              + synth.instance_block(2, "ship", scaled, geom_id=1)
              + synth.geometry_block(3, "wing_geom", POS, IDX, UV))   # no instance
    by_name = {i.name: i for i in parse(synth.awd_file(blocks)).instances}
    assert by_name["wing"].matrix == pytest.approx(scaled)


def test_unresolved_instance_dropped():
    blocks = (synth.geometry_block(1, "ship_geom", POS, IDX, UV)
              + synth.instance_block(2, "ghost", IDENT12, geom_id=99))
    names = [i.name for i in parse(synth.awd_file(blocks)).instances]
    assert names == ["ship"]          # orphan geometry synthesized, ghost dropped


def test_parse_file(tmp_path):
    from do3d.awd import parse_file
    p = tmp_path / "ship.awd"
    p.write_bytes(_single_mesh_awd())
    scene = parse_file(str(p))
    assert scene.source == str(p)
    assert scene.instances[0].name == "ship"


def test_point_classification_and_orphan_naming():
    # one body, one engine point (instanced), one orphan geometry with a null~ material
    blocks = (
        synth.geometry_block(1, "ship_geom", POS, IDX, UV)
        + synth.instance_block(2, "ship", IDENT12, geom_id=1)
        + synth.geometry_block(3, "engine_0_geom", POS, IDX, UV)
        + synth.instance_block(4, "engine_0", IDENT12, geom_id=3)
        + synth.geometry_block(5, "geometry", POS, IDX, UV)   # orphan, generic name
        + synth.material_block(6, "null~laserpoint_front")    # unused -> names the orphan
    )
    scene = parse(synth.awd_file(blocks))
    by_name = {i.name: i for i in scene.instances}
    assert by_name["engine_0"].is_point
    assert not by_name["ship"].is_point
    # orphan geometry recovered its name from the null~ material
    assert "laserpoint_front" in by_name
    assert by_name["laserpoint_front"].is_point


PREFAB_STUB = b"//Generated by Prefab3D 2.143, Thu Mar 28 2024\n{ }\n"


def test_prefab3d_text_stub_gets_a_specific_error():
    from do3d.errors import UserError
    with pytest.raises(UserError, match=r"ship.awd: Prefab3D text export, not a binary AWD"):
        parse(PREFAB_STUB, source="ship.awd")
    with pytest.raises(UserError, match="Prefab3D text export"):
        decompress(PREFAB_STUB)


def test_prefab3d_header_sniff(tmp_path):
    from do3d.awd.parser import is_prefab3d_file
    stub = tmp_path / "stub.awd"
    stub.write_bytes(PREFAB_STUB)
    real = tmp_path / "real.awd"
    real.write_bytes(synth.awd_file(b""))
    assert is_prefab3d_file(str(stub))
    assert not is_prefab3d_file(str(real))
    assert not is_prefab3d_file(str(tmp_path / "missing.awd"))
