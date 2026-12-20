"""Simulate an .awp particle effect and composite it to sprite frames (2D).

Each particle is a textured quad. The simulation is in 3D, in the space of
the particle's layer; the layer's own scale, rotation and position then put
it in the effect, and a camera looks at the effect from the front (world X to
the right, Y up) or from higher up. A quad of a layer with a billboard node
always faces that camera; any other is seen as it lies, down to nothing when
it is edge-on. The quads are composited with the layer's blend mode (additive
or alpha) in the order of the file. Output is one RGBA picture per frame.

Supports the Away3D nodes common effects use, including segmented
scale/colour, colour animation, Bezier motion, orbit, oscillator, sprite-sheet
animation and oscillating UV transforms. Follow remains a no-op for a stationary
standalone emitter. A shape that is not a plane (a mesh, sphere, box or
cylinder) is not drawn as a mesh: one flat sprite of its size stands for it.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from PIL import Image

from ..errors import AwpError, OptionError
from . import awp

T_TIME = "ParticleTimeNodeSubParser"
T_VEL = "ParticleVelocityNodeSubParser"
T_ACC = "ParticleAccelerationNodeSubParser"
T_POS = "ParticlePositionNodeSubParser"
T_SCALE = "ParticleScaleNodeSubParser"
T_SEG_SCALE = "ParticleSegmentedScaleNodeSubParser"
T_SEGCOL = "ParticleSegmentedColorNodeSubParser"
T_COLOR = "ParticleColorNodeSubParser"
T_INITCOL = "ParticleInitialColorNodeSubParser"
T_ROTVEL = "ParticleRotationalVelocityNodeSubParser"
T_ROT2HEAD = "ParticleRotateToHeadingNodeSubParser"
T_ROT2POS = "ParticleRotateToPositionNodeSubParser"
T_ORBIT = "ParticleOrbitNodeSubParser"
T_OSC = "ParticleOscillatorNodeSubParser"
T_SHEET = "ParticleSpriteSheetNodeSubParser"
T_UV = "ParticleUVNodeSubParser"
T_BEZIER = "ParticleBezierCurveNodeSubParser"
T_BILLBOARD = "ParticleBillboardNodeSubParser"
# ParticleFollowNode follows the emitter; in standalone playback the emitter is
# fixed at the origin, so it has no displacement -> correctly a no-op here.

TWO_PI = 2.0 * math.pi


@dataclass
class Particle:
    start: float
    duration: float
    pos: tuple
    vel: tuple
    acc: tuple
    scale_min: float
    scale_max: float
    scale_cycle: float
    scale_phase: float
    rot_axis: tuple
    rot_cycle: float
    delay: float = 0.0
    orbit_r: float = 0.0
    orbit_cycle: float = 0.0
    orbit_uses_cycle: bool = False
    orbit_phase: float = 0.0
    orbit_eulers: tuple = (0.0, 0.0, 0.0)
    orbit_uses_eulers: bool = True
    osc: tuple = (0.0, 0.0, 0.0)
    osc_cycle: float = 0.0
    segmented_scale: tuple = ()
    initial_color: tuple = (1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0)
    color_tracks: tuple = ()
    bezier_control: tuple | None = None
    bezier_end: tuple | None = None
    uv_cycle: float = 0.0
    uv_scale: float = 1.0
    sheet_cycle: float = 0.0
    sheet_phase: float = 0.0
    #: the point a rotate-to-position node turns the particle towards
    look_at: tuple | None = None


def _scale_params(scale_node, rng):
    """Sample ParticleScaleNode min/max, cycle duration, and phase."""
    if not scale_node:
        return 1.0, 1.0, 0.0, 0.0
    d = scale_node.get("scale", {}).get("data", {})
    scale_min = awp.sample1d(d.get("x"), rng) if d.get("x") else 1.0
    scale_max = awp.sample1d(d.get("y"), rng) if d.get("y") else 1.0
    cycle = (awp.sample1d(d.get("z"), rng) if d.get("z") else 1.0) \
        if scale_node.get("usesCycle") else 0.0
    phase = awp.sample1d(d.get("w"), rng) if scale_node.get("usesPhase") else 0.0
    return scale_min, scale_max, cycle, math.radians(phase)


def _sample_segmented_scale(node, rng):
    if not node:
        return ()
    points = [(0.0, awp.sample3d(node.get("startScale"), rng))]
    points.extend((float(p.get("life", 0.0)), awp.sample3d(p.get("scale"), rng))
                  for p in node.get("segmentPoints", []))
    points.append((1.0, awp.sample3d(node.get("endScale"), rng)))
    return tuple(sorted(points, key=lambda item: item[0]))


def _masked_color_transform(node, rng, uses_multiplier=True, uses_offset=True):
    value = awp.color_transform(node, rng)
    return ((value[:4] if uses_multiplier else (1.0, 1.0, 1.0, 1.0)) +
            (value[4:] if uses_offset else (0.0, 0.0, 0.0, 0.0)))


def _sample_segmented_color(node, rng):
    if not node:
        return ()
    use_multiplier = node.get("usesMultiplier", True)
    use_offset = node.get("usesOffset", True)
    points = [(0.0, _masked_color_transform(node.get("startColor"), rng,
                                             use_multiplier, use_offset))]
    points.extend((float(p.get("life", 0.0)),
                   _masked_color_transform(p.get("color"), rng,
                                           use_multiplier, use_offset))
                  for p in node.get("segmentPoints", []))
    points.append((1.0, _masked_color_transform(node.get("endColor"), rng,
                                                use_multiplier, use_offset)))
    return tuple(sorted(points, key=lambda item: item[0]))


def _sample_color_node(node, rng):
    if not node:
        return None
    points = (
        (0.0, _masked_color_transform(node.get("startColor"), rng,
                                      node.get("usesMultiplier", True),
                                      node.get("usesOffset", True))),
        (1.0, _masked_color_transform(node.get("endColor"), rng,
                                      node.get("usesMultiplier", True),
                                      node.get("usesOffset", True))),
    )
    cycle_duration = 0.0
    if node.get("usesCycle"):
        cycle_node = node.get("cycleDuration") or node.get("cycle")
        cycle_duration = awp.sample1d(cycle_node, rng) if cycle_node else 1.0
    phase_degrees = awp.sample1d(node.get("cyclePhase") or node.get("phase"), rng) \
        if node.get("usesPhase") else 0.0
    return points, cycle_duration, math.radians(phase_degrees)


def _sample_curve(points, life):
    if not points:
        return ()
    life = max(0.0, min(1.0, life))
    for index in range(len(points) - 1):
        l0, v0 = points[index]
        l1, v1 = points[index + 1]
        if life <= l1 or index == len(points) - 2:
            factor = (life - l0) / (l1 - l0) if l1 > l0 else 0.0
            return tuple(v0[k] + (v1[k] - v0[k]) * factor for k in range(len(v0)))
    return points[-1][1]


def _build_particles(layer: awp.Layer, seed: int, cancel_check=None,
                     count_multiplier: int = 1, limit: int | None = None) -> list[Particle]:
    rng = random.Random(seed)
    time_d = layer.nodes.get(T_TIME, {})
    scale_node = layer.nodes.get(T_SCALE)
    segmented_scale_node = layer.nodes.get(T_SEG_SCALE)
    rot = layer.nodes.get(T_ROTVEL, {})
    orbit_node = layer.nodes.get(T_ORBIT, {})
    orbit = orbit_node.get("orbit", {}).get("data", {})
    osc = layer.nodes.get(T_OSC, {}).get("oscillator", {}).get("data", {})
    uv_node = layer.nodes.get(T_UV)
    sheet_node = layer.nodes.get(T_SHEET, {})
    color_node = layer.nodes.get(T_COLOR)
    segmented_color_node = layer.nodes.get(T_SEGCOL)
    initial_color_node = layer.nodes.get(T_INITCOL)
    bezier_node = layer.nodes.get(T_BEZIER)

    out = []
    count = max(1, layer.num * count_multiplier)
    for particle_index in range(count if limit is None else min(count, limit)):
        if cancel_check and particle_index % 64 == 0:
            cancel_check()
        smin, smax, scale_cycle, scale_phase = _scale_params(scale_node, rng)
        segmented_scale = _sample_segmented_scale(segmented_scale_node, rng)
        rotation_data = rot.get("rotation", {}).get("data", {})
        rot_axis = awp.sample3d(rotation_data.get("x"), rng) if rot else (0.0, 0.0, 1.0)
        axis_length = math.sqrt(sum(value * value for value in rot_axis))
        rot_axis = tuple(value / axis_length for value in rot_axis) \
            if axis_length > 0.0 else (0.0, 0.0, 1.0)
        rot_cycle = awp.sample1d(rotation_data.get("w"), rng) if rot else 0.0
        start = awp.sample1d(time_d.get("startTime"), rng)
        dur = awp.sample1d(time_d.get("duration"), rng) or 1.0
        delay = awp.sample1d(time_d.get("delay"), rng) \
            if time_d.get("usesDelay") else 0.0
        pos = awp.sample3d(layer.nodes.get(T_POS, {}).get("position"), rng) \
            if T_POS in layer.nodes else (0.0, 0.0, 0.0)
        vel = awp.sample3d(layer.nodes.get(T_VEL, {}).get("velocity"), rng) \
            if T_VEL in layer.nodes else (0.0, 0.0, 0.0)
        acc = awp.sample3d(layer.nodes.get(T_ACC, {}).get("acceleration"), rng) \
            if T_ACC in layer.nodes else (0.0, 0.0, 0.0)
        # Orbit values are radius (x), cycle duration (y), and phase degrees (z).
        orbit_r = awp.sample1d(orbit.get("x"), rng) if orbit.get("x") else \
            (100.0 if orbit_node else 0.0)
        orbit_cycle = (awp.sample1d(orbit.get("y"), rng) if orbit.get("y") else 1.0) \
            if orbit_node.get("usesCycle") else 0.0
        orbit_phase = math.radians(awp.sample1d(orbit.get("z"), rng)) \
            if orbit_node.get("usesPhase") else 0.0
        eulers_node = orbit_node.get("eulers")
        orbit_eulers = awp.sample3d(eulers_node, rng) if eulers_node else (0.0, 0.0, 0.0)
        # oscillator: FourDCompositeWithThreeD {w:cycleDuration, x:amplitude vector}
        osc_vec = awp.sample3d(osc.get("x"), rng) if osc else (0.0, 0.0, 0.0)
        osc_cycle = awp.sample1d(osc.get("w"), rng) if osc else 0.0
        initial_color = _masked_color_transform(
            initial_color_node.get("color"), rng,
            initial_color_node.get("usesMultiplier", True),
            initial_color_node.get("usesOffset", True)) if initial_color_node else \
            (1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0)
        color_tracks = []
        if color_node:
            track = _sample_color_node(color_node, rng)
            if track:
                color_tracks.append(track)
        if segmented_color_node:
            color_tracks.append((_sample_segmented_color(segmented_color_node, rng), 0.0, 0.0))
        bezier_control = awp.sample3d(bezier_node.get("control"), rng) if bezier_node else None
        bezier_end = awp.sample3d(bezier_node.get("end"), rng) if bezier_node else None
        uv_cycle = (awp.sample1d(uv_node.get("cycle"), rng) if uv_node.get("cycle") else 1.0) \
            if uv_node else 0.0
        uv_scale = awp.sample1d(uv_node.get("scale"), rng) \
            if uv_node and uv_node.get("scale") else 1.0
        sheet_scale = sheet_node.get("scale", {}).get("data", {})
        sheet_cycle = (awp.sample1d(sheet_scale.get("x"), rng) if sheet_scale.get("x") else 1.0) \
            if sheet_node.get("usesCycle") else 0.0
        sheet_phase = awp.sample1d(sheet_scale.get("y"), rng) \
            if sheet_node.get("usesPhase") else 0.0
        out.append(Particle(
            start=start, duration=dur, pos=pos, vel=vel, acc=acc,
            scale_min=smin, scale_max=smax, scale_cycle=scale_cycle,
            scale_phase=scale_phase, rot_axis=rot_axis, rot_cycle=rot_cycle,
            delay=delay,
            orbit_r=orbit_r, orbit_cycle=orbit_cycle,
            orbit_uses_cycle=bool(orbit_node.get("usesCycle")),
            orbit_phase=orbit_phase, orbit_eulers=orbit_eulers,
            orbit_uses_eulers=bool(eulers_node) and orbit_node.get("usesEulers", True),
            osc=osc_vec, osc_cycle=osc_cycle,
            segmented_scale=segmented_scale, initial_color=initial_color,
            color_tracks=tuple(color_tracks), bezier_control=bezier_control,
            bezier_end=bezier_end, uv_cycle=uv_cycle, uv_scale=uv_scale,
            sheet_cycle=sheet_cycle, sheet_phase=sheet_phase,
            look_at=awp.sample3d(layer.nodes[T_ROT2POS].get("position"), rng)
            if T_ROT2POS in layer.nodes else None))
    return out


def _sheet(layer: awp.Layer):
    """ParticleSpriteSheetNode grid settings -> (rows, cols, frames, cycle), or None."""
    d = layer.nodes.get(T_SHEET)
    if not d:
        return None
    rows, cols = int(d.get("numRows", 1) or 1), int(d.get("numColumns", 1) or 1)
    total = min(rows * cols, int(d.get("totalFrames", rows * cols) or rows * cols))
    return (rows, cols, total, bool(d.get("usesCycle"))) if total > 1 else None


def _sheet_cell(base, sheet, life, age, particle):
    """Crop the active life- or time-driven flip-book cell."""
    if not sheet:
        return None
    rows, cols, total, uses_cycle = sheet
    w, h = base.size
    cw, ch = w // cols, h // rows
    if cw < 1 or ch < 1:  # texture smaller than its grid: use it whole
        return None
    if uses_cycle and particle.sheet_cycle > 0.0:
        idx = int(((age + particle.sheet_phase) % particle.sheet_cycle) /
                  particle.sheet_cycle * total)
    else:
        idx = int(max(0.0, min(1.0, life)) * total)
    idx = min(total - 1, max(0, idx))
    col, row = idx % cols, idx // cols
    return base.crop((col * cw, row * ch, col * cw + cw, row * ch + ch))


# --- where a layer sits and how the camera sees it ---------------------------

def _rotate_xyz(vector, eulers):
    x, y, z = vector
    ex, ey, ez = (math.radians(value) for value in eulers)
    y, z = y * math.cos(ex) - z * math.sin(ex), y * math.sin(ex) + z * math.cos(ex)
    x, z = x * math.cos(ey) + z * math.sin(ey), -x * math.sin(ey) + z * math.cos(ey)
    x, y = x * math.cos(ez) - y * math.sin(ez), x * math.sin(ez) + y * math.cos(ez)
    return x, y, z


_UNIT = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))


def _apply(rows, vector):
    """A 3x3 matrix, given as its rows, times a vector."""
    x, y, z = vector
    return tuple(row[0] * x + row[1] * y + row[2] * z for row in rows)


def _rows(columns):
    """The rows of the matrix whose columns are given."""
    return tuple(zip(*columns, strict=True))


def _look_down(vector, elevation):
    """A point of the effect as a camera ``elevation`` degrees above the front sees it.

    The answer is (right, up, away from the camera). From the front (0) that
    is x, y, z; from straight above (90) the far side of the ground is up.
    """
    x, y, z = vector
    c, s = math.cos(math.radians(elevation)), math.sin(math.radians(elevation))
    return x, y * c + z * s, z * c - y * s


def _vector(node, default, rng):
    """An x, y, z property of a layer; what is left out is ``default``."""
    if not node:
        return (default, default, default)
    data = node.get("data", {})
    if "Composite" in node.get("id", ""):
        return tuple(awp.sample1d(data[key], rng) if data.get(key) else default for key in "xyz")
    if "Const" in node.get("id", "Const"):
        return tuple(float(data.get(key, default)) for key in "xyz")
    return awp.sample3d(node, rng)


def _number(node, default, rng):
    """A one-number property of a layer; left out, it is ``default``."""
    if not node:
        return default
    if "Random" in node.get("id", "") or "Curve" in node.get("id", ""):
        return awp.sample1d(node, rng)
    value = node.get("data", {}).get("value")
    return default if value is None else float(value)


@dataclass
class Placement:
    """Where a layer sits in its effect, how fast it plays, and how the camera sees it.

    Away3D scales a layer, turns it about x, then y, then z, and moves it.
    ``world`` does the first two and the camera's own turn to a direction
    of the layer; ``origin`` is where the layer's own origin lands. Both are
    in camera space: right, up, and away from the camera.
    """

    play: float = 1.0
    time_offset: float = 0.0
    origin: tuple = (0.0, 0.0, 0.0)
    world: tuple = _UNIT
    #: the same for a sprite that always faces the camera: only the layer's scale is left
    facing: tuple = _UNIT
    #: the layer has a billboard node, so its sprites face the camera
    billboard: bool = False
    #: a billboard that only turns about one axis: its sprite frame, or None
    axial: tuple | None = None


def _layer_transform(layer: awp.Layer, elevation: float = 0.0) -> Placement:
    prop = layer.prop
    rng = random.Random(0)             # every real effect has constants here
    position = _vector(prop.get("position"), 0.0, rng)
    scale = _vector(prop.get("scale"), 1.0, rng)
    eulers = _vector(prop.get("rotation"), 0.0, rng)

    def turned(vector):                # a direction of the layer, as it lies in the effect
        return _rotate_xyz(vector, eulers)

    def seen(vector):
        return _look_down(vector, elevation)

    def scaled(vector):
        return tuple(vector[i] * scale[i] for i in range(3))

    world = _rows([seen(turned(scaled(axis))) for axis in _UNIT])
    # A billboard undoes the layer's rotation and the camera's: a camera-space
    # offset goes back to the layer (transposes of the two turns), through
    # the layer's scale and rotation, and to the camera again.
    camera = _rows([seen(axis) for axis in _UNIT])
    spin = _rows([turned(axis) for axis in _UNIT])
    undo = [_apply(_rows(spin), _apply(_rows(camera), axis)) for axis in _UNIT]
    facing = _rows([seen(turned(scaled(offset))) for offset in undo])

    node = layer.nodes.get(T_BILLBOARD)
    axial = None
    if node and node.get("usesAxis"):
        axis = tuple(float(node.get(key, 0.0) or 0.0) for key in ("axisX", "axisY", "axisZ"))
        length = math.sqrt(sum(value * value for value in axis))
        if length > 0.0:
            axis = tuple(value / length for value in axis)
            to_camera = _apply(_rows(camera), (0.0, 0.0, -1.0))
            right = _cross(to_camera, axis)
            width = math.sqrt(sum(value * value for value in right))
            # Seen along its axis the sprite has no width left: it is edge-on.
            right = tuple(value / width for value in right) if width > 1e-6 else (0.0, 0.0, 0.0)
            away = _cross(right, axis)
            axial = _rows([seen(tuple(column[i] * scale[k] for i in range(3)))
                           for k, column in enumerate((right, axis, away))])
    return Placement(
        play=_number(prop.get("playSpeed"), 1.0, rng),
        time_offset=_number(prop.get("timeOffset"), 0.0, rng),
        origin=seen(position), world=world, facing=facing,
        billboard=node is not None, axial=axial)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


# --- the shape a layer draws --------------------------------------------------

#: the size of the stand-in for a mesh that cannot be found
UNKNOWN_SIZE = (10.0, 10.0, 0.0)
_SHAPE_WORDS = {"SphereShape": "a sphere", "CubeShape": "a box", "CylinderShape": "a cylinder"}


@dataclass
class Card:
    """What stands for one particle of a layer: a textured quad, or a stand-in for a solid.

    ``axes`` are half-edges in the particle's own space. A quad has two (the
    texture's right and up). A solid shape has the three of its bounding
    box; it is drawn as one flat sprite the size of the box's outline, laid
    along ``axes[long]``. ``ball`` is a sphere, which looks the same from
    every side.
    """

    centre: tuple = (0.0, 0.0, 0.0)
    axes: tuple = ((5.0, 0.0, 0.0), (0.0, 5.0, 0.0))
    long: int = 0
    ball: bool = False
    #: what to tell the user about the stand-in, or None for a real quad
    note: str | None = None


def _card(layer: awp.Layer, find_shape=None) -> Card:
    size, centre, note = layer.shape_size, (0.0, 0.0, 0.0), None
    if size is None and layer.shape == "PlaneShape":
        size = (layer.geom_w, layer.geom_h, 0.0)
    if layer.shape == "ExternalShape":
        found = None
        if find_shape is not None and layer.shape_url:
            found = find_shape(layer.shape_url)
        label = layer.shape_url or "<no name>"
        if found is None:
            size = UNKNOWN_SIZE
            note = (f"the mesh {label} was not found; each particle is drawn as a flat "
                    f"{UNKNOWN_SIZE[0]:g} x {UNKNOWN_SIZE[1]:g} sprite")
        else:
            low, high = found
            size = tuple(float(high[i]) - float(low[i]) for i in range(3))
            centre = tuple((float(high[i]) + float(low[i])) / 2.0 for i in range(3))
            note = f"the mesh {label} is drawn as a flat sprite of its size, not as a mesh"
    elif layer.shape in _SHAPE_WORDS:
        note = f"{_SHAPE_WORDS[layer.shape]} is drawn as a flat sprite of its size, not as a mesh"
    elif layer.shape != "PlaneShape":
        note = f"the shape {layer.shape or '<no name>'} is not known; a flat sprite is drawn"
    if size is None or not all(math.isfinite(value) for value in (*size, *centre)):
        size, centre = UNKNOWN_SIZE, (0.0, 0.0, 0.0)

    halves = [abs(value) / 2.0 for value in size]
    largest = max(halves)
    flat = [i for i in range(3) if halves[i] <= largest * 1e-3]
    ball = layer.shape == "SphereShape"
    if ball:
        keep = (0, 1)
    elif len(flat) >= 2 or not flat:
        keep = (0, 1) if flat else (0, 1, 2)
    else:                               # a flat mesh keeps its own plane
        keep = {0: (2, 1), 1: (0, 2), 2: (0, 1)}[flat[0]]
    axes = [tuple(halves[i] if k == i else 0.0 for k in range(3)) for i in keep]
    for kind, values in layer.vertex_transform:
        if ball and kind != 2:
            continue
        if kind == 0:
            centre = tuple(centre[i] + values[i] for i in range(3))
        elif kind == 1:
            centre = _rotate_xyz(centre, values)
            axes = [_rotate_xyz(axis, values) for axis in axes]
        elif kind == 2:
            centre = tuple(centre[i] * values[i] for i in range(3))
            axes = [tuple(axis[i] * values[i] for i in range(3)) for axis in axes]
    lengths = [sum(value * value for value in axis) for axis in axes]
    return Card(centre=tuple(centre), axes=tuple(axes), long=lengths.index(max(lengths)),
                ball=ball, note=note)


# --- one particle at one moment -----------------------------------------------

class State(NamedTuple):
    """A living particle at one moment, in its layer's own space."""

    x: float
    y: float
    z: float
    scale: tuple          # along x, y and z
    color: tuple          # four multipliers, then four offsets
    life: float           # 0 at birth, 1 at death
    age: float            # seconds since birth
    uv: tuple | None      # (axis, offset, scale) of a moving texture


