"""Skeletons: reading them, and writing glTF skins and joint animations."""
import json
import struct

import numpy as np
import pytest

from awd2gltf import awd
from awd2gltf.build import ConvertOptions, build_model, decompose
from awd2gltf.convert import convert
from awd2gltf.errors import Awd2GltfError
from tests.builders import QUAD_INDICES, QUAD_POSITIONS, AwdBuilder, arm_file, matrix

COMPONENTS = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
SIZES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path):
    raw = path.read_bytes()
    length = struct.unpack_from("<I", raw, 12)[0]
    return json.loads(raw[20:20 + length]), raw[20 + length + 8:]


def accessor(doc, binary, index):
    spec = doc["accessors"][index]
    view = doc["bufferViews"][spec["bufferView"]]
    size = SIZES[spec["type"]]
    values = np.frombuffer(binary, COMPONENTS[spec["componentType"]], spec["count"] * size,
                           view.get("byteOffset", 0) + spec.get("byteOffset", 0))
    return values.reshape(spec["count"], size) if size > 1 else values


def model_of(raw, tmp_path, **options):
    path = tmp_path / "arm.awd"
    path.write_bytes(raw)
    return build_model(awd.read(path), path, ConvertOptions(**options))


def node_named(model, name):
    return next(n for n in model.nodes if n.name == name)


# --- reading ------------------------------------------------------------------

@pytest.mark.parametrize("pad", [0, 1])
def test_reads_skeleton_poses_and_clip(pad):
    scene = awd.parse(arm_file(pad=pad))
    [skeleton] = scene.skeletons.values()
    assert [(j.name, j.parent) for j in skeleton.joints] == [("shoulder", -1), ("elbow", 0)]
    np.testing.assert_allclose(skeleton.joints[1].inverse_bind[:3, 3], (-1, 0, -3))

    [clip] = scene.skeleton_clips
    assert (clip.name, clip.looping, clip.stitch) == ("wave", False, False)
    assert clip.durations == [100, 200, 100] and clip.joint_count == 2
    assert clip.duration_ms == 300          # the last frame is where it stops
    np.testing.assert_allclose(clip.frames[1][1][:3, 3], (1, 2, 3))
    assert clip.skeleton_id == skeleton.id

    [node] = scene.nodes
    assert node.skeleton_id == skeleton.id
    [sub] = scene.geometries[node.geometry_id].subs
    assert sub.joint_indices.tolist() == [[0], [1], [1], [0]]
    assert sub.joint_weights.tolist() == [[1.0]] * 4
    assert scene.skipped == {}


def test_a_looping_clip_runs_through_all_its_frames():
    [clip] = awd.parse(arm_file(looping=True, stitch=True)).skeleton_clips
    assert clip.duration_ms == 400


def test_skeleton_is_found_without_an_animator():
    scene = awd.parse(arm_file(animator=False))
    [skeleton] = scene.skeletons.values()
    assert scene.nodes[0].skeleton_id == skeleton.id
    assert scene.skeleton_clips[0].skeleton_id == skeleton.id


def test_clips_that_fit_no_skeleton_are_left_out():
    awd_file = AwdBuilder()
    awd_file.skeleton("rig", [("only", -1, matrix())])
    pose = awd_file.skeleton_pose("pose", [matrix(), matrix(), matrix()])
    awd_file.skeleton_clip("three joints", [pose])
    awd_file.skeleton_clip("no poses", [99])
    assert awd.parse(awd_file.build()).skeleton_clips == []


def test_a_joint_cannot_hang_from_a_later_joint():
    awd_file = AwdBuilder()
    awd_file.skeleton("rig", [("a", 1, matrix()), ("", 0, matrix())])
    [skeleton] = awd.parse(awd_file.build()).skeletons.values()
    assert [(j.name, j.parent) for j in skeleton.joints] == [("a", -1), ("joint_1", 0)]


