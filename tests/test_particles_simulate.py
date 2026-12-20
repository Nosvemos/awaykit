"""Tests for the .awp particle parser and value samplers (pure logic)."""
import json
import math
import random

import numpy as np
import pytest
from PIL import Image

from awd2gltf.errors import OptionError
from awd2gltf.particles import awp
from awd2gltf.particles import simulate as fxr
from tests.builders import effect_document, effect_layer, effect_node


def _layer(nodes=None, **kwargs):
    values = dict(name="x", texture_url="", blend_mode="add", geom_w=10, geom_h=10, num=1)
    values.update(kwargs)
    return awp.Layer(nodes=nodes or {}, **values)


def _particle(**kwargs):
    values = dict(start=0.0, duration=10.0, pos=(0.0, 0.0, 0.0), vel=(0.0, 0.0, 0.0),
                  acc=(0.0, 0.0, 0.0), scale_min=1.0, scale_max=1.0, scale_cycle=0.0,
                  scale_phase=0.0, rot_axis=(0.0, 0.0, 1.0), rot_cycle=0.0)
    values.update(kwargs)
    return fxr.Particle(**values)


def _sprite(p, layer, t, placement=None):
    """A particle's sprite at a moment: its centre and its two half-edges."""
    placement = placement or fxr.Placement()
    state = fxr._state(p, layer, placement, t)
    return fxr._sprite(p, layer, fxr._card(layer), placement, state)


def _turn(p, layer, t, placement=None):
    """How far a particle's sprite is turned in the picture, in degrees from 0 to 360."""
    _cx, _cy, ux, uy, _vx, _vy = _sprite(p, layer, t, placement)
    return round(math.degrees(math.atan2(uy, ux)), 6) % 360.0


def test_rotational_velocity_turns_once_per_cycle():
    # Away3D stores PI/cycle for a half-angle quaternion: a full turn per cycle.
    p = _particle(rot_cycle=2.0)
    assert _turn(p, _layer(), 0.5) == pytest.approx(90.0)
    assert _turn(p, _layer(), 1.0) == pytest.approx(180.0)
    assert _turn(p, _layer(), 2.0) == pytest.approx(0.0, abs=1e-6)


def test_state_lifetime_window_and_looping_delay():
    p = _particle(start=1.0, duration=2.0, delay=1.0)
    still = fxr.Placement()
    once = _layer({fxr.T_TIME: {"usesDuration": True}})
    assert fxr._state(p, once, still, 0.5) is None          # not born yet
    assert fxr._state(p, once, still, 2.0).life == pytest.approx(0.5)
    assert fxr._state(p, once, still, 3.5) is None          # expired
    looping = _layer({fxr.T_TIME: {"usesDuration": True, "usesLooping": True,
                                   "usesDelay": True}})
    assert fxr._state(p, looping, still, 3.5) is None       # in the delay gap
    assert fxr._state(p, looping, still, 4.5).life == pytest.approx(0.25)


def test_state_motion_and_depth():
    p = _particle(pos=(1.0, 2.0, 3.0), vel=(1.0, 0.0, 0.0), acc=(0.0, 2.0, 0.0))
    state = fxr._state(p, _layer(), fxr.Placement(), 2.0)
    assert (state.x, state.y, state.z) == pytest.approx((3.0, 6.0, 3.0))
    assert state.age == pytest.approx(2.0)


def test_a_layers_speed_and_time_offset_move_its_clock():
    p = _particle(vel=(1.0, 0.0, 0.0))
    fast = fxr.Placement(play=2.0, time_offset=0.5)
    assert fxr._state(p, _layer(), fast, 1.0).age == pytest.approx(2.5)


def test_sample_curve_interpolates_and_clamps():
    points = ((0.0, (0.0, 10.0)), (0.5, (1.0, 20.0)), (1.0, (3.0, 20.0)))
    assert fxr._sample_curve(points, 0.25) == pytest.approx((0.5, 15.0))
    assert fxr._sample_curve(points, 0.75) == pytest.approx((2.0, 20.0))
    assert fxr._sample_curve(points, -1.0) == pytest.approx((0.0, 10.0))
    assert fxr._sample_curve(points, 2.0) == pytest.approx((3.0, 20.0))
    assert fxr._sample_curve((), 0.5) == ()


