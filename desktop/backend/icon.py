"""Draw the application icon: the amber cube mark on a slate tile.

    python backend/icon.py src-tauri/icons/icon.png

`npm run icons` runs this. `npx tauri icon src-tauri/icons/icon.png` then cuts
the sizes from it; the application uses the desktop ones that are committed.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024
SCALE = 4          # drawn larger and scaled down, for smooth edges
TILE = "#1b1e23"
MARK = "#f2c230"
# the mark of the page's own icon, in its 32-unit grid
OUTLINE = [(16, 5.5), (25.5, 11), (25.5, 21), (16, 26.5), (6.5, 21), (6.5, 11)]
EDGES = [[(6.5, 11), (16, 16.5), (25.5, 11)], [(16, 16.5), (16, 26.5)]]
STROKE = 2.0


def draw() -> Image.Image:
    side = SIZE * SCALE
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    pen = ImageDraw.Draw(image)
    margin = side * 0.06
    pen.rounded_rectangle((margin, margin, side - margin, side - margin), radius=side * 0.2, fill=TILE)

    unit = (side - 2 * margin) / 32
    width = round(STROKE * unit)

    def place(point: tuple[float, float]) -> tuple[float, float]:
        return margin + point[0] * unit, margin + point[1] * unit

    def stroke(points: list[tuple[float, float]]) -> None:
        placed = [place(point) for point in points]
        pen.line(placed, fill=MARK, width=width)
        for x, y in placed:   # round joins and ends
            pen.ellipse((x - width / 2, y - width / 2, x + width / 2, y + width / 2), fill=MARK)

    stroke([*OUTLINE, OUTLINE[0]])
    for edge in EDGES:
        stroke(edge)
    return image.resize((SIZE, SIZE), Image.LANCZOS)


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "icon.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    draw().save(target)
    print(target)
