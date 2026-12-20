"""Turntable sprite rendering with Blender.

``render()`` converts the model to a temporary GLB, has Blender render it
from a fixed camera while the model spins, then crops every frame to one
shared box (so the sprites stay aligned) and writes the marker positions::

    out/ship_0001.png ... ship_0036.png   transparent RGBA frames
    out/ship_points.json                  marker pixel positions per frame
    out/ship_sheet.png + ship_sheet.json  optional sprite sheet
    out/ship_anim.gif (or .png, .webp)    optional animated picture of the frames
    out/ship.blend                        optional Blender scene (frame 1)
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from PIL import Image

from . import animated, awd, blender
from .build import ConvertOptions, Model, build_model
from .errors import BlenderError, OptionError
from .gltf import write_glb

SHADINGS = ("studio", "unlit", "away3d")
ENGINES = ("eevee", "cycles", "workbench")
ORIGINS = ("top-left", "bottom-left")

#: named starting points for :class:`RenderOptions`; explicit options win
PRESETS: dict[str, dict] = {
    "studio": {},
    "unlit": {"shading": "unlit", "view_transform": "Standard"},
    # Away3D's default material equations under one coloured directional
    # light and a tinted ambient term, seen from a high three-quarter view
    # through a narrow 30-degree lens: the classic look of Away3D games.
    "away3d": {
        "shading": "away3d", "view_transform": "Raw",
        "camera_elevation": 45.0, "camera_azimuth": -65.0, "fov": 30.0,
        "light_elevation": 54.0, "light_azimuth": -17.0,
        "light_color": "#a3ffff", "light_strength": 0.8,
        "ambient_color": "#ff855c", "ambient_strength": 0.5,
        "specular_strength": 1.1,
    },
}

_HEX = re.compile(r"^#?[0-9a-fA-F]{6}$")


@dataclass
class RenderOptions:
    shading: str = "studio"
    frames: int = 36
    degrees: float = 360.0            # turntable sweep across all frames
    start_angle: float = 0.0          # model rotation in the first frame
    resolution: int = 512
    engine: str = "eevee"
    samples: int = 64
    # camera
    camera_elevation: float = 30.0    # degrees above the horizon
    camera_azimuth: float = -90.0     # degrees around the up axis (-90 = front)
    fov: float = 35.0
    orthographic: bool = False
    margin: float = 1.1               # framing padding (>1 zooms out)
    distance: float | None = None     # fixed camera distance (default: fit)
    # light
    light_elevation: float = 50.0
    light_azimuth: float = -30.0
    light_color: str = "#ffffff"
    light_strength: float = 3.0
    ambient_color: str = "#ffffff"    # away3d shading only
    ambient_strength: float = 0.5     # away3d shading only
    specular_strength: float = 1.0    # away3d shading only
    emission_strength: float = 1.0
    hdri: str | None = "forest.exr"   # Blender studio light name, or a file
    world_strength: float = 0.6
    world_color: str = "#ffffff"
    view_transform: str = "Standard"
    # animation and output
    animation: str | None = None      # clip to play across the frames
    crop: bool = True
    padding: int = 4
    origin: str = "top-left"          # for marker pixel coordinates
    sheet_columns: int | None = None  # also write a sprite sheet
    animated: str | None = None       # also write the frames as one gif, apng or webp
    fps: float = 12.0                 # how fast that plays, in frames a second
    loop: bool = True                 # whether it starts again at its end
    matte: str | None = None          # colour behind its frames; None leaves them clear
    blend: bool = False               # also save the .blend scene
    hide: tuple[str, ...] = ()        # hide objects whose name contains these

    @classmethod
    def preset(cls, name: str, **overrides) -> RenderOptions:
        if name not in PRESETS:
            raise OptionError(f"unknown preset '{name}' (choose from {', '.join(PRESETS)})")
        values = {**PRESETS[name], **{k: v for k, v in overrides.items() if v is not None}}
        known = {f.name for f in fields(cls)}
        unknown = set(values) - known
        if unknown:
            raise OptionError(f"unknown render option(s): {', '.join(sorted(unknown))}")
        options = cls(**values)
        options.validate()
        return options

    def validate(self) -> None:
        def need(ok: bool, message: str) -> None:
            if not ok:
                raise OptionError(message)

        need(self.shading in SHADINGS, f"shading must be one of {', '.join(SHADINGS)}")
        need(self.engine in ENGINES, f"engine must be one of {', '.join(ENGINES)}")
        need(self.origin in ORIGINS, f"origin must be one of {', '.join(ORIGINS)}")
        need(1 <= self.frames <= 10000, "frames must be between 1 and 10000")
        need(16 <= self.resolution <= 8192, "resolution must be between 16 and 8192")
        need(1 <= self.samples <= 4096, "samples must be between 1 and 4096")
        need(1 <= self.fov <= 170, "fov must be between 1 and 170 degrees")
        need(self.margin > 0, "margin must be positive")
        need(self.padding >= 0, "padding cannot be negative")
        need(self.distance is None or self.distance > 0, "distance must be positive")
        need(self.sheet_columns is None or self.sheet_columns >= 1,
             "sheet columns must be at least 1")
        if self.animated is not None:
            animated.check(self.animated)
        animated.check("gif", self.fps, self.matte)
        if not self.crop:       # cropped frames are smaller: they are checked when written
            size = (self.resolution, self.resolution)
            if self.animated is not None:
                animated.check_size(self.frames, size)
            if self.sheet_columns:
                check_sheet(self.frames, size, self.sheet_columns)
        for name in ("light_color", "ambient_color", "world_color"):
            need(bool(_HEX.match(getattr(self, name))), f"{name} must be a hex colour like #ffaa00")
        for name in ("degrees", "start_angle", "camera_elevation", "camera_azimuth",
                     "light_elevation", "light_azimuth", "light_strength", "ambient_strength",
                     "specular_strength", "emission_strength", "world_strength"):
            need(math.isfinite(getattr(self, name)), f"{name} must be a finite number")


@dataclass
class RenderResult:
    frames: list[Path]
    size: tuple[int, int]
    points: Path | None = None
    sheet: Path | None = None
    blend: Path | None = None
    warnings: list[str] = field(default_factory=list)
    animated: Path | None = None
    fps: float = 12.0                 # the speed the frames are meant to play at


def frame_name(name: str, index: int) -> str:
    return f"{name}_{index:04d}.png"


def _frame_pattern(name: str) -> re.Pattern:
    return re.compile(re.escape(name) + r"_\d{4}\.png$")


def _model_for(source: Path, convert: ConvertOptions, warnings: list[str]) -> Model | None:
    if source.suffix.lower() in (".glb", ".gltf"):
        return None
    model = build_model(awd.read(source), source, convert)
    warnings += model.warnings
    return model


def render(source: str | os.PathLike, out_dir: str | os.PathLike,
           options: RenderOptions | None = None, convert: ConvertOptions | None = None, *,
           name: str | None = None, blender_exe: str | os.PathLike | None = None,
           progress: Callable[[str], None] | None = None,
           cancel: threading.Event | None = None) -> RenderResult:
    """Render ``source`` (an AWD, or any GLB/glTF file) as turntable sprites."""
    options = options or RenderOptions()
    options.validate()
    source = Path(source)
    out_dir = Path(out_dir)
    name = name or source.stem
    warnings: list[str] = []
    if not source.is_file():
        raise OptionError(f"no such file: {source}")
    convert = convert or ConvertOptions()
    model = _model_for(source, convert, warnings)
    if model is None and options.shading == "away3d":
        raise OptionError("away3d shading needs an AWD source (it uses the original textures)")
    blender_path = blender.find_blender(blender_exe)  # fail early, before converting

    out_dir.mkdir(parents=True, exist_ok=True)
    clean_frames(out_dir, name)

    with tempfile.TemporaryDirectory(prefix="awd2gltf-") as work_name:
        work = Path(work_name)
        materials: dict[str, dict] = {}
        if model is not None:
            glb = work / f"{name}.glb"
            write_glb(model, glb, tag_materials=True)
            if options.shading == "away3d":
                materials = _export_channels(model, work)
        else:
            glb = source
        job = {
            **asdict(options),
            "hide": list(options.hide),
            "model": str(glb.resolve()),
            "name": name,
            "frames_dir": str(out_dir.resolve()),
            "pattern": "{name}_{index:04d}.png",
            "first_index": 1,
            "raw": f".{name}_raw.json",
            "materials": materials,
            "blend": str((out_dir / f"{name}.blend").resolve()) if options.blend else None,
        }
        job_path = work / "job.json"
        job_path.write_text(json.dumps(job, indent=1), encoding="utf-8")
        if progress:
            progress(f"rendering {options.frames} frame(s) with Blender")
        try:
            blender.run_script(blender.RENDER_SCRIPT, [str(job_path)], blender=blender_path,
                               progress=progress, cancel=cancel)
        except blender.Cancelled:
            clean_frames(out_dir, name)   # half a render is of no use
            raise

    raw_path = out_dir / job["raw"]
    try:
        raw = json.loads(raw_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BlenderError("Blender finished without writing its frame list") from exc
    finally:
        raw_path.unlink(missing_ok=True)

    frames = [out_dir / f for f in raw["frames"]]
    box = crop_box(frames, raw["points"], options.padding) if options.crop else None
    size = _apply_crop(frames, box, raw["resolution"])
    result = RenderResult(frames=frames, size=size, warnings=warnings, fps=options.fps)
    if raw["points"]:
        result.points = out_dir / f"{name}_points.json"
        _write_json(result.points, points_json(raw, box, size, options.origin))
    # The frames are there by now: what cannot be made of them is said, not raised.
    if options.sheet_columns and frames:
        try:
            result.sheet = write_sheet(frames, out_dir / f"{name}_sheet.png",
                                       options.sheet_columns)
        except OptionError as exc:
            result.warnings.append(f"no sprite sheet was written: {exc}")
    if options.animated and frames:
        try:
            result.animated = animated.write(
                frames, out_dir / animated.file_name(name, options.animated), options.animated,
                fps=options.fps, loop=options.loop, matte=options.matte)
        except OptionError as exc:
            result.warnings.append(f"no animated picture was written: {exc}")
    if options.blend and (out_dir / f"{name}.blend").is_file():
        result.blend = out_dir / f"{name}.blend"
    return result


def _export_channels(model: Model, work: Path) -> dict[str, dict]:
    """Write each material's source textures as PNG for the away3d shading."""
    out: dict[str, dict] = {}
    written: dict[int, str] = {}
    for index, mat in enumerate(model.materials):
        channels = {}
        for channel, image in mat.channels.items():
            if id(image) not in written:
                path = work / f"tex{len(written)}_{channel}.png"
                image.save(path)
                written[id(image)] = str(path.resolve())
            channels[channel] = written[id(image)]
        gloss = 50.0
        if mat.roughness and mat.roughness < 1.0:  # invert roughness_from_gloss
            gloss = max(1.0, 2.0 / mat.roughness ** 2 - 2.0)
        out[str(index)] = {"channels": channels,
                           "settings": {"gloss": gloss, "double_sided": mat.double_sided,
                                        "specular": mat.specular if mat.specular is not None
                                        else 1.0}}
    return out