def test_rotate_xyz_order():
    assert fxr._rotate_xyz((1.0, 0.0, 0.0), (0.0, 0.0, 90.0)) == pytest.approx((0.0, 1.0, 0.0))
    assert fxr._rotate_xyz((0.0, 1.0, 0.0), (90.0, 0.0, 0.0)) == pytest.approx((0.0, 0.0, 1.0))


def test_output_is_straight_alpha():
    # A half-transparent white additive sprite accumulates premultiplied RGB;
    # the PNG must hold straight colour, not that colour darkened by alpha.
    canvas = np.zeros((4, 4, 4), np.float32)
    sprite = np.ones((2, 2, 4), np.float32)
    sprite[:, :, 3] = 0.5
    fxr._composite(canvas, sprite, 2.0, 2.0, additive=True)
    out = fxr._to_rgba8(canvas)
    assert tuple(out[1, 1]) == (255, 255, 255, 128)
    assert tuple(out[0, 0]) == (0, 0, 0, 0)


def test_alpha_blend_over_then_straight_output():
    canvas = np.zeros((2, 2, 4), np.float32)
    red = np.zeros((2, 2, 4), np.float32)
    red[:, :, 0] = 1.0
    red[:, :, 3] = 0.25
    fxr._composite(canvas, red, 1.0, 1.0, additive=False)
    assert tuple(fxr._to_rgba8(canvas)[0, 0]) == (255, 0, 0, 64)


def test_sheet_cell_texture_smaller_than_grid():
    sheet = (4, 4, 16, False)
    assert fxr._sheet_cell(Image.new("RGBA", (2, 2)), sheet, 0.5, 0.5, None) is None


def test_render_frames_draws_frames_and_reports_missing_texture():
    layer = _layer({fxr.T_TIME: {"duration": {"id": "OneDConstValueSubParser",
                                              "data": {"value": 1.0}}}},
                   texture_url="nowhere.png")
    effect = awp.Effect(name="fx", layers=[layer], duration=1.0)
    frames, missing = fxr.render_frames(effect, lambda url: None, frames=3, resolution=32)
    assert len(frames) == 3
    assert missing == ["nowhere.png"]
    assert frames[0].mode == "RGBA" and frames[0].size == (32, 32)
    assert frames[0].getbbox() is not None   # the soft white dot was drawn instead


def test_render_frames_uses_found_texture():
    layer = _layer({fxr.T_TIME: {"duration": {"id": "OneDConstValueSubParser",
                                              "data": {"value": 1.0}}}},
                   texture_url="red.png")
    effect = awp.Effect(name="fx", layers=[layer], duration=1.0)
    red = Image.new("RGBA", (8, 8), (255, 0, 0, 255))
    frames, missing = fxr.render_frames(effect, lambda url: red, frames=1, resolution=32)
    assert missing == []
    r, g, b, a = frames[0].getpixel((16, 16))
    assert r > 0 and g == 0 and b == 0 and a > 0


@pytest.mark.parametrize("kwargs", [{"frames": 0}, {"frames": 1001}, {"resolution": 8},
                                    {"margin": math.nan}, {"margin": 0}])
def test_render_frames_validates_options(kwargs):
    with pytest.raises(OptionError):
        fxr.render_frames(awp.Effect(name="fx"), lambda url: None, **kwargs)


def test_spritesheet_grid_and_cell():
    layer = awp.Layer(name="x", texture_url="", blend_mode="add", geom_w=1, geom_h=1,
                      num=1, nodes={"ParticleSpriteSheetNodeSubParser":
                                    {"numRows": 2, "numColumns": 2}})
    sheet = (2, 2, 4, False)
    assert fxr._sheet(layer) == sheet
    img = Image.new("RGBA", (8, 8))
    assert fxr._sheet_cell(img, sheet, 0.0, 0.0, None).size == (4, 4)   # first cell
    assert fxr._sheet_cell(img, sheet, 0.99, 0.99, None).size == (4, 4)  # last cell
    assert fxr._sheet_cell(img, None, 0.5, 0.5, None) is None  # no sheet -> no crop


def test_sample1d_const_and_random():
    assert awp.sample1d({"id": "OneDConstValueSubParser", "data": {"value": 3.5}},
                        random.Random(0)) == 3.5
    r = awp.sample1d({"id": "OneDRandomVauleSubParser", "data": {"min": 2, "max": 4}},
                     random.Random(1))
    assert 2.0 <= r <= 4.0


