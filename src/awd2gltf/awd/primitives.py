"""The built-in shapes of an AWD primitive block (type 11).

A primitive block stores only a shape and its sizes; Away3D builds the
triangles when it loads the file. These functions build the same shapes, in
the file's own (Away3D, Y-up, left-handed) space, so the rest of the library
can treat them like any other geometry.
"""
from __future__ import annotations

import numpy as np

from .model import Geometry, SubGeometry

PLANE, CUBE, SPHERE, CYLINDER, CONE, CAPSULE, TORUS = 1, 2, 3, 4, 5, 6, 7

#: primitive type -> name, for reports
NAMES = {PLANE: "plane", CUBE: "cube", SPHERE: "sphere", CYLINDER: "cylinder",
         CONE: "cone", CAPSULE: "capsule", TORUS: "torus"}


class _Builder:
    """Collects grids of vertices and joins them into one sub-geometry."""

    def __init__(self) -> None:
        self.positions: list[np.ndarray] = []
        self.normals: list[np.ndarray] = []
        self.uvs: list[np.ndarray] = []
        self.indices: list[np.ndarray] = []
        self.count = 0

    def grid(self, positions: np.ndarray, normals: np.ndarray, uvs: np.ndarray) -> None:
        """Add a (rows, columns, ...) grid of vertices and the quads between them."""
        rows, cols = positions.shape[:2]
        r, c = np.meshgrid(np.arange(rows - 1), np.arange(cols - 1), indexing="ij")
        a = (r * cols + c).reshape(-1)
        b, d = a + 1, a + cols
        e = d + 1
        tris = np.stack([a, d, e, a, e, b], axis=1).reshape(-1, 3) + self.count
        self.positions.append(positions.reshape(-1, 3))
        self.normals.append(normals.reshape(-1, 3))
        self.uvs.append(uvs.reshape(-1, 2))
        self.indices.append(tris)
        self.count += rows * cols

    def fan(self, centre: np.ndarray, ring: np.ndarray, normal: np.ndarray,
            centre_uv: np.ndarray, ring_uvs: np.ndarray) -> None:
        """Add a disc: a centre vertex joined to a closed ring of vertices."""
        n = len(ring)
        order = np.arange(n - 1)
        tris = np.stack([np.zeros(n - 1, dtype=np.int64), order + 1, order + 2],
                        axis=1) + self.count
        self.positions.append(np.vstack([centre[None], ring]))
        self.normals.append(np.tile(normal, (n + 1, 1)))
        self.uvs.append(np.vstack([centre_uv[None], ring_uvs]))
        self.indices.append(tris)
        self.count += n + 1

    def build(self) -> SubGeometry:
        positions = np.concatenate(self.positions).astype(np.float64)
        normals = np.concatenate(self.normals).astype(np.float64)
        tris = np.concatenate(self.indices)
        # Drop triangles with no area (the poles of a sphere), then wind each
        # one the way the files do: its front is where the normals point.
        a, b, c = (positions[tris[:, i]] for i in range(3))
        face = np.cross(b - a, c - a)
        tris, face = tris[np.linalg.norm(face, axis=1) > 1e-12], face[
            np.linalg.norm(face, axis=1) > 1e-12]
        backwards = np.einsum("ij,ij->i", face, normals[tris].sum(axis=1)) < 0
        tris[backwards] = tris[backwards][:, [0, 2, 1]]
        return SubGeometry(positions=positions, indices=tris.reshape(-1).astype(np.uint32),
                           uvs=np.concatenate(self.uvs).astype(np.float64), normals=normals)


def _segments(value: float | None, default: int, least: int) -> int:
    count = default if value is None else int(value)
    return int(min(max(count, least), 512))


def _unit(vectors: np.ndarray) -> np.ndarray:
    length = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return np.divide(vectors, length, out=np.zeros_like(vectors), where=length > 1e-12)


def _up(x: np.ndarray, y: np.ndarray, z: np.ndarray, y_up: bool) -> np.ndarray:
    """Away3D builds its round shapes around Z and then stands them up."""
    return np.stack([x, -z, y] if y_up else [x, y, z], axis=-1)


