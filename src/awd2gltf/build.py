"""Turn a parsed AWD scene into an export-ready, glTF-space model.

This is the one place that knows how Away3D data maps to glTF:

* **Axes.** Away3D is Y-up and left-handed; glTF is Y-up and right-handed.
  Mirroring Z (``F = diag(1, 1, -1)``) converts between them: positions and
  normals become ``F·v``, node matrices ``F·M·F``, and each triangle's winding
  is reversed so its front face stays in front.
* **UVs** keep their values: both formats put the texture origin top-left.
* **Materials** become metallic-roughness PBR materials. Away3D specular maps
  are repacked (see :func:`awd2gltf.textures.specular_to_pbr`) and an alpha
  mask is merged into the base colour's alpha channel.
* **Vertex animations** become morph targets, one per animation frame, with
  one glTF animation per clip.

The glTF and OBJ writers and the renderer only read the :class:`Model` built
here.
"""
from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from . import textures as tex
from .awd import Scene
from .awd.model import Material as AwdMaterial
from .awd.model import Node as AwdNode
from .errors import AtfError, Awd2GltfError, OptionError

FLIP = np.diag([1.0, 1.0, -1.0, 1.0])

#: default roughness for materials without a specular map (Away3D gloss 50)
DEFAULT_GLOSS = 50.0
#: where the origin of a converted model can be put
ORIGINS = ("keep", "center", "base")


@dataclass
class ConvertOptions:
    """How a scene becomes a model. Every field has a sensible default."""

    #: extra folders searched for texture files, after the model's own folder
    texture_dirs: list[Path] = field(default_factory=list)
    #: channel -> file that replaces the found texture; ``None`` drops the channel
    texture_overrides: dict[str, Path | None] = field(default_factory=dict)
    #: look for ``<name>_<channel>.<ext>`` files at all
    find_textures: bool = True
    #: node-name prefixes exported as empty marker nodes instead of meshes
    markers: tuple[str, ...] = ()
    #: glob patterns of node names to leave out (with their children)
    exclude: tuple[str, ...] = ()
    #: exact node names to leave out (with their children)
    skip_nodes: tuple[str, ...] = ()
    #: export only these vertex-animation clips (empty = all)
    clips: tuple[str, ...] = ()
    #: export vertex animations at all
    animations: bool = True
    #: uniform scale applied to the whole model (AWD has no unit; glTF means metres)
    scale: float = 1.0
    #: ``keep`` the file's origin, or move the model so the origin is at the
    #: ``center`` of its bounding box or at the middle of its ``base``
    origin: str = "keep"
    #: replace the file's normals with smooth ones computed from the triangles
    recompute_normals: bool = False
    #: mark every material as double-sided
    double_sided: bool = False
    #: write shadeless materials (``KHR_materials_unlit``)
    unlit: bool = False
    #: shrink textures whose longer side exceeds this many pixels (0 = never)
    max_texture_size: int = 0

    def check(self) -> None:
        """Raise :class:`OptionError` for a value no conversion can use."""
        if not (np.isfinite(self.scale) and self.scale > 0):
            raise OptionError("scale must be a number above 0")
        if self.origin not in ORIGINS:
            raise OptionError(f"origin must be one of {', '.join(ORIGINS)}")
        if self.max_texture_size < 0:
            raise OptionError("max texture size cannot be negative")


@dataclass
class OutMaterial:
    name: str
    base_color: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0)
    metallic: float = 0.0
    roughness: float = 0.2
    emissive: tuple[float, float, float] = (0.0, 0.0, 0.0)
    alpha_mode: str = "OPAQUE"           # OPAQUE, MASK or BLEND
    alpha_cutoff: float = 0.5
    double_sided: bool = False
    unlit: bool = False                   # KHR_materials_unlit
    specular: float | None = None         # KHR_materials_specular factor
    #: role -> image; roles: base_color, normal, metallic_roughness, emissive,
    #: occlusion, specular (strength in alpha)
    images: dict[str, Image.Image] = field(default_factory=dict)
    #: role -> source file, for reports and sidecar names
    sources: dict[str, str] = field(default_factory=dict)
    #: channel -> the decoded source image, before any glTF repacking
    channels: dict[str, Image.Image] = field(default_factory=dict)