def test_sample3d_const_and_sphere():
    assert awp.sample3d({"id": "ThreeDConstValueSubParser",
                         "data": {"x": 1, "y": 2, "z": 3}}, random.Random(0)) == (1, 2, 3)
    x, y, z = awp.sample3d({"id": "ThreeDSphereValueSubParser",
                            "data": {"innerRadius": 1, "outerRadius": 1}}, random.Random(2))
    assert abs((x * x + y * y + z * z) ** 0.5 - 1.0) < 1e-6  # on the unit sphere


def test_segmented_color_endpoints_and_mid():
    node = {
        "startColor": {"data": {"mr": 1, "mg": 0, "mb": 0, "ma": 1}},
        "segmentPoints": [{"life": 0.5,
                           "color": {"data": {"mr": 0, "mg": 1, "mb": 0, "ma": 1}}}],
        "endColor": {"data": {"mr": 0, "mg": 0, "mb": 1, "ma": 0}},
    }
    points = fxr._sample_segmented_color(node, random.Random(0))
    assert fxr._sample_curve(points, 0.0)[:4] == (1, 0, 0, 1)
    assert fxr._sample_curve(points, 0.5)[:4] == (0, 1, 0, 1)
    assert fxr._sample_curve(points, 1.0)[:4] == (0, 0, 1, 0)
    mid = fxr._sample_curve(points, 0.75)               # between green and blue
    assert mid[2] == 0.5 and mid[1] == 0.5


def test_segmented_color_samples_random_values_once_per_particle():
    """Random colour components are drawn once, not re-drawn per evaluation."""
    rand = {"id": "OneDRandomValueSubParser", "data": {"min": 0.0, "max": 1.0}}
    node = {"startColor": {"data": {"redMultiplierValue": rand}},
            "endColor": {"data": {"redMultiplierValue": rand}}}
    points = fxr._sample_segmented_color(node, random.Random(3))
    assert fxr._sample_curve(points, 0.2) == fxr._sample_curve(points, 0.2)
    unsegmented = {"startColor": {"data": {"mr": 1}}, "endColor": {"data": {"mr": 1}}}
    assert fxr._sample_curve(fxr._sample_segmented_color(unsegmented, random.Random(0)),
                             0.3)[4:] == (0.0, 0.0, 0.0, 0.0)


def test_load_minimal_effect(tmp_path):
    doc = {
        "particleEvents": [{"name": "end", "occurTime": "1.6"}],
        "customParameters": {},
        "animationDatas": [{
            "data": {
                "name": "fireball",
                "material": {"data": {"url": "flame.png", "blendMode": "add"},
                             "id": "TextureMaterialSubParser"},
                "geometry": {"data": {"assembler": {"data": {
                    "shape": {"data": {"width": 50, "height": 40},
                              "id": "PlaneShapeSubParser"},
                    "num": 3}, "id": "SingleGeometrySubParser"}}},
                "nodes": [{"id": "ParticleTimeNodeSubParser",
                           "data": {"duration": {"id": "OneDConstValueSubParser",
                                                 "data": {"value": 0.8}}}}],
            },
            "property": {"data": {"playSpeed": {"id": "OneDConstValueSubParser",
                                                "data": {"value": 1}}},
                         "id": "InstancePropertySubParser"},
        }],
    }
    p = tmp_path / "fireball.awp"
    p.write_text(json.dumps(doc), encoding="utf-8")
    eff = awp.load(str(p))
    assert eff.name == "fireball"
    assert eff.duration == 1.6
    assert len(eff.layers) == 1
    layer = eff.layers[0]
    assert layer.texture_url == "flame.png"
    assert layer.blend_mode == "add"
    assert (layer.geom_w, layer.geom_h, layer.num) == (50, 40, 3)
    assert "ParticleTimeNodeSubParser" in layer.nodes


# --- the remaining nodes of Away3D's particle editor --------------------------

def test_rotate_to_position_turns_a_particle_towards_its_point():
    still = _particle(look_at=(10.0, 10.0, 0.0))
    assert _turn(still, _layer(), 1.0) == pytest.approx(45.0)
    moving = _particle(vel=(10.0, 0.0, 0.0), look_at=(10.0, 10.0, 0.0))
    assert _turn(moving, _layer(), 1.0) == pytest.approx(90.0)
    # it adds to a turn of its own, and where it is heading wins over it
    spinning = _particle(look_at=(10.0, 10.0, 0.0), rot_cycle=4.0)
    assert _turn(spinning, _layer(), 1.0) == pytest.approx(135.0)
    heading = _layer({fxr.T_ROT2HEAD: {}})
    assert _turn(moving, heading, 1.0) == pytest.approx(0.0, abs=1e-6)


