"""AWD -> model -> glTF / GLB / OBJ."""
import json
import struct

import numpy as np
import pytest
from PIL import Image

from awd2gltf import awd
from awd2gltf.build import ConvertOptions, build_model
from awd2gltf.convert import convert, expand_inputs, output_path
from awd2gltf.errors import Awd2GltfError, OptionError
from awd2gltf.gltf import read_glb_json
from tests.builders import QUAD_INDICES, QUAD_POSITIONS, QUAD_UVS, AwdBuilder, matrix, quad_file


@pytest.fixture
def quad(tmp_path):
    path = tmp_path / "quad.awd"
    path.write_bytes(quad_file(animated=True))
    return path


def model_of(path, **options):
    return build_model(awd.read(path), path, ConvertOptions(**options))


# --- building ---------------------------------------------------------------

def test_axes_are_mirrored_and_winding_reversed(quad):
    model = model_of(quad)
    [node] = model.nodes
    np.testing.assert_allclose(node.matrix[:3, 3], (0, 0, -5))
    [prim] = model.meshes[node.mesh].primitives
    np.testing.assert_allclose(prim.positions, np.asarray(QUAD_POSITIONS) * (1, 1, -1))
    assert prim.indices.tolist() == [0, 2, 1, 0, 3, 2]
    np.testing.assert_allclose(prim.uvs, QUAD_UVS)
    # Away3D shows this quad's front to +Z; after the mirror it faces -Z
    np.testing.assert_allclose(prim.normals, [(0, 0, -1)] * 4, atol=1e-6)


def test_vertex_animation_becomes_morph_targets(quad):
    model = model_of(quad)
    [mesh] = model.meshes
    assert mesh.target_names == ["idle_0", "idle_1", "idle_2"]
    np.testing.assert_allclose(mesh.primitives[0].targets[1], [(0, 0, -1)] * 4)
    [anim] = model.animations
    assert anim.name == "idle"
    # looping clips blend the last frame back into the first
    np.testing.assert_allclose(anim.times, [0, 0.1, 0.2, 0.3])
    assert anim.weights.argmax(axis=1).tolist() == [0, 1, 2, 0]


def test_animation_options(quad):
    assert model_of(quad, animations=False).animations == []
    assert len(model_of(quad, clips=("idle",)).animations) == 1
    with pytest.raises(Awd2GltfError, match="no animation named walk"):
        model_of(quad, clips=("walk",))


def test_markers_and_exclude(tmp_path):
    awd_file = AwdBuilder()
    geo = awd_file.geometry("g", QUAD_POSITIONS, QUAD_INDICES)
    root = awd_file.container("root")
    awd_file.mesh("hull", geo, parent=root)
    awd_file.mesh("mount_left", geo, parent=root, transform=matrix((3, 0, 0)))
    debug = awd_file.container("debug", parent=root)
    awd_file.mesh("debug_box", geo, parent=debug)
    path = tmp_path / "ship.awd"
    path.write_bytes(awd_file.build())

    model = model_of(path, markers=("mount_",), exclude=("debug*",))
    names = [n.name for n in model.nodes]
    assert names == ["root", "hull", "mount_left"]
    assert model.markers == ["mount_left"]
    marker = model.nodes[names.index("mount_left")]
    assert marker.mesh is None
    # the marker sits at the centre of the geometry it replaced
    np.testing.assert_allclose(marker.matrix[:3, 3], (3.5, 0.5, 0))
    assert model.nodes[model.roots[0]].children == [1, 2]


def test_skip_nodes_leaves_out_exact_names_with_their_children(tmp_path):
    awd_file = AwdBuilder()
    geo = awd_file.geometry("g", QUAD_POSITIONS, QUAD_INDICES)
    root = awd_file.container("root")
    awd_file.mesh("hull", geo, parent=root)
    debug = awd_file.container("debug", parent=root)
    awd_file.mesh("debug_box", geo, parent=debug)
    path = tmp_path / "ship.awd"
    path.write_bytes(awd_file.build())

    assert [n.name for n in model_of(path, skip_nodes=("debug",)).nodes] == ["root", "hull"]
    # names are matched whole, not as patterns
    assert len(model_of(path, skip_nodes=("deb",)).nodes) == 4


def test_scale_reaches_positions_morph_targets_and_node_offsets(quad):
    model = model_of(quad, scale=2.0)
    [node] = model.nodes
    np.testing.assert_allclose(node.matrix[:3, 3], (0, 0, -10))
    [prim] = model.meshes[node.mesh].primitives
    np.testing.assert_allclose(prim.positions, np.asarray(QUAD_POSITIONS) * (2, 2, -2))
    np.testing.assert_allclose(prim.targets[1], [(0, 0, -2)] * 4)


