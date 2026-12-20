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
* **Skeletons** become skins. The joints hang under an armature node that
  stands where the skinned mesh stands, because glTF places a skinned mesh by
  its joints and ignores the mesh node's own transform. A skeleton animation
  becomes one glTF animation that moves the joints.
* **Lights and cameras** become nodes. Away3D's look along +Z and glTF's
  along -Z, which is exactly what mirroring Z does to a node, so their
  matrices convert like any other. A light keeps Away3D's unitless strength.
* **Sky boxes** become six images in glTF's cube-map order. Mirroring Z turns
  the cube half a turn about Y as a viewer sees it: the X faces and the Z
  faces change places, and the top and bottom faces turn half a turn.
* **UV animations** become texture transforms (``KHR_texture_transform``)
  that an animation moves (``KHR_animation_pointer``).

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
from .awd.model import CUBE_FACES, SkeletonClip, UVClip
from .awd.model import Camera as AwdCamera
from .awd.model import Light as AwdLight
from .awd.model import Material as AwdMaterial
from .awd.model import Node as AwdNode
from .awd.model import Skeleton as AwdSkeleton
from .awd.model import Texture as AwdTexture
from .awd.model import TextureProjector as AwdProjector
from .errors import AtfError, Awd2GltfError, OptionError
from .pictures import MODEL_FORMATS, check_quality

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
    #: export only these animation clips (empty = all)
    clips: tuple[str, ...] = ()
    #: export animations at all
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
    #: how textures are stored: ``png``, ``webp`` or ``jpeg`` (a texture with
    #: transparent pixels stays PNG when JPEG is asked for)
    texture_format: str = "png"
    #: quality of WebP and JPEG textures, 1-100 (100 makes WebP lossless)
    texture_quality: int = 90

    def check(self) -> None:
        """Raise :class:`OptionError` for a value no conversion can use."""
        if not (np.isfinite(self.scale) and self.scale > 0):
            raise OptionError("scale must be a number above 0")
        if self.origin not in ORIGINS:
            raise OptionError(f"origin must be one of {', '.join(ORIGINS)}")
        if self.max_texture_size < 0:
            raise OptionError("max texture size cannot be negative")
        if self.texture_format not in MODEL_FORMATS:
            raise OptionError(f"texture format must be one of {', '.join(MODEL_FORMATS)}")
        check_quality(self.texture_quality)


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
    #: Away3D blend mode: ``normal``, ``add``, ``multiply``, ``screen``, ...
    blend: str = "normal"
    #: names of the lights the file lets reach this material (None: all)
    lights: list[str] | None = None
    #: a UV animation moves this material's textures
    uv_animated: bool = False


@dataclass
class OutPrimitive:
    positions: np.ndarray                # (n, 3) float32
    normals: np.ndarray                  # (n, 3) float32
    indices: np.ndarray                  # (m,) uint32
    uvs: np.ndarray | None = None        # (n, 2) float32
    material: int | None = None
    #: morph-target position deltas, each (n, 3) float32
    targets: list[np.ndarray] = field(default_factory=list)
    #: skinning: four joints of the skin for each vertex, (n, 4) uint16, and
    #: their weights, (n, 4) float32, each row adding up to 1
    joints: np.ndarray | None = None
    weights: np.ndarray | None = None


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
    #: the skin that deforms this node's mesh
    skin: int | None = None
    #: a joint of a skeleton, or the armature node that holds one
    joint: bool = False
    light: int | None = None
    camera: int | None = None
    #: written as the node's ``extras``
    extras: dict = field(default_factory=dict)


@dataclass
class OutLight:
    """A light, shining along its node's -Z axis."""

    name: str
    kind: str                             # "point" or "directional"
    color: tuple[float, float, float] = (1.0, 1.0, 1.0)
    #: Away3D's diffuse strength, which has no unit
    intensity: float = 1.0
    specular: float = 1.0
    ambient: float = 0.0
    ambient_color: tuple[float, float, float] = (1.0, 1.0, 1.0)
    #: a point light is at full strength up to ``radius`` and gone at ``fall_off``
    radius: float = 0.0
    fall_off: float = 0.0
    casts_shadows: bool = False


