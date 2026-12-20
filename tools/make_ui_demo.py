"""Build the made-up folder that the pictures of the web interface show.

A few models, textures and particle effects, all painted or put together
here, so the pictures contain no third-party assets:

    python tools/make_ui_demo.py path/to/flash-game/assets
    awaykit ui path/to/flash-game/assets

The pictures in ``docs/images/web-ui*.jpg`` are 1280 x 800 windows of that
page at twice the resolution: the rocket with its origin at the base, the
textures as a grid, and ``engine_flame`` at frame 25.
"""
from __future__ import annotations

import itertools
import math
import shutil
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src"), str(REPO)]

from tests.builders import (  # noqa: E402
    AwdBuilder,
    arm_file,
    atf_blocks_file,
    effect_document,
    effect_layer,
    effect_node,
    matrix,
    one,
    three,
)

if len(sys.argv) != 2:
    raise SystemExit(__doc__)
ROOT = Path(sys.argv[1])

rng = np.random.default_rng(7)
models, textures, fx = ROOT / "models", ROOT / "textures", ROOT / "fx"
for folder in (models, textures, fx):
    folder.mkdir(parents=True, exist_ok=True)


def rand(lo, hi):
    return {"id": "OneDRandomVauleSubParser", "data": {"min": lo, "max": hi}}


def comp(x, y, z):
    return {"id": "ThreeDCompositeValueSubParser", "data": {"x": x, "y": y, "z": z}}


def color(r=1.0, g=1.0, b=1.0, a=1.0):
    return {"id": "CompositeColorValueSubParser", "data": {"mr": r, "mg": g, "mb": b, "ma": a}}


# --- pictures ---------------------------------------------------------------
def radial(size, power=2.0, tint=(255, 255, 255)):
    y, x = np.mgrid[0:size, 0:size]
    r = np.hypot(x - size / 2 + 0.5, y - size / 2 + 0.5) / (size / 2)
    a = np.clip(1 - r, 0, 1) ** power
    out = np.zeros((size, size, 4), np.uint8)
    for i, c in enumerate(tint):
        out[..., i] = np.clip(c * (0.55 + 0.45 * a), 0, 255)
    out[..., 3] = a * 255
    return Image.fromarray(out, "RGBA")