def test_origin_moves_the_model_onto_the_origin(quad):
    lo, hi = model_of(quad).bounds()
    np.testing.assert_allclose((lo + hi) / 2, (0.5, 0.5, -5))

    lo, hi = model_of(quad, origin="center").bounds()
    np.testing.assert_allclose((lo + hi) / 2, (0, 0, 0), atol=1e-6)

    lo, hi = model_of(quad, origin="base").bounds()
    np.testing.assert_allclose(((lo + hi) / 2)[[0, 2]], (0, 0), atol=1e-6)
    assert lo[1] == pytest.approx(0) and hi[1] == pytest.approx(1)

    # the scale is applied first, so the moved model is still on the origin
    lo, hi = model_of(quad, scale=3.0, origin="base").bounds()
    np.testing.assert_allclose(lo, (-1.5, 0, 0), atol=1e-6)
    np.testing.assert_allclose(hi, (1.5, 3, 0), atol=1e-6)


def test_recomputed_normals_follow_the_exported_winding(quad):
    [prim] = model_of(quad, recompute_normals=True).meshes[0].primitives
    np.testing.assert_allclose(prim.normals, [(0, 0, -1)] * 4, atol=1e-6)
    assert prim.normals.dtype == np.float32


def test_material_options_reach_the_gltf(quad, tmp_path):
    [plain] = model_of(quad).materials
    assert not plain.double_sided and not plain.unlit

    result = convert(quad, tmp_path / "out.glb",
                     options=ConvertOptions(double_sided=True, unlit=True))
    doc = read_glb_json(result.files[0])
    assert doc["extensionsUsed"] == ["KHR_materials_unlit"]
    [material] = doc["materials"]
    assert material["doubleSided"] is True
    assert material["extensions"] == {"KHR_materials_unlit": {}}

    lit = read_glb_json(convert(quad, tmp_path / "lit.glb").files[0])
    assert "extensionsUsed" not in lit and "extensions" not in lit["materials"][0]


def test_max_texture_size_shrinks_the_longest_side(tmp_path):
    path = tmp_path / "quad.awd"
    path.write_bytes(quad_file())
    Image.new("RGB", (64, 32), (0, 255, 0)).save(tmp_path / "quad_diffuse.png")
    assert model_of(path).materials[0].images["base_color"].size == (64, 32)
    assert model_of(path, max_texture_size=16).materials[0].images["base_color"].size == (16, 8)
    # a texture already inside the limit is left alone
    assert model_of(path, max_texture_size=128).materials[0].images["base_color"].size == (64, 32)


@pytest.mark.parametrize(("options", "message"), [
    ({"scale": 0}, "scale must be a number above 0"),
    ({"scale": -1.0}, "scale must be a number above 0"),
    ({"scale": float("nan")}, "scale must be a number above 0"),
    ({"scale": float("inf")}, "scale must be a number above 0"),
    ({"origin": "left"}, "origin must be one of"),
    ({"max_texture_size": -1}, "max texture size cannot be negative"),
])
def test_options_out_of_range_are_refused(quad, options, message):
    with pytest.raises(OptionError, match=message):
        model_of(quad, **options)


def test_material_colour_and_loose_textures(tmp_path):
    path = tmp_path / "quad.awd"
    path.write_bytes(quad_file())
    Image.new("RGB", (4, 4), (0, 255, 0)).save(tmp_path / "quad_diffuse.png")
    Image.new("RGB", (4, 4), (128, 128, 255)).save(tmp_path / "quad_normal.png")
    model = model_of(path)
    [mat] = model.materials
    assert set(mat.images) >= {"base_color", "normal"}
    assert mat.sources["diffuse"].endswith("quad_diffuse.png")

    plain = model_of(path, find_textures=False).materials[0]
    assert plain.images == {}
    assert plain.base_color[:3] == pytest.approx((1.0, 128 / 255, 0.0))


def test_texture_folders_may_be_plain_strings(tmp_path):
    path = tmp_path / "quad.awd"
    path.write_bytes(quad_file())
    (tmp_path / "skins").mkdir()
    Image.new("RGB", (4, 4), (0, 255, 0)).save(tmp_path / "skins" / "quad_diffuse.png")
    model = model_of(path, texture_dirs=[str(tmp_path / "skins")])
    assert model.materials[0].sources["diffuse"].endswith("quad_diffuse.png")


def test_texture_override_and_missing_override(tmp_path):
    path = tmp_path / "quad.awd"
    path.write_bytes(quad_file())
    other = tmp_path / "elsewhere" / "paint.png"
    other.parent.mkdir()
    Image.new("RGB", (2, 2), (255, 0, 0)).save(other)
    model = model_of(path, texture_overrides={"diffuse": other})
    assert model.materials[0].sources["diffuse"].endswith("paint.png")
    with pytest.raises(Awd2GltfError, match="texture not found"):
        model_of(path, texture_overrides={"diffuse": tmp_path / "nope.png"})


