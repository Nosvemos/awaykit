"""In-memory representation of a parsed AWD file.

The parser fills these dataclasses; the glTF/OBJ writers and the renderer read
them. Nothing here depends on Blender, and all geometry is held as numpy arrays
in the file's own (Away3D, Y-up, left-handed) coordinate system.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

#: Texture channels a material can reference, in the order writers use them.
CHANNELS = ("diffuse", "normal", "specular", "emissive", "ambient", "alpha")


def identity() -> np.ndarray:
    return np.eye(4, dtype=np.float64)


@dataclass
class SubGeometry:
    """One triangle list. ``uvs`` and ``normals`` may be ``None``."""

    positions: np.ndarray                    # (n, 3) float
    indices: np.ndarray                      # (m,) uint32, m % 3 == 0
    uvs: np.ndarray | None = None            # (n, 2) float, top-left origin
    normals: np.ndarray | None = None        # (n, 3) float
    #: skinning: (n, k) joint numbers and their (n, k) weights, k joints a vertex
    joint_indices: np.ndarray | None = None
    joint_weights: np.ndarray | None = None

    @property
    def vertex_count(self) -> int:
        return len(self.positions)

    @property
    def triangle_count(self) -> int:
        return len(self.indices) // 3


@dataclass
class Geometry:
    """A TriangleGeometry or primitive block: one or more sub-geometries."""

    id: int
    name: str
    subs: list[SubGeometry] = field(default_factory=list)
    #: positions were stored as float64
    double_precision: bool = False

    @property
    def vertex_count(self) -> int:
        return sum(s.vertex_count for s in self.subs)

    @property
    def triangle_count(self) -> int:
        return sum(s.triangle_count for s in self.subs)


@dataclass
class Texture:
    """A BitmapTexture block: an external URL or embedded image bytes."""

    id: int
    name: str
    url: str | None = None
    data: bytes | None = None


@dataclass
class Material:
    """A material block (type 81), reduced to what a PBR exporter can use."""

    id: int
    name: str
    kind: int = 2                       # 1 = colour material, 2 = texture material
    color: int | None = None            # 0xRRGGBB, colour materials only
    alpha: float = 1.0
    alpha_blending: bool = False
    alpha_threshold: float = 0.0
    repeat: bool = False
    both_sides: bool = False
    ambient: float = 1.0
    ambient_color: int = 0xFFFFFF
    specular: float = 1.0
    gloss: float = 50.0
    specular_color: int = 0xFFFFFF
    #: channel -> Texture block id, for textures the file links explicitly
    textures: dict[str, int] = field(default_factory=dict)


@dataclass
class Node:
    """A scene-graph node: a Container (22) or a MeshInstance (23)."""

    id: int
    name: str
    parent_id: int = 0
    #: local transform, 4x4 row-major (column vectors), Away3D space
    matrix: np.ndarray = field(default_factory=identity)
    geometry_id: int | None = None
    material_ids: list[int] = field(default_factory=list)
    #: the skeleton that deforms this mesh, when the file names one
    skeleton_id: int | None = None

    @property
    def is_mesh(self) -> bool:
        return self.geometry_id is not None


@dataclass
class Joint:
    """One joint of a skeleton."""

    name: str
    #: position of the parent in the skeleton's joint list, -1 for a root
    parent: int
    #: skeleton space -> joint space at rest, 4x4, Away3D space
    inverse_bind: np.ndarray = field(default_factory=identity)


@dataclass
class Skeleton:
    """A Skeleton block (101)."""

    id: int
    name: str
    joints: list[Joint] = field(default_factory=list)

    @property
    def label(self) -> str:
        """The name, or nothing when the exporter wrote a placeholder."""
        return "" if self.name in ("null", "undefined") else self.name


@dataclass
class SkeletonClip:
    """A skeleton animation (block 103) with its poses (blocks 102) resolved."""

    id: int
    name: str
    #: one entry per frame; each holds one local 4x4 matrix per joint, or
    #: ``None`` for a joint the pose leaves at rest
    frames: list[list[np.ndarray | None]] = field(default_factory=list)
    #: frame durations in milliseconds
    durations: list[int] = field(default_factory=list)
    looping: bool = True
    #: a looping clip blends its last frame back into the first; otherwise
    #: the last frame is taken to repeat the first
    stitch: bool = False
    #: the skeleton this clip drives, when the file says so
    skeleton_id: int | None = None

    @property
    def joint_count(self) -> int:
        return len(self.frames[0]) if self.frames else 0

    @property
    def duration_ms(self) -> int:
        """How long one run of the clip takes."""
        if len(self.frames) == 1 or (self.looping and self.stitch):
            return sum(self.durations)
        return sum(self.durations[:-1])


@dataclass
class VertexClip:
    """A vertex (morph) animation clip targeting one geometry (block 111/112)."""

    id: int
    name: str
    geometry_id: int
    #: one entry per frame; each holds one (n, 3) position array per sub-geometry
    frames: list[list[np.ndarray]] = field(default_factory=list)
    #: frame durations in milliseconds
    durations: list[int] = field(default_factory=list)
    looping: bool = True


@dataclass
class Scene:
    """Everything parsed from one AWD file."""

    source: str = "<memory>"
    version: tuple[int, int] = (2, 1)
    compression: str = "none"
    nodes: list[Node] = field(default_factory=list)
    geometries: dict[int, Geometry] = field(default_factory=dict)
    materials: dict[int, Material] = field(default_factory=dict)
    textures: dict[int, Texture] = field(default_factory=dict)
    clips: list[VertexClip] = field(default_factory=list)
    skeletons: dict[int, Skeleton] = field(default_factory=dict)
    skeleton_clips: list[SkeletonClip] = field(default_factory=list)
    metadata: dict[str, str] = field(default_factory=dict)
    #: block type -> count, for blocks this library reads past without using
    skipped: dict[int, int] = field(default_factory=dict)

    def node(self, node_id: int) -> Node | None:
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None

    def world_matrix(self, node: Node) -> np.ndarray:
        """``node``'s transform composed with all of its ancestors."""
        by_id = {n.id: n for n in self.nodes}
        matrix = node.matrix
        seen = {node.id}
        parent = by_id.get(node.parent_id)
        while parent is not None and parent.id not in seen:
            seen.add(parent.id)
            matrix = parent.matrix @ matrix
            parent = by_id.get(parent.parent_id)
        return matrix

    def children(self, node_id: int) -> list[Node]:
        return [n for n in self.nodes if n.parent_id == node_id]

    def roots(self) -> list[Node]:
        ids = {n.id for n in self.nodes}
        return [n for n in self.nodes if n.parent_id not in ids or n.parent_id == n.id]

    @property
    def vertex_count(self) -> int:
        return sum(self.geometries[n.geometry_id].vertex_count
                   for n in self.nodes if n.geometry_id in self.geometries)

    @property
    def triangle_count(self) -> int:
        return sum(self.geometries[n.geometry_id].triangle_count
                   for n in self.nodes if n.geometry_id in self.geometries)

    def bounds(self, skip: tuple[str, ...] = ()) -> tuple[np.ndarray, np.ndarray] | None:
        """World-space axis-aligned bounds of every mesh node (min, max)."""
        lo = hi = None
        for node in self.nodes:
            geo = self.geometries.get(node.geometry_id) if node.is_mesh else None
            if geo is None or (skip and node.name.startswith(skip)):
                continue
            world = self.world_matrix(node)
            for sub in geo.subs:
                if not len(sub.positions):
                    continue
                pts = sub.positions @ world[:3, :3].T + world[:3, 3]
                a, b = pts.min(axis=0), pts.max(axis=0)
                lo = a if lo is None else np.minimum(lo, a)
                hi = b if hi is None else np.maximum(hi, b)
        return None if lo is None else (lo, hi)