@dataclass
class OutCamera:
    """A camera, looking along its node's -Z axis with +Y up."""

    name: str
    projection: str = "perspective"       # "perspective" or "orthographic"
    yfov: float = 1.0                     # vertical field of view, radians
    xmag: float = 1.0                     # half the width of an orthographic view
    ymag: float = 1.0                     # half its height
    znear: float = 0.1
    zfar: float = 1000.0
    active: bool = False


@dataclass
class OutSkyBox:
    name: str
    #: six square images, in the order +X, -X, +Y, -Y, +Z, -Z of glTF space,
    #: laid out the way WebGL cube maps are
    faces: list[Image.Image] = field(default_factory=list)


@dataclass
class OutSkin:
    name: str
    #: the armature node; every joint is below it
    root: int
    #: node of each joint, in the order vertices refer to them
    joints: list[int] = field(default_factory=list)
    #: (joint count, 4, 4): mesh space -> joint space at rest, glTF space
    inverse_bind: np.ndarray = field(default_factory=lambda: np.zeros((0, 4, 4)))


@dataclass
class OutTrack:
    """The movement of one node over an animation's key times."""

    node: int
    translations: np.ndarray             # (len(times), 3)
    rotations: np.ndarray                # (len(times), 4) quaternions, x y z w
    scales: np.ndarray | None = None     # (len(times), 3); None: never scaled


@dataclass
class OutAnimation:
    name: str
    times: np.ndarray                    # seconds, strictly increasing
    #: a vertex animation: the mesh and its (len(times), target count) weights
    mesh: int | None = None
    weights: np.ndarray | None = None
    #: a skeleton animation: one track for each joint node
    tracks: list[OutTrack] = field(default_factory=list)
    #: a UV animation: the materials whose textures move, and for each key
    #: time the offset (2), rotation (1, radians) and scale (2) that
    #: ``KHR_texture_transform`` takes
    materials: list[int] = field(default_factory=list)
    uv: np.ndarray | None = None


@dataclass
class Model:
    name: str
    source: str
    nodes: list[OutNode] = field(default_factory=list)
    roots: list[int] = field(default_factory=list)
    meshes: list[OutMesh] = field(default_factory=list)
    materials: list[OutMaterial] = field(default_factory=list)
    animations: list[OutAnimation] = field(default_factory=list)
    skins: list[OutSkin] = field(default_factory=list)
    lights: list[OutLight] = field(default_factory=list)
    cameras: list[OutCamera] = field(default_factory=list)
    skybox: OutSkyBox | None = None
    warnings: list[str] = field(default_factory=list)
    #: files read for this model that no material names (the faces of a sky box)
    inputs: list[str] = field(default_factory=list)
    #: how the writers store the textures (see :class:`ConvertOptions`)
    texture_format: str = "png"
    texture_quality: int = 90

    def world_matrices(self) -> dict[int, np.ndarray]:
        out: dict[int, np.ndarray] = {}
        # a loop, not recursion: a file can nest deeper than Python recurses
        todo = [(root, np.eye(4)) for root in reversed(self.roots)]
        while todo:
            index, parent = todo.pop()
            if index in out:
                continue
            out[index] = parent @ self.nodes[index].matrix
            todo += [(child, out[index]) for child in reversed(self.nodes[index].children)]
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


