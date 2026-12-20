"""Writing a :class:`~awd2gltf.build.Model` as Wavefront OBJ with an MTL file.

OBJ has no hierarchy or animation: every mesh is baked into world space as
its own object, in its rest pose. Textures are written as PNG files next to
the ``.obj``.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np

from . import pictures
from .build import Model
from .errors import OptionError
from .files import FileNames, input_files, write_atomic

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(name: str, fallback: str) -> str:
    return _SAFE.sub("_", name).strip("_") or fallback


def write_obj(model: Model, path: str | os.PathLike) -> list[Path]:
    """Write ``name.obj``, ``name.mtl`` and the texture images beside them.

    Returns every file written, the ``.obj`` first.
    """
    if model.texture_format == "webp":
        raise OptionError("an OBJ material cannot name WebP textures: use png or jpeg, "
                          "or write glTF or GLB")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    mtl_path = path.with_suffix(".mtl")

    names = _material_names(model)
    images = _write_mtl(model, names, mtl_path)

    lines = [f"# {model.name} (from {Path(model.source).name}) - written by awd2gltf",
             f"mtllib {mtl_path.name}"]
    v_base = vt_base = 1
    for index, world in sorted(model.world_matrices().items()):
        node = model.nodes[index]
        if node.mesh is None:
            continue
        # a node scaled to nothing has no inverse; its normals come out as zero
        normal_matrix = np.linalg.pinv(world[:3, :3]).T
        flips = np.linalg.det(world[:3, :3]) < 0
        lines.append(f"o {_safe(node.name, f'object{index}')}")
        for prim in model.meshes[node.mesh].primitives:
            pts = prim.positions.astype(np.float64) @ world[:3, :3].T + world[:3, 3]
            nrm = prim.normals.astype(np.float64) @ normal_matrix.T
            length = np.linalg.norm(nrm, axis=1, keepdims=True)
            nrm = np.divide(nrm, length, out=np.zeros_like(nrm), where=length > 1e-12)
            lines += [f"v {x:.6g} {y:.6g} {z:.6g}" for x, y, z in pts]
            lines += [f"vn {x:.6g} {y:.6g} {z:.6g}" for x, y, z in nrm]
            has_uv = prim.uvs is not None
            if has_uv:  # OBJ puts the texture origin bottom-left
                lines += [f"vt {u:.6g} {1.0 - v:.6g}" for u, v in prim.uvs]
            if prim.material is not None:
                lines.append(f"usemtl {names[prim.material]}")
            tris = prim.indices.reshape(-1, 3).astype(np.int64)
            if flips:
                tris = tris[:, [0, 2, 1]]
            if has_uv:
                # positions and normals share a number; texture coordinates count
                # on their own, since a mesh without them writes none
                lines += ["f " + " ".join(f"{i + v_base}/{i + vt_base}/{i + v_base}" for i in tri)
                          for tri in tris]
                vt_base += len(prim.uvs)
            else:
                lines += ["f " + " ".join(f"{i + v_base}//{i + v_base}" for i in tri)
                          for tri in tris]
            v_base += len(prim.positions)
    write_atomic(path, "\n".join(lines) + "\n")
    return [path, mtl_path, *images]


def _material_names(model: Model) -> list[str]:
    names, seen = [], set()
    for i, mat in enumerate(model.materials):
        name = _safe(mat.name, f"material{i}")
        while name in seen:
            name = f"{name}_{i}"
        seen.add(name)
        names.append(name)
    return names


def _write_mtl(model: Model, names: list[str], mtl_path: Path) -> list[Path]:
    written: dict[int, str] = {}
    files = FileNames(mtl_path.parent, input_files(model))

    def image(mat_index: int, role: str) -> str | None:
        img = model.materials[mat_index].images.get(role)
        if img is None:
            return None
        if id(img) not in written:
            # named after the .obj, as the .mtl is, so two models written to
            # one folder keep their pictures apart
            stem = _safe(mtl_path.stem, "model")
            if names[mat_index] != _safe(model.name, "model"):
                stem = f"{stem}_{names[mat_index]}"
            data, kind = pictures.encode(img, model.texture_format, model.texture_quality,
                                         keep_alpha=True)
            # never the name of a picture the model was read from, nor one twice
            file = files.claim(f"{stem}_{role}", pictures.suffix(kind))
            write_atomic(mtl_path.parent / file, data)
            written[id(img)] = file
        return written[id(img)]

    out = [f"# materials for {model.name} - written by awd2gltf"]
    for i, mat in enumerate(model.materials):
        r, g, b, a = mat.base_color
        out += ["", f"newmtl {names[i]}",
                f"Kd {r:.4f} {g:.4f} {b:.4f}",
                "Ka 1.0000 1.0000 1.0000",
                f"Ke {mat.emissive[0]:.4f} {mat.emissive[1]:.4f} {mat.emissive[2]:.4f}",
                "Ks 0.5000 0.5000 0.5000",
                f"Ns {max(1.0, (1.0 - mat.roughness) * 100):.1f}",
                f"d {a:.4f}",
                "illum 2"]
        if file := image(i, "base_color"):
            out.append(f"map_Kd {file}")
            if mat.alpha_mode != "OPAQUE":
                out.append(f"map_d -imfchan m {file}")
        if file := image(i, "normal"):
            out.append(f"norm {file}")
            out.append(f"map_Bump -bm 1.0 {file}")
        if file := image(i, "emissive"):
            out.append(f"map_Ke {file}")
        if file := image(i, "occlusion"):
            out.append(f"map_Ka {file}")
    write_atomic(mtl_path, "\n".join(out) + "\n")
    return [mtl_path.parent / name for name in written.values()]
