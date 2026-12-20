"""AWD1, the text format of Prefab3D 1.x."""
import numpy as np
import pytest

from awd2gltf import awd
from awd2gltf.awd.text import _unpack
from awd2gltf.build import ConvertOptions, build_model
from awd2gltf.errors import AwdError
from tests.builders import QUAD_INDICES, QUAD_POSITIONS, QUAD_UVS, quad_file, text_file

QUAD_FACES = [(1, 0, 2, 1, 0, 2), (2, 0, 3, 2, 0, 3)]


@pytest.mark.parametrize(("packed", "plain"), [
    ("17.02ee", "23.0750"),          # a leading zero stays, the rest is hexadecimal
    ("-c9.1f2", "-201.498"),
    ("0.5/a/0", "0.5/10/0"),
    ("64.001,0.0271", "100.001,0.0625"),
])
def test_packed_numbers(packed, plain):
    assert _unpack(packed) == plain


def test_unreadable_numbers_are_refused():
    with pytest.raises(AwdError, match="unreadable number"):
        _unpack("12.zz")


def test_reads_a_text_file():
    scene = awd.parse(text_file())
    assert scene.version == (1, 2) and scene.compression == "none"
    assert scene.metadata == {"generator": "Prefab3D", "generator_version": "2.143"}
    [node] = scene.nodes
    assert node.name == "quad" and node.is_mesh
    [sub] = scene.geometries[node.geometry_id].subs
    assert (sub.vertex_count, sub.triangle_count) == (4, 2)


def test_text_and_binary_files_agree(tmp_path):
    """The same quad, written both ways, becomes the same model."""
    def triangles(raw, name):
        path = tmp_path / name
        path.write_bytes(raw)
        model = build_model(awd.read(path), path, ConvertOptions(find_textures=False))
        [prim] = model.meshes[0].primitives
        corners = np.hstack([prim.positions, prim.uvs, prim.normals])[prim.indices]
        return sorted(corners.reshape(-1, 3, 8).round(6).tolist())

    text = text_file([{"name": "quad", "positions": QUAD_POSITIONS, "faces": QUAD_FACES,
                       # the text format counts v from the bottom of the image
                       "uvs": [(u, 1 - v) for u, v in QUAD_UVS], "translation": (0, 0, 5)}])
    ours, theirs = triangles(text, "text.awd"), triangles(quad_file(), "binary.awd")
    # same faces, though each may start at another of its corners
    assert len(ours) == len(theirs) == len(QUAD_INDICES) // 3
    for mine, other in zip(ours, theirs, strict=True):
        assert sorted(mine) == sorted(other)


def test_corners_that_match_become_one_vertex():
    # two triangles written with six separate vertices, as Prefab3D does
    positions = [QUAD_POSITIONS[i] for i in (0, 1, 2, 0, 2, 3)]
    uvs = [QUAD_UVS[i] for i in (0, 1, 2, 0, 2, 3)]
    scene = awd.parse(text_file([{"name": "quad", "positions": positions, "uvs": uvs,
                                  "faces": [(1, 0, 2, 1, 0, 2), (4, 3, 5, 4, 3, 5)]}]))
    [sub] = next(iter(scene.geometries.values())).subs
    assert (sub.vertex_count, sub.triangle_count) == (4, 2)
    # a seam in the texture keeps its two vertices
    uvs[3] = (0.5, 0.5)
    scene = awd.parse(text_file([{"name": "quad", "positions": positions, "uvs": uvs,
                                  "faces": [(1, 0, 2, 1, 0, 2), (4, 3, 5, 4, 3, 5)]}]))
    assert next(iter(scene.geometries.values())).subs[0].vertex_count == 5


def test_objects_without_geometry_and_containers():
    scene = awd.parse(text_file(
        [{"name": "hull", "positions": QUAD_POSITIONS, "uvs": QUAD_UVS, "faces": QUAD_FACES,
          "container": 1, "translation": (1, 2, 3)},
         {"name": "", "container": 7}],
        containers=[("world", (0, 0, 0)), ("null", (10, 0, 0))]))
    world, group, hull, marker = scene.nodes
    assert (world.name, group.name) == ("world", "container_1")
    assert group.parent_id == world.id and world.parent_id == 0
    np.testing.assert_allclose(group.matrix[:3, 3], (10, 0, 0))
    assert hull.parent_id == group.id and hull.is_mesh
    np.testing.assert_allclose(hull.matrix[:3, 3], (1, 2, 3))
    # no geometry, no name, and a container that is not there
    assert (marker.name, marker.is_mesh, marker.parent_id) == ("object_1", False, 0)


def test_mesh_files_ignore_the_container_section():
    raw = text_file().replace(b"#c\n", b"#c\n0,1,0,0,0,0,1,0,0,0,0,1,0,ghost\n")
    assert [n.name for n in awd.parse(raw).nodes] == ["quad"]


def test_reading_stops_at_the_end_marker():
    leftovers = "leftovers of a longer save\n#o\n0,broken\n"
    assert len(awd.parse(text_file(tail=leftovers)).nodes) == 1