def test_a_vertex_animator_names_no_skeleton():
    awd_file = AwdBuilder()
    geo = awd_file.geometry("g", QUAD_POSITIONS, QUAD_INDICES)
    mesh = awd_file.mesh("m", geo)
    skeleton = awd_file.skeleton("rig", [("a", -1, matrix())])
    awd_file.animator("vertices", awd_file.animation_set("set", []), [mesh],
                      skeleton=skeleton, kind=2)
    [node] = awd.parse(awd_file.build()).nodes
    assert node.skeleton_id is None


# --- building -----------------------------------------------------------------

def test_skin_and_joints(tmp_path):
    model = model_of(arm_file(), tmp_path)
    [skin] = model.skins
    armature = model.nodes[skin.root]
    assert (skin.name, armature.name) == ("rig", "rig_armature")
    assert [model.nodes[j].name for j in skin.joints] == ["shoulder", "elbow"]

    # the armature stands where the mesh stands, and holds the joints
    mesh_node = node_named(model, "arm")
    assert mesh_node.skin == 0
    np.testing.assert_allclose(armature.matrix, mesh_node.matrix)
    assert armature.children == [skin.joints[0]]
    assert model.nodes[skin.joints[0]].children == [skin.joints[1]]

    # mirrored like everything else: z changes sign
    np.testing.assert_allclose(node_named(model, "elbow").matrix[:3, 3], (1, 0, -3), atol=1e-6)
    np.testing.assert_allclose(skin.inverse_bind[1][:3, 3], (-1, 0, 3), atol=1e-6)

    [prim] = model.meshes[mesh_node.mesh].primitives
    assert prim.joints.dtype == np.uint16
    assert prim.joints.tolist() == [[0, 0, 0, 0], [1, 0, 0, 0], [1, 0, 0, 0], [0, 0, 0, 0]]
    np.testing.assert_allclose(prim.weights, [[1, 0, 0, 0]] * 4)


def test_skeleton_clip_becomes_joint_tracks(tmp_path):
    model = model_of(arm_file(), tmp_path)
    [animation] = model.animations
    assert animation.name == "wave" and animation.weights is None
    np.testing.assert_allclose(animation.times, [0, 0.1, 0.3])
    shoulder, elbow = animation.tracks
    assert [model.nodes[t.node].name for t in animation.tracks] == ["shoulder", "elbow"]
    np.testing.assert_allclose(elbow.translations, [(1, 0, -3), (1, 2, -3), (1, 0, -3)], atol=1e-6)
    np.testing.assert_allclose(elbow.rotations, [(0, 0, 0, 1)] * 3, atol=1e-6)
    np.testing.assert_allclose(shoulder.translations, 0, atol=1e-6)
    assert elbow.scales is None


def test_only_a_stitched_loop_returns_to_its_first_frame(tmp_path):
    [looping] = model_of(arm_file(looping=True), tmp_path).animations
    np.testing.assert_allclose(looping.times, [0, 0.1, 0.3])
    [stitched] = model_of(arm_file(looping=True, stitch=True), tmp_path).animations
    np.testing.assert_allclose(stitched.times, [0, 0.1, 0.3, 0.4])
    np.testing.assert_allclose(stitched.tracks[1].translations[-1], (1, 0, -3), atol=1e-6)


def test_animation_options(tmp_path):
    still = model_of(arm_file(), tmp_path, animations=False)
    assert still.animations == [] and len(still.skins) == 1
    assert len(model_of(arm_file(), tmp_path, clips=("wave",)).animations) == 1
    with pytest.raises(Awd2GltfError, match="no animation named walk"):
        model_of(arm_file(), tmp_path, clips=("walk",))


def test_scale_reaches_joints_and_tracks(tmp_path):
    model = model_of(arm_file(), tmp_path, scale=2.0)
    [skin] = model.skins
    np.testing.assert_allclose(skin.inverse_bind[1][:3, 3], (-2, 0, 6), atol=1e-6)
    np.testing.assert_allclose(node_named(model, "elbow").matrix[:3, 3], (2, 0, -6), atol=1e-6)
    np.testing.assert_allclose(model.animations[0].tracks[1].translations[1], (2, 4, -6),
                               atol=1e-6)


