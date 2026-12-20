"""Lights, cameras, sky boxes, texture projectors, methods and UV animations."""
import io
import json
import struct

import numpy as np
import pytest
from PIL import Image

from awd2gltf import awd
from awd2gltf.build import ConvertOptions, build_model, uv_transform
from awd2gltf.cli import main
from awd2gltf.convert import convert
from awd2gltf.describe import describe
from awd2gltf.errors import Awd2GltfError
from awd2gltf.gltf import read_glb_json
from tests.builders import QUAD_INDICES, QUAD_POSITIONS, QUAD_UVS, AwdBuilder, matrix

LOOK_DOWN = [1, 0, 0, 0, 0, 1, 0, -1, 0, 0, 500, 0]     # +Z of the object points down


def f32(value: float) -> bytes:
    return struct.pack("<f", value)


def u32(value: int) -> bytes:
    return struct.pack("<I", value)


def png(colour, size: int = 4, corner=None) -> bytes:
    image = Image.new("RGB", (size, size), colour)
    if corner is not None:
        image.putpixel((0, 0), corner)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def quad(builder: AwdBuilder, name: str = "quad", materials=()) -> int:
    geometry = builder.geometry(f"{name}_geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    return builder.mesh(name, geometry, list(materials))


def textured(builder: AwdBuilder, name: str = "paint", **material) -> int:
    texture = builder.texture(f"{name}_image", data=png((200, 40, 40)))
    return builder.material(name, diffuse=texture, **material)


def model_of(builder: AwdBuilder, tmp_path, **options):
    path = tmp_path / "scene.awd"
    path.write_bytes(builder.build())
    return build_model(awd.read(path), path, ConvertOptions(**options))


def glb_of(builder: AwdBuilder, tmp_path, **options) -> dict:
    path = tmp_path / "scene.awd"
    path.write_bytes(builder.build())
    convert(path, tmp_path / "scene.glb", "glb", ConvertOptions(**options))
    return read_glb_json(tmp_path / "scene.glb")


# --- lights -----------------------------------------------------------------

def test_point_light_is_read():
    builder = AwdBuilder()
    builder.light("lamp", transform=matrix((10, 20, 30)), props={
        1: f32(200.0), 2: f32(600.0), 3: u32(0xFF40A0FF), 4: f32(0.5), 5: f32(2.0),
        7: u32(0x102030), 8: f32(0.25), 9: bytes([1])})
    [light] = awd.parse(builder.build()).lights
    assert (light.name, light.kind) == ("lamp", "point")
    assert (light.radius, light.fall_off) == (200.0, 600.0)
    assert light.color == 0x40A0FF and light.ambient_color == 0x102030
    assert (light.diffuse, light.specular, light.ambient) == (2.0, 0.5, 0.25)
    assert light.casts_shadows
    assert light.matrix[:3, 3].tolist() == [10.0, 20.0, 30.0]


def test_directional_light_is_aimed_by_its_direction():
    builder = AwdBuilder()
    builder.light("sun", kind=2, transform=matrix((1, 2, 3)), wide=True,
                  props={21: f32(-1.0), 22: f32(-1.0), 23: f32(1.0)})
    builder.light("noon", kind=2, props={21: f32(0.0), 22: f32(-2.0), 23: f32(0.0)})
    builder.light("lost", kind=2, props={21: f32(0.0), 22: f32(0.0), 23: f32(0.0)})
    sun, noon, lost = awd.parse(builder.build()).lights
    assert sun.kind == "directional" and sun.direction == (-1.0, -1.0, 1.0)
    assert np.allclose(sun.matrix[:3, 2], np.array([-1, -1, 1]) / np.sqrt(3))
    assert np.allclose(sun.matrix[:3, :3] @ sun.matrix[:3, :3].T, np.eye(3))    # a pure turn
    assert sun.matrix[:3, 3].tolist() == [1.0, 2.0, 3.0]
    assert np.allclose(noon.matrix[:3, 2], [0, -1, 0])       # straight down still has an up
    assert np.allclose(np.linalg.det(noon.matrix[:3, :3]), 1.0)
    assert np.allclose(lost.matrix[:3, 2], np.array([0, -1, 1]) / np.sqrt(2))   # no direction


def test_lights_reach_the_gltf(tmp_path):
    builder = AwdBuilder()
    builder.light("sun", kind=2, props={3: u32(0xFF8000), 5: f32(1.5),
                                        21: f32(0.0), 22: f32(0.0), 23: f32(1.0)})
    builder.light("lamp", transform=matrix((1, 2, 3)),
                  props={1: f32(200.0), 2: f32(600.0), 4: f32(0.5), 9: bytes([1])})
    quad(builder)
    gltf = glb_of(builder, tmp_path)
    assert "KHR_lights_punctual" in gltf["extensionsUsed"]
    sun, lamp = gltf["extensions"]["KHR_lights_punctual"]["lights"]
    assert sun == {"name": "sun", "type": "directional", "intensity": 1.5,
                   "color": [1.0, pytest.approx(0.501961, abs=1e-6), 0.0]}
    assert lamp["type"] == "point" and lamp["range"] == 600.0 and lamp["intensity"] == 1.0
    nodes = {node["name"]: node for node in gltf["nodes"]}
    assert nodes["sun"]["extensions"] == {"KHR_lights_punctual": {"light": 0}}
    # a light that shines along +Z in Away3D shines along -Z of its glTF node
    assert "matrix" not in nodes["sun"]            # it needs no turn at all
    assert nodes["lamp"]["matrix"][12:15] == [1.0, 2.0, -3.0]
    assert nodes["lamp"]["extras"]["awd2gltf_light"] == {
        "diffuse": 1.0, "specular": 0.5, "ambient": 0.0, "ambientColor": [1.0, 1.0, 1.0],
        "castsShadows": True, "radius": 200.0, "fallOff": 600.0}
    assert "radius" not in nodes["sun"]["extras"]["awd2gltf_light"]


def test_a_light_of_an_unknown_kind_is_counted_as_skipped():
    builder = AwdBuilder()
    builder.light("odd", kind=7)
    builder.block(41, b"\x00\x01")                 # cut short
    quad(builder)
    scene = awd.parse(builder.build())
    assert scene.lights == [] and scene.skipped == {41: 2}
    assert [node.name for node in scene.nodes] == ["quad"]


def test_light_pickers_name_the_lights_of_a_material(tmp_path):
    builder = AwdBuilder()
    sun = builder.light("sun", kind=2)
    lamp = builder.light("lamp")
    picker = builder.light_picker("lights", [lamp, sun, 999])
    quad(builder, materials=[builder.material("lit", color=0x808080, props={22: u32(picker)}),])
    quad(builder, "plain", [builder.material("free", color=0x808080)])
    scene = awd.parse(builder.build())
    assert scene.light_pickers[picker].light_ids == [lamp, sun, 999]
    gltf = glb_of(builder, tmp_path)
    lit, free = gltf["materials"]
    assert lit["extras"]["awd2gltf_lights"] == ["lamp", "sun"]
    assert "awd2gltf_lights" not in free.get("extras", {})


def test_a_command_puts_a_light_somewhere_else():
    builder = AwdBuilder()
    holder = builder.container("holder", transform=matrix((100, 0, 0)))
    lamp = builder.light("lamp")
    sun = builder.light("sun", kind=2, props={21: f32(1.0), 22: f32(0.0), 23: f32(0.0)})
    builder.command("place lamp", lamp, parent=holder, transform=matrix((0, 50, 0)))
    builder.command("place sun", sun, transform=matrix((7, 8, 9)))
    builder.command("nothing", 4242)               # an object the file does not have
    builder.command("other", lamp, kind=2)         # a command this library does not know
    scene = awd.parse(builder.build())
    lamp_light, sun_light = scene.lights
    assert lamp_light.parent_id == holder
    assert scene.world_matrix(lamp_light)[:3, 3].tolist() == [100.0, 50.0, 0.0]
    assert sun_light.matrix[:3, 3].tolist() == [7.0, 8.0, 9.0]
    assert np.allclose(sun_light.matrix[:3, 2], [1, 0, 0])      # still aimed by its direction
    assert scene.skipped == {253: 1}


# --- cameras ----------------------------------------------------------------

def test_cameras_are_read():
    builder = AwdBuilder()
    builder.camera("main", transform=matrix((0, 60, -400)), lens_props={101: f32(50.0)},
                   props={101: f32(10.0), 102: f32(5000.0)}, active=True)
    builder.camera("top", lens=5002, lens_props={101: f32(400.0)}, transform=LOOK_DOWN)
    builder.camera("side", lens=5003, lens_props={101: f32(-100.0), 102: f32(300.0),
                                                  103: f32(-50.0), 104: f32(150.0)})
    builder.camera("odd", lens=5999)
    scene = awd.parse(builder.build())
    main_camera, top, side = scene.cameras
    assert main_camera.projection == "perspective" and main_camera.active
    assert (main_camera.fov, main_camera.near, main_camera.far) == (50.0, 10.0, 5000.0)
    assert (top.projection, top.height, top.active) == ("orthographic", 400.0, False)
    assert (top.near, top.far) == (20.0, 3000.0)
    assert side.bounds == (-100.0, 300.0, -50.0, 150.0) and side.height == 200.0
    assert scene.skipped == {42: 1}


def test_cameras_reach_the_gltf(tmp_path):
    builder = AwdBuilder()
    builder.camera("main", transform=matrix((0, 60, -400)), lens_props={101: f32(50.0)},
                   props={101: f32(10.0), 102: f32(5000.0)}, active=True)
    builder.camera("top", lens=5002, lens_props={101: f32(400.0)}, transform=LOOK_DOWN)
    builder.camera("side", lens=5003, lens_props={101: f32(-100.0), 102: f32(300.0),
                                                  103: f32(-50.0), 104: f32(150.0)})
    builder.camera("broken", props={101: f32(0.0), 102: f32(-5.0)})
    quad(builder)
    gltf = glb_of(builder, tmp_path)
    main_camera, top, side, broken = gltf["cameras"]
    assert main_camera == {"name": "main", "type": "perspective", "extras": {"awd2gltf_active": True},
                           "perspective": {"yfov": pytest.approx(np.radians(50.0), abs=1e-6),
                                           "znear": 10.0, "zfar": 5000.0}}
    assert top == {"name": "top", "type": "orthographic",
                   "orthographic": {"xmag": 200.0, "ymag": 200.0, "znear": 20.0, "zfar": 3000.0}}
    assert (side["orthographic"]["xmag"], side["orthographic"]["ymag"]) == (200.0, 100.0)
    assert broken["perspective"]["znear"] == 0.1 and broken["perspective"]["zfar"] == 100.0
    nodes = {node["name"]: node for node in gltf["nodes"]}
    assert nodes["main"]["camera"] == 0
    assert nodes["main"]["matrix"][12:15] == [0.0, 60.0, 400.0]
    # looking down: the view axis (-Z of the glTF node) points along -Y
    top_matrix = np.array(nodes["top"]["matrix"]).reshape(4, 4).T
    assert np.allclose(top_matrix[:3, :3] @ [0, 0, -1], [0, -1, 0])
    # an off-centre view is a centred one, seen from the middle of its bounds
    assert nodes["side"]["matrix"][12:15] == [100.0, 50.0, 0.0]


def test_scale_reaches_lights_and_cameras(tmp_path):
    builder = AwdBuilder()
    builder.light("lamp", transform=matrix((10, 0, 0)), props={1: f32(200.0), 2: f32(600.0)})
    builder.camera("main", transform=matrix((0, 0, -400)),
                   props={101: f32(10.0), 102: f32(5000.0)})
    builder.camera("top", lens=5002, lens_props={101: f32(400.0)})
    quad(builder)
    model = model_of(builder, tmp_path, scale=0.1)
    [lamp] = model.lights
    assert (lamp.radius, lamp.fall_off) == pytest.approx((20.0, 60.0))
    main_camera, top = model.cameras
    assert (main_camera.znear, main_camera.zfar) == pytest.approx((1.0, 500.0))
    assert (top.xmag, top.ymag) == pytest.approx((20.0, 20.0))
    places = {node.name: node.matrix[:3, 3].tolist() for node in model.nodes}
    assert places["lamp"] == pytest.approx([1.0, 0.0, 0.0])
    assert places["main"] == pytest.approx([0.0, 0.0, 40.0])


# --- texture projectors -----------------------------------------------------

def test_texture_projectors_become_named_empties(tmp_path):
    builder = AwdBuilder()
    slide = builder.texture("slide", url="slide.png")
    builder.projector("beamer", slide, transform=matrix((1, 2, 3)), aspect=1.5, fov=40.0)
    builder.projector("blind", 77)
    quad(builder)
    [projector, _blind] = awd.parse(builder.build()).projectors
    assert (projector.texture_id, projector.aspect_ratio, projector.fov) == (slide, 1.5, 40.0)
    nodes = {node["name"]: node for node in glb_of(builder, tmp_path)["nodes"]}
    assert nodes["beamer"]["extras"]["awd2gltf_projector"] == {
        "texture": "slide.png", "aspectRatio": 1.5, "fieldOfView": 40.0}
    assert nodes["beamer"]["matrix"][12:15] == [1.0, 2.0, -3.0]
    assert nodes["blind"]["extras"]["awd2gltf_projector"]["texture"] is None


# --- sky boxes --------------------------------------------------------------

SKY = {"posx": (255, 0, 0), "negx": (128, 0, 0), "posy": (0, 255, 0), "negy": (0, 128, 0),
       "posz": (0, 0, 255), "negz": (0, 0, 128)}


def test_cube_textures_are_read():
    builder = AwdBuilder()
    linked = builder.cube_texture("sky", urls=[f"{face}.png" for face in SKY])
    packed = builder.cube_texture("", images=[png(colour) for colour in SKY.values()])
    builder.sky_box("heaven", linked)
    scene = awd.parse(builder.build())
    assert [face.url for face in scene.cube_textures[linked].faces] == [f"{f}.png" for f in SKY]
    assert [face.name for face in scene.cube_textures[linked].faces][:2] == ["sky_posx", "sky_negx"]
    assert all(face.data for face in scene.cube_textures[packed].faces)
    assert scene.cube_textures[packed].faces[0].name == "posx"
    [sky] = scene.sky_boxes
    assert (sky.name, sky.cube_texture_id) == ("heaven", linked)


def test_sky_box_faces_are_laid_out_for_gltf(tmp_path):
    """Away3D's +X is glTF's +X, but its +Z is glTF's -Z: the side faces swap
    places and the top and the bottom turn by half."""
    builder = AwdBuilder()
    images = [png(colour, corner=(255, 255, 255)) for colour in SKY.values()]
    images[3] = png(SKY["negy"], size=8, corner=(255, 255, 255))    # one face is larger
    builder.sky_box("heaven", builder.cube_texture("sky", images=images))
    quad(builder)
    sky = model_of(builder, tmp_path).skybox
    assert sky.name == "heaven"
    assert {face.size for face in sky.faces} == {(8, 8)}
    middle = [face.getpixel((1, 6)) for face in sky.faces]
    assert np.allclose(middle, [SKY["negx"], SKY["posx"], SKY["posy"], SKY["negy"],
                                SKY["negz"], SKY["posz"]], atol=3)   # enlarging blurs a little
    assert sky.faces[3].getpixel((7, 7)) == (255, 255, 255)       # turned by half
    assert sky.faces[3].getpixel((0, 0)) == SKY["negy"]
    assert sky.faces[0].getpixel((0, 0))[1] > 200                 # the sides are not turned


def test_sky_box_reaches_every_gltf_form(tmp_path):
    builder = AwdBuilder()
    cube = builder.cube_texture("sky", images=[png(colour) for colour in SKY.values()])
    builder.sky_box("", cube)
    quad(builder, materials=[textured(builder)])
    gltf = glb_of(builder, tmp_path)
    assert gltf["scenes"][0]["extras"]["awd2gltf_skybox"] == {
        "name": "sky", "textures": [1, 2, 3, 4, 5, 6]}
    assert len(gltf["images"]) == 7 and len(gltf["textures"]) == 7
    convert(tmp_path / "scene.awd", tmp_path / "loose" / "scene.gltf", "gltf")
    written = sorted(p.name for p in (tmp_path / "loose").iterdir())
    assert [name for name in written if "sky" in name] == [
        f"scene_sky_{face}.png" for face in ("negx", "negy", "negz", "posx", "posy", "posz")]
    with Image.open(tmp_path / "loose" / "scene_sky_posx.png") as image:
        assert image.getpixel((1, 1)) == SKY["negx"]            # Away3D's -X side
    convert(tmp_path / "scene.awd", tmp_path / "flat" / "scene.obj", "obj")
    assert not [p for p in (tmp_path / "flat").iterdir() if "sky" in p.name]


def test_sky_boxes_that_cannot_be_shown_are_reported(tmp_path):
    builder = AwdBuilder()
    builder.sky_box("empty", 4242)
    builder.sky_box("far", builder.cube_texture("far", urls=[f"{face}.png" for face in SKY]))
    damaged = [png(colour) for colour in SKY.values()]
    damaged[2] = b"ATF" + bytes(20)
    builder.sky_box("damaged", builder.cube_texture("damaged", images=damaged))
    quad(builder)
    model = model_of(builder, tmp_path)
    assert model.skybox is None
    assert "sky box 'empty' has no cube texture" in model.warnings
    assert "sky box image 'posx.png' not found" in model.warnings
    assert any(w.startswith("sky box image skipped: ") for w in model.warnings)


def test_sky_box_images_are_found_beside_the_file(tmp_path):
    for face, colour in SKY.items():
        Image.new("RGB", (4, 4), colour).save(tmp_path / f"{face}.png")
    builder = AwdBuilder()
    builder.sky_box("far", builder.cube_texture("far", urls=[f"{face}.png" for face in SKY]))
    quad(builder)
    sky = model_of(builder, tmp_path).skybox
    assert sky.faces[1].getpixel((0, 0)) == SKY["posx"]


# --- materials: blend modes and methods -------------------------------------

def test_blend_mode_reaches_the_gltf(tmp_path):
    builder = AwdBuilder()
    quad(builder, "glow", [builder.material("glow", color=0xFFFFFF, props={9: bytes([1])})])
    quad(builder, "odd", [builder.material("odd", color=0xFFFFFF, props={9: bytes([200])})])
    scene = awd.parse(builder.build())
    assert [m.blend_mode for m in scene.materials.values()] == ["add", "normal"]
    glow, odd = glb_of(builder, tmp_path)["materials"]
    assert glow["extras"]["awd2gltf_blend"] == "add"
    assert "awd2gltf_blend" not in odd.get("extras", {})


def test_methods_a_material_can_show_are_used():
    builder = AwdBuilder()
    shade = builder.texture("shade", url="shade.png")
    mask = builder.texture("mask", url="mask.png")
    shared = builder.method("shared tint", 402, {101: f32(0.5), 102: f32(1.0),
                                                 103: f32(0.25), 104: f32(0.0)})
    lamp = builder.light("lamp")
    shadow = builder.shadow_method("soft shadow", lamp, kind=1102)
    builder.material("lit", color=0xFFFFFF, methods=[
        (404, {1: u32(shade)}), (407, {1: u32(mask), 701: bytes([1])}),
        (999, {1: u32(shared)}), (998, {1: u32(shadow)}), (406, {601: u32(0xFF0000)})])
    builder.material("added", color=0xFFFFFF, methods=[
        (54, {1: u32(shade), 401: bytes([1])}),          # an added light map is not occlusion
        (407, {1: u32(4242)}), (999, {1: u32(4242)})])   # blocks the file does not have
    scene = awd.parse(builder.build())
    lit, added = scene.materials.values()
    assert lit.textures == {"ambient": shade, "alpha": mask}
    assert lit.tint == (1.0, 0.25, 0.0, 0.5)
    assert [m.label for m in lit.methods] == [
        "light map", "alpha mask", "colour transform", "dithered shadow", "rim light"]
    assert lit.methods[1].values == {1: mask, 701: True}
    assert lit.methods[2].name == "shared tint"
    assert lit.methods[3].light_id == lamp and scene.methods[shadow].light_id == lamp
    assert added.textures == {} and added.tint is None
    assert added.methods[2].kind == 999              # kept as it stands


def test_a_colour_transform_tints_the_material(tmp_path):
    builder = AwdBuilder()
    material = builder.material("tinted", color=0xFFFFFF, methods=[
        (402, {101: f32(0.5), 102: f32(1.0), 103: f32(0.5), 104: f32(0.0)})])
    quad(builder, materials=[material])
    [out] = model_of(builder, tmp_path).materials
    assert out.base_color == pytest.approx((1.0, 0.5, 0.0, 0.5), abs=0.01)


def test_unknown_methods_have_a_plain_label():
    assert awd.Method(kind=31337).label == "method 31337"


# --- UV animations ----------------------------------------------------------

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
QUARTER_TURN = (0.0, 1.0, -1.0, 0.0, 0.0, 0.0)


def test_uv_clips_are_read():
    builder = AwdBuilder()
    builder.uv_clip("scroll", [IDENTITY, (1, 0, 0, 1, 0.5, 0.25), (1, 0, 0, 1, float("nan"), 0)],
                    durations=[100, 200, 300])
    builder.uv_clip("lost", [(float("inf"), 0, 0, 1, 0, 0)])
    scene = awd.parse(builder.build())
    [clip] = scene.uv_clips
    assert clip.frames == [IDENTITY, (1.0, 0.0, 0.0, 1.0, 0.5, 0.25)]
    assert clip.durations == [100, 200] and clip.mesh_ids == []
    assert scene.skipped == {121: 1}


@pytest.mark.parametrize(("frame", "expected"), [
    (IDENTITY, (0.0, 0.0, 0.0, 1.0, 1.0)),
    ((1, 0, 0, 1, 0.5, -0.25), (0.5, -0.25, 0.0, 1.0, 1.0)),
    # turning and stretching happen about the middle of the texture
    (QUARTER_TURN, (0.0, 1.0, np.pi / 2, 1.0, 1.0)),
    ((2, 0, 0, 4, 0, 0), (-0.5, -1.5, 0.0, 2.0, 4.0)),
])
def test_uv_transform(frame, expected):
    assert uv_transform(frame) == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("frame", [QUARTER_TURN, (0.6, 0.8, -1.6, 1.2, 0.3, 0.1)])
def test_uv_transform_keeps_the_middle_where_away3d_puts_it(frame):
    """``KHR_texture_transform`` moves a point to offset + turn * scale * point."""
    tx, ty, rotation, sx, sy = uv_transform(frame)
    turn = np.array([[np.cos(rotation), np.sin(rotation)], [-np.sin(rotation), np.cos(rotation)]])
    middle = np.array([tx, ty]) + turn @ (np.array([sx, sy]) * 0.5)
    assert middle == pytest.approx([0.5 + frame[4], 0.5 + frame[5]])


def test_uv_animation_reaches_the_gltf(tmp_path):
    builder = AwdBuilder()
    quad(builder, materials=[textured(builder)])
    quad(builder, "bare", [builder.material("grey", color=0x808080)])
    builder.uv_clip("scroll", [IDENTITY, (1, 0, 0, 1, 0.5, 0), (1, 0, 0, 1, 1, 0)],
                    durations=[1000, 1000, 1000])
    builder.uv_clip("still", [QUARTER_TURN])
    gltf = glb_of(builder, tmp_path)
    assert {"KHR_texture_transform", "KHR_animation_pointer"} <= set(gltf["extensionsUsed"])
    paint, grey = gltf["materials"]
    texture = paint["pbrMetallicRoughness"]["baseColorTexture"]
    assert texture["extensions"]["KHR_texture_transform"] == {
        "offset": [0.0, 0.0], "rotation": 0.0, "scale": [1.0, 1.0]}
    assert "baseColorTexture" not in grey["pbrMetallicRoughness"]
    scroll, still = gltf["animations"]
    base = "/materials/0/pbrMetallicRoughness/baseColorTexture/extensions/KHR_texture_transform/"
    assert [c["target"] for c in scroll["channels"]] == [
        {"path": "pointer", "extensions": {"KHR_animation_pointer": {"pointer": base + what}}}
        for what in ("offset", "rotation", "scale")]
    times = gltf["accessors"][scroll["samplers"][0]["input"]]
    assert (times["count"], times["min"], times["max"]) == (3, [0.0], [2.0])
    offsets = gltf["accessors"][scroll["samplers"][0]["output"]]
    assert (offsets["type"], offsets["count"]) == ("VEC2", 3)
    assert gltf["accessors"][scroll["samplers"][1]["output"]]["type"] == "SCALAR"
    assert gltf["accessors"][still["samplers"][0]["input"]]["count"] == 1


def test_uv_animation_moves_only_the_meshes_its_animator_names(tmp_path):
    builder = AwdBuilder()
    first = quad(builder, "first", [textured(builder, "one")])
    quad(builder, "second", [textured(builder, "two")])
    clip = builder.uv_clip("scroll", [IDENTITY, (1, 0, 0, 1, 1, 0)])
    builder.animator("mover", builder.animation_set("moves", [clip]), [first, first], kind=3)
    scene = awd.parse(builder.build())
    assert scene.uv_clips[0].mesh_ids == [first]
    model = model_of(builder, tmp_path)
    [animation] = model.animations
    assert animation.materials == [0] and animation.uv.shape == (2, 5)
    assert [m.uv_animated for m in model.materials] == [True, False]


def test_uv_animation_without_a_texture_is_reported(tmp_path):
    builder = AwdBuilder()
    quad(builder, materials=[builder.material("grey", color=0x808080)])
    builder.uv_clip("scroll", [IDENTITY, (1, 0, 0, 1, 1, 0)])
    model = model_of(builder, tmp_path)
    assert model.animations == []
    assert "UV animation 'scroll' has no textured material to move" in model.warnings


def test_uv_animations_follow_the_animation_options(tmp_path):
    builder = AwdBuilder()
    quad(builder, materials=[textured(builder)])
    builder.uv_clip("scroll", [IDENTITY, (1, 0, 0, 1, 1, 0)])
    assert model_of(builder, tmp_path, animations=False).animations == []
    with pytest.raises(Awd2GltfError, match=r"no animation named other \(available: scroll\)"):
        model_of(builder, tmp_path, clips=["other"])
    assert [a.name for a in model_of(builder, tmp_path, clips=["scroll"]).animations] == ["scroll"]


# --- what the file holds ----------------------------------------------------

def full_scene() -> AwdBuilder:
    builder = AwdBuilder()
    slide = builder.texture("slide", url="slide.png")
    lamp = builder.light("lamp", props={1: f32(200.0), 2: f32(600.0), 3: u32(0x40A0FF),
                                        5: f32(2.0), 9: bytes([1])})
    builder.light("sun", kind=2)
    builder.camera("main", lens_props={101: f32(50.0)}, active=True)
    builder.camera("top", lens=5002, lens_props={101: f32(400.0)})
    builder.camera("side", lens=5003)
    builder.projector("beamer", slide)
    builder.sky_box("heaven", builder.cube_texture("sky", urls=[f"{f}.png" for f in SKY]))
    builder.sky_box("nowhere", 4242)
    material = builder.material("glow", color=0xFFFFFF, props={9: bytes([1])},
                                methods=[(406, {}), (998, {1: u32(builder.shadow_method("s", lamp))})])
    quad(builder, materials=[material])
    builder.uv_clip("scroll", [IDENTITY, IDENTITY], durations=[250, 750])
    return builder


def test_describe_lists_the_scene(tmp_path):
    path = tmp_path / "scene.awd"
    path.write_bytes(full_scene().build())
    info = describe(path)
    assert info["lights"] == [
        {"name": "lamp", "type": "point", "color": "#40a0ff", "strength": 2.0,
         "casts_shadows": True, "radius": 200.0, "fall_off": 600.0},
        {"name": "sun", "type": "directional", "color": "#ffffff", "strength": 1.0,
         "casts_shadows": False}]
    main_camera, top, side = info["cameras"]
    assert main_camera == {"name": "main", "projection": "perspective", "active": True,
                           "near": 20.0, "far": 3000.0, "fov": 50.0}
    assert top["height"] == 400.0 and "fov" not in top
    assert side["bounds"] == [-400.0, 400.0, -300.0, 300.0] and "height" not in side
    assert info["sky_boxes"] == [{"name": "heaven", "faces": [f"{f}.png" for f in SKY]},
                                 {"name": "nowhere", "faces": []}]
    assert info["projectors"] == ["beamer"]
    [material] = info["materials"]
    assert (material["blend"], material["methods"]) == ("add", ["rim light", "filtered shadow"])
    assert {"name": "scroll", "type": "uv", "frames": 2, "duration_ms": 1000,
            "looping": True} in info["animations"]
    assert info["skipped_blocks"] == {}


def test_info_command_prints_the_scene(tmp_path, capsys):
    path = tmp_path / "scene.awd"
    path.write_bytes(full_scene().build())
    assert main(["info", str(path)]) == 0
    out = capsys.readouterr().out
    assert "light lamp: point, #40a0ff, strength 2, full to 200, gone at 600, casts shadows" in out
    assert "light sun: directional, #ffffff, strength 1\n" in out
    assert "camera main: perspective, 50 degrees, 20 to 3000, active" in out
    assert "camera top: orthographic, 400 high, 20 to 3000\n" in out
    assert "camera side: orthographic, off-centre -400 400 -300 300, 20 to 3000" in out
    assert "sky box heaven: posx.png, negx.png" in out
    assert "sky box nowhere: no cube texture" in out
    assert "texture projector beamer" in out
    assert "material glow: add blend, rim light, filtered shadow" in out
    assert "scroll: uv, 2 frames, 1.00s, loops" in out
    assert main(["info", str(path), "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["lights"]) == 2


def test_obj_leaves_lights_and_cameras_out(tmp_path):
    path = tmp_path / "scene.awd"
    path.write_bytes(full_scene().build())
    convert(path, tmp_path / "scene.obj", "obj")
    text = (tmp_path / "scene.obj").read_text()
    assert "o quad" in text
    assert not any(name in text for name in ("lamp", "sun", "main", "beamer"))
