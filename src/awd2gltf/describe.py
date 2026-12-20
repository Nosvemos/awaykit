"""JSON-friendly descriptions of AWD models, ATF textures and AWP effects.

Used by ``awd2gltf info`` and the web UI.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import atf, awd
from . import textures as tex
from .errors import AtfError, Awd2GltfError

BLOCK_NAMES = {11: "primitive", 21: "scene", 31: "skybox", 41: "light", 42: "camera",
               43: "texture projector", 51: "light picker", 83: "cube texture",
               91: "shared method", 92: "shadow method", 121: "UV animation", 253: "command"}


def version_label(version: tuple[int, int]) -> str:
    """``2.1``, or ``c.1`` for variants that store a letter as the major version."""
    major, minor = version
    return f"{chr(major) if 97 <= major <= 122 else major}.{minor}"


def kind_of(path: str | os.PathLike) -> str:
    """``awd``, ``atf``, ``image``, ``effect`` or ``unknown``, from name and content."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".awd":
        return "awd"
    if suffix == ".atf":
        return "atf"
    if suffix in (".png", ".jpg", ".jpeg"):
        return "image"
    if suffix in (".awp", ".zip"):
        return "effect"
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "unknown"
    if head.startswith(b"AWD"):
        return "awd"
    if atf.is_atf(head):
        return "atf"
    return "unknown"


def describe_awd(path: str | os.PathLike, texture_dirs: list[Path] | None = None) -> dict:
    path = Path(path)
    scene = awd.read(path)
    by_id = {n.id: n for n in scene.nodes}

    def depth(node) -> int:
        level, seen = 0, set()
        while node.parent_id in by_id and node.id not in seen:
            seen.add(node.id)
            node = by_id[node.parent_id]
            level += 1
        return level

    def hexa(rgb: int) -> str:
        return f"#{rgb & 0xFFFFFF:06x}"

    def face(texture) -> str:
        return texture.url or "embedded"

    lo_hi = scene.bounds()
    found = tex.find_textures(path.stem, [path.parent, *(Path(d) for d in texture_dirs or ())])
    return {
        "file": str(path),
        "type": "awd",
        "version": version_label(scene.version),
        "compression": scene.compression,
        "metadata": scene.metadata,
        "vertices": scene.vertex_count,
        "triangles": scene.triangle_count,
        "bounds": None if lo_hi is None else [list(map(float, lo_hi[0])),
                                               list(map(float, lo_hi[1]))],
        "nodes": [{"name": n.name, "depth": depth(n), "mesh": n.is_mesh,
                   "vertices": sum(len(s.positions) for s in
                                   scene.geometries[n.geometry_id].subs)
                   if n.is_mesh and n.geometry_id in scene.geometries else 0,
                   "materials": [scene.materials[m].name for m in n.material_ids
                                 if m in scene.materials],
                   "skinned": n.skeleton_id is not None}
                  for n in scene.nodes],
        "skeletons": [{"name": s.label or f"skeleton {s.id}", "joints": len(s.joints)}
                      for s in scene.skeletons.values()],
        "materials": [{"name": m.name, "type": "color" if m.kind == 1 else "texture",
                       "blend": m.blend_mode,
                       "methods": [method.label for method in m.methods],
                       "linked_textures": {ch: scene.textures[t].url or scene.textures[t].name
                                           for ch, t in m.textures.items()
                                           if t in scene.textures}}
                      for m in scene.materials.values()],
        "animations": [{"name": c.name, "type": "vertex", "frames": len(c.frames),
                        "duration_ms": sum(c.durations), "looping": c.looping}
                       for c in scene.clips]
        + [{"name": c.name, "type": "skeleton", "frames": len(c.frames),
            "duration_ms": c.duration_ms, "looping": c.looping}
           for c in scene.skeleton_clips]
        + [{"name": c.name, "type": "uv", "frames": len(c.frames),
            "duration_ms": sum(c.durations), "looping": True}
           for c in scene.uv_clips],
        "lights": [{"name": light.name, "type": light.kind, "color": hexa(light.color),
                    "strength": float(light.diffuse), "casts_shadows": light.casts_shadows,
                    **({"radius": float(light.radius), "fall_off": float(light.fall_off)}
                       if light.kind == "point" else {})}
                   for light in scene.lights],
        "cameras": [{"name": c.name, "projection": c.projection, "active": c.active,
                     "near": float(c.near), "far": float(c.far),
                     **({"fov": float(c.fov)} if c.projection == "perspective"
                        else {"height": float(c.height)} if c.bounds is None
                        else {"bounds": [float(b) for b in c.bounds]})}
                    for c in scene.cameras],
        "sky_boxes": [{"name": s.name,
                       "faces": [face(f) for f in scene.cube_textures[s.cube_texture_id].faces]
                       if s.cube_texture_id in scene.cube_textures else []}
                      for s in scene.sky_boxes],
        "projectors": [p.name for p in scene.projectors],
        "textures": {ch: str(p) for ch, p in found.items()},
        "skipped_blocks": {BLOCK_NAMES.get(k, f"type {k}"): v for k, v in scene.skipped.items()},
    }


def describe_atf(path: str | os.PathLike) -> dict:
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise AtfError(f"cannot read {path}: {exc.strerror or exc}") from exc
    meta = atf.info(raw)
    return {"file": str(path), "type": "atf", **meta}


def describe_effect(path: str | os.PathLike, effect: str | None = None,
                    texture_dirs: list[Path] | None = None) -> dict:
    from . import particles

    path = Path(path)
    out: dict = {"file": str(path), "type": "effect"}
    source = particles.open_effect(path, effect, texture_dirs)
    if path.suffix.lower() == ".zip":
        out["effects"] = particles.list_effects(path)
        out["effect"] = source.member
    out.update({
        "name": source.effect.name,
        "duration": source.effect.duration,
        "layers": [{"name": layer.name, "particles": layer.num, "texture": layer.texture_url,
                    "blend": layer.blend_mode, "found": source.find_texture(layer.texture_url)
                    is not None, "unknown_nodes": layer.unknown_nodes}
                   for layer in source.effect.layers],
    })
    return out


def describe(path: str | os.PathLike, texture_dirs: list[Path] | None = None) -> dict:
    kind = kind_of(path)
    if kind == "awd":
        return describe_awd(path, texture_dirs)
    if kind == "atf":
        return describe_atf(path)
    if kind == "effect":
        return describe_effect(path, texture_dirs=texture_dirs)
    if kind == "image":
        from PIL import Image
        try:
            with Image.open(path) as image:
                return {"file": str(path), "type": "image", "format": image.format,
                        "width": image.width, "height": image.height, "mode": image.mode}
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
            # a file with a picture's name that holds something else, or one too big to open
            raise Awd2GltfError(f"{path}: not a picture that can be read ({exc})") from exc
    raise Awd2GltfError(f"{path}: not an AWD model, ATF texture or AWP effect")