def test_the_point_to_face_is_sampled_for_each_particle():
    point = {"id": "ThreeDConstValueSubParser", "data": {"x": 1, "y": 2, "z": 3}}
    layer = _layer({fxr.T_ROT2POS: {"position": point}}, num=2)
    assert [p.look_at for p in fxr._build_particles(layer, 1)] == [(1, 2, 3), (1, 2, 3)]
    assert fxr._build_particles(_layer(), 1)[0].look_at is None


def test_nodes_that_are_not_simulated_are_named():
    layer = _layer({fxr.T_TIME: {}, fxr.T_ROT2POS: {}, "ParticleBillboardNodeSubParser": {},
                    "ParticleFollowNodeSubParser": {}, "ParticleWarpNodeSubParser": {},
                    "Homemade": {}})
    assert layer.unknown_nodes == ["Homemade", "ParticleWarpNodeSubParser"]
    assert len(awp.KNOWN_NODES) == 19 and _layer().unknown_nodes == []


# --- where a layer puts its particles and how its sprites lie ------------------

WHITE = Image.new("RGBA", (4, 4), (255, 255, 255, 255))


def _loaded(*layers, end=1.0):
    return awp.loads(effect_document(*layers, end=end), "fx")


def _placed(elevation=0.0, **kwargs):
    layer = _loaded(effect_layer(**kwargs)).layers[0]
    return layer, fxr._layer_transform(layer, elevation)


def _draw(effect, **options):
    options.setdefault("elevation", 0.0)
    options.setdefault("resolution", 64)
    options.setdefault("frames", 2)
    drawing = fxr.Drawing(effect, lambda url: WHITE, **options)
    return list(drawing), drawing


def _alpha(picture):
    return np.asarray(picture)[:, :, 3]


def test_a_layers_scale_rotation_and_position_reach_its_particles():
    # scaled, then turned about z (x goes to y), then moved
    layer, placement = _placed(scale=(2, 3, 1), rotation=(0, 0, 90), position=(100, 0, 0))
    p = _particle(pos=(10.0, 0.0, 0.0), vel=(5.0, 0.0, 0.0))
    cx, cy, ux, uy, vx, vy = _sprite(p, layer, 0.0, placement)
    assert (cx, cy) == pytest.approx((100.0, 20.0))
    # a plain quad is part of the layer: it is scaled and turned with it
    assert (ux, uy) == pytest.approx((0.0, 20.0), abs=1e-9)
    assert (vx, vy) == pytest.approx((-30.0, 0.0), abs=1e-9)
    cx, cy, *_ = _sprite(p, layer, 1.0, placement)
    assert (cx, cy) == pytest.approx((100.0, 30.0))      # so is the way it moves


def test_a_billboard_keeps_facing_the_camera_in_a_turned_layer():
    plain, turned = _placed(scale=(2, 2, 2), rotation=(0, 90, 0))
    p = _particle(pos=(0.0, 5.0, 0.0))
    cx, cy, ux, uy, vx, vy = _sprite(p, plain, 0.0, turned)
    assert (cx, cy) == pytest.approx((0.0, 10.0))
    assert math.hypot(ux, uy) == pytest.approx(0.0, abs=1e-9)        # seen edge-on
    assert (vx, vy) == pytest.approx((0.0, 20.0))

    facing, turned = _placed(scale=(2, 2, 2), rotation=(0, 90, 0),
                             nodes=(effect_node("Billboard"),))
    assert turned.billboard
    cx, cy, ux, uy, vx, vy = _sprite(p, facing, 0.0, turned)
    assert (cx, cy) == pytest.approx((0.0, 10.0))                    # put where the layer says
    assert (ux, uy) == pytest.approx((20.0, 0.0), abs=1e-9)          # only its scale is left
    assert (vx, vy) == pytest.approx((0.0, 20.0), abs=1e-9)


