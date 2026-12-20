"""``awd2gltf info``: describing models, textures, effects and images."""
import struct
import zipfile

import pytest
from PIL import Image

from awd2gltf.describe import describe, kind_of, version_label
from awd2gltf.errors import AtfError, Awd2GltfError
from tests.builders import (
    AwdBuilder,
    arm_file,
    atf_raw_file,
    dxt1_block,
    effect_json,
    quad_file,
    text_file,
)


@pytest.mark.parametrize(("version", "label"), [((2, 1), "2.1"), ((ord("c"), 0), "c.0")])
def test_version_label(version, label):
    assert version_label(version) == label


def test_kind_by_extension_and_content(tmp_path):
    for name in ("a.awd", "a.atf", "a.png", "a.jpeg", "a.awp", "a.zip"):
        (tmp_path / name).write_bytes(b"")
    assert [kind_of(tmp_path / n) for n in ("a.awd", "a.atf", "a.png", "a.jpeg", "a.awp",
                                            "a.zip")] == ["awd", "atf", "image", "image",
                                                          "effect", "effect"]
    (tmp_path / "model.bin").write_bytes(quad_file())
    (tmp_path / "texture.bin").write_bytes(atf_raw_file(2, 4, 4, dxt1_block(0, 0, [0] * 16)))
    (tmp_path / "other.bin").write_bytes(b"hello")
    assert kind_of(tmp_path / "model.bin") == "awd"
    assert kind_of(tmp_path / "texture.bin") == "atf"
    assert kind_of(tmp_path / "other.bin") == "unknown"
    assert kind_of(tmp_path / "missing.bin") == "unknown"


def test_describe_awd(tmp_path):
    builder = AwdBuilder()
    geo = builder.geometry("tri", [0, 0, 0, 1, 0, 0, 0, 1, 0], [0, 1, 2])
    tex = builder.texture("skin", url="skin.png")
    mat = builder.material("paint", diffuse=tex)
    group = builder.container("group")
    builder.mesh("tri", geo, [mat], parent=group)
    builder.unknown(41)                         # a light: counted, not read
    path = tmp_path / "ship.awd"
    path.write_bytes(builder.build())
    Image.new("RGB", (4, 4)).save(tmp_path / "ship.png")

    info = describe(path)
    assert info["type"] == "awd" and info["version"] == "2.1"
    assert (info["vertices"], info["triangles"]) == (3, 1)
    assert info["bounds"] == [[0.0, 0.0, 0.0], [1.0, 1.0, 0.0]]
    assert [(n["name"], n["depth"], n["mesh"], n["vertices"]) for n in info["nodes"]] == \
        [("group", 0, False, 0), ("tri", 1, True, 3)]
    assert info["nodes"][1]["materials"] == ["paint"]
    assert info["materials"] == [{"name": "paint", "type": "texture", "blend": "normal",
                                  "methods": [], "linked_textures": {"diffuse": "skin.png"}}]
    assert info["textures"] == {"diffuse": str(tmp_path / "ship.png")}
    assert info["skipped_blocks"] == {"light": 1}
    assert info["skeletons"] == [] and not info["nodes"][1]["skinned"]


def test_describe_animation(tmp_path):
    path = tmp_path / "quad.awd"
    path.write_bytes(quad_file(animated=True))
    [clip] = describe(path)["animations"]
    assert clip["frames"] > 1 and clip["duration_ms"] > 0 and clip["type"] == "vertex"


def test_describe_skeleton(tmp_path):
    path = tmp_path / "arm.awd"
    path.write_bytes(arm_file())
    info = describe(path)
    assert info["skeletons"] == [{"name": "rig", "joints": 2}]
    assert info["nodes"][0]["skinned"]
    assert info["animations"] == [{"name": "wave", "type": "skeleton", "frames": 3,
                                   "duration_ms": 300, "looping": False}]
    assert info["skipped_blocks"] == {}


def test_describe_text_file(tmp_path):
    path = tmp_path / "old.awd"
    path.write_bytes(text_file())
    info = describe(path)
    assert info["type"] == "awd" and info["version"] == "1.2"
    assert (info["vertices"], info["triangles"]) == (4, 2)
    assert info["metadata"]["generator"] == "Prefab3D"


def test_describe_atf(tmp_path):
    path = tmp_path / "t.atf"
    path.write_bytes(atf_raw_file(2, 8, 4, dxt1_block(0, 0, [0] * 16) * 2))
    info = describe(path)
    assert info["type"] == "atf" and (info["width"], info["height"]) == (8, 4)


def test_describe_unreadable_atf(tmp_path):
    from awd2gltf.describe import describe_atf
    with pytest.raises(AtfError, match="cannot read"):
        describe_atf(tmp_path / "missing.atf")


def test_describe_image(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGBA", (6, 3)).save(path)
    assert describe(path) == {"file": str(path), "type": "image", "format": "PNG",
                              "width": 6, "height": 3, "mode": "RGBA"}


def test_describe_effect_and_archive(tmp_path):
    Image.new("RGBA", (2, 2)).save(tmp_path / "spark.png")
    awp_path = tmp_path / "boom.awp"
    awp_path.write_text(effect_json("spark.png", count=5))
    info = describe(awp_path)
    assert info["type"] == "effect" and info["name"] == "boom"
    assert info["layers"] == [{"name": "sparks", "particles": 5, "texture": "spark.png",
                               "blend": "add", "found": True, "unknown_nodes": []}]

    archive = tmp_path / "pack.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a.awp", effect_json("nowhere.png"))
    info = describe(archive)
    assert info["effects"] == ["a.awp"] and info["layers"][0]["found"] is False


def test_describe_rejects_unknown_files(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_bytes(struct.pack("<I", 7))
    with pytest.raises(Awd2GltfError, match="not an AWD model"):
        describe(path)
