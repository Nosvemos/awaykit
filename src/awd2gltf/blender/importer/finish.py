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

glTF has no sky box, and Blender's world takes one picture of the whole sky
(longitude across, latitude down), not the six faces of a cube. The faces are
read from the file awd2gltf wrote and laid out as that picture.
"""
import base64
import json
import math
import os
import struct

import numpy as np
from mathutils import Vector

LIGHT_KEY = "awd2gltf_light"
ACTIVE_KEY = "awd2gltf_active"
SKYBOX_KEY = "awd2gltf_skybox"
#: the widest sky picture that is made, in pixels
SKY_WIDTH = 4096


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


def _file_parts(path):
    """The description of a glTF or GLB file and a function that reads its buffers."""
    with open(path, "rb") as handle:
        raw = handle.read()
    if raw[:4] != b"glTF":
        folder = os.path.dirname(os.path.abspath(path))

        def buffer(entry):
            uri = entry.get("uri", "")
            if uri.startswith("data:"):
                return base64.b64decode(uri.split(",", 1)[1])
            with open(os.path.join(folder, uri), "rb") as source:
                return source.read()
        return json.loads(raw.decode("utf-8")), buffer, folder
    at, chunks = 12, {}
    while at + 8 <= len(raw):
        size, kind = struct.unpack_from("<I4s", raw, at)
        chunks.setdefault(kind, raw[at + 8:at + 8 + size])
        at += 8 + size + (-size % 4)
    return json.loads(chunks[b"JSON"].decode("utf-8")), lambda entry: chunks.get(b"BIN\0", b""), ""


def sky_images(path):
    """The sky box of the file at ``path``: ``(name, six pictures as file bytes)``.

    The pictures are in the order +X, -X, +Y, -Y, +Z, -Z. ``None`` when the
    file has no sky box or it cannot be read.
    """
    try:
        gltf, buffer, folder = _file_parts(path)
        sky = (gltf.get("scenes") or [{}])[0].get("extras", {}).get(SKYBOX_KEY)
        if not sky or len(sky.get("textures", ())) != 6:
            return None
        pictures = []
        for index in sky["textures"]:
            texture = gltf["textures"][index]
            if "source" not in texture:         # a WebP picture is named by an extension
                texture = texture["extensions"]["EXT_texture_webp"]
            image = gltf["images"][texture["source"]]
            if "bufferView" in image:
                view = gltf["bufferViews"][image["bufferView"]]
                start = view.get("byteOffset", 0)
                data = buffer(gltf["buffers"][view["buffer"]])
                pictures.append(data[start:start + view["byteLength"]])
            elif image["uri"].startswith("data:"):
                pictures.append(base64.b64decode(image["uri"].split(",", 1)[1]))
            else:
                with open(os.path.join(folder, image["uri"]), "rb") as source:
                    pictures.append(source.read())
        return str(sky.get("name") or "sky"), pictures
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return None


def sky_picture(faces, width):
    """Six cube faces as one picture of the whole sky, the way Blender's world reads it.

    ``faces`` are equal squares in the order +X, -X, +Y, -Y, +Z, -Z with their
    top row first, as awd2gltf writes them: for a cube map sampler, which sees
    the cube from inside with X mirrored. The picture is ``width`` across and
    half as high, top row first.
    """
    height = width // 2
    across = (np.arange(width) + 0.5) / width * 2 * math.pi - math.pi
    up = math.pi / 2 - (np.arange(height) + 0.5) / height * math.pi
    level = np.cos(up)[:, None]
    # the direction every pixel looks in, in Blender's axes (Z up)
    east, north = -level * np.cos(across)[None], level * np.sin(across)[None]
    top = np.broadcast_to(np.sin(up)[:, None], east.shape)
    # the same direction as the cube map sampler takes it: glTF's axes, X mirrored
    x, y, z = -east, top, -north
    size = faces[0].shape[0]
    out = np.empty((height, width) + faces[0].shape[2:], faces[0].dtype)
    longest = np.argmax(np.stack([np.abs(x), np.abs(y), np.abs(z)]), axis=0)
    sides = ((0, x, -z, -y), (0, -x, z, -y), (1, y, x, z), (1, -y, x, -z),
             (2, z, x, -y), (2, -z, -x, -y))
    for face, (axis, along, right, down) in zip(faces, sides):
        here = (longest == axis) & (along > 0)
        col = ((right[here] / along[here] + 1) / 2 * size).astype(np.int64).clip(0, size - 1)
        row = ((down[here] / along[here] + 1) / 2 * size).astype(np.int64).clip(0, size - 1)
        out[here] = face[row, col]
    return out


def setup_sky(scene, path):
    """Make the sky box of the file at ``path`` the world of ``scene``; its name, or ``None``."""
    found = sky_images(path)
    if found is None:
        return None
    import bpy
    name, pictures = found
    faces = []
    for data in pictures:
        image = bpy.data.images.new("awd2gltf face", 1, 1)
        try:
            image.pack(data=data, data_len=len(data))
            image.source = "FILE"
            wide, high = image.size
            pixels = np.empty(wide * high * 4, np.float32)
            image.pixels.foreach_get(pixels)
        finally:
            bpy.data.images.remove(image)
        if wide != high or wide < 1:
            return None
        faces.append(pixels.reshape(high, wide, 4)[::-1])          # Blender keeps the bottom row first
    if len({face.shape for face in faces}) != 1:
        return None
    picture = sky_picture(faces, min(SKY_WIDTH, 4 * faces[0].shape[0]))
    image = bpy.data.images.new(name, picture.shape[1], picture.shape[0], alpha=False)
    image.pixels.foreach_set(np.ascontiguousarray(picture[::-1]).ravel())
    image.pack()
    world = bpy.data.worlds.new(name)
    if getattr(world, "node_tree", None) is None:
        world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputWorld")
    background = tree.nodes.new("ShaderNodeBackground")
    sky = tree.nodes.new("ShaderNodeTexEnvironment")
    sky.image = image
    sky.location, background.location, output.location = (-300, 0), (0, 0), (200, 0)
    tree.links.new(sky.outputs["Color"], background.inputs["Color"])
    tree.links.new(background.outputs["Background"], output.inputs["Surface"])
    scene.world = world
    return name


def finish(scene, objects, take_camera=False, sky=None):
    """Set up the lights and the active camera among freshly imported ``objects``.

    A scene that already has a camera keeps it, unless ``take_camera`` is set.
    ``sky`` is the file the objects came from: its sky box, if it has one,
    becomes the world of the scene.
    """
    if sky:
        setup_sky(scene, sky)
    objects = list(objects)
    centre = centre_of(objects)
    for ob in objects:
        if ob.type == "LIGHT":
            finish_light(ob, centre)
        elif ob.type == "CAMERA" and ob.data.get(ACTIVE_KEY):
            if take_camera or scene.camera is None:
                scene.camera = ob