def test_a_billboard_turns_towards_where_it_goes_in_the_picture():
    layer, placement = _placed(nodes=(effect_node("Billboard"), effect_node("RotateToHeading")))
    assert _turn(_particle(vel=(0.0, 5.0, 0.0)), layer, 1.0, placement) == pytest.approx(90.0)
    assert _turn(_particle(vel=(-5.0, 0.0, 0.0)), layer, 1.0, placement) == pytest.approx(180.0)


def test_the_camera_can_look_down_on_the_effect():
    layer, front = _placed()
    p = _particle(pos=(0.0, 0.0, 10.0))                  # ten units away from the camera
    assert _sprite(p, layer, 0.0, front)[:2] == pytest.approx((0.0, 0.0))
    layer, above = _placed(elevation=90.0)
    cx, cy, ux, uy, vx, vy = _sprite(p, layer, 0.0, above)
    assert (cx, cy) == pytest.approx((0.0, 10.0))        # from above, away is up the picture
    assert math.hypot(vx, vy) == pytest.approx(0.0, abs=1e-9)   # and an upright quad is edge-on
    # one laid on the ground shows whole from above, and a billboard from anywhere
    layer, above = _placed(elevation=90.0, rotation=(90, 0, 0))
    assert abs(_sprite(p, layer, 0.0, above)[5]) == pytest.approx(10.0)
    layer, above = _placed(elevation=90.0, nodes=(effect_node("Billboard"),))
    assert _sprite(p, layer, 0.0, above)[2:] == pytest.approx((10.0, 0.0, 0.0, 10.0), abs=1e-9)


def test_the_picture_is_fitted_to_turned_sprites():
    # a 20 x 20 quad turned 45 degrees reaches as far as its corner, not its side
    effect = _loaded(effect_layer(rotation=(0, 0, 45)))
    frames, drawing = _draw(effect, resolution=64, margin=1.0)
    assert drawing._scale == pytest.approx(32.0 / (10.0 * math.sqrt(2.0)))
    alpha = _alpha(frames[0])
    assert alpha[32, 1] > 0 and alpha[1, 32] > 0         # its corners reach the sides
    assert alpha[2, 2] == 0                              # and nothing is cut off there


def test_a_sprite_far_larger_than_the_picture_is_clipped_not_skipped():
    for edges in ((5000.0, 0.0, 0.0, -5000.0), (4000.0, 3000.0, 3000.0, -4000.0)):
        pixels, x0, y0 = fxr._raster(WHITE, 16.0, 16.0, *edges, 32, fxr._PLAIN, None, False)
        assert (x0, y0) == (0, 0) and pixels.shape == (32, 32, 4)   # no more than the canvas
        assert pixels[:, :, 3].min() == pytest.approx(1.0)
    # one that lies wholly outside is nothing
    assert fxr._raster(WHITE, -500.0, 16.0, 30.0, 40.0, 40.0, -30.0, 32,
                       fxr._PLAIN, None, False) is None


def test_a_sprite_scaled_to_nothing_leaves_no_mark():
    # a second layer gives the picture its size; the first has no size at all
    effect = _loaded(effect_layer("gone", scale=(0, 0, 0)),
                     effect_layer("there", position=(100, 0, 0)))
    frames, drawing = _draw(effect)
    assert _alpha(frames[0])[:, :40].max() == 0          # not even one pixel where it sits
    assert _alpha(frames[0])[:, 40:].max() == 255
    assert drawing.warnings == []


def test_a_sprite_thinner_than_a_pixel_is_drawn_faint():
    # two specks 400 units apart: each is a third of a pixel wide and as high
    effect = _loaded(effect_layer("left", position=(-200, 0, 0),
                                  shape={"id": "PlaneShapeSubParser",
                                         "data": {"width": 2, "height": 2}}),
                     effect_layer("right", position=(200, 0, 0),
                                  shape={"id": "PlaneShapeSubParser",
                                         "data": {"width": 2, "height": 2}}))
    frames, drawing = _draw(effect, margin=1.0)
    alpha = _alpha(frames[0])
    assert 20 <= alpha.max() <= 27                       # a tenth of a pixel is covered
    assert int(alpha.astype(np.int64).sum()) <= 2 * 27   # one faint pixel each
    assert any("layer 'left': its particles are smaller than a pixel" in w
               for w in drawing.warnings)