def decompose(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Split a 4x4 matrix into translation, rotation (quaternion x y z w) and scale."""
    translation = np.array(matrix[:3, 3], dtype=np.float64)
    basis = np.array(matrix[:3, :3], dtype=np.float64)
    scale = np.linalg.norm(basis, axis=0)
    if np.linalg.det(basis) < 0:
        scale[0] = -scale[0]
    safe = np.where(np.abs(scale) > 1e-12, scale, 1.0)
    r = basis / safe
    # Shepperd's method: divide by the largest of the four components.
    trace = r[0, 0] + r[1, 1] + r[2, 2]
    if trace > 0:
        w = np.sqrt(1.0 + trace) / 2
        q = np.array([(r[2, 1] - r[1, 2]) / (4 * w), (r[0, 2] - r[2, 0]) / (4 * w),
                      (r[1, 0] - r[0, 1]) / (4 * w), w])
    else:
        i = int(np.argmax(np.diag(r)))
        j, k = (i + 1) % 3, (i + 2) % 3
        root = np.sqrt(max(1.0 + r[i, i] - r[j, j] - r[k, k], 1e-12)) * 2
        q = np.zeros(4)
        q[i] = root / 4
        q[j] = (r[j, i] + r[i, j]) / root
        q[k] = (r[k, i] + r[i, k]) / root
        q[3] = (r[k, j] - r[j, k]) / root
    length = np.linalg.norm(q)
    q = q / length if length > 1e-12 and np.isfinite(length) else np.array([0.0, 0.0, 0.0, 1.0])
    return translation, q, scale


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
        if awd and awd.tint is not None:  # a colour transform method
            color = tuple(float(np.clip(c * t, 0.0, 1.0)) for c, t in zip(color, awd.tint))
            alpha = float(np.clip(alpha * awd.tint[3], 0.0, 1.0))
        mat.base_color = (*color, alpha)
        if awd:
            mat.blend = awd.blend_mode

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
    model = Model(name=name or awd_path.stem, source=str(awd_path),
                  texture_format=options.texture_format, texture_quality=options.texture_quality)
    model.warnings += scene.warnings
    dirs = [awd_path.parent, *(Path(d) for d in options.texture_dirs)]
    for path in options.texture_overrides.values():
        if path is not None and not Path(path).is_file():
            raise Awd2GltfError(f"texture not found: {path}")

    shared = _texture_sources(scene, awd_path, options, dirs)
    materials = _MaterialBuilder(model, dirs)

    by_id = {n.id: n for n in scene.objects}
    excluded: set[int] = set()
    for node in scene.objects:  # a node is excluded with all of its descendants
        current = node
        seen = set()
        while current is not None and current.id not in seen:
            seen.add(current.id)
            if current.name in options.skip_nodes or _excluded(current.name, options.exclude):
                excluded.add(node.id)
                break
            current = by_id.get(current.parent_id)

    def wanted(clip) -> bool:
        return options.animations and (not options.clips or clip.name in options.clips)

    wanted_clips = [c for c in scene.clips if wanted(c)]
    if options.clips:
        names = [c.name for c in (*scene.clips, *scene.skeleton_clips, *scene.uv_clips)]
        missing = set(options.clips) - set(names)
        if missing:
            raise Awd2GltfError(f"no animation named {', '.join(sorted(missing))} "
                                f"(available: {', '.join(names) or 'none'})")

    mesh_cache: dict[tuple[int, tuple[int, ...], bool], int] = {}
    index_of: dict[int, int] = {}
    skinned: list[tuple[AwdNode, AwdSkeleton]] = []
    moved: dict[int, np.ndarray] = {}      # marker node -> how far it moved to its centre
    hollow: set[int] = set()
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
            centre[:3, 3] = np.nan_to_num(_flip_points(pts.mean(axis=0, keepdims=True))[0],
                                          posinf=0.0, neginf=0.0)
            out.matrix = matrix @ centre
            moved[len(model.nodes)] = centre[:3, 3]
        elif geo is not None and not any(_drawable(sub) for sub in geo.subs):
            # glTF has no mesh without triangles: the node stays, as an empty one
            if geo.id not in hollow and geo.subs:
                hollow.add(geo.id)
                model.warnings.append(f"'{geo.name or node.name}' has no triangles: "
                                      "written as an empty node")
        elif geo is not None and geo.subs:
            skeleton = scene.skeletons.get(node.skeleton_id)
            key = (geo.id, tuple(node.material_ids), skeleton is not None)
            if key not in mesh_cache:
                mesh_cache[key] = _add_mesh(model, scene, geo, node, wanted_clips,
                                            shared, materials, dirs, skeleton)
            out.mesh = mesh_cache[key]
            if skeleton is not None:
                skinned.append((node, skeleton))
        model.nodes.append(out)
        index_of[node.id] = len(model.nodes) - 1

    for extra in (*scene.lights, *scene.cameras, *scene.projectors):
        if extra.id not in excluded and extra.id not in index_of:
            model.nodes.append(_extra_node(model, scene, extra))
            index_of[extra.id] = len(model.nodes) - 1

    for node in scene.objects:
        if node.id not in index_of:
            continue
        parent = index_of.get(node.parent_id) if node.parent_id != node.id else None
        if parent is None:
            model.roots.append(index_of[node.id])
        else:
            model.nodes[parent].children.append(index_of[node.id])
            if parent in moved:
                # the marker went to the middle of its mesh; what hangs on it stays put
                child = model.nodes[index_of[node.id]]
                back = np.eye(4)
                back[:3, 3] = -moved[parent]
                child.matrix = back @ child.matrix
    _add_skins(model, skinned, index_of, [c for c in scene.skeleton_clips if wanted(c)])
    _name_lights(model, scene, materials)
    for clip in scene.uv_clips:
        if wanted(clip):
            _uv_animation(model, scene, clip, index_of)
    model.skybox = _sky_box(model, scene, dirs)
    _apply_options(model, options)
    return model


def _extra_node(model: Model, scene: Scene,
                extra: AwdLight | AwdCamera | AwdProjector) -> OutNode:
    """The node of a light, a camera or a texture projector."""
    out = OutNode(name=extra.name, matrix=FLIP @ extra.matrix @ FLIP)
    if isinstance(extra, AwdLight):
        model.lights.append(OutLight(
            name=extra.name, kind=extra.kind, color=_rgb(extra.color),
            intensity=max(float(extra.diffuse), 0.0), specular=float(extra.specular),
            ambient=float(extra.ambient), ambient_color=_rgb(extra.ambient_color),
            radius=max(float(extra.radius), 0.0), fall_off=max(float(extra.fall_off), 0.0),
            casts_shadows=extra.casts_shadows))
        out.light = len(model.lights) - 1
    elif isinstance(extra, AwdCamera):
        camera = OutCamera(name=extra.name, projection=extra.projection, active=extra.active,
                           yfov=float(np.radians(np.clip(extra.fov, 1.0, 179.0))),
                           znear=float(extra.near), zfar=float(extra.far))
        if extra.bounds is not None:
            # an off-centre view is a centred one seen from a shifted place
            left, right, bottom, top = extra.bounds
            camera.xmag, camera.ymag = abs(right - left) / 2, abs(top - bottom) / 2
            shift = np.eye(4)
            shift[:2, 3] = (left + right) / 2, (bottom + top) / 2
            out.matrix = out.matrix @ shift
        else:
            camera.xmag = camera.ymag = abs(float(extra.height)) / 2
        if not (np.isfinite(camera.znear) and camera.znear > 0):
            camera.znear = 0.1
        if not (np.isfinite(camera.zfar) and camera.zfar > camera.znear):
            camera.zfar = camera.znear * 1000.0
        model.cameras.append(camera)
        out.camera = len(model.cameras) - 1
    else:
        texture = scene.textures.get(extra.texture_id)
        out.extras["awd2gltf_projector"] = {
            "texture": (texture.url or texture.name) if texture else None,
            "aspectRatio": round(float(extra.aspect_ratio), 6),
            "fieldOfView": round(float(extra.fov), 6)}
    return out


def _name_lights(model: Model, scene: Scene, materials: _MaterialBuilder) -> None:
    """Say which lights each material takes, where the file has light pickers."""
    names = {light.id: light.name for light in scene.lights}
    for (awd_id, _sources), index in materials.index.items():
        awd = scene.materials.get(awd_id)
        picker = scene.light_pickers.get(awd.light_picker_id) if awd else None
        if picker is not None:
            model.materials[index].lights = [names[i] for i in picker.light_ids if i in names]


def uv_transform(frame: tuple[float, ...]) -> tuple[float, float, float, float, float]:
    """One UV animation frame as ``KHR_texture_transform`` takes it: offset
    (2), rotation in radians and scale (2).

    Away3D turns and stretches a texture about its middle, the extension
    about its corner; the offset makes up the difference.
    """
    a, b, c, d, tx, ty = frame
    rotation = float(np.arctan2(b, a))
    sx, sy = float(np.hypot(a, b)), float(np.hypot(c, d))
    cos, sin = np.cos(rotation), np.sin(rotation)
    # where the extension's turn and stretch leave the middle of the texture
    mid_u = 0.5 * (cos * sx + sin * sy)
    mid_v = 0.5 * (-sin * sx + cos * sy)
    return (float(tx + 0.5 - mid_u), float(ty + 0.5 - mid_v), rotation, sx, sy)


def _uv_animation(model: Model, scene: Scene, clip: UVClip, index_of: dict[int, int]) -> None:
    """Add ``clip`` as an animation of the textures of the meshes it plays on,
    or of every textured material when the file names no mesh."""
    textured = [i for i, m in enumerate(model.materials) if m.images]
    meshes = {model.nodes[index_of[m]].mesh for m in clip.mesh_ids if m in index_of}
    meshes.discard(None)
    if meshes:
        used = {p.material for m in meshes for p in model.meshes[m].primitives}
        textured = [i for i in textured if i in used]
    if not textured:
        model.warnings.append(f"UV animation '{clip.name}' has no textured material to move")
        return
    _order, times = _key_times(clip.durations, len(clip.frames), False)
    if len(clip.frames) == 1:  # one frame: a still, held for its duration
        times = times[:1]
    keys = np.array([uv_transform(frame) for frame in clip.frames], dtype=np.float32)
    for index in textured:
        model.materials[index].uv_animated = True
    model.animations.append(OutAnimation(name=clip.name, times=times[:len(keys)],
                                         materials=textured, uv=keys))


def _sky_box(model: Model, scene: Scene, dirs: list[Path]) -> OutSkyBox | None:
    """The first sky box whose six images can be found, in glTF's layout."""
    for sky in scene.sky_boxes:
        cube = scene.cube_textures.get(sky.cube_texture_id)
        if cube is None or len(cube.faces) != len(CUBE_FACES):
            model.warnings.append(f"sky box '{sky.name}' has no cube texture")
            continue
        images = [_face_image(model, face, dirs) for face in cube.faces]
        if any(image is None for image in images):
            continue
        size = max(max(image.size) for image in images)
        posx, negx, posy, negy, posz, negz = (
            image.convert("RGB") if image.size == (size, size)
            else image.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)
            for image in images)
        half_turn = Image.Transpose.ROTATE_180
        return OutSkyBox(name=sky.name or cube.name,
                         faces=[negx, posx, posy.transpose(half_turn),
                                negy.transpose(half_turn), negz, posz])
    return None