@pytest.mark.parametrize(("change", "message"), [
    (lambda raw: raw.split(b"#o")[0], "no objects in this AWD1 text file"),
    (lambda raw: raw.replace(b"0,1,0,0,0,0,1,0,0,0,0,1,0", b"0,1,0"), "unreadable object line"),
    (lambda raw: raw.replace(b"f:1,0,2", b"f:1,0,zz"), "unreadable faces of 'quad'"),
    (lambda raw: raw.replace(b"f:1,0,2,1,0,2,", b"f:1,0,2,1,0,"), "not six numbers each"),
    (lambda raw: raw.replace(b"f:1,0,2", b"f:1,0,ff"), "outside its vertices"),
    (lambda raw: raw.replace(b"v:0/0/0", b"v:0/0"), "not a list of 3 numbers"),
])
def test_rejects_broken_text_files(change, message):
    with pytest.raises(AwdError, match=message):
        awd.parse(change(text_file()))


def test_an_unreadable_matrix_becomes_no_transform():
    raw = text_file().replace(b"0,1,0,0,0,0,1,0,0,0,0,1,0", b"0,1,0,0,x,0,1,0,0,0,0,1,0")
    np.testing.assert_allclose(awd.parse(raw).nodes[0].matrix, np.eye(4))


# --- texture images, both sides and levels -----------------------------------

def test_objects_name_their_texture_image(tmp_path):
    from PIL import Image
    Image.new("RGB", (2, 2), (10, 200, 30)).save(tmp_path / "hull.png")
    quad = {"positions": QUAD_POSITIONS, "uvs": QUAD_UVS, "faces": QUAD_FACES}
    raw = text_file([{"name": "hull", "image": "images/hull.png", **quad},
                     {"name": "twin", "image": "images/hull.png", **quad},
                     {"name": "leaf", "image": "", "both_sides": True, **quad},
                     {"name": "bare", "image": "", **quad}])
    scene = awd.parse(raw)
    hull, twin, leaf, bare = scene.nodes
    assert hull.material_ids == twin.material_ids and bare.material_ids == []
    [material] = [scene.materials[i] for i in hull.material_ids]
    assert (material.name, material.both_sides) == ("hull", False)
    assert scene.textures[material.textures["diffuse"]].url == "images/hull.png"
    [sheet] = [scene.materials[i] for i in leaf.material_ids]
    assert sheet.both_sides and sheet.textures == {} and sheet.name == "material"
    # ids of materials and textures stay clear of those of nodes and geometries
    taken = {n.id for n in scene.nodes} | set(scene.geometries)
    assert not taken & (set(scene.materials) | set(scene.textures))

    path = tmp_path / "ship.awd"
    path.write_bytes(raw)
    model = build_model(awd.read(path), path, ConvertOptions())
    by_name = {m.name: m for m in model.materials}
    assert by_name["hull"].images["base_color"].getpixel((0, 0))[:3] == (10, 200, 30)
    assert by_name["material"].double_sided and not by_name["hull"].double_sided


def test_plain_files_do_not_read_a_texture_field():
    """Without ``#f:2`` the thirteenth field is not a texture image."""
    raw = text_file().replace(b"false,0,0,0\n", b"false,0,0,0,stray.png\n")
    scene = awd.parse(raw)
    assert b"stray.png" in raw
    assert scene.materials == {} and scene.nodes[0].material_ids == []


def test_a_level_gives_every_face_its_texture():
    positions = QUAD_POSITIONS + [(x, y, 1) for x, y, _ in QUAD_POSITIONS]
    faces = [*QUAD_FACES, (5, 4, 6, 1, 0, 2), (6, 4, 7, 2, 0, 3)]
    level = {"name": "room", "positions": positions, "uvs": QUAD_UVS, "faces": faces}
    scene = awd.parse(text_file([{**level, "materials": [1, 0, 0, 1]}],
                                images=["wall.jpg", "textures/floor.jpg"]))
    [room] = scene.nodes
    subs = scene.geometries[room.geometry_id].subs
    assert [sub.triangle_count for sub in subs] == [2, 2]
    urls = [scene.textures[scene.materials[i].textures["diffuse"]].url for i in room.material_ids]
    assert urls == ["wall.jpg", "textures/floor.jpg"]
    assert [scene.materials[i].name for i in room.material_ids] == ["wall", "floor"]
    # the first part holds the faces of image 0: the second and the third face
    assert subs[0].vertex_count == 6

    # a list that does not fit the faces is not used
    scene = awd.parse(text_file([{**level, "materials": [0, 1]}], images=["wall.jpg"]))
    assert len(scene.geometries[scene.nodes[0].geometry_id].subs) == 1
    assert scene.nodes[0].material_ids == []
    # an image the file does not list leaves its faces without a material of their own
    scene = awd.parse(text_file([{**level, "materials": [0, 0, 5, 5]}], images=["wall.jpg"]))
    wall, other = (scene.materials[i] for i in scene.nodes[0].material_ids)
    assert "diffuse" in wall.textures and other.textures == {}
