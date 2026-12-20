"""AWD files that are damaged or odd: they convert to valid files, with a warning, or
fail with an error of this package's own."""
import json
import struct
import zlib

import numpy as np
import pytest

from awd2gltf.awd import parser, read
from awd2gltf.build import ConvertOptions, build_model
from awd2gltf.convert import convert
from awd2gltf.errors import AwdError
from awd2gltf.gltf import _scrub, _unit, read_glb_json
from tests.builders import (
    QUAD_INDICES,
    QUAD_POSITIONS,
    QUAD_UVS,
    AwdBuilder,
    matrix,
    quad_file,
    string,
    text_file,
)


def strict_json(path) -> dict:
    """The JSON of a GLB, read the way a strict reader does: NaN and Infinity are errors."""
    with open(path, "rb") as f:
        f.seek(12)
        size = struct.unpack("<I", f.read(4))[0]
        f.seek(20)
        text = f.read(size)

    def refuse(name):
        raise AssertionError(f"{name} in the JSON")
    return json.loads(text, parse_constant=refuse)


def built(tmp_path, awd: AwdBuilder, name: str = "model", **options):
    path = tmp_path / f"{name}.awd"
    path.write_bytes(awd.build())
    return build_model(read(path), path, ConvertOptions(**options))


# --- the scene graph ------------------------------------------------------------