def _face_image(model: Model, face: AwdTexture, dirs: list[Path]) -> Image.Image | None:
    if face.data:
        source = tex.TextureSource(data=face.data, label=f"{face.name} (embedded)")
    else:
        path = tex.resolve_url(face.url or "", dirs)
        if path is None:
            model.warnings.append(f"sky box image '{face.url}' not found")
            return None
        source = tex.TextureSource(path=path)
        model.inputs.append(str(path))
    try:
        return tex.load(source)
    except AtfError as exc:
        model.warnings.append(f"sky box image skipped: {exc}")
        return None


def _add_skins(model: Model, skinned: list[tuple[AwdNode, AwdSkeleton]],
               index_of: dict[int, int], clips: list[SkeletonClip]) -> None:
    """Give every skinned mesh node its joints, and animate them.

    Meshes that share a skeleton and stand in the same place share one armature.
    """
    armatures: dict[tuple, int] = {}
    joints_of: dict[int, list[list[int]]] = {}    # skeleton id -> joint nodes, per armature
    for node, skeleton in skinned:
        out = model.nodes[index_of[node.id]]
        parent = index_of.get(node.parent_id) if node.parent_id != node.id else None
        key = (skeleton.id, parent, out.matrix.round(9).tobytes())
        if key not in armatures:
            model.nodes.append(OutNode(name=f"{skeleton.label or node.name}_armature",
                                       matrix=out.matrix.copy(), joint=True))
            root = len(model.nodes) - 1
            (model.roots if parent is None else model.nodes[parent].children).append(root)
            joints, inverse_bind = _add_joints(model, skeleton, root)
            model.skins.append(OutSkin(name=skeleton.label or node.name, root=root,
                                       joints=joints, inverse_bind=inverse_bind))
            armatures[key] = len(model.skins) - 1
            joints_of.setdefault(skeleton.id, []).append(joints)
        out.skin = armatures[key]

    for clip in clips:
        animation = _skeleton_animation(model, clip, joints_of.get(clip.skeleton_id, []))
        if animation is not None:
            model.animations.append(animation)