def _orbit_angle(p: Particle, life, age):
    if p.orbit_uses_cycle:
        return TWO_PI * age / p.orbit_cycle + p.orbit_phase if p.orbit_cycle > 0.0 else 0.0
    return TWO_PI * life


def _state(p: Particle, layer, inst: Placement, t) -> State | None:
    age = t * inst.play + inst.time_offset - p.start
    time_node = layer.nodes.get(T_TIME, {})
    if age < 0.0:
        return None
    if time_node.get("usesDuration"):
        if time_node.get("usesLooping"):
            period = p.duration + (p.delay if time_node.get("usesDelay") else 0.0)
            if period <= 0.0:
                return None
            age %= period
            if time_node.get("usesDelay") and age >= p.duration:
                return None
        elif age > p.duration:
            return None
    life = age / p.duration if p.duration else 0.0

    x = p.pos[0] + p.vel[0] * age + 0.5 * p.acc[0] * age * age
    y = p.pos[1] + p.vel[1] * age + 0.5 * p.acc[1] * age * age
    z = p.pos[2] + p.vel[2] * age + 0.5 * p.acc[2] * age * age
    if p.bezier_control and p.bezier_end:
        u = life
        control_weight = 2.0 * u * (1.0 - u)
        end_weight = u * u
        x += control_weight * p.bezier_control[0] + end_weight * p.bezier_end[0]
        y += control_weight * p.bezier_control[1] + end_weight * p.bezier_end[1]
        z += control_weight * p.bezier_control[2] + end_weight * p.bezier_end[2]
    th = _orbit_angle(p, life, age)
    orbit = (p.orbit_r * math.cos(th), p.orbit_r * math.sin(th), 0.0)
    if p.orbit_uses_eulers:
        # Away3D applies Euler rotations to the orbit plane in X, Y, Z order.
        orbit = _rotate_xyz(orbit, p.orbit_eulers)
    x += orbit[0]
    y += orbit[1]
    z += orbit[2]
    if p.osc_cycle > 0.0:
        sn = math.sin(TWO_PI * age / p.osc_cycle)
        x += p.osc[0] * sn
        y += p.osc[1] * sn
        z += p.osc[2] * sn
    s = p.scale_min + (p.scale_max - p.scale_min) * life
    if p.scale_cycle > 0.0:
        midpoint = (p.scale_min + p.scale_max) / 2.0
        amplitude = abs(p.scale_max - p.scale_min) / 2.0
        s = midpoint + amplitude * math.sin(TWO_PI * age / p.scale_cycle + p.scale_phase)
    scale = (s, s, s)
    if p.segmented_scale:
        segmented = _sample_curve(p.segmented_scale, life)
        scale = (s * segmented[0], s * segmented[1], s * segmented[2])

    color = list(p.initial_color)
    for points, cycle_duration, cycle_phase in p.color_tracks:
        if cycle_duration > 0.0:
            # A cycling colour swings about the middle of its two colours and
            # never leaves them, as a cycling scale does: the start colour at
            # the top of the wave, the end colour at the bottom.
            wave = math.sin(TWO_PI * age / cycle_duration + cycle_phase)
            start_color, end_color = points[0][1], points[-1][1]
            transform = tuple((start_color[index] + end_color[index]) / 2.0 +
                              (start_color[index] - end_color[index]) / 2.0 * wave
                              for index in range(len(start_color)))
        else:
            transform = _sample_curve(points, life)
        for index in range(4):
            color[index] *= transform[index]
            color[index + 4] += transform[index + 4]

    # Away3D UV animation is sinusoidal in system time, with a texture scale.
    uv = None
    uvd = layer.nodes.get(T_UV)
    if uvd and p.uv_cycle > 0.0:
        uv = (uvd.get("axis", "x"), math.sin(TWO_PI * age / p.uv_cycle), p.uv_scale)
    return State(x, y, z, scale, tuple(color), life, age, uv)


