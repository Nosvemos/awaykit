"""Parser + value samplers for Away3D '.awp' particle effects (plain JSON).

An .awp describes one or more particle *layers* (animationDatas). Each layer has:
  - a textured material (TextureMaterial: url + blendMode)
  - a geometry assembler (a shape, mostly a plane W x H, and the particle count `num`)
  - animation nodes (time / velocity / acceleration / scale / colour / rotation)
  - per-instance property curves (position / scale / rotation / timeOffset / playSpeed)

Node/value parameters use "value sub-parsers" (const / random / 3D distributions /
composite colour). This module turns those into Python sample functions so the
renderer can instantiate concrete particles.
"""
from __future__ import annotations

import itertools
import json
import math
import os
import random
from collections.abc import Callable
from dataclasses import dataclass, field

from ..errors import AwpError

# --- value samplers ---------------------------------------------------------

def sample1d(node, rng) -> float:
    if not node:
        return 0.0
    d = node.get("data", {})
    if "Random" in node.get("id", ""):           # note source typo: "Vaule"
        return rng.uniform(d.get("min", 0.0), d.get("max", 0.0))
    if "Curve" in node.get("id", ""):
        # Curves act as one-dimensional distributions for particle properties.
        # Sample their normalized input with the same seeded stream as Random.
        anchors = sorted(d.get("anchorDatas", []), key=lambda item: float(item.get("x", 0.0)))
        if not anchors:
            return 0.0
        t = rng.random()
        if t <= float(anchors[0].get("x", 0.0)):
            return float(anchors[0].get("y", 0.0))
        for left, right in itertools.pairwise(anchors):
            x0, x1 = float(left.get("x", 0.0)), float(right.get("x", 0.0))
            if t <= x1:
                y0, y1 = float(left.get("y", 0.0)), float(right.get("y", 0.0))
                factor = (t - x0) / (x1 - x0) if x1 > x0 else 0.0
                return y0 + (y1 - y0) * factor
        return float(anchors[-1].get("y", 0.0))
    return float(d.get("value", 0.0))


def sample3d(node, rng) -> tuple[float, float, float]:
    """Return an (x, y, z) sample from a 1D/3D value sub-parser."""
    if not node:
        return (0.0, 0.0, 0.0)
    d = node.get("data", {})
    i = node.get("id", "")
    if "Sphere" in i:
        # ThreeDSphereSetter.generateOneValue samples volume, then normalizes
        # a random cube vector (the shipped implementation, not uniform angle).
        rng.random()  # unused angle sampled by the AS3 setter
        inner, outer = d.get("innerRadius", 0.0), d.get("outerRadius", 0.0)
        r = (rng.random() * (outer ** 3 - inner ** 3) + inner ** 3) ** (1 / 3)
        direction = tuple(rng.random() - .5 for _ in range(3))
        length = math.sqrt(sum(x * x for x in direction))
        sx, sy, sz = tuple(x / length for x in direction) if length else (1, 0, 0)
        return (d.get("centerX", 0) + r * sx,
                d.get("centerY", 0) + r * sy,
                d.get("centerZ", 0) + r * sz)
    if "Cylinder" in i:
        r = rng.uniform(d.get("innerRadius", 0.0), d.get("outerRadius", 0.0))
        th = rng.uniform(0.0, 2.0 * math.pi)
        h = d.get("height", 0.0)
        return (d.get("centerX", 0) + r * math.cos(th),
                d.get("centerY", 0) + rng.uniform(-h / 2, h / 2),
                d.get("centerZ", 0) + r * math.sin(th))
    if "Composite" in i:                          # ThreeDComposite {x,y,z: 1D}
        return (sample1d(d.get("x"), rng),
                sample1d(d.get("y"), rng),
                sample1d(d.get("z"), rng))
    return (float(d.get("x", 0.0)), float(d.get("y", 0.0)), float(d.get("z", 0.0)))


