"""Writing a :class:`~awd2gltf.build.Model` as glTF 2.0 (``.glb`` or ``.gltf``)."""
from __future__ import annotations

import json
import math
import os
import re
import struct
from pathlib import Path

import numpy as np

from . import __version__, pictures
from .build import Model, OutCamera, OutLight, decompose
from .files import FileNames, input_files, write_atomic

# glTF constants
ARRAY_BUFFER = 34962
ELEMENT_ARRAY_BUFFER = 34963
FLOAT = 5126
UNSIGNED_SHORT = 5123
UNSIGNED_INT = 5125
LINEAR = 9729
LINEAR_MIPMAP_LINEAR = 9987
REPEAT = 10497
CLAMP_TO_EDGE = 33071

#: scene ``extras`` key of a sky box: its six textures, +X -X +Y -Y +Z -Z
SKYBOX_KEY = "awd2gltf_skybox"
#: where each texture of a material sits in the glTF JSON, by role
_TEXTURE_PATHS = {
    "base_color": "pbrMetallicRoughness/baseColorTexture",
    "metallic_roughness": "pbrMetallicRoughness/metallicRoughnessTexture",
    "normal": "normalTexture",
    "occlusion": "occlusionTexture",
    "emissive": "emissiveTexture",
    "specular": "extensions/KHR_materials_specular/specularTexture",
}

_GLB_MAGIC = 0x46546C67
_JSON_CHUNK = 0x4E4F534A
_BIN_CHUNK = 0x004E4942

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


class _Document:
    """Accumulates the glTF JSON and its single binary buffer."""

    def __init__(self, model: Model):
        self.model = model
        self.json: dict = {
            "asset": {"version": "2.0", "generator": f"awd2gltf {__version__}"},
            "scene": 0, "scenes": [{"name": model.name, "nodes": []}],
            "nodes": [], "buffers": [], "bufferViews": [], "accessors": [],
        }
        self.chunks: list[bytes] = []
        self.length = 0
        self.extensions: set[str] = set()
        #: the extensions a reader cannot do without
        self.required: set[str] = set()
        self.files: list[Path] = []

    # -- buffer helpers --------------------------------------------------
    def view(self, data: bytes, target: int | None = None) -> int:
        pad = (-self.length) % 4
        if pad:
            self.chunks.append(b"\0" * pad)
            self.length += pad
        view = {"buffer": 0, "byteOffset": self.length, "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        self.chunks.append(data)
        self.length += len(data)
        self.json["bufferViews"].append(view)
        return len(self.json["bufferViews"]) - 1

    def accessor(self, array: np.ndarray, kind: str, target: int | None = None,
                 bounds: bool = False) -> int:
        if array.dtype == np.float32:
            component = FLOAT
            if not np.isfinite(array).all():    # glTF holds no NaN and no infinity
                array = np.nan_to_num(array, nan=0.0, posinf=0.0, neginf=0.0)
        elif array.dtype == np.uint16:
            component = UNSIGNED_SHORT
        else:
            array = array.astype(np.uint32)
            component = UNSIGNED_INT
        array = np.ascontiguousarray(array)
        acc = {"bufferView": self.view(array.tobytes(), target), "componentType": component,
               "count": int(len(array)), "type": kind}
        if bounds and len(array):
            flat = array.reshape(len(array), -1)
            acc["min"] = [float(v) for v in flat.min(axis=0)]
            acc["max"] = [float(v) for v in flat.max(axis=0)]
        self.json["accessors"].append(acc)
        return len(self.json["accessors"]) - 1

    def binary(self) -> bytes:
        return b"".join(self.chunks)


def _unit(value: float, default: float) -> float:
    """A factor glTF wants between 0 and 1: clipped, or ``default`` when it is no number."""
    value = float(value)
    return round(min(max(value, 0.0), 1.0), 6) if math.isfinite(value) else default


def _scrub(value, found: list[float]):
    """``value`` with every NaN and infinity in it made 0: JSON has neither."""
    if isinstance(value, float):
        if math.isfinite(value):
            return value
        found.append(value)
        return 0.0
    if isinstance(value, dict):
        return {key: _scrub(item, found) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item, found) for item in value]
    return value