@dataclass
class OutPrimitive:
    positions: np.ndarray                # (n, 3) float32
    normals: np.ndarray                  # (n, 3) float32
    indices: np.ndarray                  # (m,) uint32
    uvs: np.ndarray | None = None        # (n, 2) float32
    material: int | None = None
    #: morph-target position deltas, each (n, 3) float32
    targets: list[np.ndarray] = field(default_factory=list)


@dataclass
class OutMesh:
    name: str
    primitives: list[OutPrimitive] = field(default_factory=list)
    target_names: list[str] = field(default_factory=list)


@dataclass
class OutNode:
    name: str
    matrix: np.ndarray                   # local 4x4, glTF space
    mesh: int | None = None
    children: list[int] = field(default_factory=list)
    marker: bool = False


@dataclass
class OutAnimation:
    name: str
    mesh: int
    times: np.ndarray                    # seconds, strictly increasing
    weights: np.ndarray                  # (len(times), target count)


@dataclass
class Model:
    name: str
    source: str
    nodes: list[OutNode] = field(default_factory=list)
    roots: list[int] = field(default_factory=list)
    meshes: list[OutMesh] = field(default_factory=list)
    materials: list[OutMaterial] = field(default_factory=list)
    animations: list[OutAnimation] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def world_matrices(self) -> dict[int, np.ndarray]:
        out: dict[int, np.ndarray] = {}

        def walk(index: int, parent: np.ndarray) -> None:
            out[index] = parent @ self.nodes[index].matrix
            for child in self.nodes[index].children:
                walk(child, out[index])

        for root in self.roots:
            walk(root, np.eye(4))
        return out

    def bounds(self) -> tuple[np.ndarray, np.ndarray] | None:
        lo = hi = None
        for index, world in self.world_matrices().items():
            node = self.nodes[index]
            if node.mesh is None:
                continue
            for prim in self.meshes[node.mesh].primitives:
                if not len(prim.positions):
                    continue
                pts = prim.positions @ world[:3, :3].T + world[:3, 3]
                a, b = pts.min(axis=0), pts.max(axis=0)
                lo = a if lo is None else np.minimum(lo, a)
                hi = b if hi is None else np.maximum(hi, b)
        return None if lo is None else (lo, hi)

    @property
    def markers(self) -> list[str]:
        return [n.name for n in self.nodes if n.marker]


# --- geometry helpers ------------------------------------------------------

def _flip_points(points: np.ndarray) -> np.ndarray:
    out = np.array(points, dtype=np.float64, copy=True)
    out[:, 2] *= -1.0
    return out


def _flip_winding(indices: np.ndarray) -> np.ndarray:
    tris = indices.reshape(-1, 3)
    return tris[:, [0, 2, 1]].reshape(-1)