def test_a_layer_seen_edge_on_is_not_drawn_and_says_so():
    effect = _loaded(effect_layer("wall", rotation=(0, 90, 0)), effect_layer("front"))
    frames, drawing = _draw(effect)
    assert _alpha(frames[0]).max() == 255
    assert [w for w in drawing.warnings if "edge-on" in w] == [
        "layer 'wall': it is seen edge-on from here, so it is not drawn "
        "(another elevation shows it)"]
    # from somewhere else it shows, and nothing is said
    _frames, drawing = _draw(_loaded(effect_layer("wall", rotation=(90, 0, 0))), elevation=45.0)
    assert drawing.warnings == []


# --- shapes that are not planes ------------------------------------------------

def _shape(kind, **data):
    return {"id": f"{kind}SubParser", "data": data}


def test_a_solid_shape_is_drawn_as_a_sprite_of_its_size_with_a_warning():
    effect = _loaded(effect_layer("crate", shape=_shape("CubeShape", width=40, height=20,
                                                         depth=10)),
                     effect_layer("ball", shape=_shape("SphereShape", radius=15)),
                     effect_layer("pipe", shape=_shape("CylinderShape", topRadius=5,
                                                        bottomRadius=5, height=60)))
    crate, ball, pipe = effect.layers
    assert (crate.shape, crate.shape_size) == ("CubeShape", (40.0, 20.0, 10.0))
    p = _particle()
    _cx, _cy, ux, uy, vx, vy = _sprite(p, crate, 0.0)
    assert (abs(ux), abs(vy)) == pytest.approx((20.0, 10.0))         # not the old 10 x 10
    _cx, _cy, ux, uy, vx, vy = _sprite(p, ball, 0.0)
    assert (abs(ux), abs(vy)) == pytest.approx((15.0, 15.0))
    _cx, _cy, ux, uy, vx, vy = _sprite(p, pipe, 0.0)
    assert math.hypot(ux, uy) == pytest.approx(30.0) and math.hypot(vx, vy) == pytest.approx(5.0)

    _frames, drawing = _draw(effect)
    assert drawing.warnings == [
        "layer 'crate': a box is drawn as a flat sprite of its size, not as a mesh",
        "layer 'ball': a sphere is drawn as a flat sprite of its size, not as a mesh",
        "layer 'pipe': a cylinder is drawn as a flat sprite of its size, not as a mesh"]


def test_a_mesh_shape_takes_the_size_of_its_mesh_when_that_is_found():
    effect = _loaded(effect_layer("ring", shape=_shape("ExternalShape", url="ring.awd")))
    layer = effect.layers[0]
    assert (layer.shape, layer.shape_url, layer.shape_size) == ("ExternalShape", "ring.awd", None)

    _frames, drawing = _draw(effect)                     # nobody knows the mesh
    assert drawing.warnings == ["layer 'ring': the mesh ring.awd was not found; each particle "
                                "is drawn as a flat 10 x 10 sprite"]

    asked = []

    def find_shape(url):                                 # a flat ring lying on the ground
        asked.append(url)
        return (-50.0, 0.0, -30.0), (50.0, 0.0, 30.0)

    effect.find_shape = find_shape
    _frames, drawing = _draw(effect, elevation=90.0, frames=3)
    assert asked == ["ring.awd"]                         # asked once, not for every frame
    assert drawing.warnings == ["layer 'ring': the mesh ring.awd is drawn as a flat sprite "
                                "of its size, not as a mesh"]
    card = fxr._card(layer, find_shape)
    lengths = sorted(math.sqrt(sum(v * v for v in axis)) for axis in card.axes)
    assert lengths == pytest.approx([30.0, 50.0])        # it keeps its own plane
    # seen from the front that plane is edge-on, as the ring would be
    frames, drawing = _draw(effect, elevation=0.0)
    assert _alpha(frames[0]).max() == 0 and any("edge-on" in w for w in drawing.warnings)


def test_a_shape_that_is_not_known_is_named():
    layer = _layer(shape="TorusShape", shape_size=None)
    assert fxr._card(layer).note == "the shape TorusShape is not known; a flat sprite is drawn"


# --- how long, how many, and one frame at a time --------------------------------