def _image_name(model: Model, stem: str, mat_index: int, role: str) -> str:
    material = model.materials[mat_index].name
    prefix = stem if material == model.name else f"{stem}_{material}"
    base = _SAFE.sub("_", f"{prefix}_{role}").strip("_")
    return base or f"image_{mat_index}_{role}"


def _build(model: Model, external_images: Path | None, tag: bool = False) -> _Document:
    doc = _Document(model)
    j = doc.json

    # materials and textures
    j["textures"], j["images"] = [], []
    j["samplers"] = [{"magFilter": LINEAR, "minFilter": LINEAR_MIPMAP_LINEAR,
                      "wrapS": REPEAT, "wrapT": REPEAT}]
    image_index: dict[int, int] = {}
    names = None if external_images is None else \
        FileNames(external_images.parent, input_files(model))
    # pictures beside a .gltf carry its name, as its .bin does, so two models
    # written to one folder keep their pictures apart
    stem = model.name if external_images is None else external_images.stem

    def add_texture(image, name: str, sampler: int = 0) -> int:
        key = id(image)
        if key not in image_index:
            data, kind = pictures.encode(image, model.texture_format, model.texture_quality,
                                         keep_alpha=True)
            if external_images is None:
                j["images"].append({"name": name, "mimeType": pictures.MODEL_FORMATS[kind],
                                    "bufferView": doc.view(data)})
            else:
                # never the name of a picture the model was read from, nor one twice
                file = names.claim(name, pictures.suffix(kind))
                image_path = external_images.parent / file
                write_atomic(image_path, data)
                doc.files.append(image_path)
                j["images"].append({"name": name, "uri": file})
            source = len(j["images"]) - 1
            if kind == "webp":      # core glTF knows PNG and JPEG only
                j["textures"].append({"sampler": sampler,
                                      "extensions": {"EXT_texture_webp": {"source": source}}})
                doc.extensions.add("EXT_texture_webp")
                doc.required.add("EXT_texture_webp")
            else:
                j["textures"].append({"sampler": sampler, "source": source})
            image_index[key] = len(j["textures"]) - 1
        return image_index[key]

    if model.materials:
        j["materials"] = []

        def texture(mat_index: int, role: str) -> dict | None:
            material = model.materials[mat_index]
            image = material.images.get(role)
            if image is None:
                return None
            info: dict = {"index": add_texture(image, _image_name(model, stem, mat_index, role))}
            if material.uv_animated:
                # the transform an animation moves; at rest it changes nothing
                info["extensions"] = {"KHR_texture_transform": {
                    "offset": [0.0, 0.0], "rotation": 0.0, "scale": [1.0, 1.0]}}
                doc.extensions.add("KHR_texture_transform")
            return info

        for i, mat in enumerate(model.materials):
            pbr: dict = {"baseColorFactor": [_unit(c, 1.0) for c in mat.base_color],
                         "metallicFactor": _unit(mat.metallic, 0.0),
                         "roughnessFactor": _unit(mat.roughness, 1.0)}
            out: dict = {"name": mat.name, "pbrMetallicRoughness": pbr}
            if (t := texture(i, "base_color")) is not None:
                pbr["baseColorTexture"] = t
            if (t := texture(i, "metallic_roughness")) is not None:
                pbr["metallicRoughnessTexture"] = t
            if (t := texture(i, "normal")) is not None:
                out["normalTexture"] = t
            if (t := texture(i, "occlusion")) is not None:
                out["occlusionTexture"] = t
            if (t := texture(i, "emissive")) is not None:
                out["emissiveTexture"] = t
            if any(mat.emissive):
                out["emissiveFactor"] = [_unit(c, 0.0) for c in mat.emissive]
            if mat.specular is not None:
                ext: dict = {"specularFactor": _unit(mat.specular, 1.0)}
                if (t := texture(i, "specular")) is not None:
                    ext["specularTexture"] = t
                out["extensions"] = {"KHR_materials_specular": ext}
                doc.extensions.add("KHR_materials_specular")
            if mat.unlit:
                out.setdefault("extensions", {})["KHR_materials_unlit"] = {}
                doc.extensions.add("KHR_materials_unlit")
            if mat.alpha_mode != "OPAQUE":
                out["alphaMode"] = mat.alpha_mode
                if mat.alpha_mode == "MASK":
                    out["alphaCutoff"] = _unit(mat.alpha_cutoff, 0.5)
            if mat.double_sided:
                out["doubleSided"] = True
            extras: dict = {}
            if tag:
                extras["awd2gltf_material"] = i
            if mat.blend != "normal":
                extras["awd2gltf_blend"] = mat.blend
            if mat.lights is not None:
                extras["awd2gltf_lights"] = list(mat.lights)
            if extras:
                out["extras"] = extras
            j["materials"].append(out)

    if model.skybox is not None:
        j["samplers"].append({"magFilter": LINEAR, "minFilter": LINEAR,
                              "wrapS": CLAMP_TO_EDGE, "wrapT": CLAMP_TO_EDGE})
        prefix = _SAFE.sub("_", f"{stem}_sky").strip("_") or "sky"
        j["scenes"][0]["extras"] = {SKYBOX_KEY: {
            "name": model.skybox.name,
            "textures": [add_texture(face, f"{prefix}_{side}", sampler=1)
                         for face, side in zip(model.skybox.faces, _SKY_SIDES)]}}
    if not j["images"]:
        for key in ("images", "textures", "samplers"):
            del j[key]

    # meshes
    if model.meshes:
        j["meshes"] = []
    for mesh in model.meshes:
        prims = []
        for prim in mesh.primitives:
            attrs = {"POSITION": doc.accessor(prim.positions, "VEC3", ARRAY_BUFFER, bounds=True),
                     "NORMAL": doc.accessor(prim.normals, "VEC3", ARRAY_BUFFER)}
            if prim.uvs is not None:
                attrs["TEXCOORD_0"] = doc.accessor(prim.uvs, "VEC2", ARRAY_BUFFER)
            if prim.joints is not None and prim.weights is not None:
                attrs["JOINTS_0"] = doc.accessor(prim.joints.astype(np.uint16), "VEC4",
                                                 ARRAY_BUFFER)
                attrs["WEIGHTS_0"] = doc.accessor(prim.weights.astype(np.float32), "VEC4",
                                                  ARRAY_BUFFER)
            small = len(prim.positions) < 65536
            indices = prim.indices.astype(np.uint16 if small else np.uint32)
            out = {"attributes": attrs,
                   "indices": doc.accessor(indices, "SCALAR", ELEMENT_ARRAY_BUFFER),
                   "mode": 4}
            if prim.material is not None:
                out["material"] = prim.material
            if prim.targets:
                out["targets"] = [{"POSITION": doc.accessor(t, "VEC3", ARRAY_BUFFER, bounds=True)}
                                  for t in prim.targets]
            prims.append(out)
        entry: dict = {"name": mesh.name, "primitives": prims}
        if mesh.target_names:
            entry["weights"] = [0.0] * len(mesh.target_names)
            entry["extras"] = {"targetNames": mesh.target_names}
        j["meshes"].append(entry)

    # nodes
    identity = np.eye(4)
    animated = {track.node for anim in model.animations for track in anim.tracks}
    for index, node in enumerate(model.nodes):
        out = {"name": node.name}
        if index in animated:
            # glTF allows an animated node no matrix, only its three parts
            translation, rotation, scale = decompose(node.matrix)
            out["translation"] = [float(v) for v in translation]
            out["rotation"] = [float(v) for v in rotation]
            if not np.allclose(scale, 1.0, atol=1e-6):
                out["scale"] = [float(v) for v in scale]
        elif not np.allclose(node.matrix, identity, atol=1e-9):
            # glTF stores matrices column by column
            out["matrix"] = [float(v) for v in node.matrix.T.reshape(-1)]
        if node.mesh is not None:
            out["mesh"] = node.mesh
            if node.skin is not None and all(
                    p.joints is not None for p in model.meshes[node.mesh].primitives):
                out["skin"] = node.skin
        if node.children:
            out["children"] = list(node.children)
        extras = dict(node.extras)
        if node.marker:
            extras["marker"] = True
        if node.camera is not None:
            out["camera"] = node.camera
        if node.light is not None:
            out["extensions"] = {"KHR_lights_punctual": {"light": node.light}}
            extras["awd2gltf_light"] = _light_extras(model.lights[node.light])
        if extras:
            out["extras"] = extras
        j["nodes"].append(out)
    j["scenes"][0]["nodes"] = list(model.roots)

    if model.lights:
        j["extensions"] = {"KHR_lights_punctual": {"lights": [_light(light) for light in model.lights]}}
        doc.extensions.add("KHR_lights_punctual")
    if model.cameras:
        j["cameras"] = [_camera(c) for c in model.cameras]

    if model.skins:
        j["skins"] = [{
            "name": skin.name, "skeleton": skin.root, "joints": list(skin.joints),
            # matrices are stored column by column
            "inverseBindMatrices": doc.accessor(
                skin.inverse_bind.transpose(0, 2, 1).reshape(-1, 16).astype(np.float32), "MAT4"),
        } for skin in model.skins]

    # animations: one per clip. A vertex animation drives the morph weights of
    # every node that shows the animated mesh; a skeleton animation moves joints.
    if model.animations:
        j["animations"] = []
    for anim in model.animations:
        if anim.uv is not None:
            moving = _uv_animation(doc, anim)
            if moving is not None:
                j["animations"].append(moving)
            continue
        if anim.tracks:
            times = doc.accessor(anim.times.astype(np.float32), "SCALAR", bounds=True)
            samplers, channels = [], []
            for track in anim.tracks:
                for path, values, kind in (("translation", track.translations, "VEC3"),
                                           ("rotation", track.rotations, "VEC4"),
                                           ("scale", track.scales, "VEC3")):
                    if values is None:
                        continue
                    samplers.append({"input": times, "interpolation": "LINEAR",
                                     "output": doc.accessor(values.astype(np.float32), kind)})
                    channels.append({"sampler": len(samplers) - 1,
                                     "target": {"node": track.node, "path": path}})
            j["animations"].append({"name": anim.name, "samplers": samplers,
                                    "channels": channels})
            continue
        nodes = [i for i, n in enumerate(model.nodes) if n.mesh == anim.mesh]
        if not nodes or anim.weights is None:
            continue
        times = doc.accessor(anim.times.astype(np.float32), "SCALAR", bounds=True)
        weights = doc.accessor(anim.weights.reshape(-1).astype(np.float32), "SCALAR")
        j["animations"].append({
            "name": anim.name,
            "samplers": [{"input": times, "output": weights, "interpolation": "LINEAR"}],
            "channels": [{"sampler": 0, "target": {"node": n, "path": "weights"}}
                         for n in nodes[:1]],
        })
        # further nodes sharing the mesh get their own channel on the same sampler
        for n in nodes[1:]:
            j["animations"][-1]["channels"].append(
                {"sampler": 0, "target": {"node": n, "path": "weights"}})
    if "animations" in j and not j["animations"]:
        del j["animations"]

    if doc.extensions:
        j["extensionsUsed"] = sorted(doc.extensions)
    if doc.required:
        j["extensionsRequired"] = sorted(doc.required)
    for key in ("bufferViews", "accessors"):
        if not j[key]:
            del j[key]
    odd: list[float] = []
    doc.json = _scrub(j, odd)
    if odd:
        note = (f"{len(odd)} value{'s' if len(odd) > 1 else ''} in the file "
                f"{'are' if len(odd) > 1 else 'is'} not a number: written as 0")
        if note not in model.warnings:
            model.warnings.append(note)
    return doc