def _add_joints(model: Model, skeleton: AwdSkeleton, root: int) -> tuple[list[int], np.ndarray]:
    """Add one node for each joint, in its rest pose; returns the nodes and
    the inverse bind matrices, both in joint order."""
    inverse_bind = np.stack([FLIP @ j.inverse_bind @ FLIP for j in skeleton.joints]
                            or [np.eye(4)])[:len(skeleton.joints)]
    world = []
    for matrix in inverse_bind:
        try:
            world.append(np.linalg.inv(matrix))
        except np.linalg.LinAlgError:
            world.append(np.eye(4))
    first = len(model.nodes)
    for index, joint in enumerate(skeleton.joints):
        local = world[index] if joint.parent < 0 else inverse_bind[joint.parent] @ world[index]
        model.nodes.append(OutNode(name=joint.name, matrix=local, joint=True))
        holder = root if joint.parent < 0 else first + joint.parent
        model.nodes[holder].children.append(first + index)
    return list(range(first, first + len(skeleton.joints))), inverse_bind


def _key_times(durations: list[int], count: int, wrap: bool) -> tuple[list[int], np.ndarray]:
    """Frame order and key times, in seconds, of a clip.

    Away3D holds frame ``i`` for ``durations[i]`` while it blends into frame
    ``i + 1``. With ``wrap`` the last frame blends back into the first.
    """
    order = list(range(count))
    if wrap or count == 1:
        order.append(0)
    spans = [max(int(d), 1) for d in durations] or [1]
    spans += [spans[-1]] * (len(order) - 1 - len(spans))
    return order, (np.cumsum([0, *spans[:len(order) - 1]]) / 1000.0).astype(np.float32)


