"""Turntable renderer, run inside Blender (4.2 or newer).

    blender --background --factory-startup --python render_turntable.py -- JOB.json

The job file is written by ``awd2gltf.render``. This script imports the model
(a ``.glb``), sets up lights, camera and materials for the chosen shading,
spins the model about the vertical axis and renders one PNG per frame on a
transparent background. It also writes ``raw.json`` with the screen position of
every marker in every frame; cropping and the final JSON happen afterwards in
system Python.

Shadings:

* ``studio``  - the imported PBR materials under an HDRI, a sun light and the
  chosen view transform.
* ``unlit``   - base colour (and emission) only, no lighting at all.
* ``away3d``  - the Away3D/Stage3D default material equations (Blinn-Phong with
  one directional light, ambient term, gloss from the specular map, glow,
  ambient occlusion and alpha mask), evaluated as emission so Blender adds no
  lighting of its own. This reproduces how the model looks in an Away3D
  scene, using the source channel textures from the job file.

This file must only import Blender's own modules and the standard library.
"""
import json
import math
import os
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector


def rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def direction(elevation, azimuth):
    """Unit vector at ``elevation`` degrees above the ground plane and
    ``azimuth`` degrees counter-clockwise from +X (Blender Z-up)."""
    el, az = math.radians(elevation), math.radians(azimuth)
    return Vector((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)))


def ensure_nodes(block):
    if getattr(block, "node_tree", None) is None:
        block.use_nodes = True
    return block.node_tree


# --- scene -----------------------------------------------------------------

def scene_bounds(objects):
    lo = Vector((math.inf,) * 3)
    hi = Vector((-math.inf,) * 3)
    for ob in objects:
        if ob.type != "MESH" or ob.hide_render:
            continue
        for corner in ob.bound_box:
            w = ob.matrix_world @ Vector(corner)
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))
    if lo.x == math.inf:
        lo, hi = Vector((-1, -1, -1)), Vector((1, 1, 1))
    centre = (lo + hi) / 2
    radius = max((hi - lo).length / 2, 1e-4)
    return centre, radius


def turntable_root(centre):
    root = bpy.data.objects.new("turntable", None)
    bpy.context.scene.collection.objects.link(root)
    root.location = centre
    bpy.context.view_layer.update()
    for ob in list(bpy.context.scene.objects):
        if ob is not root and ob.parent is None:
            ob.parent = root
            ob.matrix_parent_inverse = root.matrix_world.inverted()
    return root


def setup_world(job):
    world = bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    nt = ensure_nodes(world)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = job["world_strength"]
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    color = (*rgb(job["world_color"]), 1.0)
    hdri = job.get("hdri") or ""
    path = ""
    if hdri:
        path = hdri if os.path.isabs(hdri) else os.path.join(
            bpy.utils.system_resource("DATAFILES", path="studiolights/world"), hdri)
    if path and os.path.isfile(path):
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(path, check_existing=True)
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 1.0
        nt.links.new(env.outputs["Color"], mix.inputs["A"])
        mix.inputs["B"].default_value = color
        nt.links.new(mix.outputs["Result"], bg.inputs["Color"])
    else:
        if hdri:
            print(f"[awd2gltf] HDRI not found: {hdri}; using a plain world colour")
        bg.inputs["Color"].default_value = color