def smoke(size):
    noise = Image.fromarray((rng.random((size // 8, size // 8)) * 255).astype(np.uint8))
    noise = noise.resize((size, size), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(4))
    mask = np.asarray(radial(size, 1.3))[..., 3] / 255
    a = np.asarray(noise) / 255 * mask
    out = np.zeros((size, size, 4), np.uint8)
    out[..., :3] = (150 + 80 * (np.asarray(noise) / 255))[..., None]
    out[..., 3] = np.clip(a * 1.7, 0, 1) * 255
    return Image.fromarray(out, "RGBA")


def star(size, arms=4):
    y, x = np.mgrid[0:size, 0:size]
    dx, dy = (x - size / 2 + 0.5) / (size / 2), (y - size / 2 + 0.5) / (size / 2)
    r, ang = np.hypot(dx, dy), np.arctan2(dy, dx)
    ray = np.abs(np.cos(ang * arms / 2)) ** 24
    a = np.clip((1 - r) ** 2 * (0.25 + ray * 1.6) + np.clip(1 - r * 5, 0, 1), 0, 1)
    out = np.zeros((size, size, 4), np.uint8)
    out[..., 0], out[..., 1], out[..., 2] = 255, 236, 190
    out[..., 3] = a * 255
    return Image.fromarray(out, "RGBA")


def ring(size):
    y, x = np.mgrid[0:size, 0:size]
    r = np.hypot(x - size / 2 + 0.5, y - size / 2 + 0.5) / (size / 2)
    a = np.exp(-((r - 0.72) / 0.07) ** 2)
    out = np.zeros((size, size, 4), np.uint8)
    out[..., 0], out[..., 1], out[..., 2] = 120, 210, 255
    out[..., 3] = a * 255
    return Image.fromarray(out, "RGBA")


def plates(size):
    image = Image.new("RGB", (size, size), (104, 114, 130))
    d = ImageDraw.Draw(image)
    step = size // 4
    for i in range(4):
        for j in range(4):
            shade = int(rng.integers(-14, 14))
            box = [i * step + 2, j * step + 2, (i + 1) * step - 3, (j + 1) * step - 3]
            d.rectangle(box, fill=(110 + shade, 121 + shade, 138 + shade), outline=(58, 64, 76))
            for cx, cy in ((box[0] + 7, box[1] + 7), (box[2] - 7, box[1] + 7),
                           (box[0] + 7, box[3] - 7), (box[2] - 7, box[3] - 7)):
                d.ellipse([cx - 2, cy - 2, cx + 2, cy + 2], fill=(52, 58, 68))
    d.rectangle([0, size * 0.44, size, size * 0.5], fill=(232, 176, 40))
    return image


def normal_of(image):
    h = np.asarray(image.convert("L"), float) / 255
    dx = np.gradient(h, axis=1) * 6
    dy = np.gradient(h, axis=0) * 6
    n = np.stack([-dx, -dy, np.ones_like(h)], axis=-1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    return Image.fromarray(((n * 0.5 + 0.5) * 255).astype(np.uint8), "RGB")


def hazard(size):
    y, x = np.mgrid[0:size, 0:size]
    band = ((x + y) // (size // 8)) % 2
    out = np.where(band[..., None] == 0, (236, 184, 36), (34, 36, 42)).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def ramp(width, height):
    stops = [(0, (20, 8, 40)), (0.3, (170, 30, 30)), (0.6, (245, 140, 30)), (0.85, (255, 226, 120)),
             (1, (255, 255, 255))]
    out = np.zeros((height, width, 3), np.uint8)
    for x in range(width):
        t = x / (width - 1)
        for (t0, c0), (t1, c1) in itertools.pairwise(stops):
            if t0 <= t <= t1:
                k = (t - t0) / (t1 - t0)
                out[:, x] = [c0[i] + (c1[i] - c0[i]) * k for i in range(3)]
    return Image.fromarray(out, "RGB")


def nebula(size):
    layers = []
    for scale in (8, 16, 32):
        n = Image.fromarray((rng.random((size // scale, size // scale)) * 255).astype(np.uint8))
        layers.append(np.asarray(n.resize((size, size), Image.Resampling.BICUBIC), float) / 255)
    f = layers[0] * 0.2 + layers[1] * 0.3 + layers[2] * 0.5
    out = np.zeros((size, size, 3))
    out[..., 0] = 30 + 190 * f ** 2
    out[..., 1] = 20 + 70 * f
    out[..., 2] = 60 + 170 * np.sqrt(f)
    stars = rng.random((size, size)) > 0.997
    out[stars] = 255
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


def flag_picture(width, height):
    image = Image.new("RGB", (width, height), (36, 62, 120))
    d = ImageDraw.Draw(image)
    d.rectangle([0, height * 0.36, width, height * 0.64], fill=(240, 240, 236))
    d.ellipse([width * 0.4, height * 0.3, width * 0.6, height * 0.7], fill=(236, 184, 36))
    return image


def crate_picture(size):
    image = Image.new("RGB", (size, size), (150, 108, 62))
    d = ImageDraw.Draw(image)
    for i in range(0, size, size // 6):
        d.line([i, 0, i, size], fill=(118, 82, 46), width=2)
    edge = size // 10
    d.rectangle([0, 0, size - 1, size - 1], outline=(92, 62, 34), width=edge)
    d.line([edge, edge, size - edge, size - edge], fill=(92, 62, 34), width=edge)
    return image


# --- compressed textures ----------------------------------------------------
def rgb565(c):
    return (int(c[0]) >> 3 << 11) | (int(c[1]) >> 2 << 5) | (int(c[2]) >> 3)


def dxt1_blocks(image):
    """A plain BC1 encoding: the darkest and the lightest pixel of every block."""
    px = np.asarray(image.convert("RGB"), float)
    out = bytearray()
    for by in range(0, px.shape[0], 4):
        for bx in range(0, px.shape[1], 4):
            block = px[by:by + 4, bx:bx + 4].reshape(16, 3)
            lum = block @ (0.3, 0.59, 0.11)
            hi, lo = block[lum.argmax()], block[lum.argmin()]
            c0, c1 = rgb565(hi), rgb565(lo)
            if c0 == c1:
                out += struct.pack("<HHI", c0, c1, 0)
                continue
            if c0 < c1:
                c0, c1, hi, lo = c1, c0, lo, hi
            palette = np.array([hi, lo, (2 * hi + lo) / 3, (hi + 2 * lo) / 3])
            pick = np.abs(block[:, None] - palette[None]).sum(-1).argmin(1)
            out += struct.pack("<HHI", c0, c1, sum(int(s) << (2 * i) for i, s in enumerate(pick)))
    return bytes(out)


def atf_dxt1(image):
    levels, level = [], image
    while True:
        levels.append([dxt1_blocks(level)])
        if min(level.size) <= 4:
            break
        level = level.resize((level.width // 2, level.height // 2), Image.Resampling.BOX)
    return atf_blocks_file(3, image.width, image.height, levels)


# --- models -----------------------------------------------------------------
def flag_model():
    cols, rows, width, height = 14, 8, 3.0, 1.8

    def grid(phase):
        pts = []
        for j in range(rows + 1):
            for i in range(cols + 1):
                u = i / cols
                pts += [u * width, 2.4 + (1 - j / rows) * height,
                        math.sin(u * 5.0 - phase) * 0.22 * u]
        return pts

    uvs, tris = [], []
    for j in range(rows + 1):
        for i in range(cols + 1):
            uvs += [i / cols, j / rows]
    for j in range(rows):
        for i in range(cols):
            a = j * (cols + 1) + i
            b = a + cols + 1
            tris += [a, b, a + 1, a + 1, b, b + 1]
    awd = AwdBuilder()
    awd.metadata("awaykit demo", "tools/make_ui_demo.py")
    cloth = awd.geometry("cloth", grid(0), tris, uvs)
    pole_pos, pole_tri = [], []
    for i in range(8):
        ang = 2 * math.pi * i / 8
        for y in (0.0, 4.4):
            pole_pos += [math.cos(ang) * 0.05 - 0.05, y, math.sin(ang) * 0.05]
    for i in range(8):
        a, b = i * 2, ((i + 1) % 8) * 2
        pole_tri += [a, a + 1, b, b, a + 1, b + 1]
    pole = awd.geometry("pole", pole_pos, pole_tri)
    root = awd.container("flag")
    awd.mesh("cloth", cloth, [awd.material("cloth", color=0xFFFFFF)], parent=root)
    awd.mesh("pole", pole, [awd.material("steel", color=0x9AA3B2)], parent=root)
    frames = [grid(2 * math.pi * k / 12) for k in range(12)]
    awd.clip("wave", cloth, frames, durations=[80] * 12)
    return awd.build()


def crate_model():
    positions, uvs, tris = [], [], []
    faces = [((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (-1, 0, 0), (0, 1, 0)),
             ((1, 0, 0), (0, 0, -1), (0, 1, 0)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
             ((0, 1, 0), (1, 0, 0), (0, 0, -1)), ((0, -1, 0), (1, 0, 0), (0, 0, 1))]
    for n, u, v in faces:
        base = len(positions) // 3
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            positions += [n[i] + su * u[i] + sv * v[i] for i in range(3)]
            uvs += [(su + 1) / 2, (1 - sv) / 2]
        tris += [base, base + 1, base + 2, base, base + 2, base + 3]
    awd = AwdBuilder()
    awd.metadata("awaykit demo", "tools/make_ui_demo.py")
    geo = awd.geometry("box", positions, tris, uvs)
    awd.mesh("crate", geo, [awd.material("wood", color=0xFFFFFF)], transform=matrix((0, 1, 0)))
    return awd.build()


shutil.copy(REPO / "docs/images/demo/rocket.awd", models / "rocket.awd")
shutil.copy(REPO / "docs/images/demo/rocket_diffuse.png", models / "rocket_diffuse.png")
shutil.copy(REPO / "docs/images/demo/rocket_glow.png", models / "rocket_glow.png")
(models / "flag.awd").write_bytes(flag_model())
flag_picture(256, 128).save(models / "flag_diffuse.png")
(models / "crate.awd").write_bytes(crate_model())
crate_picture(256).save(models / "crate_diffuse.png")
(models / "arm.awd").write_bytes(arm_file())

hull = plates(256)
hull.save(textures / "hull_plates.png")
normal_of(hull).save(textures / "hull_plates_normal.png")
hazard(128).save(textures / "hazard_stripes.png")
ramp(256, 32).save(textures / "fire_ramp.png")
nebula(256).save(textures / "nebula.jpg", quality=90)
ring(128).save(textures / "shock_ring.png")
star(128).save(textures / "lens_star.png")
radial(128, 2.2, (120, 200, 255)).save(textures / "glow_blue.png")
(textures / "hull_plates.atf").write_bytes(atf_dxt1(hull))
(textures / "nebula.atf").write_bytes(atf_dxt1(nebula(256)))
(textures / "hazard_stripes.atf").write_bytes(atf_dxt1(hazard(128)))

radial(64, 1.6, (255, 190, 90)).save(fx / "flame.png")
smoke(64).save(fx / "smoke.png")
star(64).save(fx / "spark.png")
ring(64).save(fx / "ring.png")



def plane(size):
    return {"id": "PlaneShapeSubParser", "data": {"width": size, "height": size}}


def loop(lo, hi):
    """Particles that live between ``lo`` and ``hi`` seconds and then start again."""
    return {"usesDuration": True, "usesLooping": True,
            "startTime": rand(0, hi), "duration": rand(lo, hi)}


billboard = effect_node("Billboard")
(fx / "engine_flame.awp").write_text(effect_document(
    effect_layer("smoke", texture="smoke.png", count=30, shape=plane(80), blend="normal", position=(0, 130, 0),
                 time=loop(1.3, 1.9), nodes=(
                     billboard,
                     effect_node("Velocity", velocity=comp(rand(-26, 26), rand(-150, -95), rand(-26, 26))),
                     effect_node("Scale", scale={"data": {"x": one(0.5), "y": one(2.4)}}),
                     effect_node("Color", startColor=color(a=0.75), endColor=color(a=0.0)))),
    effect_layer("flame", texture="flame.png", count=80, shape=plane(70), time=loop(0.45, 0.8), position=(0, 130, 0),
                 nodes=(
                     billboard,
                     effect_node("Velocity", velocity=comp(rand(-14, 14), rand(-230, -150), rand(-14, 14))),
                     effect_node("Scale", scale={"data": {"x": one(1.2), "y": one(0.45)}}),
                     effect_node("Color", startColor=color(1, 0.95, 0.8, 1),
                                 endColor=color(1, 0.3, 0.1, 0.0)))),
    effect_layer("sparks", texture="spark.png", count=26, shape=plane(18), time=loop(0.5, 1.1), position=(0, 130, 0),
                 nodes=(
                     billboard,
                     effect_node("Velocity", velocity=comp(rand(-70, 70), rand(-260, -120), rand(-70, 70))),
                     effect_node("Acceleration", acceleration=three(0, 90, 0)))),
    end=2.0))
(fx / "shockwave.awp").write_text(effect_document(
    effect_layer("ring", texture="ring.png", count=3, shape=plane(60), time=loop(0.9, 1.0),
                 nodes=(billboard, effect_node("Scale", scale={"data": {"x": one(0.2), "y": one(4.0)}}),
                        effect_node("Color", startColor=color(), endColor=color(a=0.0)))),
    effect_layer("burst", texture="spark.png", count=40, shape=plane(14), time=loop(0.6, 1.0),
                 nodes=(billboard, effect_node("Velocity", velocity={
                     "id": "ThreeDSphereValueSubParser",
                     "data": {"innerRadius": 60, "outerRadius": 160}}))),
    end=1.0))
(fx / "sparkle.awp").write_text(effect_document(
    effect_layer("stars", texture="spark.png", count=30, shape=plane(18), time=loop(0.5, 1.4),
                 nodes=(billboard,
                        effect_node("Position", position={
                            "id": "ThreeDSphereValueSubParser",
                            "data": {"innerRadius": 10, "outerRadius": 90}}),
                        effect_node("Scale", scale={"data": {"x": one(0.1), "y": one(1.3)}}),
                        effect_node("Color", startColor=color(), endColor=color(a=0.0)))),
    end=1.4))
print(f"{sum(1 for p in ROOT.rglob('*') if p.is_file())} files written under {ROOT}")