def smooth_normals(positions: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """Area-weighted vertex normals of a triangle list (counter-clockwise front)."""
    normals = np.zeros_like(positions, dtype=np.float64)
    tris = indices.reshape(-1, 3)
    if len(tris):
        a, b, c = (positions[tris[:, i]] for i in range(3))
        face = np.cross(b - a, c - a)
        for i in range(3):
            np.add.at(normals, tris[:, i], face)
    return _normalized(normals)


def _normalized(vectors: np.ndarray) -> np.ndarray:
    length = np.linalg.norm(vectors, axis=1, keepdims=True)
    good = np.isfinite(length[:, 0]) & (length[:, 0] > 1e-12)
    out = np.zeros_like(vectors, dtype=np.float64)
    out[good] = vectors[good] / length[good]
    out[~good] = (0.0, 1.0, 0.0)
    return out


# --- materials -------------------------------------------------------------

def _rgb(color: int) -> tuple[float, float, float]:
    return ((color >> 16 & 255) / 255.0, (color >> 8 & 255) / 255.0, (color & 255) / 255.0)


class _MaterialBuilder:
    """Builds and de-duplicates output materials, loading each image once."""

    def __init__(self, model: Model, base_dirs: list[Path]):
        self.model = model
        self.base_dirs = base_dirs
        self.images: dict[tex.TextureSource, Image.Image | None] = {}
        self.index: dict[tuple, int] = {}
        self.derived: dict[tuple, Image.Image] = {}

    def derive(self, key: tuple, make) -> Image.Image:
        """An image computed from loaded ones, computed once per key."""
        if key not in self.derived:
            self.derived[key] = make()
        return self.derived[key]

    def image(self, source: tex.TextureSource | None) -> Image.Image | None:
        if source is None:
            return None
        if source not in self.images:
            try:
                self.images[source] = tex.load(source)
            except AtfError as exc:
                self.model.warnings.append(f"texture skipped: {exc}")
                self.images[source] = None
        return self.images[source]

    def get(self, awd: AwdMaterial | None, sources: dict[str, tex.TextureSource]) -> int:
        key = (awd.id if awd else None, tuple(sorted((k, str(v)) for k, v in sources.items())))
        if key not in self.index:
            self.model.materials.append(self._build(awd, sources))
            self.index[key] = len(self.model.materials) - 1
        return self.index[key]

    def _build(self, awd: AwdMaterial | None, sources: dict[str, tex.TextureSource]) -> OutMaterial:
        name = (awd.name if awd and awd.name else None) or self.model.name
        gloss = awd.gloss if awd else DEFAULT_GLOSS
        mat = OutMaterial(name=name, double_sided=bool(awd and awd.both_sides),
                          roughness=float(tex.roughness_from_gloss(gloss)))
        img = {ch: self.image(src) for ch, src in sources.items()}
        mat.sources = {ch: str(src) for ch, src in sources.items() if img.get(ch) is not None}
        mat.channels = {ch: image for ch, image in img.items() if image is not None}

        color = (1.0, 1.0, 1.0) if img.get("diffuse") is not None else (0.8, 0.8, 0.8)
        if awd and awd.kind == 1 and awd.color is not None:
            color = _rgb(awd.color)
        alpha = awd.alpha if awd else 1.0
        mat.base_color = (*color, alpha)

        base = img.get("diffuse")
        if img.get("alpha") is not None:
            base = self.derive(("alpha", sources.get("diffuse"), sources["alpha"]),
                               lambda: tex.with_alpha(img.get("diffuse"), img["alpha"]))
            mat.alpha_mode, mat.alpha_cutoff = "MASK", 0.5
        if base is not None:
            mat.images["base_color"] = base
            if mat.alpha_mode == "OPAQUE" and awd and tex.has_transparency(base):
                if awd.alpha_blending:
                    mat.alpha_mode = "BLEND"
                elif awd.alpha_threshold > 0:
                    mat.alpha_mode, mat.alpha_cutoff = "MASK", awd.alpha_threshold
        if mat.alpha_mode == "OPAQUE" and alpha < 1.0:
            mat.alpha_mode = "BLEND"

        if img.get("normal") is not None:
            mat.images["normal"] = self.derive(("rgb", sources["normal"]),
                                               lambda: img["normal"].convert("RGB"))
        if img.get("emissive") is not None:
            mat.images["emissive"] = self.derive(("rgb", sources["emissive"]),
                                                 lambda: img["emissive"].convert("RGB"))
            mat.emissive = (1.0, 1.0, 1.0)
        if img.get("ambient") is not None:
            mat.images["occlusion"] = self.derive(("rgb", sources["ambient"]),
                                                  lambda: img["ambient"].convert("RGB"))

        if img.get("metallic") is not None or img.get("roughness") is not None:
            mat.images["metallic_roughness"] = self.derive(
                ("mr", sources.get("metallic"), sources.get("roughness")),
                lambda: tex.metallic_roughness(img.get("metallic"), img.get("roughness")))
            mat.metallic = 1.0 if img.get("metallic") is not None else 0.0
            mat.roughness = 1.0
        elif img.get("specular") is not None:
            packed = self.derive(("spec", sources["specular"], gloss),
                                 lambda: tex.specular_to_pbr(img["specular"], gloss))
            mat.images["metallic_roughness"] = packed
            mat.images["specular"] = packed
            mat.roughness = 1.0
            mat.specular = min(1.0, awd.specular if awd else 1.0)
        return mat


# --- the build -------------------------------------------------------------

def _texture_sources(scene: Scene, awd_path: Path, options: ConvertOptions,
                     dirs: list[Path]) -> dict[str, tex.TextureSource]:
    """The texture set shared by every mesh, from files and user overrides."""
    found: dict[str, tex.TextureSource] = {}
    if options.find_textures:
        stem = awd_path.stem
        for channel, path in tex.find_textures(stem, dirs).items():
            found[channel] = tex.TextureSource(path=path)
    for channel, path in options.texture_overrides.items():
        if path is None:
            found.pop(channel, None)
        else:
            found[channel] = tex.TextureSource(path=Path(path))
    return found


def _linked_sources(scene: Scene, awd: AwdMaterial | None, dirs: list[Path],
                    warnings: list[str]) -> dict[str, tex.TextureSource]:
    """Textures an AWD material links explicitly through texture blocks."""
    out: dict[str, tex.TextureSource] = {}
    if awd is None:
        return out
    for channel, tex_id in awd.textures.items():
        block = scene.textures.get(tex_id)
        if block is None:
            continue
        if block.data:
            out[channel] = tex.TextureSource(data=block.data, label=f"{block.name} (embedded)")
        elif block.url:
            path = tex.resolve_url(block.url, dirs)
            if path is None:
                warnings.append(f"texture '{block.url}' of material '{awd.name}' not found")
            else:
                out[channel] = tex.TextureSource(path=path)
    return out


def _excluded(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) or p in name for p in patterns)