def _velocity(p: Particle, st: State):
    """How fast and which way the particle is moving, in its layer's own space."""
    life, age = st.life, st.age
    velocity = [p.vel[i] + p.acc[i] * age for i in range(3)]
    if p.bezier_control and p.bezier_end and p.duration:
        for i in range(3):
            velocity[i] += 2.0 * ((1.0 - 2.0 * life) * p.bezier_control[i] +
                                  life * p.bezier_end[i]) / p.duration
    if p.orbit_r:
        th = _orbit_angle(p, life, age)
        if p.orbit_uses_cycle:
            rate = TWO_PI / p.orbit_cycle if p.orbit_cycle > 0.0 else 0.0
        else:
            rate = TWO_PI / p.duration if p.duration else 0.0
        around = (-p.orbit_r * math.sin(th) * rate, p.orbit_r * math.cos(th) * rate, 0.0)
        if p.orbit_uses_eulers:
            around = _rotate_xyz(around, p.orbit_eulers)
        for i in range(3):
            velocity[i] += around[i]
    if p.osc_cycle > 0.0:
        rate = TWO_PI / p.osc_cycle
        swing = math.cos(rate * age) * rate
        for i in range(3):
            velocity[i] += p.osc[i] * swing
    return tuple(velocity)


def _about(vector, axis, angle):
    """``vector`` turned by ``angle`` radians about the unit vector ``axis``."""
    c, s = math.cos(angle), math.sin(angle)
    dot = sum(vector[i] * axis[i] for i in range(3)) * (1.0 - c)
    cross = _cross(axis, vector)
    return tuple(vector[i] * c + cross[i] * s + axis[i] * dot for i in range(3))


