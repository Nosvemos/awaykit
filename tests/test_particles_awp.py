"""Edge-case tests for the .awp parser and value samplers (awd2gltf/particles/awp.py)."""
import json
import math
import random

import pytest

from awd2gltf.errors import AwpError
from awd2gltf.particles import awp
from tests.builders import effect_document, effect_json, effect_layer, one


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


# --- files that are not what they should be -------------------------------------

def _assembler(doc):
    return doc["animationDatas"][0]["data"]["geometry"]["data"]["assembler"]["data"]


def _nodes(doc):
    return doc["animationDatas"][0]["data"]["nodes"]


def _changed(change) -> str:
    doc = json.loads(effect_json())
    change(doc)
    return json.dumps(doc)


BROKEN = {
    "the layers are not a list": lambda d: d.update(animationDatas=None),
    "a layer is not an object": lambda d: d.update(animationDatas=[None]),
    "the end time is a word": lambda d: d["particleEvents"][0].update(occurTime="abc"),
    "the end time is infinite": lambda d: d["particleEvents"][0].update(occurTime=math.inf),
    "the particle count is a word": lambda d: _assembler(d).update(num="many"),
    "a duration has no value": lambda d: _nodes(d)[0]["data"]["duration"]["data"].update(
        value=None),
    "a random value has no lowest": lambda d: _nodes(d)[0]["data"].update(
        startTime={"id": "OneDRandomVauleSubParser", "data": {"min": None, "max": 1}}),
    "a radius is a word": lambda d: _nodes(d).append(
        {"id": "ParticleVelocityNodeSubParser", "data": {"velocity": {
            "id": "ThreeDSphereValueSubParser",
            "data": {"innerRadius": "5", "outerRadius": 1}}}}),
}

ODD_BUT_READABLE = {
    "a layer without data": lambda d: d["animationDatas"][0].update(data=None),
    "a layer without properties": lambda d: d["animationDatas"][0].update(property=None),
    "no nodes": lambda d: d["animationDatas"][0]["data"].update(nodes=None),
    "a node without data": lambda d: _nodes(d)[0].update(data=None),
    "a node without a name": lambda d: _nodes(d).append({"data": {}}),
    "a node nobody knows": lambda d: _nodes(d).append(
        {"id": "ParticleWarpNodeSubParser", "data": {}}),
    "no material": lambda d: d["animationDatas"][0]["data"].update(material=None),
    "no texture name": lambda d: d["animationDatas"][0]["data"]["material"]["data"].update(
        url=None),
    "an end without a time": lambda d: d["particleEvents"][0].update(occurTime=None),
    "no events": lambda d: d.update(particleEvents=None),
    "fewer than no particles": lambda d: _assembler(d).update(num=-5),
    "a shape without a width": lambda d: _assembler(d)["shape"]["data"].update(width=None),
    "a width in quotes": lambda d: _assembler(d)["shape"]["data"].update(width="12"),
    "half a position": lambda d: d["animationDatas"][0]["property"]["data"].update(
        position={"id": "ThreeDCompositeValueSubParser", "data": {"x": one(3)}}),
    "no layers": lambda d: d.update(animationDatas=[]),
}


@pytest.mark.parametrize("change", BROKEN.values(), ids=BROKEN.keys())
def test_a_broken_effect_file_is_refused_as_one(change):
    with pytest.raises(AwpError, match=r"^bad: not a readable \.awp effect"):
        awp.loads(_changed(change), "bad")


@pytest.mark.parametrize("change", ODD_BUT_READABLE.values(), ids=ODD_BUT_READABLE.keys())
def test_an_odd_effect_file_is_still_read(change):
    effect = awp.loads(_changed(change), "odd")
    assert effect.duration > 0 and all(layer.num >= 1 for layer in effect.layers)


@pytest.mark.parametrize("text", ["[]", "3", '"effect"', "null", "{}"])
def test_json_that_is_not_an_effect_is_refused(text):
    with pytest.raises(AwpError, match=r"not an \.awp effect"):
        awp.loads(text, "bad")