def build_model(scene: Scene, awd_path: str | os.PathLike,
                options: ConvertOptions | None = None, name: str | None = None) -> Model:
    """Convert a parsed scene into a glTF-space :class:`Model`."""
    options = options or ConvertOptions()
    options.check()
    awd_path = Path(awd_path)
    model = Model(name=name or awd_path.stem, source=str(awd_path))
    dirs = [awd_path.parent, *(Path(d) for d in options.texture_dirs)]
    for path in options.texture_overrides.values():
        if path is not None and not Path(path).is_file():
            raise Awd2GltfError(f"texture not found: {path}")

    shared = _texture_sources(scene, awd_path, options, dirs)
    materials = _MaterialBuilder(model, dirs)

    by_id = {n.id: n for n in scene.nodes}
    excluded: set[int] = set()
    for node in scene.nodes:  # a node is excluded with all of its descendants
        current: AwdNode | None = node
        seen = set()
        while current is not None and current.id not in seen:
            seen.add(current.id)
            if current.name in options.skip_nodes or _excluded(current.name, options.exclude):
                excluded.add(node.id)
                break
            current = by_id.get(current.parent_id)

    wanted_clips = [c for c in scene.clips
                    if options.animations and (not options.clips or c.name in options.clips)]
    if options.clips:
        missing = set(options.clips) - {c.name for c in scene.clips}
        if missing:
            raise Awd2GltfError(f"no animation named {', '.join(sorted(missing))} "
                                f"(available: {', '.join(c.name for c in scene.clips) or 'none'})")

    mesh_cache: dict[tuple[int, tuple[int, ...]], int] = {}
    index_of: dict[int, int] = {}
    for node in scene.nodes:
        if node.id in excluded:
            continue
        geo = scene.geometries.get(node.geometry_id) if node.is_mesh else None
        is_marker = bool(options.markers) and node.name.startswith(options.markers)
        matrix = FLIP @ node.matrix @ FLIP
        out = OutNode(name=node.name, matrix=matrix, marker=is_marker)
        if geo is not None and is_marker:
            pts = np.concatenate([s.positions for s in geo.subs if len(s.positions)] or
                                 [np.zeros((1, 3))])
            centre = np.eye(4)
            centre[:3, 3] = _flip_points(pts.mean(axis=0, keepdims=True))[0]
            out.matrix = matrix @ centre
        elif geo is not None and geo.subs:
            key = (geo.id, tuple(node.material_ids))
            if key not in mesh_cache:
                mesh_cache[key] = _add_mesh(model, scene, geo, node, wanted_clips,
                                            shared, materials, dirs)
            out.mesh = mesh_cache[key]
        model.nodes.append(out)
        index_of[node.id] = len(model.nodes) - 1

    for node in scene.nodes:
        if node.id not in index_of:
            continue
        parent = index_of.get(node.parent_id) if node.parent_id != node.id else None
        if parent is None:
            model.roots.append(index_of[node.id])
        else:
            model.nodes[parent].children.append(index_of[node.id])
    _apply_options(model, options)
    return model