def test_alpha_mask_makes_material_transparent(tmp_path):
    path = tmp_path / "quad.awd"
    path.write_bytes(quad_file())
    Image.new("RGB", (4, 4), (255, 255, 255)).save(tmp_path / "quad_diffuse.png")
    mask = Image.new("L", (4, 4), 255)
    mask.putpixel((0, 0), 0)
    mask.save(tmp_path / "quad_alpha.png")
    [mat] = model_of(path).materials
    assert mat.alpha_mode in ("MASK", "BLEND")
    assert mat.images["base_color"].mode == "RGBA"


# --- writing ----------------------------------------------------------------

def test_glb_structure(quad, tmp_path):
    result = convert(quad, tmp_path / "out.glb")
    assert result.files == [tmp_path / "out.glb"]
    raw = (tmp_path / "out.glb").read_bytes()
    magic, version, length = struct.unpack_from("<4sII", raw)
    assert (magic, version, length) == (b"glTF", 2, len(raw))
    doc = read_glb_json(tmp_path / "out.glb")
    assert doc["asset"]["version"] == "2.0"
    [mesh] = doc["meshes"]
    [prim] = mesh["primitives"]
    assert len(prim["targets"]) == 3
    assert mesh["extras"]["targetNames"] == ["idle_0", "idle_1", "idle_2"]
    position = doc["accessors"][prim["attributes"]["POSITION"]]
    assert position["count"] == 4
    assert position["min"] == pytest.approx([0, 0, -0]) and position["max"][:2] == [1, 1]
    [anim] = doc["animations"]
    assert anim["name"] == "idle" and anim["samplers"][0]["interpolation"] == "LINEAR"


def test_gltf_writes_external_buffer(quad, tmp_path):
    Image.new("RGB", (4, 4), (0, 0, 255)).save(quad.parent / "quad_diffuse.png")
    result = convert(quad, tmp_path / "out" / "model.gltf")
    names = sorted(p.name for p in result.files)
    assert "model.gltf" in names and "model.bin" in names
    assert any(n.endswith(".png") for n in names)
    doc = json.loads((tmp_path / "out" / "model.gltf").read_text())
    assert doc["buffers"][0]["uri"] == "model.bin"
    for image in doc["images"]:
        assert (tmp_path / "out" / image["uri"]).is_file()


def test_obj_writes_geometry_and_materials(quad, tmp_path):
    result = convert(quad, tmp_path / "quad.obj")
    text = (tmp_path / "quad.obj").read_text()
    assert text.count("\nv ") == 4
    assert text.count("\nvt ") == 4
    assert text.count("\nf ") == 2
    assert "mtllib quad.mtl" in text
    assert (tmp_path / "quad.mtl").is_file()
    assert result.summary()["format"] == "obj"


def test_summary(quad, tmp_path):
    summary = convert(quad, tmp_path).summary()
    assert summary["vertices"] == 4 and summary["triangles"] == 2
    assert summary["animations"] == ["idle"]
    assert summary["output"].endswith("quad.glb")


# --- paths --------------------------------------------------------------------

def test_output_path(tmp_path):
    src = tmp_path / "ship.awd"
    assert output_path(src, None, None) == (tmp_path / "ship.glb", "glb")
    assert output_path(src, None, "obj") == (tmp_path / "ship.obj", "obj")
    assert output_path(src, tmp_path / "x.gltf", None) == (tmp_path / "x.gltf", "gltf")
    assert output_path(src, tmp_path, "gltf") == (tmp_path / "ship.gltf", "gltf")
    assert output_path(src, f"{tmp_path}/new/", None) == (tmp_path / "new" / "ship.glb", "glb")
    with pytest.raises(OptionError, match="unknown format"):
        output_path(src, None, "fbx")
    with pytest.raises(OptionError, match="does not match"):
        output_path(src, tmp_path / "x.glb", "obj")


def test_expand_inputs(tmp_path):
    (tmp_path / "b.awd").write_bytes(b"")
    (tmp_path / "a.awd").write_bytes(b"")
    (tmp_path / "notes.txt").write_bytes(b"")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "c.awd").write_bytes(b"")
    assert [p.name for p in expand_inputs([tmp_path])] == ["a.awd", "b.awd"]
    assert [p.name for p in expand_inputs([tmp_path], recursive=True)] == ["a.awd", "b.awd",
                                                                           "c.awd"]
    assert len(expand_inputs([tmp_path / "a.awd", tmp_path])) == 2
