"""The built-in shapes of the primitive block."""
import numpy as np
import pytest

from awd2gltf import awd
from awd2gltf.awd import primitives
from tests.builders import CAPSULE, CONE, CUBE, CYLINDER, PLANE, SPHERE, TORUS, AwdBuilder


def volume(sub) -> float:
    """Signed volume: positive when every face shows its front to the outside."""
    a, b, c = (sub.positions[sub.indices.reshape(-1, 3)[:, i]] for i in range(3))
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6)


def faces_follow_normals(sub) -> bool:
    a, b, c = (sub.positions[sub.indices.reshape(-1, 3)[:, i]] for i in range(3))
    facing = np.cross(b - a, c - a)
    mean = sub.normals[sub.indices.reshape(-1, 3)].sum(axis=1)
    return bool(np.all(np.einsum("ij,ij->i", facing, mean) > 0))


@pytest.mark.parametrize(("shape", "size", "expected"), [
    (primitives.cube(2, 4, 6), (2, 4, 6), 48.0),
    (primitives.sphere(1, 48, 24), (2, 2, 2), 4 / 3 * np.pi),
    (primitives.cylinder(1, 1, 2, 64), (2, 2, 2), 2 * np.pi),
    (primitives.cylinder(0, 1, 3, 64), (2, 3, 2), np.pi),            # a cone
    (primitives.torus(3, 1, 64, 32), (8, 2, 8), 2 * np.pi ** 2 * 3),
])
def test_closed_shapes(shape, size, expected):
    lo, hi = shape.positions.min(axis=0), shape.positions.max(axis=0)
    np.testing.assert_allclose(hi - lo, size, atol=1e-6)
    np.testing.assert_allclose(lo + hi, 0, atol=1e-6)       # centred on the origin
    assert volume(shape) == pytest.approx(expected, rel=0.02)
    assert faces_follow_normals(shape)
    np.testing.assert_allclose(np.linalg.norm(shape.normals, axis=1), 1, atol=1e-6)
    assert shape.uvs.min() >= 0 and shape.uvs.max() <= 1
    assert shape.indices.max() < len(shape.positions)


def test_capsule_height_is_the_straight_part():
    shape = primitives.capsule(1, 4, 48, 25)
    np.testing.assert_allclose(np.ptp(shape.positions, axis=0), (2, 6, 2), rtol=0.01)
    assert volume(shape) == pytest.approx(4 * np.pi + 4 / 3 * np.pi, rel=0.02)
    assert faces_follow_normals(shape)


def test_plane_lies_flat_or_stands_up():
    flat = primitives.plane(4, 2, 2, 1)
    np.testing.assert_allclose(np.ptp(flat.positions, axis=0), (4, 0, 2))
    np.testing.assert_allclose(flat.normals, [(0, 1, 0)] * len(flat.positions), atol=1e-9)
    assert flat.triangle_count == 4

    upright = primitives.plane(4, 2, y_up=False)
    np.testing.assert_allclose(np.ptp(upright.positions, axis=0), (4, 2, 0))
    assert faces_follow_normals(upright)

    both = primitives.plane(4, 2, double_sided=True)
    assert both.triangle_count == 2 * primitives.plane(4, 2).triangle_count


def test_round_shapes_can_lie_along_z():
    lying = primitives.cylinder(1, 1, 6, 32, y_up=False)
    np.testing.assert_allclose(np.ptp(lying.positions, axis=0), (2, 2, 6), atol=1e-6)
    assert volume(lying) > 0 and faces_follow_normals(lying)


def test_cylinder_without_ends_is_open():
    closed = primitives.cylinder(1, 1, 2, 16)
    tube = primitives.cylinder(1, 1, 2, 16, top_closed=False, bottom_closed=False)
    assert tube.triangle_count == closed.triangle_count - 2 * 16


@pytest.mark.parametrize(("kind", "size"), [
    (PLANE, (100, 0, 100)), (CUBE, (100, 100, 100)), (SPHERE, (100, 100, 100)),
    (CYLINDER, (100, 100, 100)), (CONE, (100, 100, 100)), (CAPSULE, (100, 200, 100)),
    (TORUS, (200, 100, 200)),
])
def test_blocks_use_away3d_sizes_when_none_are_given(kind, size):
    awd_file = AwdBuilder()
    shape = awd_file.primitive("thing", kind)
    awd_file.mesh("thing", shape)
    scene = awd.parse(awd_file.build())
    lo, hi = scene.bounds()
    np.testing.assert_allclose(hi - lo, size, rtol=0.01, atol=1e-6)
    assert scene.geometries[shape].name == "thing" and scene.skipped == {}


def test_block_properties_set_the_shape():
    awd_file = AwdBuilder()
    box = awd_file.primitive("box", CUBE, {101: 2, 102: 4, 103: 6}, counts={301: 2})
    floor = awd_file.primitive("floor", PLANE, {101: 8, 102: 2}, flags={701: False, 702: True})
    awd_file.mesh("box", box)
    awd_file.mesh("floor", floor)
    scene = awd.parse(awd_file.build())
    [sub] = scene.geometries[box].subs
    np.testing.assert_allclose(np.ptp(sub.positions, axis=0), (2, 4, 6))
    assert sub.triangle_count == 12 + 8          # two faces more for each extra segment
    [plane] = scene.geometries[floor].subs
    np.testing.assert_allclose(np.ptp(plane.positions, axis=0), (8, 2, 0))
    assert plane.triangle_count == 4             # both sides


def test_unknown_shapes_are_counted_not_guessed():
    awd_file = AwdBuilder()
    awd_file.primitive("mystery", 42)
    scene = awd.parse(awd_file.build())
    assert scene.geometries == {} and scene.skipped == {11: 1}
