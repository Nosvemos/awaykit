"""Runs inside Blender: finish what Blender's glTF importer leaves undone.

awd2gltf writes an Away3D light with its own strength, a number without a
unit where 1 lights a surface fully. Blender's importer reads that number as
lux or candela, which leaves the scene nearly black. :func:`finish` sets the
strength Blender needs from the numbers awd2gltf keeps beside each light, and
makes the camera the file marks as active the camera of the scene.

A sun gets ``diffuse * pi`` W/m2, which lights a white surface exactly as
strongly as in Away3D. A point light in Away3D keeps its full strength up to
its radius and fades to nothing at its fall-off distance, while Blender's
fades with the square of the distance from the start. The two cannot agree
everywhere, so the power is chosen to match at the middle of the model, or at
the radius when the model is farther away than that.
"""
import math

from mathutils import Vector

LIGHT_KEY = "awd2gltf_light"
ACTIVE_KEY = "awd2gltf_active"


def centre_of(objects):
    """The middle of the meshes among ``objects``, or ``None`` without any."""
    low = Vector((math.inf,) * 3)
    high = Vector((-math.inf,) * 3)
    for ob in objects:
        if ob.type != "MESH":
            continue
        for corner in ob.bound_box:
            point = ob.matrix_world @ Vector(corner)
            low = Vector(map(min, low, point))
            high = Vector(map(max, high, point))
    return None if low.x == math.inf else (low + high) / 2


def light_strength(kind, diffuse, distance=0.0, radius=0.0):
    """Blender's strength for an Away3D light: W/m2 for a sun, W for a point."""
    if kind == "SUN":
        return diffuse * math.pi
    reach = min(distance, radius) if radius > 0 else distance
    return diffuse * 4 * math.pi ** 2 * max(reach, 1e-3) ** 2


def finish_light(ob, centre):
    facts = ob.get(LIGHT_KEY)
    if facts is None or "diffuse" not in facts:
        return
    diffuse = float(facts["diffuse"])
    data = ob.data
    if data.type == "SUN":
        data.energy = light_strength("SUN", diffuse)
    elif data.type == "POINT":
        place = ob.matrix_world.translation
        distance = (place - centre).length if centre is not None else 0.0
        radius = float(facts.get("radius", 0.0))
        data.energy = light_strength("POINT", diffuse, distance or radius or 1.0, radius)
    else:
        return
    data.specular_factor = float(facts.get("specular", diffuse)) / diffuse if diffuse > 0 else 0.0
    data.use_shadow = bool(facts.get("castsShadows", False))


def finish(scene, objects, take_camera=False):
    """Set up the lights and the active camera among freshly imported ``objects``.

    A scene that already has a camera keeps it, unless ``take_camera`` is set.
    """
    objects = list(objects)
    centre = centre_of(objects)
    for ob in objects:
        if ob.type == "LIGHT":
            finish_light(ob, centre)
        elif ob.type == "CAMERA" and ob.data.get(ACTIVE_KEY):
            if take_camera or scene.camera is None:
                scene.camera = ob
