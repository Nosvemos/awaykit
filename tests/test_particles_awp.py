"""Edge-case tests for the .awp parser and value samplers (awd2gltf/particles/awp.py)."""
import json
import math
import random

import pytest

from awd2gltf.particles import awp


def test_load_tolerates_utf8_bom(tmp_path):
    p = tmp_path / "bom.awp"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"animationDatas": []}).encode())
    eff = awp.load(str(p))
    assert eff.name == "bom" and eff.layers == [] and eff.duration == 1.0


def test_load_defaults_for_sparse_layer(tmp_path):
    p = tmp_path / "sparse.awp"
    p.write_text(json.dumps({"animationDatas": [{"data": {}}],
                             "particleEvents": [{"name": "start", "occurTime": 5}]}))
    eff = awp.load(str(p))
    layer = eff.layers[0]
    assert (layer.name, layer.texture_url, layer.blend_mode) == ("layer", "", "normal")
    assert (layer.geom_w, layer.geom_h, layer.num, layer.repeat) == (10.0, 10.0, 1, False)
    assert eff.duration == 1.0          # no 'end' event -> default duration


def test_sample1d_curve_interpolates_sorted_anchors():
    node = {"id": "OneDCurveValueSubParser",
            "data": {"anchorDatas": [{"x": 1.0, "y": 10.0}, {"x": 0.0, "y": 0.0}]}}

    class FixedRng:
        def __init__(self, t):
            self.t = t

        def random(self):
            return self.t

    assert awp.sample1d(node, FixedRng(0.25)) == pytest.approx(2.5)
    assert awp.sample1d(node, FixedRng(0.0)) == 0.0
    assert awp.sample1d({"id": "OneDCurveValueSubParser", "data": {}}, FixedRng(0.5)) == 0.0


def test_sample1d_empty_node():
    assert awp.sample1d(None, random.Random(0)) == 0.0
    assert awp.sample1d({}, random.Random(0)) == 0.0


def test_sample3d_composite_and_cylinder():
    comp = {"id": "ThreeDCompositeValueSubParser",
            "data": {"x": {"id": "OneDConstValueSubParser", "data": {"value": 1}},
                     "z": {"id": "OneDConstValueSubParser", "data": {"value": 3}}}}
    assert awp.sample3d(comp, random.Random(0)) == (1.0, 0.0, 3.0)
    cyl = {"id": "ThreeDCylinderValueSubParser",
           "data": {"innerRadius": 2, "outerRadius": 2, "height": 4, "centerY": 10}}
    for seed in range(5):
        x, y, z = awp.sample3d(cyl, random.Random(seed))
        assert math.hypot(x, z) == pytest.approx(2.0)
        assert 8.0 <= y <= 12.0
    assert awp.sample3d(None, random.Random(0)) == (0.0, 0.0, 0.0)


def test_color_transform_nested_and_offsets():
    node = {"data": {"redMultiplierValue": {"id": "OneDConstValueSubParser",
                                            "data": {"value": 0.5}},
                     "mg": 0.25, "oa": 255,
                     "blueOffsetValue": {"id": "OneDConstValueSubParser",
                                         "data": {"value": 51}}}}
    mr, mg, mb, ma, o_r, og, ob, oa = awp.color_transform(node, random.Random(0))
    assert (mr, mg, mb, ma) == (0.5, 0.25, 1.0, 1.0)
    assert (o_r, og, ob, oa) == (0.0, 0.0, pytest.approx(0.2), 1.0)


def test_renderer_segmented_color_flags_and_clamp():
    """The renderer samples a segmented colour curve once per particle."""
    from awd2gltf.particles import simulate as fxr
    node = {"usesMultiplier": False, "usesOffset": True,
            "startColor": {"data": {"mr": 0.1, "or": 255}},
            "endColor": {"data": {"mr": 0.9, "or": 0}}}
    points = fxr._sample_segmented_color(node, random.Random(0))
    start = fxr._sample_curve(points, -1.0)                   # clamped to 0
    assert start[:4] == (1.0, 1.0, 1.0, 1.0)                  # multipliers disabled
    assert start[4] == pytest.approx(1.0)
    end = fxr._sample_curve(points, 2.0)                      # clamped to 1
    assert end[4] == pytest.approx(0.0)
    assert fxr._sample_segmented_color(None, random.Random(0)) == ()
    assert fxr._sample_curve((), 0.5) == ()