def plane(width=100.0, height=100.0, seg_w=1, seg_h=1, y_up=True,
          double_sided=False) -> SubGeometry:
    u, v = np.meshgrid(np.linspace(0, 1, seg_w + 1), np.linspace(0, 1, seg_h + 1))
    x, y = (u - 0.5) * width, (v - 0.5) * height
    zero = np.zeros_like(x)
    positions = np.stack([x, zero, y] if y_up else [x, y, zero], axis=-1)
    normal = np.array([0.0, 1.0, 0.0] if y_up else [0.0, 0.0, -1.0])
    normals = np.broadcast_to(normal, positions.shape)
    uvs = np.stack([u, 1 - v], axis=-1)
    out = _Builder()
    out.grid(positions, normals, uvs)
    if double_sided:
        out.grid(positions, -normals, uvs)
    return out.build()


def cube(width=100.0, height=100.0, depth=100.0, seg_w=1, seg_h=1, seg_d=1,
         tile6=True) -> SubGeometry:
    hw, hh, hd = width / 2, height / 2, depth / 2
    tu, tv = (1 / 3, 1 / 2) if tile6 else (1.0, 1.0)
    step_u, step_v = (tu, tv) if tile6 else (0.0, 0.0)
    out = _Builder()

    def face(cols, rows, point, normal, cell, flip_u=False, flip_v=True):
        i, j = np.meshgrid(np.linspace(0, 1, cols + 1), np.linspace(0, 1, rows + 1))
        positions = point(i, j)
        normals = np.broadcast_to(np.array(normal, dtype=np.float64), positions.shape)
        u = cell[0] * step_u + tu * (1 - i if flip_u else i)
        v = cell[1] * step_v + tv * (1 - j if flip_v else j)
        out.grid(positions, normals, np.stack([u, v], axis=-1))

    def at(x, y, z):
        return np.stack(np.broadcast_arrays(x, y, z), axis=-1).astype(np.float64)

    face(seg_w, seg_h, lambda i, j: at(-hw + i * width, -hh + j * height, -hd), (0, 0, -1), (1, 1))
    face(seg_w, seg_h, lambda i, j: at(-hw + i * width, -hh + j * height, hd), (0, 0, 1), (2, 0),
         flip_u=True)
    face(seg_w, seg_d, lambda i, j: at(-hw + i * width, hh, -hd + j * depth), (0, 1, 0), (1, 0))
    face(seg_w, seg_d, lambda i, j: at(-hw + i * width, -hh, -hd + j * depth), (0, -1, 0), (0, 0),
         flip_v=False)
    face(seg_d, seg_h, lambda i, j: at(-hw, -hh + j * height, -hd + i * depth), (-1, 0, 0), (0, 1))
    face(seg_d, seg_h, lambda i, j: at(hw, -hh + j * height, -hd + i * depth), (1, 0, 0), (2, 1),
         flip_u=True)
    return out.build()


def sphere(radius=50.0, seg_w=16, seg_h=12, y_up=True) -> SubGeometry:
    u, v = np.meshgrid(np.linspace(0, 1, seg_w + 1), np.linspace(0, 1, seg_h + 1))
    ring = radius * np.sin(np.pi * v)
    positions = _up(ring * np.cos(2 * np.pi * u), ring * np.sin(2 * np.pi * u),
                    -radius * np.cos(np.pi * v), y_up)
    out = _Builder()
    out.grid(positions, _unit(positions), np.stack([u, v], axis=-1))
    return out.build()


def cylinder(top_radius=50.0, bottom_radius=50.0, height=100.0, seg_w=16, seg_h=1,
             top_closed=True, bottom_closed=True, y_up=True) -> SubGeometry:
    u, v = np.meshgrid(np.linspace(0, 1, seg_w + 1), np.linspace(0, 1, seg_h + 1))
    angle = 2 * np.pi * u
    radius = top_radius + v * (bottom_radius - top_radius)
    z = -height / 2 + v * height
    slope = (bottom_radius - top_radius) / height if height else 0.0
    positions = _up(radius * np.cos(angle), radius * np.sin(angle), z, y_up)
    normals = _unit(_up(np.cos(angle), np.sin(angle), np.full_like(z, -slope), y_up))
    out = _Builder()
    out.grid(positions, normals, np.stack([u, v], axis=-1))
    turn = 2 * np.pi * np.linspace(0, 1, seg_w + 1)
    for closed, r, level, facing in ((top_closed, top_radius, -height / 2, -1.0),
                                     (bottom_closed, bottom_radius, height / 2, 1.0)):
        if not closed or r <= 0:
            continue
        zero = np.zeros(1)
        ring = _up(r * np.cos(turn), r * np.sin(turn), np.full_like(turn, level), y_up)
        out.fan(_up(zero, zero, np.full(1, level), y_up)[0], ring,
                _up(zero, zero, np.full(1, facing), y_up)[0], np.array([0.5, 0.5]),
                np.stack([0.5 + 0.5 * np.cos(turn), 0.5 + 0.5 * np.sin(turn)], axis=-1))
    return out.build()