def test_bytes_that_are_not_text_are_refused():
    with pytest.raises(AwpError):
        awp.loads(b"\xff\xfe\x00garbage", "bad")


# --- how long an effect is -------------------------------------------------------

def _timed(start=0.0, duration=1.0, **more):
    return {"usesDuration": True, "startTime": one(start), "duration": one(duration), **more}


def test_an_end_event_says_how_long_the_effect_is():
    effect = awp.loads(effect_document(effect_layer(time=_timed(0.0, 9.0)), end=2.5), "fx")
    assert (effect.duration, effect.duration_from) == (2.5, "end")


def test_without_an_end_event_the_layers_say_how_long_the_effect_is():
    # the latest birth plus the longest life, and the longest layer counts
    effect = awp.loads(effect_document(effect_layer("short", time=_timed(0.5, 2.0)),
                                       effect_layer("long", time=_timed(1.0, 3.25))), "fx")
    assert (effect.duration, effect.duration_from) == (4.25, "layers")
    assert [awp.own_length(layer) for layer in effect.layers] == [2.5, 4.25]


def test_the_length_of_a_layer_counts_its_pause_speed_and_offset():
    def length(time, **placed):
        return awp.own_length(awp.loads(effect_document(effect_layer(time=time, **placed)),
                                        "fx").layers[0])

    assert length(_timed(0.5, 2.0)) == 2.5
    # one round of a loop: the pause belongs to it, but only when the layer loops
    assert length(_timed(0.5, 2.0, usesLooping=True, usesDelay=True, delay=one(1.0))) == 3.5
    assert length(_timed(0.5, 2.0, usesDelay=True, delay=one(1.0))) == 2.5
    assert length(_timed(0.5, 2.0, usesLooping=True, delay=one(1.0))) == 2.5
    # a layer played twice as fast is over in half the time; one that starts ahead, sooner
    assert length(_timed(0.5, 2.0), play_speed=2) == 1.25
    assert length(_timed(0.5, 2.0), time_offset=0.5) == 2.0
    assert length(_timed(0.5, 2.0), play_speed=2, time_offset=0.5) == 1.0
    # of values picked at random, the largest
    picked = {"id": "OneDRandomVauleSubParser", "data": {"min": 1.0, "max": 3.0}}
    assert length({"usesDuration": True, "startTime": picked, "duration": picked}) == 6.0
    # particles that never end give no length, nor does a layer that stands still
    assert length({"startTime": one(0.5), "duration": one(2.0)}) == 0.0
    assert length(_timed(0.5, 2.0), play_speed=0) == 0.0


def test_an_effect_that_gives_no_length_lasts_one_second():
    endless = awp.loads(effect_document(effect_layer()), "fx")
    assert (endless.duration, endless.duration_from) == (1.0, "default")
    empty = awp.loads(effect_document(), "fx")
    assert (empty.duration, empty.duration_from) == (1.0, "default")


def test_a_shape_keeps_its_kind_and_size():
    def layer(shape):
        return awp.loads(effect_document(effect_layer(shape=shape)), "fx").layers[0]

    plane = layer({"id": "PlaneShapeSubParser", "data": {"width": 30, "height": 12}})
    assert (plane.shape, plane.shape_size) == ("PlaneShape", (30.0, 12.0, 0.0))
    assert (plane.geom_w, plane.geom_h) == (30.0, 12.0)
    mesh = layer({"id": "ExternalShapeSubParser", "data": {"url": "models/ring.awd"}})
    assert (mesh.shape, mesh.shape_url, mesh.shape_size) == ("ExternalShape", "models/ring.awd",
                                                             None)
    ball = layer({"id": "SphereShapeSubParser", "data": {"radius": 7}})
    assert (ball.shape, ball.shape_size) == ("SphereShape", (14.0, 14.0, 14.0))
