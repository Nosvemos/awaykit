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

#: The six faces of a cube texture, in the order a file stores them.
CUBE_FACES = ("posx", "negx", "posy", "negy", "posz", "negz")

#: Away3D blend modes, by the number a material stores.
BLEND_MODES = ("normal", "add", "alpha", "darken", "difference", "erase", "hardlight",
               "invert", "layer", "lighten", "multiply", "normal", "overlay", "screen",
               "shader", "overlay")

#: Shading and effect methods, by the number a file stores.
METHOD_NAMES = {
    1: "environment map ambient", 51: "depth diffuse", 52: "gradient diffuse",
    53: "wrap diffuse", 54: "light map diffuse", 55: "cel diffuse",
    56: "subsurface scattering", 101: "anisotropic specular", 102: "Phong specular",
    103: "cel specular", 104: "Fresnel specular", 152: "simple water normal",
    401: "colour matrix", 402: "colour transform", 403: "environment map",
    404: "light map", 405: "projective texture", 406: "rim light", 407: "alpha mask",
    408: "refraction environment map", 409: "outline", 410: "Fresnel environment map",
    411: "fog", 998: "shadow", 999: "shared effect",
    1001: "cascade shadow", 1002: "near shadow", 1101: "filtered shadow",
    1102: "dithered shadow", 1103: "soft shadow", 1104: "hard shadow",
}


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
class Method:
    """A shading or effect method: part of a material, or a block of its own
    (91 effect method, 92 shadow method) that materials share."""

    kind: int
    name: str = ""
    #: property number -> value: 1-3 are block ids, 101-107 numbers, 401-402
    #: small whole numbers, 601-602 colours, 701-702 switches
    values: dict[int, float | int | bool] = field(default_factory=dict)
    #: the light a shadow method belongs to
    light_id: int | None = None

    @property
    def label(self) -> str:
        return METHOD_NAMES.get(self.kind, f"method {self.kind}")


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
    #: how the material is drawn over what is behind it; see :data:`BLEND_MODES`
    blend_mode: str = "normal"
    #: the LightPicker block that says which lights reach this material
    light_picker_id: int | None = None
    #: shading and effect methods, with shared ones resolved
    methods: list[Method] = field(default_factory=list)
    #: red, green, blue and alpha multipliers of a colour transform method
    tint: tuple[float, float, float, float] | None = None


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
class Light:
    """A Light block (41): a point light or a directional light."""

    id: int
    name: str
    parent_id: int = 0
    #: local transform, as for a :class:`Node`. A light shines along its +Z
    #: axis; for a directional light the matrix is built from its direction.
    matrix: np.ndarray = field(default_factory=identity)
    kind: str = "point"                 # "point" or "directional"
    color: int = 0xFFFFFF
    #: strength of the diffuse and specular light; Away3D has no unit for it
    diffuse: float = 1.0
    specular: float = 1.0
    ambient: float = 0.0
    ambient_color: int = 0xFFFFFF
    #: a point light is at full strength up to ``radius`` and gone at ``fall_off``
    radius: float = 90000.0
    fall_off: float = 100000.0
    #: where a directional light shines, in its parent's space
    direction: tuple[float, float, float] = (0.0, -1.0, 1.0)
    casts_shadows: bool = False


@dataclass
class Camera:
    """A Camera block (42). A camera looks along its +Z axis, +Y up."""

    id: int
    name: str
    parent_id: int = 0
    matrix: np.ndarray = field(default_factory=identity)
    projection: str = "perspective"     # "perspective" or "orthographic"
    #: vertical field of view in degrees (perspective)
    fov: float = 60.0
    #: height of the view (orthographic)
    height: float = 500.0
    #: min x, max x, min y, max y of an off-centre orthographic view
    bounds: tuple[float, float, float, float] | None = None
    near: float = 20.0
    far: float = 3000.0
    #: the file marks this camera as the one to look through
    active: bool = False


@dataclass
class TextureProjector:
    """A TextureProjector block (43): projects a texture like a slide projector."""

    id: int
    name: str
    parent_id: int = 0
    matrix: np.ndarray = field(default_factory=identity)
    texture_id: int = 0
    aspect_ratio: float = 1.0
    fov: float = 60.0


@dataclass
class LightPicker:
    """A LightPicker block (51): the lights that reach the materials using it."""

    id: int
    name: str
    light_ids: list[int] = field(default_factory=list)


@dataclass
class CubeTexture:
    """A CubeTexture block (83): six images, in the order of :data:`CUBE_FACES`."""

    id: int
    name: str
    faces: list[Texture] = field(default_factory=list)


@dataclass
class SkyBox:
    """A SkyBox block (31): a cube texture drawn behind everything."""

    id: int
    name: str
    cube_texture_id: int = 0


@dataclass
class UVClip:
    """A UV animation (block 121): the texture slides, turns and stretches.

    A frame is the 2D matrix ``a, b, c, d, tx, ty``. Away3D reads it as an
    offset ``(tx, ty)``, a scale (the lengths of ``(a, b)`` and ``(c, d)``)
    and a rotation (the angle of ``(a, b)``), and applies the scale and the
    rotation about the middle of the texture.
    """

    id: int
    name: str
    frames: list[tuple[float, float, float, float, float, float]] = field(default_factory=list)
    #: frame durations in milliseconds
    durations: list[int] = field(default_factory=list)
    #: meshes an animator plays this clip on (empty: the file does not say)
    mesh_ids: list[int] = field(default_factory=list)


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
    lights: list[Light] = field(default_factory=list)
    cameras: list[Camera] = field(default_factory=list)
    projectors: list[TextureProjector] = field(default_factory=list)
    light_pickers: dict[int, LightPicker] = field(default_factory=dict)
    cube_textures: dict[int, CubeTexture] = field(default_factory=dict)
    sky_boxes: list[SkyBox] = field(default_factory=list)
    uv_clips: list[UVClip] = field(default_factory=list)
    #: effect and shadow method blocks that materials share
    methods: dict[int, Method] = field(default_factory=dict)
    metadata: dict[str, str] = field(default_factory=dict)
    #: block type -> count, for blocks this library reads past without using
    skipped: dict[int, int] = field(default_factory=dict)
    #: what the reader had to mend to make sense of the file
    warnings: list[str] = field(default_factory=list)

    def node(self, node_id: int) -> Node | None:
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None

    @property
    def objects(self) -> list[Node | Light | Camera | TextureProjector]:
        """Everything that has a place in the scene graph."""
        return [*self.nodes, *self.lights, *self.cameras, *self.projectors]

    def world_matrix(self, node: Node | Light | Camera | TextureProjector,
                     by_id: dict | None = None) -> np.ndarray:
        """``node``'s transform composed with all of its ancestors.

        ``by_id`` is every object by its id, for a caller that asks for many nodes.
        """
        if by_id is None:
            by_id = {n.id: n for n in self.objects}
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
        by_id = {n.id: n for n in self.objects}
        for node in self.nodes:
            geo = self.geometries.get(node.geometry_id) if node.is_mesh else None
            if geo is None or (skip and node.name.startswith(skip)):
                continue
            world = self.world_matrix(node, by_id)
            for sub in geo.subs:
                if not len(sub.positions):
                    continue
                pts = sub.positions @ world[:3, :3].T + world[:3, 3]
                a, b = pts.min(axis=0), pts.max(axis=0)
                lo = a if lo is None else np.minimum(lo, a)
                hi = b if hi is None else np.maximum(hi, b)
        return None if lo is None else (lo, hi)
