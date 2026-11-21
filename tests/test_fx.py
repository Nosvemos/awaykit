"""Tests for the .awp particle parser and value samplers (pure logic)."""
import json
import math
import random

import numpy as np
import pytest
from PIL import Image

from do3d.fx import awp
from do3d.fx import render as fxr

IDENTITY_INST = ((0.0, 0.0, 0.0), (1.0, 1.0), 0.0, 1.0, 0.0)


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


def test_rotational_velocity_turns_once_per_cycle():
    # Away3D stores PI/cycle for a half-angle quaternion: a full turn per cycle.
    p = _particle(rot_cycle=2.0)
    angle = fxr._state(p, _layer(), IDENTITY_INST, 1.0)[5]
    assert angle == pytest.approx(180.0)
    assert fxr._state(p, _layer(), IDENTITY_INST, 2.0)[5] == pytest.approx(360.0)


def test_state_lifetime_window_and_looping_delay():
    p = _particle(start=1.0, duration=2.0, delay=1.0)
    once = _layer({fxr.T_TIME: {"usesDuration": True}})
    assert fxr._state(p, once, IDENTITY_INST, 0.5) is None          # not born yet
    assert fxr._state(p, once, IDENTITY_INST, 2.0)[6] == pytest.approx(0.5)  # life
    assert fxr._state(p, once, IDENTITY_INST, 3.5) is None          # expired
    looping = _layer({fxr.T_TIME: {"usesDuration": True, "usesLooping": True,
                                   "usesDelay": True}})
    assert fxr._state(p, looping, IDENTITY_INST, 3.5) is None       # in the delay gap
    assert fxr._state(p, looping, IDENTITY_INST, 4.5)[6] == pytest.approx(0.25)


def test_state_motion_and_depth():
    p = _particle(pos=(1.0, 2.0, 3.0), vel=(1.0, 0.0, 0.0), acc=(0.0, 2.0, 0.0))
    x, y, *_rest, z = fxr._state(p, _layer(), IDENTITY_INST, 2.0, depth=True)
    assert (x, y, z) == pytest.approx((3.0, 6.0, 3.0))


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


def test_remove_stale_frames_keeps_other_effects(tmp_path):
    for name in ("fire_1.png", "fire_12.png", "fire_trail_1.png", "fire_x.png", "fire_2.txt"):
        (tmp_path / name).write_bytes(b"")
    fxr._remove_stale_frames(str(tmp_path), "fire")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fire_2.txt", "fire_trail_1.png",
                                                          "fire_x.png"]


def test_sheet_cell_texture_smaller_than_grid():
    sheet = (4, 4, 16, False)
    assert fxr._sheet_cell(Image.new("RGBA", (2, 2)), sheet, 0.5, 0.5, None) is None


def test_render_effect_writes_frames_and_reports_missing_texture(tmp_path):
    layer = _layer({fxr.T_TIME: {"duration": {"id": "OneDConstValueSubParser",
                                              "data": {"value": 1.0}}}},
                   texture_url="nowhere.png")
    effect = awp.Effect(name="fx", layers=[layer], duration=1.0)
    (tmp_path / "fx_99.png").write_bytes(b"stale")
    warnings = []
    paths = fxr.render_effect(effect, str(tmp_path), str(tmp_path / "a"),
                              str(tmp_path / "b"), frames=3, resolution=32,
                              warnings=warnings)
    assert [p.rsplit("_", 1)[1] for p in paths] == ["1.png", "2.png", "3.png"]
    assert not (tmp_path / "fx_99.png").exists()
    assert warnings == ["nowhere.png"]
    with Image.open(paths[0]) as frame:
        assert frame.mode == "RGBA" and frame.size == (32, 32)
        assert frame.getbbox() is not None   # white fallback quad was drawn


def test_render_effect_validates_options(tmp_path):
    effect = awp.Effect(name="fx")
    for kwargs in ({"frames": 0}, {"resolution": 8}, {"margin": math.nan}):
        with pytest.raises(ValueError):
            fxr.render_effect(effect, str(tmp_path), "", "", **kwargs)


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