def _skeleton_animation(model: Model, clip: SkeletonClip,
                        armatures: list[list[int]]) -> OutAnimation | None:
    order, times = _key_times(clip.durations, len(clip.frames), clip.looping and clip.stitch)
    animation = OutAnimation(name=clip.name, times=times)
    for joints in armatures:
        for index, node in enumerate(joints[:clip.joint_count]):
            rest = model.nodes[node].matrix
            keys = []
            for frame in order:
                pose = clip.frames[frame][index]
                keys.append(decompose(rest if pose is None else FLIP @ pose @ FLIP))
            rotations = np.array([k[1] for k in keys])
            for row in range(1, len(rotations)):  # keep to the short way round
                if np.dot(rotations[row], rotations[row - 1]) < 0:
                    rotations[row] = -rotations[row]
            scales = np.array([k[2] for k in keys])
            animation.tracks.append(OutTrack(
                node=node,
                translations=np.array([k[0] for k in keys], dtype=np.float32),
                rotations=rotations.astype(np.float32),
                scales=None if np.allclose(scales, 1.0, atol=1e-4) else scales.astype(np.float32)))
    return animation if animation.tracks else None


def _skin_weights(sub, joint_count: int) -> tuple[np.ndarray, np.ndarray]:
    """The four strongest joints of every vertex and their weights, adding up to 1."""
    count = len(sub.positions)
    indices = np.zeros((count, 4), dtype=np.int64)
    weights = np.zeros((count, 4), dtype=np.float64)
    if sub.joint_weights is not None and sub.joint_indices is not None:
        given = np.where(sub.joint_indices < joint_count, np.clip(sub.joint_weights, 0, None), 0)
        strongest = np.argsort(-given, axis=1, kind="stable")[:, :4]
        width = strongest.shape[1]
        weights[:, :width] = np.take_along_axis(given, strongest, axis=1)
        indices[:, :width] = np.take_along_axis(sub.joint_indices, strongest, axis=1)
    total = weights.sum(axis=1, keepdims=True)
    loose = total[:, 0] <= 1e-12      # a vertex no joint holds follows the first joint
    weights[loose] = (1.0, 0.0, 0.0, 0.0)
    total[loose] = 1.0
    weights /= total
    indices[weights <= 0] = 0
    return indices.astype(np.uint16), weights.astype(np.float32)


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
        for skin in model.skins:
            skin.inverse_bind = skin.inverse_bind.copy()
            skin.inverse_bind[:, :3, 3] *= options.scale
        for animation in model.animations:
            for track in animation.tracks:
                track.translations = track.translations * scale
        for light in model.lights:
            light.radius *= options.scale
            light.fall_off *= options.scale
        for camera in model.cameras:
            camera.xmag *= options.scale
            camera.ymag *= options.scale
            camera.znear *= options.scale
            camera.zfar *= options.scale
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