def capsule(radius=50.0, height=100.0, seg_w=16, seg_h=15, y_up=True) -> SubGeometry:
    u, v = np.meshgrid(np.linspace(0, 1, seg_w + 1), np.linspace(0, 1, seg_h + 1))
    ring = radius * np.sin(np.pi * v)
    x, y = ring * np.cos(2 * np.pi * u), ring * np.sin(2 * np.pi * u)
    z = -radius * np.cos(np.pi * v)
    rows = np.arange(seg_h + 1)[:, None]
    offset = np.where(rows > seg_h / 2, height / 2, -height / 2)
    out = _Builder()
    out.grid(_up(x, y, z + offset, y_up), _unit(_up(x, y, z, y_up)), np.stack([u, v], axis=-1))
    return out.build()


def torus(radius=50.0, tube_radius=50.0, seg_r=16, seg_t=8, y_up=True) -> SubGeometry:
    u, v = np.meshgrid(np.linspace(0, 1, seg_r + 1), np.linspace(0, 1, seg_t + 1))
    around, tube = 2 * np.pi * u, 2 * np.pi * v
    nx, ny, nz = np.cos(tube) * np.cos(around), np.cos(tube) * np.sin(around), np.sin(tube)
    positions = _up(radius * np.cos(around) + tube_radius * nx,
                    radius * np.sin(around) + tube_radius * ny, tube_radius * nz, y_up)
    out = _Builder()
    out.grid(positions, _unit(_up(nx, ny, nz, y_up)), np.stack([u, v], axis=-1))
    return out.build()


def build(block_id: int, name: str, kind: int, numbers: dict[int, float],
          flags: dict[int, bool]) -> Geometry | None:
    """The geometry of a primitive block, or ``None`` for an unknown shape.

    ``numbers`` and ``flags`` are the block's properties by key: 101-103 are
    sizes, 301-303 segment counts and 701-703 switches. Missing ones take
    Away3D's defaults.
    """
    size = lambda key, default: float(numbers.get(key, default))  # noqa: E731
    flag = lambda key, default: bool(flags.get(key, default))  # noqa: E731
    seg = numbers.get
    if kind == PLANE:
        sub = plane(size(101, 100), size(102, 100), _segments(seg(301), 1, 1),
                    _segments(seg(302), 1, 1), flag(701, True), flag(702, False))
    elif kind == CUBE:
        sub = cube(size(101, 100), size(102, 100), size(103, 100), _segments(seg(301), 1, 1),
                   _segments(seg(302), 1, 1), _segments(seg(303), 1, 1), flag(701, True))
    elif kind == SPHERE:
        sub = sphere(size(101, 50), _segments(seg(301), 16, 3), _segments(seg(302), 12, 2),
                     flag(701, True))
    elif kind == CYLINDER:
        sub = cylinder(size(101, 50), size(102, 50), size(103, 100), _segments(seg(301), 16, 3),
                       _segments(seg(302), 1, 1), flag(701, True), flag(702, True),
                       flag(703, True))
    elif kind == CONE:
        sub = cylinder(0.0, size(101, 50), size(102, 100), _segments(seg(301), 16, 3),
                       _segments(seg(302), 1, 1), False, flag(701, True), flag(702, True))
    elif kind == CAPSULE:
        sub = capsule(size(101, 50), size(102, 100), _segments(seg(301), 16, 3),
                      _segments(seg(302), 15, 2), flag(701, True))
    elif kind == TORUS:
        sub = torus(size(101, 50), size(102, 50), _segments(seg(301), 16, 3),
                    _segments(seg(302), 8, 3), flag(701, True))
    else:
        return None
    return Geometry(id=block_id, name=name, subs=[sub])