def two_arms(second_offset):
    awd_file = AwdBuilder()
    geo = awd_file.geometry("g", QUAD_POSITIONS, QUAD_INDICES,
                            joints=[0, 0, 0, 0], weights=[1, 1, 1, 1])
    first = awd_file.mesh("left", geo)
    second = awd_file.mesh("right", geo, transform=matrix(second_offset))
    skeleton = awd_file.skeleton("null", [("root", -1, matrix())])
    awd_file.animator("a", awd_file.animation_set("s", []), [first, second], skeleton=skeleton)
    return awd_file.build()


def test_meshes_in_one_place_share_an_armature(tmp_path):
    together = model_of(two_arms((0, 0, 0)), tmp_path)
    assert len(together.skins) == 1
    assert [n.skin for n in together.nodes if n.mesh is not None] == [0, 0]
    # a skeleton with a placeholder name borrows the name of its mesh
    assert together.skins[0].name == "left"

    apart = model_of(two_arms((4, 0, 0)), tmp_path)
    assert len(apart.skins) == 2
    assert [n.skin for n in apart.nodes if n.mesh is not None] == [0, 1]


def test_weights_keep_the_four_strongest_joints(tmp_path):
    awd_file = AwdBuilder()
    joints = [(f"j{i}", -1, matrix()) for i in range(5)]
    geo = awd_file.geometry(
        "g", QUAD_POSITIONS, QUAD_INDICES,
        joints=[0, 1, 2, 3, 4] * 4,
        weights=[1, 2, 3, 4, 10] + [0, 0, 0, 0, 0] + [1, 0, 0, 0, 5] + [-1, 1, 0, 0, 0])
    awd_file.mesh("m", geo)
    awd_file.skeleton("rig", joints)
    [prim] = model_of(awd_file.build(), tmp_path).meshes[0].primitives
    assert prim.joints[0].tolist() == [4, 3, 2, 1]
    np.testing.assert_allclose(prim.weights[0], np.array([10, 4, 3, 2]) / 19)
    # nothing holds the second vertex, so the first joint does
    assert prim.joints[1].tolist() == [0, 0, 0, 0] and prim.weights[1].tolist() == [1, 0, 0, 0]
    assert prim.joints[2].tolist() == [4, 0, 0, 0]
    np.testing.assert_allclose(prim.weights[2], [5 / 6, 1 / 6, 0, 0])
    # weights below zero count for nothing
    assert prim.joints[3].tolist() == [1, 0, 0, 0] and prim.weights[3].tolist() == [1, 0, 0, 0]
    np.testing.assert_allclose(prim.weights.sum(axis=1), 1)


def test_a_mesh_needs_a_skeleton_with_all_its_joints(tmp_path):
    awd_file = AwdBuilder()
    geo = awd_file.geometry("g", QUAD_POSITIONS, QUAD_INDICES,
                            joints=[0, 0, 0, 7], weights=[1, 1, 1, 1])
    awd_file.mesh("m", geo)
    awd_file.skeleton("rig", [("a", -1, matrix())])
    model = model_of(awd_file.build(), tmp_path)
    assert model.skins == [] and model.meshes[0].primitives[0].joints is None


def test_decompose_takes_a_matrix_apart():
    angle = np.radians(90)
    turn = np.array([[np.cos(angle), -np.sin(angle), 0, 0],
                     [np.sin(angle), np.cos(angle), 0, 0],
                     [0, 0, 1, 0], [0, 0, 0, 1]])
    matrix4 = turn @ np.diag([2.0, 3.0, 4.0, 1.0])
    matrix4[:3, 3] = (5, 6, 7)
    translation, rotation, scale = decompose(matrix4)
    np.testing.assert_allclose(translation, (5, 6, 7))
    np.testing.assert_allclose(scale, (2, 3, 4))
    np.testing.assert_allclose(rotation, (0, 0, np.sin(angle / 2), np.cos(angle / 2)), atol=1e-9)


# --- writing ------------------------------------------------------------------