_SKY_SIDES = ("posx", "negx", "posy", "negy", "posz", "negz")


def _light(light: OutLight) -> dict:
    out: dict = {"name": light.name, "type": light.kind,
                 "color": [round(float(c), 6) for c in light.color],
                 "intensity": round(float(light.intensity), 6)}
    if light.kind == "point" and light.fall_off > 0:
        out["range"] = float(light.fall_off)
    return out


def _light_extras(light: OutLight) -> dict:
    """What glTF has no place for: Away3D's own numbers for a light."""
    out: dict = {"diffuse": round(float(light.intensity), 6),
                 "specular": round(float(light.specular), 6),
                 "ambient": round(float(light.ambient), 6),
                 "ambientColor": [round(float(c), 6) for c in light.ambient_color],
                 "castsShadows": light.casts_shadows}
    if light.kind == "point":
        out["radius"] = float(light.radius)
        out["fallOff"] = float(light.fall_off)
    return out


def _camera(camera: OutCamera) -> dict:
    out: dict = {"name": camera.name, "type": camera.projection}
    if camera.projection == "perspective":
        out["perspective"] = {"yfov": round(float(camera.yfov), 6),
                              "znear": float(camera.znear), "zfar": float(camera.zfar)}
    else:
        out["orthographic"] = {"xmag": float(camera.xmag) or 1.0,
                               "ymag": float(camera.ymag) or 1.0,
                               "znear": float(camera.znear), "zfar": float(camera.zfar)}
    if camera.active:
        out["extras"] = {"awd2gltf_active": True}
    return out