def crop_box(frames: list[Path], points: dict[str, list], padding: int,
             threshold: int = 0) -> tuple[int, int, int, int] | None:
    """One box holding every frame's visible pixels and markers, plus padding."""
    lut = [255 if v > threshold else 0 for v in range(256)]
    box = None
    width = height = 0
    for i, path in enumerate(frames):
        with Image.open(path) as image:
            width, height = image.size
            bbox = image.convert("RGBA").getchannel("A").point(lut).getbbox()
        boxes = [bbox] if bbox else []
        for track in points.values():
            p = track[i] if i < len(track) else None
            if p:
                boxes.append((math.floor(p[0]), math.floor(p[1]),
                              math.ceil(p[0]) + 1, math.ceil(p[1]) + 1))
        for x1, y1, x2, y2 in boxes:
            box = (x1, y1, x2, y2) if box is None else (
                min(box[0], x1), min(box[1], y1), max(box[2], x2), max(box[3], y2))
    if box is None:
        return None
    return (max(0, box[0] - padding), max(0, box[1] - padding),
            min(width, box[2] + padding), min(height, box[3] + padding))


def _apply_crop(frames: list[Path], box, resolution: int) -> tuple[int, int]:
    if box is None:
        return resolution, resolution
    for path in frames:
        with Image.open(path) as image:
            cropped = image.convert("RGBA").crop(box)
        cropped.save(path)
    return box[2] - box[0], box[3] - box[1]