def color_transform(node, rng=None) -> tuple[float, ...]:
    """Sample a CompositeColor value as normalized multipliers and offsets."""
    d = (node or {}).get("data", {})
    rng = rng or random
    channels = (
        ("redMultiplierValue", "mr", 1.0),
        ("greenMultiplierValue", "mg", 1.0),
        ("blueMultiplierValue", "mb", 1.0),
        ("alphaMultiplierValue", "ma", 1.0),
    )
    offsets = (
        ("redOffsetValue", "or"),
        ("greenOffsetValue", "og"),
        ("blueOffsetValue", "ob"),
        ("alphaOffsetValue", "oa"),
    )

    def component(primary, fallback, default):
        value = d.get(primary)
        if isinstance(value, dict):
            return sample1d(value, rng)
        return float(d.get(fallback, default))

    multipliers = tuple(component(nested, direct, default)
                        for nested, direct, default in channels)
    offset_values = []
    for nested, direct in offsets:
        value = d.get(nested)
        raw = sample1d(value, rng) if isinstance(value, dict) else float(d.get(direct, 0.0))
        offset_values.append(raw / 255.0)
    return multipliers + tuple(offset_values)


# --- model ------------------------------------------------------------------

#: every animation node of the Away3D particle editor, by the name of its reader
KNOWN_NODES = frozenset(f"Particle{name}NodeSubParser" for name in (
    "Time", "Velocity", "Acceleration", "Position", "Scale", "SegmentedScale", "Color",
    "InitialColor", "SegmentedColor", "RotationalVelocity", "RotateToHeading",
    "RotateToPosition", "Orbit", "Oscillator", "BezierCurve", "SpriteSheet", "UV",
    "Billboard", "Follow"))


@dataclass
class Layer:
    name: str
    texture_url: str
    blend_mode: str
    geom_w: float
    geom_h: float
    num: int
    nodes: dict = field(default_factory=dict)      # id -> data
    prop: dict = field(default_factory=dict)       # per-instance property curves
    repeat: bool = False
    #: what each particle is: ``PlaneShape``, ``ExternalShape`` (a mesh file),
    #: ``SphereShape``, ``CubeShape`` or ``CylinderShape``
    shape: str = "PlaneShape"
    #: the mesh file of an ``ExternalShape``
    shape_url: str = ""
    #: how large the shape is along x, y and z; None for a mesh, whose file says
    shape_size: tuple[float, float, float] | None = None
    #: what the shape's points go through before anything else, in turn:
    #: (0, a move), (1, a turn in degrees about x, y, z) or (2, a scale)
    vertex_transform: tuple = ()

    @property
    def unknown_nodes(self) -> list[str]:
        """Animation nodes of this layer that awd2gltf has no reader for."""
        return sorted(str(name) for name in self.nodes if name not in KNOWN_NODES)


@dataclass
class Effect:
    name: str
    layers: list = field(default_factory=list)
    duration: float = 1.0
    #: where the duration is from: the ``end`` event, the ``layers``, or the ``default``
    duration_from: str = "default"
    #: ``find_shape(url)`` gives the lowest and highest corner of a mesh a
    #: layer names, or None; whoever opens the effect and knows its folder sets it
    find_shape: Callable | None = field(default=None, repr=False, compare=False)


#: the longest an effect without an ``end`` event is taken to be, in seconds
LONGEST_OWN = 3600.0