def _uv_animation(doc: _Document, anim) -> dict | None:
    """An animation of texture transforms: every texture of every material it
    names follows the same offset, rotation and scale."""
    model = doc.model
    pointers = [f"/materials/{index}/{path}/extensions/KHR_texture_transform"
                for index in anim.materials
                for role, path in _TEXTURE_PATHS.items()
                if model.materials[index].images.get(role) is not None]
    if not pointers or anim.uv is None or not len(anim.uv):
        return None
    keys = anim.uv.astype(np.float32)
    times = doc.accessor(anim.times.astype(np.float32), "SCALAR", bounds=True)
    samplers = [{"input": times, "interpolation": "LINEAR", "output": output} for output in (
        doc.accessor(keys[:, 0:2], "VEC2"),
        doc.accessor(keys[:, 2], "SCALAR"),
        doc.accessor(keys[:, 3:5], "VEC2"))]
    channels = [{"sampler": sampler, "target": {"path": "pointer", "extensions": {
        "KHR_animation_pointer": {"pointer": f"{pointer}/{part}"}}}}
        for pointer in pointers
        for sampler, part in enumerate(("offset", "rotation", "scale"))]
    doc.extensions.update(("KHR_animation_pointer", "KHR_texture_transform"))
    return {"name": anim.name, "samplers": samplers, "channels": channels}