def setup_sun(job):
    data = bpy.data.lights.new("Sun", "SUN")
    data.energy = job["light_strength"]
    data.color = rgb(job["light_color"])
    sun = bpy.data.objects.new("Sun", data)
    to_light = direction(job["light_elevation"], job["light_azimuth"])
    sun.rotation_euler = to_light.to_track_quat("Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(sun)


def setup_camera(job, centre, radius):
    data = bpy.data.cameras.new("Camera")
    cam = bpy.data.objects.new("Camera", data)
    bpy.context.scene.collection.objects.link(cam)
    view = direction(job["camera_elevation"], job["camera_azimuth"])
    margin = job["margin"]
    # Before the angle: Blender keeps the lens, not the angle, so an angle set
    # while the sensor still fits the width becomes another one once it fits
    # the height (35 degrees asked for came out as 23.7).
    data.sensor_fit = "VERTICAL"
    if job["orthographic"]:
        distance = job.get("distance") or radius * 4.0
        data.type = "ORTHO"
        data.ortho_scale = radius * 2.0 * margin
    else:
        half = math.radians(max(1.0, min(job["fov"], 170.0)) / 2)
        fitted = max(radius * margin / max(math.sin(half), 1e-3), radius * 1.5)
        distance = job.get("distance") or fitted
        data.type = "PERSP"
        data.angle = 2 * half
    data.clip_start = max(1e-3, min(radius * 1e-3, distance * 1e-3))
    data.clip_end = distance + radius * 4.0 + 1.0
    cam.location = centre + view * distance
    cam.rotation_euler = (centre - cam.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = cam
    return cam


def setup_render(job):
    sc = bpy.context.scene
    engines = {"eevee": ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"), "cycles": ("CYCLES",),
               "workbench": ("BLENDER_WORKBENCH",)}
    for engine in engines[job["engine"]]:
        try:
            sc.render.engine = engine
            break
        except TypeError:
            continue
    sc.render.resolution_x = sc.render.resolution_y = job["resolution"]
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = True
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    if job["engine"] == "eevee":
        sc.eevee.taa_render_samples = job["samples"]
    elif job["engine"] == "cycles":
        sc.cycles.samples = job["samples"]
        sc.cycles.device = "CPU"
    try:
        sc.view_settings.view_transform = job["view_transform"]
    except TypeError:
        print(f"[awd2gltf] view transform {job['view_transform']!r} unavailable")
    sc.view_settings.look = "None"


# --- materials -------------------------------------------------------------

class Graph:
    """A tiny helper for building shader node graphs."""

    def __init__(self, material):
        self.nt = ensure_nodes(material)
        self.nt.nodes.clear()

    def node(self, kind):
        return self.nt.nodes.new("ShaderNode" + kind)

    def put(self, value, socket):
        if hasattr(value, "node"):
            self.nt.links.new(value, socket)
        else:
            if socket.type == "RGBA" and len(value) == 3:
                value = (*value, 1.0)
            socket.default_value = value

    def math(self, op, a, b=0.0, clamp=False):
        n = self.node("Math")
        n.operation = op
        n.use_clamp = clamp
        self.put(a, n.inputs[0])
        self.put(b, n.inputs[1])
        return n.outputs[0]

    def vec(self, op, a, b=(0.0, 0.0, 0.0)):
        n = self.node("VectorMath")
        n.operation = op
        self.put(a, n.inputs[0])
        self.put(b, n.inputs[3] if op == "SCALE" else n.inputs[1])
        return n.outputs["Value" if op == "DOT_PRODUCT" else "Vector"]

    def image(self, path, non_color=True):
        if not path or not os.path.isfile(path):
            return None
        n = self.node("TexImage")
        n.image = bpy.data.images.load(path, check_existing=True)
        if non_color:
            n.image.colorspace_settings.name = "Non-Color"
        n.image.alpha_mode = "CHANNEL_PACKED"
        n.extension = "REPEAT"
        return n

    def output(self, color, alpha=1.0):
        emission = self.node("Emission")
        self.put(color, emission.inputs["Color"])
        transparent = self.node("BsdfTransparent")
        mix = self.node("MixShader")
        self.put(alpha, mix.inputs[0])
        self.put(transparent.outputs[0], mix.inputs[1])
        self.put(emission.outputs[0], mix.inputs[2])
        self.put(mix.outputs[0], self.node("OutputMaterial").inputs["Surface"])


def principled_of(material):
    if not material or not material.node_tree:
        return None
    for node in material.node_tree.nodes:
        if node.type == "BSDF_PRINCIPLED":
            return node
    return None


def linked_source(socket):
    return socket.links[0].from_socket if socket.is_linked else None


def unlit_material(material, emission_strength):
    """Base colour plus emission, without lighting, keeping the alpha."""
    bsdf = principled_of(material)
    if bsdf is None:
        return
    nt = material.node_tree
    base = linked_source(bsdf.inputs["Base Color"])
    alpha = linked_source(bsdf.inputs["Alpha"])
    glow = linked_source(bsdf.inputs["Emission Color"])
    add = nt.nodes.new("ShaderNodeVectorMath")
    add.operation = "ADD"
    if base:
        nt.links.new(base, add.inputs[0])
    else:
        add.inputs[0].default_value = bsdf.inputs["Base Color"].default_value[:3]
    if glow:
        scale = nt.nodes.new("ShaderNodeVectorMath")
        scale.operation = "SCALE"
        nt.links.new(glow, scale.inputs[0])
        scale.inputs[3].default_value = emission_strength
        nt.links.new(scale.outputs[0], add.inputs[1])
    emission = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(add.outputs[0], emission.inputs["Color"])
    transparent = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    if alpha:
        nt.links.new(alpha, mix.inputs[0])
    else:
        mix.inputs[0].default_value = bsdf.inputs["Alpha"].default_value
    nt.links.new(transparent.outputs[0], mix.inputs[1])
    nt.links.new(emission.outputs[0], mix.inputs[2])
    out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
    nt.links.new(mix.outputs[0], out.inputs["Surface"])


def away3d_material(name, channels, settings, job, base_color):
    """Away3D's default lit material, computed as an emission shader.

    ``channels`` maps diffuse/normal/specular/emissive/ambient/alpha to PNG
    files holding the source textures unchanged (Stage3D samples them as plain
    numbers, hence Non-Color everywhere and the Raw view transform).
    """
    mat = bpy.data.materials.new(name + "_away3d")
    mat.use_backface_culling = not settings.get("double_sided")
    g = Graph(mat)
    tex = {ch: g.image(path) for ch, path in channels.items()}
    diffuse = tex.get("diffuse")
    base = diffuse.outputs["Color"] if diffuse else base_color
    geometry = g.node("NewGeometry")
    normal = geometry.outputs["Normal"]
    if tex.get("normal"):
        n = g.node("NormalMap")
        g.put(tex["normal"].outputs["Color"], n.inputs["Color"])
        normal = n.outputs["Normal"]
    view = geometry.outputs["Incoming"]

    # The light direction is fixed in world space while the model spins,
    # exactly as a scene light behaves in Away3D.
    light = tuple(direction(job["light_elevation"], job["light_azimuth"]))
    light_color = rgb(job["light_color"])
    ndl = g.math("MAXIMUM", g.vec("DOT_PRODUCT", normal, light), 0.0)
    direct = g.vec("SCALE", light_color, g.math("MULTIPLY", ndl, job["light_strength"]))
    direct = g.vec("MINIMUM", direct, (1.0, 1.0, 1.0))
    ambient = tuple(c * job["ambient_strength"] for c in rgb(job["ambient_color"]))
    half = g.vec("NORMALIZE", g.vec("ADD", light, view))
    ndh = g.math("MAXIMUM", g.vec("DOT_PRODUCT", normal, half), 0.0)
    gloss = settings.get("gloss", 50.0)
    strength = job["specular_strength"] * settings.get("specular", 1.0)
    if tex.get("specular"):
        split = g.node("SeparateXYZ")
        g.put(tex["specular"].outputs["Color"], split.inputs[0])
        strength = g.math("MULTIPLY", split.outputs["X"], strength)
        gloss = g.math("MULTIPLY", split.outputs["Y"], gloss)
    spec = g.math("MULTIPLY", g.math("POWER", ndh, gloss), strength)
    specular = g.vec("SCALE", light_color, spec)
    color = g.vec("ADD", g.vec("MULTIPLY", base, g.vec("ADD", direct, ambient)), specular)

    alpha = 1.0
    if tex.get("alpha"):
        mask = g.node("SeparateXYZ")
        g.put(tex["alpha"].outputs["Color"], mask.inputs[0])
        alpha = g.math("GREATER_THAN", mask.outputs["X"], 0.499999)
        color = g.vec("SCALE", color, mask.outputs["X"])
    if tex.get("emissive"):
        color = g.vec("ADD", color, g.vec("SCALE", tex["emissive"].outputs["Color"],
                                          job["emission_strength"]))
    if tex.get("ambient"):
        color = g.vec("MULTIPLY", color, tex["ambient"].outputs["Color"])
    g.output(color, alpha)
    return mat


def apply_shading(job):
    shading = job["shading"]
    materials = job.get("materials") or {}
    seen = set()
    for ob in bpy.context.scene.objects:
        if ob.type != "MESH":
            continue
        for slot in ob.material_slots:
            mat = slot.material
            if mat is None:
                continue
            if shading == "away3d":
                key = str(mat.get("awd2gltf_material", ""))
                info = materials.get(key)
                if info is None:
                    continue
                bsdf = principled_of(mat)
                base = tuple(bsdf.inputs["Base Color"].default_value[:3]) if bsdf else (0.6,) * 3
                if not info["channels"].get("diffuse") and base == (1.0, 1.0, 1.0):
                    base = (0.6, 0.6, 0.6)
                cache_key = ("away3d", key)
                if cache_key not in seen:
                    seen.add(cache_key)
                    info["blender"] = away3d_material(mat.name, info["channels"],
                                                      info["settings"], job, base).name
                slot.material = bpy.data.materials[info["blender"]]
            elif shading == "unlit":
                if mat.name not in seen:
                    seen.add(mat.name)
                    unlit_material(mat, job["emission_strength"])
            else:
                bsdf = principled_of(mat)
                if bsdf is not None and "Emission Strength" in bsdf.inputs:
                    if bsdf.inputs["Emission Color"].is_linked:
                        bsdf.inputs["Emission Strength"].default_value = job["emission_strength"]


# --- animation -------------------------------------------------------------

def animated(ob):
    """The animation data an imported object carries: its own (an armature's
    joints) and that of its shape keys (a vertex animation)."""
    keys = getattr(getattr(ob, "data", None), "shape_keys", None)
    return [anim for anim in (ob.animation_data, keys.animation_data if keys else None) if anim]


def choose_clip(name):
    """Solo one imported animation (by name, or the first); return its range."""
    end = 1.0
    found = False
    for ob in bpy.context.scene.objects:
        for anim in animated(ob):
            tracks = list(anim.nla_tracks)
            names = [strip.action.name if strip.action else ""
                     for tr in tracks for strip in tr.strips]
            pick = 0
            if name:
                matches = [i for i, tr in enumerate(tracks)
                           if any(s.action and s.action.name.split(".")[0] == name
                                  for s in tr.strips)]
                if not matches and anim.action and anim.action.name.split(".")[0] == name:
                    pick = None
                elif matches:
                    pick = matches[0]
                else:
                    print(f"[awd2gltf] animation {name!r} not on {ob.name} (has {names})")
                    continue
            if pick is not None and tracks:
                anim.action = None
                for i, tr in enumerate(tracks):
                    tr.mute = i != pick
                for strip in tracks[pick].strips:
                    end = max(end, strip.frame_end)
            elif anim.action:
                end = max(end, anim.action.frame_range[1])
            found = True
    return found, end


# --- main ------------------------------------------------------------------

def main():
    job_path = sys.argv[sys.argv.index("--") + 1]
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    out_dir = job["frames_dir"]
    os.makedirs(out_dir, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=job["model"])
    sc = bpy.context.scene

    hidden = job.get("hide") or []
    for ob in sc.objects:
        # the renderer lights the model itself; the file's own lights stay out
        if ob.type == "LIGHT" or any(h in ob.name for h in hidden):
            ob.hide_render = True
    apply_shading(job)

    centre, radius = scene_bounds(sc.objects)
    root = turntable_root(centre)
    setup_world(job)
    if job["shading"] == "studio":
        setup_sun(job)
    cam = setup_camera(job, centre, radius)
    setup_render(job)

    markers = [ob for ob in sc.objects if ob.type == "EMPTY" and ob.get("marker")
               and not ob.hide_render]
    points = {ob.name: [] for ob in markers}
    has_clip, clip_end = choose_clip(job.get("animation"))

    frames = job["frames"]
    step = job["degrees"] / frames if frames > 1 else 0.0
    res = job["resolution"]
    files = []
    for f in range(frames):
        root.rotation_euler.z = math.radians(job["start_angle"] + f * step)
        if has_clip and clip_end > 1:
            t = 1.0 + (clip_end - 1.0) * (f / max(frames - 1, 1))
            sc.frame_set(int(t), subframe=t - int(t))
        else:
            sc.frame_set(1)
        bpy.context.view_layer.update()
        if f == 0 and job.get("blend"):
            bpy.ops.file.pack_all()
            bpy.ops.wm.save_as_mainfile(filepath=job["blend"], copy=True)
        if job.get("scene_only"):
            break
        name = job["pattern"].format(name=job["name"], index=f + job["first_index"])
        sc.render.filepath = os.path.join(out_dir, name)
        bpy.ops.render.render(write_still=True)
        files.append(name)
        for ob in markers:
            co = world_to_camera_view(sc, cam, ob.matrix_world.translation)
            visible = co.z > 0 and 0 <= co.x <= 1 and 0 <= co.y <= 1
            # 0..1 spans the outer pixel edges; pixel i's centre is (i + 0.5) / res
            points[ob.name].append([co.x * res - 0.5, (1 - co.y) * res - 0.5] if visible else None)
        print(f"[awd2gltf] frame {f + 1}/{frames}", flush=True)

    with open(os.path.join(out_dir, job["raw"]), "w", encoding="utf-8") as f:
        json.dump({"resolution": res, "frames": files, "points": points}, f)


if __name__ == "__main__":
    main()