def _heading_frame(direction):
    """The frame of a quad whose x axis points along ``direction``, or None for no direction.

    The quad keeps facing the layer's z axis as nearly as it can.
    """
    length = math.sqrt(sum(value * value for value in direction))
    if length <= 1e-12 or not math.isfinite(length):
        return None
    along = tuple(value / length for value in direction)
    flat = math.hypot(along[0], along[1])
    side = (-along[1] / flat, along[0] / flat, 0.0) if flat > 1e-9 else (0.0, 1.0, 0.0)
    return along, side, _cross(along, side)


def _sprite(p: Particle, layer, card: Card, inst: Placement, st: State):
    """The parallelogram a particle covers in the picture.

    Returns its centre and its two half-edges (the texture's right and up) as
    ``(cx, cy, ux, uy, vx, vy)``, in the effect's units with y up.

    The nodes act in Away3D's order: the particle's scale, its spin, its turn
    towards where it is going, then the billboard, the particle's position
    and last the layer's own scale, rotation and position. A layer without a
    billboard node is a real quad in the layer: turning the layer turns and
    foreshortens it, down to nothing when it is seen edge-on. A billboard
    always faces the camera, so of the layer only its scale and position
    reach the sprite, and it turns towards where the particle goes in the
    picture.
    """
    vectors = [tuple(v[i] * st.scale[i] for i in range(3)) for v in (card.centre, *card.axes)]
    if p.rot_cycle > 0.0 and not card.ball:
        # Away3D stores PI / cycle because its shader builds a quaternion from
        # the half angle: one full turn per cycle.
        angle = TWO_PI * st.age / p.rot_cycle
        vectors = [_about(v, p.rot_axis, angle) for v in vectors]
    heading = T_ROT2HEAD in layer.nodes
    towards = None
    if heading:
        towards = _velocity(p, st)
    elif p.look_at is not None:
        towards = (p.look_at[0] - st.x, p.look_at[1] - st.y, p.look_at[2] - st.z)
    if card.ball or inst.billboard:
        if towards is not None and not card.ball:
            seen = _apply(inst.world, towards)
            if abs(seen[0]) > 1e-12 or abs(seen[1]) > 1e-12:
                angle = math.atan2(seen[1], seen[0])
                vectors = [_about(v, _UNIT[2], angle) for v in vectors]
        frame = inst.axial if inst.axial is not None and not card.ball else inst.facing
        vectors = [_apply(frame, v) for v in vectors]
    else:
        if towards is not None:
            if heading:
                frame = _heading_frame(towards)
                if frame is not None:
                    vectors = [tuple(v[0] * frame[0][i] + v[1] * frame[1][i] + v[2] * frame[2][i]
                                     for i in range(3)) for v in vectors]
            elif abs(towards[0]) > 1e-12 or abs(towards[1]) > 1e-12:
                # turned in its own plane towards the point
                angle = math.atan2(towards[1], towards[0])
                vectors = [_about(v, _UNIT[2], angle) for v in vectors]
        vectors = [_apply(inst.world, v) for v in vectors]
    place = _apply(inst.world, (st.x, st.y, st.z))
    cx = inst.origin[0] + place[0] + vectors[0][0]
    cy = inst.origin[1] + place[1] + vectors[0][1]
    if len(vectors) == 3:
        (ux, uy, _), (vx, vy, _) = vectors[1], vectors[2]
        return cx, cy, ux, uy, vx, vy
    # A solid shape: one flat sprite as large as the outline of its bounding
    # box, laid along the longest side of the box.
    edges = [(v[0], v[1]) for v in vectors[1:]]
    lx, ly = edges[card.long]
    length = math.hypot(lx, ly)
    longest = max(math.hypot(ex, ey) for ex, ey in edges)
    if length > longest * 1e-3:
        lx, ly = lx / length, ly / length
    else:                               # seen along its longest side
        lx, ly = 1.0, 0.0
    along = sum(abs(ex * lx + ey * ly) for ex, ey in edges)
    across = sum(abs(ey * lx - ex * ly) for ex, ey in edges)
    return cx, cy, lx * along, ly * along, -ly * across, lx * across