def write_glb(model: Model, path: str | os.PathLike, tag_materials: bool = False) -> list[Path]:
    """Write a self-contained binary glTF file; returns ``[path]``.

    ``tag_materials`` stores each material's index in its ``extras``, so a
    renderer can match imported materials back to the model.
    """
    path = Path(path)
    doc = _build(model, external_images=None, tag=tag_materials)
    binary = doc.binary()
    binary += b"\0" * ((-len(binary)) % 4)
    if binary:
        doc.json["buffers"] = [{"byteLength": len(binary)}]
    else:
        del doc.json["buffers"]
    text = json.dumps(doc.json, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")
    text += b" " * ((-len(text)) % 4)
    chunks = struct.pack("<II", len(text), _JSON_CHUNK) + text
    if binary:
        chunks += struct.pack("<II", len(binary), _BIN_CHUNK) + binary
    header = struct.pack("<III", _GLB_MAGIC, 2, 12 + len(chunks))
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, header + chunks)
    return [path]


def write_gltf(model: Model, path: str | os.PathLike) -> list[Path]:
    """Write ``name.gltf`` with a ``name.bin`` buffer and PNG images beside it.

    Returns every file written, the ``.gltf`` first.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = _build(model, external_images=path)
    binary = doc.binary()
    files = [path]
    if binary:
        bin_path = path.with_suffix(".bin")
        write_atomic(bin_path, binary)
        files.append(bin_path)
        doc.json["buffers"] = [{"byteLength": len(binary), "uri": bin_path.name}]
    else:
        del doc.json["buffers"]
    text = json.dumps(doc.json, indent=2, ensure_ascii=False, allow_nan=False)
    write_atomic(path, text)
    return files + doc.files


def read_glb_json(path: str | os.PathLike) -> dict:
    """The JSON chunk of a ``.glb`` file (for tests and inspection)."""
    raw = Path(path).read_bytes()
    magic, _version, _length = struct.unpack_from("<III", raw)
    if magic != _GLB_MAGIC:
        raise ValueError(f"{path} is not a GLB file")
    size, kind = struct.unpack_from("<II", raw, 12)
    if kind != _JSON_CHUNK:
        raise ValueError(f"{path} has no JSON chunk")
    return json.loads(raw[20:20 + size])