def _apply_options(model: Model, options: ConvertOptions) -> None:
    """The options that reshape a finished model: scale, origin, normals, materials."""
    if options.scale != 1.0:
        scale = np.float32(options.scale)
        for mesh in model.meshes:
            for prim in mesh.primitives:
                prim.positions = prim.positions * scale
                prim.targets = [t * scale for t in prim.targets]
        for node in model.nodes:
            node.matrix = node.matrix.copy()
            node.matrix[:3, 3] *= options.scale
    if options.origin != "keep" and (bounds := model.bounds()) is not None:
        lo, hi = bounds
        offset = (lo + hi) / 2
        if options.origin == "base":
            offset[1] = lo[1]
        for root in model.roots:
            node = model.nodes[root]
            node.matrix = node.matrix.copy()
            node.matrix[:3, 3] -= offset
    if options.recompute_normals:
        for mesh in model.meshes:
            for prim in mesh.primitives:
                prim.normals = smooth_normals(prim.positions, prim.indices).astype(np.float32)
    for material in model.materials:
        material.double_sided = material.double_sided or options.double_sided
        material.unlit = options.unlit
    if options.max_texture_size:
        limit = options.max_texture_size
        shrunk: dict[int, Image.Image] = {}  # images shared by materials stay shared
        for material in model.materials:
            for role, image in material.images.items():
                if max(image.size) <= limit:
                    continue
                if id(image) not in shrunk:
                    ratio = limit / max(image.size)
                    size = (max(1, round(image.width * ratio)), max(1, round(image.height * ratio)))
                    shrunk[id(image)] = image.resize(size, Image.Resampling.LANCZOS)
                material.images[role] = shrunk[id(image)]


def _add_mesh(model: Model, scene: Scene, geo, node: AwdNode, clips, shared,
              materials: _MaterialBuilder, dirs) -> int:
    mesh = OutMesh(name=geo.name or node.name)
    awd_mats = [scene.materials.get(mid) for mid in node.material_ids]
    geo_clips = [c for c in clips if c.geometry_id == geo.id]
    for sub_index, sub in enumerate(geo.subs):
        awd = awd_mats[min(sub_index, len(awd_mats) - 1)] if awd_mats else None
        sources = dict(shared)
        sources.update(_linked_sources(scene, awd, dirs, model.warnings))
        positions = _flip_points(sub.positions)
        indices = _flip_winding(sub.indices.astype(np.uint32))
        if sub.normals is not None:
            normals = _flip_points(sub.normals)
            lengths = np.linalg.norm(normals, axis=1)
            if not np.all(np.isfinite(lengths) & (lengths > 1e-12)):
                normals = smooth_normals(positions, indices)
            else:
                normals = normals / lengths[:, None]
        else:
            normals = smooth_normals(positions, indices)
        prim = OutPrimitive(
            positions=positions.astype(np.float32),
            normals=normals.astype(np.float32),
            indices=indices,
            uvs=None if sub.uvs is None else sub.uvs.astype(np.float32),
            material=materials.get(awd, sources))
        for clip in geo_clips:
            for frame in clip.frames:
                prim.targets.append((_flip_points(frame[sub_index]) - positions).astype(np.float32))
        mesh.primitives.append(prim)
    for clip in geo_clips:
        mesh.target_names += [f"{clip.name}_{i}" for i in range(len(clip.frames))]
    model.meshes.append(mesh)
    mesh_index = len(model.meshes) - 1

    offset = 0
    total = len(mesh.target_names)
    for clip in geo_clips:
        # Away3D blends frame i into frame i+1 over durations[i]; a looping
        # clip then blends the last frame back into the first.
        count = len(clip.frames)
        durations = [max(int(d), 1) for d in clip.durations] or [1]
        order = list(range(count))
        if clip.looping or count == 1:
            order.append(0)
        times = np.cumsum([0, *durations[:len(order) - 1]]) / 1000.0
        weights = np.zeros((len(order), total), dtype=np.float32)
        for row, frame in enumerate(order):
            weights[row, offset + frame] = 1.0
        model.animations.append(OutAnimation(name=clip.name, mesh=mesh_index,
                                             times=times.astype(np.float32), weights=weights))
        offset += count
    return mesh_index