def _apply_uv_transform(image, axis, offset, uv_scale, repeat):
    """Sample scaled/offset UVs using the material's repeat or clamp mode."""
    if abs(offset) < 1e-8 and abs(uv_scale - 1.0) < 1e-8:
        return image
    source = np.asarray(image, np.float32)
    height, width = source.shape[:2]
    u = ((np.arange(width, dtype=np.float32) + 0.5) / width) * uv_scale
    v = ((np.arange(height, dtype=np.float32) + 0.5) / height) * uv_scale
    if axis == "x":
        u += offset
    elif axis == "y":
        v += offset
    if repeat:
        u = (u % 1.0) * width - 0.5
        v = (v % 1.0) * height - 0.5
    else:
        u = np.clip(u * width - 0.5, 0.0, width - 1.0)
        v = np.clip(v * height - 0.5, 0.0, height - 1.0)
    x0, y0 = np.floor(u).astype(int), np.floor(v).astype(int)
    fx, fy = (u - x0)[None, :, None], (v - y0)[:, None, None]
    if repeat:
        x0, x1 = x0 % width, (x0 + 1) % width
        y0, y1 = y0 % height, (y0 + 1) % height
    else:
        x0, x1 = x0.clip(0, width - 1), (x0 + 1).clip(0, width - 1)
        y0, y1 = y0.clip(0, height - 1), (y0 + 1).clip(0, height - 1)
    top = source[y0[:, None], x0[None, :]] * (1.0 - fx) + source[y0[:, None], x1[None, :]] * fx
    bottom = source[y1[:, None], x0[None, :]] * (1.0 - fx) + source[y1[:, None], x1[None, :]] * fx
    return Image.fromarray(np.clip(top * (1.0 - fy) + bottom * fy, 0, 255).astype(np.uint8), "RGBA")