def points_json(raw: dict, box, size: tuple[int, int], origin: str) -> dict:
    """Marker positions in cropped-frame pixels; ``null`` when off screen."""
    x0, y0 = (box[0], box[1]) if box else (0, 0)
    tracks = {}
    for marker, values in raw["points"].items():
        track = []
        for p in values:
            if not p:
                track.append(None)
                continue
            x, y = p[0] - x0, p[1] - y0
            if origin == "bottom-left":
                y = size[1] - 1 - y
            track.append([round(x), round(y)])
        tracks[marker] = track
    return {"frames": len(raw["frames"]), "size": list(size), "origin": origin,
            "points": tracks}


def check_sheet(count: int, size: tuple[int, int], columns: int) -> None:
    """Refuse a sprite sheet of ``count`` frames of ``size`` that is too large to put together."""
    columns = max(1, min(columns, count))
    rows = math.ceil(count / columns)
    width, height = size[0] * columns, size[1] * rows
    if width * height > animated.MAX_PIXELS:
        raise OptionError(
            f"a sprite sheet of {count} frames of {size[0]} x {size[1]} pixels would be "
            f"{width} x {height} (at most {animated.MAX_PIXELS // 1_000_000} million pixels): "
            "use fewer or smaller frames")


def write_sheet(frames: list[Path], path: Path, columns: int) -> Path:
    """Pack frames into a grid image with a JSON index beside it."""
    columns = max(1, min(columns, len(frames)))
    rows = math.ceil(len(frames) / columns)
    with Image.open(frames[0]) as first:
        w, h = first.size
    check_sheet(len(frames), (w, h), columns)
    sheet = Image.new("RGBA", (w * columns, h * rows), (0, 0, 0, 0))
    cells = []
    for i, frame in enumerate(frames):
        x, y = (i % columns) * w, (i // columns) * h
        with Image.open(frame) as image:
            sheet.paste(image.convert("RGBA"), (x, y))
        cells.append({"file": frame.name, "x": x, "y": y, "w": w, "h": h})
    sheet.save(path)
    _write_json(path.with_suffix(".json"), {"image": path.name, "frame_size": [w, h],
                                           "columns": columns, "rows": rows, "frames": cells})
    return path


def _write_json(path: Path, data) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temp, path)


def clean_frames(out_dir: Path, name: str) -> None:
    """Remove the frames and sidecars a previous render of ``name`` left."""
    pattern = _frame_pattern(name)
    left = {f"{name}_points.json", f"{name}_sheet.png", f"{name}_sheet.json",
            f".{name}_raw.json", *(animated.file_name(name, fmt) for fmt in animated.FORMATS)}
    for path in out_dir.iterdir():
        if pattern.match(path.name) or path.name in left:
            path.unlink()


__all__ = ["ENGINES", "PRESETS", "SHADINGS", "RenderOptions", "RenderResult", "render",
           "check_sheet", "crop_box", "points_json", "write_sheet", "frame_name", "clean_frames"]