def test_a_node_that_is_its_own_ancestor_is_cut_loose(tmp_path):
    awd = AwdBuilder()
    awd.container("a", parent=2)       # a hangs on b ...
    awd.container("b", parent=1)       # ... and b on a
    geo = awd.geometry("geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    awd.mesh("leaf", geo, parent=2)
    model = built(tmp_path, awd)
    assert any("its own ancestor" in warning for warning in model.warnings)
    assert len(model.world_matrices()) == len(model.nodes) == 3
    result = convert(tmp_path / "model.awd", tmp_path / "model.glb", "glb")
    assert read_glb_json(result.files[0])["scenes"][0]["nodes"]


def test_two_objects_of_one_id_both_stay(tmp_path):
    awd = AwdBuilder()
    awd.container("first")
    data = struct.pack("<I", 0) + struct.pack("<12f", *matrix()) + string("second")
    awd.blocks.append(struct.pack("<IBBBI", 1, 0, 22, 0, len(data)) + data)    # id 1 again
    model = built(tmp_path, awd)
    assert sorted(node.name for node in model.nodes) == ["first", "second"]
    assert any("same id" in warning or "id" in warning for warning in model.warnings)


def test_geometry_no_mesh_uses_never_becomes_the_parent_of_block_zero(tmp_path):
    awd = AwdBuilder()
    geo = awd.geometry("used", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    awd.mesh("root", geo)
    awd.mesh("other", geo)
    data_start = len(awd.blocks)
    awd.geometry("orphan", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    # give the unused geometry the id 0, the one a node without a parent points at
    block = awd.blocks[data_start]
    awd.blocks[data_start] = struct.pack("<I", 0) + block[4:]
    model = built(tmp_path, awd)
    assert all(not node.children for node in model.nodes)
    assert len(model.roots) == len(model.nodes)


def test_a_very_deep_tree_converts(tmp_path):
    awd = AwdBuilder()
    parent = 0
    for index in range(1500):
        parent = awd.container(f"n{index}", parent=parent, transform=matrix((1, 0, 0)))
    geo = awd.geometry("geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    awd.mesh("leaf", geo, parent=parent)
    (tmp_path / "deep.awd").write_bytes(awd.build())
    result = convert(tmp_path / "deep.awd", tmp_path / "deep.glb", "glb")
    assert result.summary()["vertices"] == 4
    model = build_model(read(tmp_path / "deep.awd"), tmp_path / "deep.awd", ConvertOptions())
    assert model.world_matrices()[len(model.nodes) - 1][0, 3] == pytest.approx(1500)


# --- geometry ---------------------------------------------------------------------

@pytest.mark.parametrize("positions, indices", [([], []), (QUAD_POSITIONS, [])])
def test_geometry_without_triangles_becomes_an_empty_node(tmp_path, positions, indices):
    awd = AwdBuilder()
    awd.mesh("hollow", awd.geometry("nothing", positions, indices))
    awd.mesh("solid", awd.geometry("geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS))
    (tmp_path / "m.awd").write_bytes(awd.build())
    for fmt in ("glb", "obj"):
        result = convert(tmp_path / "m.awd", tmp_path / f"m.{fmt}", fmt)
        assert any("no triangles" in warning for warning in result.warnings)
    doc = strict_json(tmp_path / "m.glb")
    assert len(doc["meshes"]) == 1
    assert [node["name"] for node in doc["nodes"]] == ["hollow", "solid"]
    assert "mesh" not in doc["nodes"][0]
    assert all(accessor["count"] > 0 for accessor in doc["accessors"])
    assert all(view["byteLength"] > 0 for view in doc["bufferViews"])


def test_positions_that_are_not_numbers_are_written_as_zero(tmp_path):
    awd = AwdBuilder()
    bad = [(0, 0, 0), (1, 0, 0), (float("nan"), 1, 0), (0, float("inf"), 0)]
    awd.mesh("odd", awd.geometry("geom", bad, QUAD_INDICES, QUAD_UVS))
    (tmp_path / "odd.awd").write_bytes(awd.build())
    result = convert(tmp_path / "odd.awd", tmp_path / "odd.glb", "glb")
    assert any("not numbers" in warning for warning in result.warnings)
    doc = strict_json(tmp_path / "odd.glb")
    bounds = doc["accessors"][doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    assert np.isfinite(bounds["min"] + bounds["max"]).all()
    convert(tmp_path / "odd.awd", tmp_path / "odd.obj", "obj")
    assert "nan" not in (tmp_path / "odd.obj").read_text().lower()


def test_a_transform_that_is_not_a_number_goes_to_the_origin(tmp_path):
    awd = AwdBuilder()
    geo = awd.geometry("geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    awd.mesh("lost", geo, transform=matrix((float("nan"), 0, 0)))
    model = built(tmp_path, awd)
    assert np.array_equal(model.nodes[0].matrix, np.eye(4))
    assert strict_json(convert(tmp_path / "model.awd", tmp_path / "m.glb", "glb").files[0])


def test_factors_are_kept_in_range_and_json_holds_only_numbers():
    assert _unit(5.0, 1.0) == 1.0
    assert _unit(-2, 1.0) == 0.0
    assert _unit(float("nan"), 0.5) == 0.5
    assert _unit(float("inf"), 1.0) == 1.0
    found: list[float] = []
    cleaned = _scrub({"a": [1.0, float("nan")], "b": {"c": float("-inf")}, "d": "nan"}, found)
    assert cleaned == {"a": [1.0, 0.0], "b": {"c": 0.0}, "d": "nan"}
    assert len(found) == 2


def test_what_hangs_on_a_marker_stays_where_it_was(tmp_path):
    def child_position(**options):
        awd = AwdBuilder()
        far = [(x + 10, y, z) for x, y, z in QUAD_POSITIONS]
        marker = awd.mesh("engine_left", awd.geometry("far", far, QUAD_INDICES, QUAD_UVS),
                          transform=matrix((0, 2, 0)))
        awd.mesh("flame", awd.geometry("geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS),
                 parent=marker, transform=matrix((0, 0, 3)))
        model = built(tmp_path, awd, **options)
        index = [node.name for node in model.nodes].index("flame")
        return model, model.world_matrices()[index][:3, 3]

    plain, expected = child_position()
    marked, moved = child_position(markers=("engine_",))
    assert np.allclose(moved, expected)
    marker = marked.nodes[[node.name for node in marked.nodes].index("engine_left")]
    assert marker.marker and not np.allclose(marker.matrix[:3, 3], plain.nodes[0].matrix[:3, 3])


# --- packed data and text -----------------------------------------------------------

def test_a_body_that_ends_early_is_an_awd_error(tmp_path):
    whole = quad_file()
    for cut in (len(whole) - 5, len(whole) // 2):
        (tmp_path / "cut.awd").write_bytes(whole[:cut])
        with pytest.raises(AwdError, match="corrupt zlib"):
            read(tmp_path / "cut.awd")


def test_a_body_that_unpacks_too_large_is_refused(tmp_path, monkeypatch):
    body = bytes(5000)
    data = b"AWD\x02\x01" + struct.pack("<HBI", 0, 1, len(body)) + zlib.compress(body)
    (tmp_path / "bomb.awd").write_bytes(data)
    monkeypatch.setattr(parser, "MAX_UNPACKED", 1000)
    with pytest.raises(AwdError):
        read(tmp_path / "bomb.awd")


@pytest.mark.parametrize("old, new", [(b"#v:1.2", "#v:²".encode()),
                                      (b",-1,false", b",--1,false")])
def test_text_files_with_numbers_that_are_none_are_awd_errors_or_read(tmp_path, old, new):
    text = text_file()
    assert old in text
    (tmp_path / "t.awd").write_bytes(text.replace(old, new, 1))
    try:
        read(tmp_path / "t.awd")
    except AwdError:
        pass          # refused by name, never with a bare ValueError