def soft_dot(size: int = 32) -> Image.Image:
    """A white dot that fades out towards its edge: what stands for a missing texture."""
    span = (np.arange(size, dtype=np.float32) + 0.5) / size * 2.0 - 1.0
    distance = np.sqrt(span[None, :] ** 2 + span[:, None] ** 2)
    fade = np.clip(1.0 - distance, 0.0, 1.0)
    alpha = fade * fade * (3.0 - 2.0 * fade)           # smooth at the middle and at the rim
    pixels = np.full((size, size, 4), 255, np.uint8)
    pixels[:, :, 3] = np.rint(alpha * 255.0).astype(np.uint8)
    return Image.fromarray(pixels, "RGBA")


class TextureCache:
    """Decoded layer textures by URL; ``find`` maps a URL to an image or None."""

    def __init__(self, find):
        self.find = find
        self.cache = {}
        self.missing = []

    def get(self, url: str):
        if url not in self.cache:
            img = self.find(url)
            if img is None:  # soft white dot so the effect still renders
                img = soft_dot()
                missing = url or "<empty texture URL>"
                if missing not in self.missing:
                    self.missing.append(missing)
            elif img.mode != "RGBA":
                img = img.convert("RGBA")
            self.cache[url] = img
        return self.cache[url]


def _blend(canvas, sprite_rgba, x0, y0, additive):
    """Put a sprite on the canvas with its top-left pixel at (x0, y0)."""
    h, w = sprite_rgba.shape[:2]
    cx0, cy0 = max(0, x0), max(0, y0)
    cx1 = min(canvas.shape[1], x0 + w)
    cy1 = min(canvas.shape[0], y0 + h)
    if cx1 <= cx0 or cy1 <= cy0:
        return
    sp = sprite_rgba[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
    a = sp[:, :, 3:4]
    region = canvas[cy0:cy1, cx0:cx1]
    if additive:
        rgb = sp[:, :, :3] * a
        region[:, :, :3] += rgb
        # additive output alpha from brightness, so black background stays transparent
        lum = rgb.max(axis=2, keepdims=True)
        region[:, :, 3:4] = np.clip(region[:, :, 3:4] + lum, 0.0, 1.0)
    else:
        region[:, :, :3] = region[:, :, :3] * (1 - a) + sp[:, :, :3] * a
        region[:, :, 3:4] = region[:, :, 3:4] * (1 - a) + a


def _composite(canvas, sprite_rgba, cx, cy, additive):
    """Put a sprite on the canvas with its middle at (cx, cy)."""
    h, w = sprite_rgba.shape[:2]
    _blend(canvas, sprite_rgba, int(round(cx - w / 2)), int(round(cy - h / 2)), additive)


def _to_rgba8(canvas):
    """Premultiplied float canvas -> straight-alpha RGBA8 as PNG expects.

    _composite accumulates premultiplied RGB. Writing it unchanged would
    darken every partially transparent pixel a second time when the PNG is
    composited (faint glows and soft edges came out too dark).
    """
    canvas = np.clip(canvas, 0.0, 1.0)
    alpha = canvas[:, :, 3:4]
    rgb = np.divide(canvas[:, :, :3], alpha,
                    out=np.zeros_like(canvas[:, :, :3]), where=alpha > 0.0)
    out = np.concatenate((np.clip(rgb, 0.0, 1.0), alpha), axis=2)
    return np.rint(out * 255.0).astype(np.uint8)


#: a sprite that covers less than this much of a pixel is not drawn: it would not
#: change the picture by one step of its 256
FAINTEST = 1.0 / 256.0
#: the colour of a particle that leaves its texture as it is
_PLAIN = (1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0)


def _tinted(sprite: Image.Image, color) -> np.ndarray:
    """The sprite as floats, with a particle's colour multipliers and offsets."""
    arr = np.asarray(sprite, np.float32) / 255.0
    if color != _PLAIN:
        arr = np.clip(arr * np.array(color[:4], np.float32) + np.array(color[4:], np.float32),
                      0.0, 1.0)
    return arr


def _raster(src: Image.Image, cx, cy, ux, uy, vx, vy, resolution, color, uv, repeat):
    """Draw one sprite: its pixels as floats and where its top-left one goes, or None.

    The sprite is the parallelogram with its middle at (cx, cy) and the
    half-edges (ux, uy), to the texture's right, and (vx, vy), to its top; all
    in pixels with y down. Only what falls on the canvas is drawn, so a
    sprite far larger than the picture costs no more than one that fills it.
    """
    half_w, half_h = math.hypot(ux, uy), math.hypot(vx, vy)
    width, height = max(1, round(2.0 * half_w)), max(1, round(2.0 * half_h))
    upright = abs(uy) < 0.25 and abs(vx) < 0.25
    if upright and width <= 2 * resolution and height <= 2 * resolution:
        sprite = src.resize((width, height), Image.Resampling.BILINEAR)
        if ux < 0:
            sprite = sprite.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if vy > 0:                      # the texture's top points down the picture
            sprite = sprite.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        if uv:
            sprite = _apply_uv_transform(sprite, uv[0], uv[1], uv[2], repeat)
        return (_tinted(sprite, color), int(round(cx - width / 2)), int(round(cy - height / 2)))

    reach_x, reach_y = abs(ux) + abs(vx), abs(uy) + abs(vy)
    x0, x1 = max(0, math.floor(cx - reach_x)), min(resolution, math.ceil(cx + reach_x))
    y0, y1 = max(0, math.floor(cy - reach_y)), min(resolution, math.ceil(cy + reach_y))
    det = ux * vy - vx * uy
    if x1 <= x0 or y1 <= y0 or abs(det) < 1e-9:
        return None
    # Shrink the texture to the size it is drawn at first (one drawn larger
    # is taken from the texture as it is), then lay it out.
    sprite = src
    size = (min(width, src.width), min(height, src.height))
    if size != src.size:
        sprite = src.resize(size, Image.Resampling.BILINEAR)
    if uv:
        sprite = _apply_uv_transform(sprite, uv[0], uv[1], uv[2], repeat)
    if color != _PLAIN:
        sprite = Image.fromarray(np.rint(_tinted(sprite, color) * 255.0).astype(np.uint8), "RGBA")
    # From a pixel of the picture back to one of the texture: across the
    # texture is how far along (ux, uy) the pixel lies, down it how far
    # against (vx, vy).
    w, h = sprite.size
    ax, ay = vy / det * w / 2.0, -vx / det * w / 2.0
    bx, by = uy / det * h / 2.0, -ux / det * h / 2.0
    coefficients = (ax, ay, w / 2.0 + ax * (x0 - cx) + ay * (y0 - cy),
                    bx, by, h / 2.0 + bx * (x0 - cx) + by * (y0 - cy))
    laid = sprite.transform((x1 - x0, y1 - y0), Image.Transform.AFFINE, coefficients,
                            resample=Image.Resampling.BILINEAR)
    return np.asarray(laid, np.float32) / 255.0, x0, y0


# --- drawing an effect --------------------------------------------------------

#: how many degrees above the front view the camera stands unless told otherwise.
#: Effects are made to be seen from above at a slant: many of their layers lie
#: flat on the ground and others stand upright, and from here both show
ELEVATION = 45.0
#: the most particles of one layer, and of one effect, that are simulated
MAX_PARTICLES = 20_000
MAX_TOTAL = 100_000
#: the longest an effect may be asked to last, in seconds
LONGEST = 3600.0

#: what a value of the wrong kind in an effect file makes the simulation raise
_BAD_VALUE = (TypeError, ValueError, AttributeError, KeyError, IndexError, ArithmeticError)


def check_options(frames=30, resolution=256, margin=1.2, duration=None,
                  elevation=ELEVATION) -> None:
    """Refuse drawing options that cannot be used, before anything is drawn."""
    def number(value) -> bool:
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value))

    if isinstance(frames, bool) or not isinstance(frames, int) or not 1 <= frames <= 1000:
        raise OptionError("frames must be between 1 and 1000")
    if isinstance(resolution, bool) or not isinstance(resolution, int) \
            or not 16 <= resolution <= 4096:
        raise OptionError("resolution must be between 16 and 4096 pixels")
    if not number(margin) or not 0.05 <= margin <= 10.0:
        raise OptionError("margin must be between 0.05 and 10")
    if duration is not None and (not number(duration) or not 0.0 < duration <= LONGEST):
        raise OptionError(f"duration must be more than 0 and at most {LONGEST:g} seconds")
    if not number(elevation) or not -90.0 <= elevation <= 90.0:
        raise OptionError("elevation must be between -90 and 90 degrees")


