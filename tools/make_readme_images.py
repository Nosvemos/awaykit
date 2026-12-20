"""Build the demo model and render the images shown in the README.

Everything is generated here: a small procedural rocket written as an AWD2
file, with diffuse and glow textures painted in code, so the pictures contain
no third-party assets. Run from the repository root (needs Blender):

    python tools/make_readme_images.py

It writes ``docs/images/demo/`` (the AWD and its textures, also handy for
trying the tool) and ``docs/images/hero.png``.
"""
from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from tests.builders import AwdBuilder, matrix  # noqa: E402

from awd2gltf.convert import convert  # noqa: E402
from awd2gltf.render import RenderOptions, render  # noqa: E402

DEMO = ROOT / "docs" / "images" / "demo"
HERO = ROOT / "docs" / "images" / "hero.png"

#: rocket body profile, bottom to top: (radius, height)
PROFILE = [(0.0, 0.0), (0.42, 0.05), (0.5, 0.35), (0.55, 1.2), (0.52, 2.0),
           (0.42, 2.6), (0.25, 3.05), (0.0, 3.3)]
SIDES = 24


def lathe() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Positions, UVs, normals and triangles of the rotated profile."""
    prof = np.array(PROFILE)
    tangents = np.gradient(prof, axis=0)
    normals2d = np.stack([tangents[:, 1], -tangents[:, 0]], axis=1)
    normals2d /= np.linalg.norm(normals2d, axis=1, keepdims=True)
    height = prof[:, 1].max()
    positions, uvs, normals = [], [], []
    for i in range(SIDES + 1):              # last column repeats the first (UV seam)
        angle = 2 * math.pi * i / SIDES
        c, s = math.cos(angle), math.sin(angle)
        for (r, y), (nr, ny) in zip(prof, normals2d):
            positions.append((r * c, y, r * s))
            normals.append((nr * c, ny, nr * s))
            uvs.append((i / SIDES, 1.0 - y / height))
    rows = len(prof)
    triangles = []
    for i in range(SIDES):
        for j in range(rows - 1):
            a, b = i * rows + j, (i + 1) * rows + j
            triangles += [(a, a + 1, b), (b, a + 1, b + 1)]
    return (np.array(positions), np.array(uvs), np.array(normals),
            np.array(triangles).ravel())


def fins() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Three flat fins around the bottom of the body."""
    shape = [(0.5, 0.1), (1.15, -0.25), (1.1, 0.35), (0.53, 1.1)]
    positions, uvs, triangles = [], [], []
    for k in range(3):
        angle = 2 * math.pi * k / 3 + math.pi / 2
        c, s = math.cos(angle), math.sin(angle)
        base = len(positions)
        for r, y in shape:
            positions.append((r * c, y, r * s))
            uvs.append((0.02, 0.98))         # the red corner of the texture
        triangles += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
    return np.array(positions), np.array(uvs), np.array(triangles).ravel()


def paint_textures(size: int = 512) -> tuple[Image.Image, Image.Image]:
    """Diffuse: white hull, red nose and bands, round windows. Glow: the windows."""
    diffuse = Image.new("RGB", (size, size), (232, 234, 240))
    glow = Image.new("RGB", (size, size), (0, 0, 0))
    d, g = ImageDraw.Draw(diffuse), ImageDraw.Draw(glow)
    red, steel = (214, 48, 49), (70, 78, 96)
    d.rectangle([0, 0, size, int(size * 0.16)], fill=red)               # nose
    d.rectangle([0, int(size * 0.5), size, int(size * 0.56)], fill=red)  # band
    d.rectangle([0, int(size * 0.9), size, size], fill=steel)          # engine
    d.rectangle([0, 0, 12, 12], fill=red)                              # fin colour
    for k in range(4):                                                 # windows
        cx, cy, r = (k + 0.5) * size / 4, size * 0.32, size * 0.04
        d.ellipse([cx - r - 6, cy - r - 6, cx + r + 6, cy + r + 6], fill=steel)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(120, 200, 255))
        g.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(90, 180, 255))
    return diffuse, glow


def build_demo() -> Path:
    DEMO.mkdir(parents=True, exist_ok=True)
    builder = AwdBuilder()
    builder.metadata("awd2gltf demo", "tools/make_readme_images.py")
    pos, uv, nrm, tri = lathe()
    body = builder.geometry("body", pos.ravel(), tri, uv.ravel(), nrm.ravel())
    fpos, fuv, ftri = fins()
    fin_geo = builder.geometry("fins", fpos.ravel(), ftri, fuv.ravel())
    hull = builder.material("hull", color=0xFFFFFF)
    fin_mat = builder.material("fin", color=0xFFFFFF, props={7: bytes([1])})
    root = builder.container("rocket", transform=matrix((0, -1.6, 0)))
    builder.mesh("body", body, [hull], parent=root)
    builder.mesh("fins", fin_geo, [fin_mat], parent=root)
    builder.container("engine_flame", parent=root, transform=matrix((0, -0.1, 0)))
    path = DEMO / "rocket.awd"
    path.write_bytes(builder.build())
    diffuse, glow = paint_textures()
    diffuse.save(DEMO / "rocket_diffuse.png")
    glow.save(DEMO / "rocket_glow.png")
    return path


def _font(size: int):
    for name in ("segoeuisb.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def hero(model: Path) -> None:
    """Three panels: Away3D look, glTF in a PBR renderer, a sprite sheet."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        convert(model, tmp / "rocket.glb")
        common = {"resolution": 640, "start_angle": 35.0, "crop": False, "margin": 1.45,
                  "camera_elevation": 20.0}
        old = render(model, tmp / "old", RenderOptions.preset("away3d", frames=1, **common))
        new = render(tmp / "rocket.glb", tmp / "new",
                     RenderOptions.preset("studio", frames=1, samples=96, **common))
        sheet = render(model, tmp / "sheet", RenderOptions.preset(
            "studio", frames=8, resolution=200, crop=True, padding=6, sheet_columns=4,
            camera_elevation=20.0, samples=32))
        panels = [("AWD in Away3D", Image.open(old.frames[0])),
                  ("glTF 2.0 (PBR)", Image.open(new.frames[0])),
                  ("Sprite sheet", Image.open(sheet.sheet))]
        cell, pad, top = 640, 40, 90
        canvas = Image.new("RGBA", (pad + 3 * (cell + pad), top + cell + pad),
                           (22, 27, 34, 255))
        draw = ImageDraw.Draw(canvas)
        font = _font(34)
        for k, (label, image) in enumerate(panels):
            x = pad + k * (cell + pad)
            draw.rounded_rectangle([x, top, x + cell, top + cell], 18, fill=(34, 40, 49))
            image = image.convert("RGBA")
            image.thumbnail((cell - 40, cell - 40))
            canvas.alpha_composite(image, (x + (cell - image.width) // 2,
                                           top + (cell - image.height) // 2))
            width = draw.textlength(label, font=font)
            draw.text((x + (cell - width) / 2, 28), label, font=font, fill=(230, 237, 243))
            if k < 2:
                ax, ay = x + cell + pad / 2, top + cell / 2
                draw.polygon([(ax - 10, ay - 14), (ax + 12, ay), (ax - 10, ay + 14)],
                             fill=(139, 148, 158))
        canvas.convert("RGB").save(HERO, optimize=True)


if __name__ == "__main__":
    demo = build_demo()
    hero(demo)
    print(f"wrote {demo} and {HERO}")