def test_duration_and_elevation_are_options_of_a_drawing():
    effect = _loaded(effect_layer(), end=4.0)
    assert fxr.Drawing(effect, lambda url: WHITE, frames=5).times == [0.0, 1.0, 2.0, 3.0, 4.0]
    short = fxr.Drawing(effect, lambda url: WHITE, frames=3, duration=1.0)
    assert short.duration == 1.0 and short.times == [0.0, 0.5, 1.0]
    assert fxr.Drawing(effect, lambda url: WHITE).elevation == fxr.ELEVATION == 45.0
    frames, missing = fxr.render_frames(effect, lambda url: WHITE, frames=2, resolution=32,
                                        duration=0.5, elevation=10.0)
    assert len(frames) == 2 and missing == []


@pytest.mark.parametrize("options", [{"duration": 0}, {"duration": -1.0}, {"duration": math.inf},
                                     {"duration": 3601}, {"duration": "2"}, {"elevation": 91},
                                     {"elevation": math.nan}, {"frames": 2.5},
                                     {"resolution": True}, {"margin": "wide"}])
def test_options_that_cannot_be_used_are_refused(options):
    with pytest.raises(OptionError):
        fxr.Drawing(awp.Effect(name="fx"), lambda url: None, **options)


def test_frames_are_drawn_one_at_a_time():
    seen = []
    drawing = fxr.Drawing(_loaded(effect_layer()), lambda url: WHITE, frames=4, resolution=32,
                          progress=lambda done, total: seen.append((done, total)))
    pictures = iter(drawing)
    assert next(pictures).size == (32, 32) and seen == []    # the others are not drawn yet
    next(pictures)
    assert seen == [(1, 4)]
    assert len(list(pictures)) == 2 and seen[-1] == (4, 4)


def test_an_absurd_number_of_particles_is_cut_with_a_warning(monkeypatch):
    # what real effects hold is far below both limits
    assert fxr.MAX_PARTICLES >= 20_000 and fxr.MAX_TOTAL >= fxr.MAX_PARTICLES
    effect = _loaded(effect_layer("many", count=12), effect_layer("more", count=9))
    monkeypatch.setattr(fxr, "MAX_PARTICLES", 5)
    drawing = fxr.Drawing(effect, lambda url: WHITE, frames=1, resolution=32)
    assert [len(ready.particles) for ready in drawing.prepare()] == [5, 5]
    assert drawing.warnings == ["layer 'many': only 5 of its 12 particles are drawn",
                                "layer 'more': only 5 of its 9 particles are drawn"]
    # and all the layers together have a limit of their own
    monkeypatch.setattr(fxr, "MAX_TOTAL", 6)
    drawing = fxr.Drawing(effect, lambda url: WHITE, frames=1, resolution=32)
    assert [len(ready.particles) for ready in drawing.prepare()] == [5, 1]


# --- colour and the stand-in texture --------------------------------------------

def test_a_colour_cycle_swings_between_its_two_colours():
    start = (1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0)
    end = (0.0, 0.5, 1.0, 0.8, 0.0, 0.0, 0.0, 0.0)
    p = _particle(color_tracks=((((0.0, start), (1.0, end)), 2.0, 0.0),))
    colours = [fxr._state(p, _layer(), fxr.Placement(), t / 20.0).color for t in range(41)]
    for index in range(4):
        values = [colour[index] for colour in colours]
        low, high = min(start[index], end[index]), max(start[index], end[index])
        assert min(values) == pytest.approx(low) and max(values) == pytest.approx(high)
    # it starts midway, is at the first colour a quarter of the way round, then the second
    assert colours[0][0] == pytest.approx(0.5)
    assert colours[10][:4] == pytest.approx(start[:4])
    assert colours[30][:4] == pytest.approx(end[:4])


def test_the_stand_in_for_a_missing_texture_is_a_soft_dot():
    dot = fxr.soft_dot(32)
    pixels = np.asarray(dot)
    assert dot.mode == "RGBA" and dot.size == (32, 32)
    assert (pixels[:, :, :3] == 255).all()
    assert pixels[16, 16, 3] > 240 and pixels[0, 0, 3] == 0 and pixels[16, 0, 3] < 8
    assert 60 < pixels[16, 8, 3] < 200                   # it fades, it has no hard edge

    frames, missing = fxr.render_frames(_loaded(effect_layer()), lambda url: None, frames=1,
                                        resolution=64, margin=1.0, elevation=0.0)
    alpha = _alpha(frames[0])
    assert missing == ["spark.png"]
    assert alpha[32, 32] > 240 and alpha[1, 1] == 0 and alpha[62, 62] == 0   # no solid square