def trs(node, key=None):
    matrix4 = np.eye(4)
    x, y, z, w = (key or {}).get("rotation", node.get("rotation", (0, 0, 0, 1)))
    matrix4[:3, :3] = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                       [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                       [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    matrix4[:3, 3] = (key or {}).get("translation", node.get("translation", (0, 0, 0)))
    return matrix4


def test_glb_carries_the_skin_and_plays_it(tmp_path):
    source = tmp_path / "arm.awd"
    source.write_bytes(arm_file())
    result = convert(source, tmp_path / "arm.glb")
    assert result.summary()["animations"] == ["wave"]
    doc, binary = read_glb(result.files[0])
    names = [n["name"] for n in doc["nodes"]]

    [skin] = doc["skins"]
    assert [names[j] for j in skin["joints"]] == ["shoulder", "elbow"]
    assert names[skin["skeleton"]] == "rig_armature"
    inverse_bind = accessor(doc, binary, skin["inverseBindMatrices"]).reshape(-1, 4, 4)
    inverse_bind = inverse_bind.transpose(0, 2, 1)   # glTF stores columns first

    mesh_node = doc["nodes"][names.index("arm")]
    assert mesh_node["skin"] == 0
    attributes = doc["meshes"][mesh_node["mesh"]]["primitives"][0]["attributes"]
    positions = accessor(doc, binary, attributes["POSITION"])
    joints = accessor(doc, binary, attributes["JOINTS_0"])
    weights = accessor(doc, binary, attributes["WEIGHTS_0"])
    assert doc["accessors"][attributes["JOINTS_0"]]["componentType"] == 5123

    # animated nodes are written as translation and rotation, never as a matrix
    [animation] = doc["animations"]
    targets = {(names[c["target"]["node"]], c["target"]["path"]) for c in animation["channels"]}
    assert targets == {("shoulder", "translation"), ("shoulder", "rotation"),
                       ("elbow", "translation"), ("elbow", "rotation")}
    for joint in skin["joints"]:
        assert "matrix" not in doc["nodes"][joint]

    def pose_at(key):
        local = {}
        for channel in animation["channels"]:
            sampler = animation["samplers"][channel["sampler"]]
            values = accessor(doc, binary, sampler["output"])[key]
            local.setdefault(channel["target"]["node"], {})[channel["target"]["path"]] = values
        return local

    def skinned(key):
        """Where the vertices are at one key, worked out the way a viewer does."""
        local = pose_at(key)
        world = {skin["skeleton"]: np.array(doc["nodes"][skin["skeleton"]]["matrix"])
                 .reshape(4, 4).T}
        pending = [skin["skeleton"]]
        while pending:
            parent = pending.pop()
            for child in doc["nodes"][parent].get("children", ()):
                world[child] = world[parent] @ trs(doc["nodes"][child], local.get(child))
                pending.append(child)
        out = np.zeros((len(positions), 3))
        for vertex, point in enumerate(positions):
            for joint, weight in zip(joints[vertex], weights[vertex], strict=True):
                moved = world[skin["joints"][joint]] @ inverse_bind[joint] @ [*point, 1.0]
                out[vertex] += weight * moved[:3]
        return out

    times = accessor(doc, binary, animation["samplers"][0]["input"])
    np.testing.assert_allclose(times, [0, 0.1, 0.3])
    # at rest the mesh is where it would be without a skeleton: 5 back, mirrored
    rest = np.asarray(QUAD_POSITIONS) * (1, 1, -1) + (0, 0, -5)
    np.testing.assert_allclose(skinned(0), rest, atol=1e-6)
    # in the middle the elbow lifts the right edge by two
    np.testing.assert_allclose(skinned(1), rest + [(0, 0, 0), (0, 2, 0), (0, 2, 0), (0, 0, 0)],
                               atol=1e-6)


def test_gltf_and_obj_of_a_skinned_model(tmp_path):
    source = tmp_path / "arm.awd"
    source.write_bytes(arm_file())
    doc = json.loads(convert(source, tmp_path / "arm.gltf").files[0].read_text())
    assert len(doc["skins"]) == 1 and len(doc["animations"]) == 1
    # OBJ has no skeletons: the mesh comes out in its rest pose
    obj = convert(source, tmp_path / "arm.obj").files[0].read_text()
    assert obj.count("\nv ") == 4 and "v 1 1 -5" in obj.replace(".000000", "").replace(".0", "")