def _drawable(sub) -> bool:
    """Whether a sub-mesh has anything to draw: vertices, and a triangle."""
    return len(sub.positions) > 0 and len(sub.indices) >= 3


def _finite(values: np.ndarray, what: str, name: str, warnings: list[str]) -> np.ndarray:
    """``values`` with every NaN and infinity made 0, and a warning when there was one.

    Neither glTF nor OBJ can hold them, and one in a position spoils the
    bounds of the whole model.
    """
    if np.isfinite(values).all():
        return values
    message = f"'{name}' has {what} that are not numbers: written as 0"
    if message not in warnings:
        warnings.append(message)
    return np.nan_to_num(values, nan=0.0, posinf=0.0, neginf=0.0)


def _add_mesh(model: Model, scene: Scene, geo, node: AwdNode, clips, shared,
              materials: _MaterialBuilder, dirs, skeleton: AwdSkeleton | None = None) -> int:
    mesh = OutMesh(name=geo.name or node.name)
    awd_mats = [scene.materials.get(mid) for mid in node.material_ids]
    geo_clips = [c for c in clips if c.geometry_id == geo.id]
    label = geo.name or node.name
    for sub_index, sub in enumerate(geo.subs):
        if not _drawable(sub):
            continue
        awd = awd_mats[min(sub_index, len(awd_mats) - 1)] if awd_mats else None
        sources = dict(shared)
        sources.update(_linked_sources(scene, awd, dirs, model.warnings))
        positions = _finite(_flip_points(sub.positions), "positions", label, model.warnings)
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
            uvs=None if sub.uvs is None else _finite(
                sub.uvs, "texture coordinates", label, model.warnings).astype(np.float32),
            material=materials.get(awd, sources))
        for clip in geo_clips:
            for frame in clip.frames:
                target = _finite(_flip_points(frame[sub_index]), "animated positions", label,
                                 model.warnings)
                prim.targets.append((target - positions).astype(np.float32))
        if skeleton is not None:
            prim.joints, prim.weights = _skin_weights(sub, len(skeleton.joints))
        mesh.primitives.append(prim)
    for clip in geo_clips:
        mesh.target_names += [f"{clip.name}_{i}" for i in range(len(clip.frames))]
    model.meshes.append(mesh)
    mesh_index = len(model.meshes) - 1

    offset = 0
    total = len(mesh.target_names)
    for clip in geo_clips:
        count = len(clip.frames)
        order, times = _key_times(clip.durations, count, clip.looping)
        weights = np.zeros((len(order), total), dtype=np.float32)
        for row, frame in enumerate(order):
            weights[row, offset + frame] = 1.0
        model.animations.append(OutAnimation(name=clip.name, mesh=mesh_index,
                                             times=times, weights=weights))
        offset += count
    return mesh_index