@dataclass
class _Drawn:
    """One layer made ready: its particles, where it sits and what was drawn of it."""

    layer: awp.Layer
    particles: list
    placement: Placement
    sheet: tuple | None
    card: Card
    alive: int = 0        # sprites that were due
    drawn: int = 0        # sprites that were put on a frame
    edge_on: int = 0      # sprites long enough to see but too thin to draw
    small: int = 0        # sprites that cover less than half a pixel


def _prepared(layer: awp.Layer, seed: int, count: int, elevation: float, find_shape=None,
              cancel_check=None) -> _Drawn:
    try:
        return _Drawn(layer, _build_particles(layer, seed, cancel_check, limit=count),
                      _layer_transform(layer, elevation), _sheet(layer), _card(layer, find_shape))
    except _BAD_VALUE as exc:
        raise AwpError(f"layer '{layer.name}' cannot be read: {exc}") from exc


def check(effect: awp.Effect) -> None:
    """Try one particle of every layer, so a bad value is found when the file is read.

    Raises :class:`~awd2gltf.errors.AwpError` naming the layer.
    """
    for index, layer in enumerate(effect.layers):
        ready = _prepared(layer, index, 1, 0.0)
        particle = ready.particles[0]
        try:
            # once at the middle of its life, whenever it is born
            middle = Placement(time_offset=particle.start + particle.duration / 2.0)
            for placement, t in ((middle, 0.0), (ready.placement, 0.0),
                                 (ready.placement, effect.duration)):
                state = _state(particle, layer, placement, t)
                if state is not None:
                    _sprite(particle, layer, ready.card, ready.placement, state)
        except _BAD_VALUE as exc:
            raise AwpError(f"{effect.name}: layer '{layer.name}' cannot be read: {exc}") from exc