def _object(value, what: str) -> dict:
    """``value`` as a JSON object; nothing at all counts as an empty one."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise AwpError(f"{what} is not an object")
    return value


def _array(value, what: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise AwpError(f"{what} is not a list")
    return value


def _number(value, default: float, what: str) -> float:
    """``value`` as a number (a number in quotes will do); nothing at all is ``default``."""
    if value is None:
        return default
    try:
        if isinstance(value, (bool, dict, list)):
            raise ValueError
        number = float(value)
    except ValueError:
        raise AwpError(f"{what} is not a number: {value!r}") from None
    if not math.isfinite(number):
        raise AwpError(f"{what} is not a finite number")
    return number


def _text(value, what: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise AwpError(f"{what} is not text: {value!r}")
    return value


def _all_finite(value) -> bool:
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_all_finite(item) for item in value.values())
    if isinstance(value, list):
        return all(_all_finite(item) for item in value)
    return True


def _shape(data: dict, where: str) -> dict:
    """The assembler of a layer as the fields of :class:`Layer` that describe its shape."""
    geometry = _object(_object(data.get("geometry"), f"{where}: its geometry").get("data"),
                       f"{where}: its geometry")
    assembler = _object(_object(geometry.get("assembler"), f"{where}: its assembler").get("data"),
                        f"{where}: its assembler")
    node = _object(assembler.get("shape"), f"{where}: its shape")
    shape = _object(node.get("data"), f"{where}: its shape")
    kind = _text(node.get("id"), f"{where}: the shape's id").removesuffix("SubParser") \
        or "PlaneShape"

    def size(key: str, default: float) -> float:
        return _number(shape.get(key), default, f"{where}: the shape's {key}")

    width, height = size("width", 10.0), size("height", 10.0)
    if kind == "ExternalShape":
        extent = None
    elif kind == "SphereShape":
        extent = (2.0 * size("radius", 50.0),) * 3
    elif kind == "CubeShape":
        extent = (size("width", 100.0), size("height", 100.0), size("depth", 100.0))
    elif kind == "CylinderShape":           # it stands along y
        across = 2.0 * max(size("topRadius", 50.0), size("bottomRadius", 50.0))
        extent = (across, size("height", 100.0), across)
    else:
        extent = (width, height, 0.0)

    transforms = []
    moved = _object(_object(assembler.get("vertexTransform"),
                            f"{where}: its vertex transform").get("data"),
                    f"{where}: its vertex transform")
    for step in _array(moved.get("transforms"), f"{where}: its vertex transform"):
        step = _object(step, f"{where}: a vertex transform")
        values = _object(_object(step.get("data"), f"{where}: a vertex transform").get("data"),
                         f"{where}: a vertex transform")
        kind_of = int(_number(step.get("type"), -1, f"{where}: a vertex transform's type"))
        default = 1.0 if kind_of == 2 else 0.0
        transforms.append((kind_of, tuple(
            _number(values.get(key), default, f"{where}: a vertex transform") for key in "xyz")))

    count = _number(assembler.get("num"), 1, f"{where}: its particle count")
    return {"geom_w": width, "geom_h": height, "num": max(1, int(count)), "shape": kind,
            "shape_url": _text(shape.get("url"), f"{where}: the shape's url"),
            "shape_size": extent, "vertex_transform": tuple(transforms)}


def _upper(node) -> float:
    """The largest number a one-dimensional value can give."""
    if not node:
        return 0.0
    data = node.get("data", {})
    kind = node.get("id", "")
    if "Random" in kind:
        return max(float(data.get("min", 0.0)), float(data.get("max", 0.0)))
    if "Curve" in kind:
        return max((float(anchor.get("y", 0.0)) for anchor in data.get("anchorDatas", [])),
                   default=0.0)
    return float(data.get("value", 0.0))


def own_length(layer: Layer) -> float:
    """How many seconds of the effect a layer takes to play through once, or 0.

    That is the latest any of its particles is born plus the longest one
    lives (and, for a layer that loops with a pause, the longest pause): a
    whole burst, or one round of a loop. It is in the effect's time, so the
    layer's own speed and time offset are counted. A layer whose particles
    never end gives no length.
    """
    time = layer.nodes.get("ParticleTimeNodeSubParser")
    if not time or not time.get("usesDuration"):
        return 0.0
    length = _upper(time.get("startTime")) + (_upper(time.get("duration")) or 1.0)
    if time.get("usesLooping") and time.get("usesDelay"):
        length += max(0.0, _upper(time.get("delay")))
    speed = layer.prop.get("playSpeed", {}).get("data", {}).get("value", 1.0)
    offset = layer.prop.get("timeOffset", {}).get("data", {}).get("value", 0.0)
    speed = 1.0 if speed is None else float(speed)
    if speed <= 0.0:
        return 0.0
    return max(0.0, (length - (0.0 if offset is None else float(offset))) / speed)


def loads(text: str | bytes, name: str = "effect") -> Effect:
    """Parse the JSON text of an .awp file into an Effect.

    Layers come from ``animationDatas``. The duration is the time of the
    ``end`` particle event. An effect without one lasts as long as its
    longest layer takes to play through once (see :func:`own_length`), and
    one second when no layer says: ``Effect.duration_from`` tells which.

    Anything that is not a readable effect raises
    :class:`~awd2gltf.errors.AwpError`: text that is not JSON, a value of the
    wrong kind, a number that is not finite.
    """
    if isinstance(text, bytes):
        text = text.decode("utf-8-sig", errors="replace")
    try:
        d = json.loads(text.lstrip("\ufeff"))
    except (ValueError, RecursionError) as exc:
        raise AwpError(f"{name}: not an .awp effect (invalid JSON: {exc})") from exc
    if not isinstance(d, dict) or "animationDatas" not in d:
        raise AwpError(f"{name}: not an .awp effect (no animationDatas)")
    try:
        effect = _effect(d, name)
        from . import simulate
        simulate.check(effect)
    except AwpError as exc:
        message = str(exc)
        raise AwpError(message if message.startswith(f"{name}:") else
                       f"{name}: not a readable .awp effect ({message})") from exc
    except (TypeError, ValueError, AttributeError, KeyError, IndexError, ArithmeticError,
            RecursionError) as exc:
        raise AwpError(f"{name}: not a readable .awp effect ({exc})") from exc
    return effect


def _effect(d: dict, name: str) -> Effect:
    if not isinstance(d["animationDatas"], list):
        raise AwpError("animationDatas is not a list")
    if not _all_finite(d):
        raise AwpError("it holds a number that is not finite")
    layers = []
    for index, ad in enumerate(d["animationDatas"], start=1):
        where = f"layer {index}"
        if not isinstance(ad, dict):
            raise AwpError(f"{where} is not an object")
        data = _object(ad.get("data"), where)
        mat = _object(_object(data.get("material"), f"{where}: its material").get("data"),
                      f"{where}: its material")
        nodes = {}
        for node in _array(data.get("nodes"), f"{where}: its nodes"):
            node = _object(node, f"{where}: a node")
            key = node.get("id")
            nodes[key if isinstance(key, str) else str(key)] = _object(
                node.get("data"), f"{where}: the data of node {key}")
        prop = _object(_object(ad.get("property"), f"{where}: its property").get("data"),
                       f"{where}: its property")
        for key, value in prop.items():
            _object(_object(value, f"{where}: its {key}").get("data"), f"{where}: its {key}")
        layers.append(Layer(
            name=_text(data.get("name"), f"{where}: its name") or "layer",
            texture_url=_text(mat.get("url"), f"{where}: the texture's url"),
            blend_mode=_text(mat.get("blendMode"), f"{where}: the blend mode") or "normal",
            repeat=bool(mat.get("repeat", False)), nodes=nodes, prop=prop,
            **_shape(data, where)))

    duration = 0.0
    for ev in _array(d.get("particleEvents"), "particleEvents"):
        ev = _object(ev, "a particle event")
        if ev.get("name") == "end":
            duration = max(duration, _number(ev.get("occurTime"), 0.0,
                                             "the time of the end event"))
    source = "end"
    if duration <= 0.0:
        duration, source = max((own_length(layer) for layer in layers), default=0.0), "layers"
    if duration <= 0.0:
        duration, source = 1.0, "default"
    return Effect(name=name, layers=layers, duration=min(duration, LONGEST_OWN),
                  duration_from=source)


def load(path: str | os.PathLike) -> Effect:
    """Load an .awp file."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        raise AwpError(f"cannot read {path}: {exc.strerror or exc}") from exc
    return loads(raw, os.path.splitext(os.path.basename(path))[0])