class Drawing:
    """An effect made ready to be drawn, one frame at a time.

    Going through it gives the frames as RGBA pictures, each drawn when it is
    asked for, so however many there are only one is held at a time::

        drawing = Drawing(effect, find_texture, frames=30)
        for picture in drawing:
            ...
        drawing.warnings        # what could not be drawn as the effect says

    ``find_texture(url)`` returns a layer's texture as a PIL image, or None
    (a soft white dot is used instead and the URL is listed in ``missing``).
    ``duration`` is how many seconds of the effect the frames cover; left
    out, it is the effect's own. ``elevation`` is how many degrees the camera
    stands above the front view: 0 looks at the effect from the front, 90
    from straight above. ``progress(done, frames)`` is called after each
    frame. ``warnings`` is complete once every frame has been drawn.
    """

    def __init__(self, effect: awp.Effect, find_texture, frames: int = 30,
                 resolution: int = 256, margin: float = 1.2, *, duration: float | None = None,
                 elevation: float = ELEVATION, cancel_check=None, progress=None):
        check_options(frames, resolution, margin, duration, elevation)
        self.effect = effect
        self.frames = frames
        self.resolution = resolution
        self.margin = margin
        self.elevation = float(elevation)
        self.duration = float(effect.duration if duration is None else duration)
        self.times = [self.duration * f / max(1, frames - 1) for f in range(frames)]
        self.warnings: list[str] = []
        self._cancel_check = cancel_check
        self._progress = progress
        self._textures = TextureCache(find_texture)
        self._layers: list[_Drawn] | None = None
        self._scale = 1.0

    @property
    def missing(self) -> list[str]:
        """The texture URLs that were asked for and not found, so far."""
        return list(self._textures.missing)

    def _check(self) -> None:
        if self._cancel_check:
            self._cancel_check()

    def _warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def prepare(self) -> list:
        """Build the particles and fit the picture to them; drawing the first frame does it too."""
        if self._layers is not None:
            return self._layers
        shapes: dict = {}
        finder = getattr(self.effect, "find_shape", None)

        def find_shape(url):
            if url not in shapes:
                shapes[url] = finder(url) if finder else None
            return shapes[url]

        layers = []
        left = MAX_TOTAL
        for index, layer in enumerate(self.effect.layers):
            self._check()
            wanted = max(1, layer.num)
            count = max(1, min(wanted, MAX_PARTICLES, left))
            left -= count
            if count < wanted:
                self._warn(f"layer '{layer.name}': only {count} of its {wanted} particles "
                           "are drawn")
            try:
                ready = _prepared(layer, index, count, self.elevation, find_shape,
                                  self._cancel_check)
            except AwpError as exc:
                raise AwpError(f"{self.effect.name}: {exc}") from exc
            if ready.card.note:
                self._warn(f"layer '{layer.name}': {ready.card.note}")
            layers.append(ready)

        # How far the effect reaches from its middle at any of the frames:
        # the corners of every sprite, however it is turned.
        reach = 0.0
        for ready in layers:
            for number, particle in enumerate(ready.particles):
                if number % 32 == 0:
                    self._check()
                for t in self.times:
                    state = _state(particle, ready.layer, ready.placement, t)
                    if state is None:
                        continue
                    cx, cy, ux, uy, vx, vy = _sprite(particle, ready.layer, ready.card,
                                                     ready.placement, state)
                    far = max(abs(cx) + abs(ux) + abs(vx), abs(cy) + abs(uy) + abs(vy))
                    if far > reach and math.isfinite(far):
                        reach = far
        if reach <= 1e-9:
            reach = 1.0
        self._scale = (self.resolution / 2) / (reach * self.margin)
        self._layers = layers
        return layers

    def __iter__(self):
        layers = self.prepare()
        resolution, scale, half = self.resolution, self._scale, self.resolution / 2
        for done, t in enumerate(self.times, start=1):
            self._check()
            canvas = np.zeros((resolution, resolution, 4), np.float32)
            for ready in layers:
                self._draw_layer(canvas, ready, t, scale, half)
            yield Image.fromarray(_to_rgba8(canvas), "RGBA")
            if self._progress:
                self._progress(done, self.frames)
        for ready in layers:
            name = ready.layer.name
            if not ready.drawn and ready.edge_on and ready.edge_on >= ready.small:
                self._warn(f"layer '{name}': it is seen edge-on from here, so it is not drawn "
                           "(another elevation shows it)")
            elif ready.alive and ready.small * 2 > ready.alive:
                self._warn(f"layer '{name}': its particles are smaller than a pixel at this "
                           "resolution, so they are faint (a larger picture shows them)")

    def _draw_layer(self, canvas, ready: _Drawn, t, scale, half) -> None:
        layer = ready.layer
        base = self._textures.get(layer.texture_url)
        additive = layer.blend_mode == "add"
        resolution = self.resolution
        for number, particle in enumerate(ready.particles):
            if number % 32 == 0:
                self._check()
            state = _state(particle, layer, ready.placement, t)
            if state is None:
                continue
            ready.alive += 1
            cx, cy, ux, uy, vx, vy = _sprite(particle, layer, ready.card, ready.placement, state)
            cx, cy = half + cx * scale, half - cy * scale
            ux, uy, vx, vy = ux * scale, -uy * scale, vx * scale, -vy * scale
            if not all(math.isfinite(value) for value in (cx, cy, ux, uy, vx, vy)):
                continue
            # How wide and how high the sprite is, measured square to its sides.
            # One thinner than a pixel is drawn a pixel thick and as much
            # fainter as it is thinner, which is what it covers of the pixel:
            # a sprite scaled to nothing, or seen edge-on, leaves no mark.
            wide, high = math.hypot(ux, uy), math.hypot(vx, vy)
            area = abs(ux * vy - vx * uy)
            across = 2.0 * area / high if high > 0.0 else 0.0
            up = 2.0 * area / wide if wide > 0.0 else 0.0
            cover = min(1.0, across) * min(1.0, up)
            if cover < FAINTEST:
                if 2.0 * max(wide, high) >= 1.0 and min(across, up) < FAINTEST:
                    ready.edge_on += 1
                elif cover > 1e-6:      # one scaled to nothing is not there at any size
                    ready.small += 1
                continue
            if across < 1.0:
                ux, uy = ux / across, uy / across
            if up < 1.0:
                vx, vy = vx / up, vy / up
            source = _sheet_cell(base, ready.sheet, state.life, state.age, particle) or base
            placed = _raster(source, cx, cy, ux, uy, vx, vy, resolution, state.color, state.uv,
                             layer.repeat)
            if placed is None:
                continue
            pixels = placed[0]
            if cover < 1.0:
                if cover < 0.5:
                    ready.small += 1
                pixels = pixels.copy()
                pixels[:, :, 3] *= cover
            ready.drawn += 1
            _blend(canvas, pixels, placed[1], placed[2], additive)


def render_frames(effect: awp.Effect, find_texture, frames: int = 30, resolution: int = 256,
                  margin: float = 1.2, cancel_check=None, progress=None, *,
                  duration: float | None = None,
                  elevation: float = ELEVATION) -> tuple[list[Image.Image], list[str]]:
    """Simulate ``effect`` and draw ``frames`` evenly spaced RGBA frames.

    This holds every frame at once; :class:`Drawing` gives them one by one
    and also says what it had to leave out. The options are its own.
    Returns the frames and the missing texture URLs.
    """
    drawing = Drawing(effect, find_texture, frames, resolution, margin, duration=duration,
                      elevation=elevation, cancel_check=cancel_check, progress=progress)
    return list(drawing), drawing.missing
