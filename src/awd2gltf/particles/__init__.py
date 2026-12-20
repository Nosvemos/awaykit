"""Away3D particle effects (``.awp``) rendered to sprite frames, no Blender needed.

An effect can be a loose ``.awp`` file or a ``.zip`` that holds one together
with its textures. Layer textures are looked up by file name (any of ATF, PNG
or JPEG, whatever the URL's extension) inside the archive, next to the effect
and in any extra texture folders. The meshes some layers use for their
particles are looked up the same way, for their size.
"""
from __future__ import annotations

import io
import os
import struct
import threading
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from .. import atf
from .. import textures as tex
from ..errors import Awd2GltfError, AwpError, OptionError
from ..render import RenderResult, crop_box, write_sheet
from . import awp
from .simulate import ELEVATION, Drawing, check_options, render_frames

__all__ = ["Drawing", "Effect", "EffectSource", "list_effects", "open_effect", "own_speed",
           "render", "render_frames", "warnings_of"]

Effect = awp.Effect

#: the largest file taken out of an archive, and the largest effect file, in bytes
MAX_MEMBER_BYTES = 256 << 20
MAX_EFFECT_BYTES = 64 << 20
#: the largest picture used as a texture, in pixels (8192 x 8192)
MAX_TEXTURE_PIXELS = 1 << 26
#: the mesh files a layer's shape is looked for in, by extension
MESH_EXTENSIONS = (".awd", ".obj")
#: an effect whose length was worked out from its layers and is longer than
#: this many seconds is pointed out
LONG_EFFECT = 20.0

#: what reading a damaged archive member, picture or mesh can raise
_UNREADABLE = (Awd2GltfError, OSError, ValueError, EOFError, SyntaxError, MemoryError,
               RuntimeError, NotImplementedError, IndexError, KeyError, struct.error,
               zlib.error, zipfile.BadZipFile, Image.DecompressionBombError)


def _file_name(url: str) -> str:
    return url.replace("\\", "/").split("?")[0].rsplit("/", 1)[-1]


def _member(zf: zipfile.ZipFile, name: str, limit: int = MAX_MEMBER_BYTES) -> bytes:
    """One file of an archive; ``ValueError`` if it is larger than ``limit`` bytes."""
    size = zf.getinfo(name).file_size
    if size > limit:
        raise ValueError(f"{size} bytes is too large (at most {limit})")
    return zf.read(name)


def _picture(source: tex.TextureSource) -> Image.Image:
    """Decode a texture, refusing one too large to hold."""
    raw = source.path.read_bytes() if source.path is not None else source.data or b""
    if not atf.is_atf(raw):
        with Image.open(io.BytesIO(raw)) as image:      # reads the header only
            width, height = image.size
        if width * height > MAX_TEXTURE_PIXELS:
            raise ValueError(f"{width} x {height} pixels is too large")
    image = tex.load(tex.TextureSource(data=raw, label=str(source)))
    if image.width * image.height > MAX_TEXTURE_PIXELS:
        raise ValueError(f"{image.width} x {image.height} pixels is too large")
    return image


def _mesh_box(raw: bytes, name: str):
    """The lowest and highest corner of the points of a mesh file, or None for no points."""
    if name.lower().endswith(".obj"):
        points = []
        for line in raw.decode("utf-8", "replace").splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0] == "v":
                # Away3D reads an OBJ file with its z turned round
                points.append((float(parts[1]), float(parts[2]), -float(parts[3])))
        groups = [np.array(points, np.float64)] if points else []
    else:
        from .. import awd
        scene = awd.parse(raw, name)
        groups = [np.asarray(sub.positions, np.float64) for geometry in scene.geometries.values()
                  for sub in geometry.subs if len(sub.positions)]
    if not groups:
        return None
    points = np.concatenate(groups)
    if not np.isfinite(points).all():
        return None
    return (tuple(float(v) for v in points.min(axis=0)),
            tuple(float(v) for v in points.max(axis=0)))


@dataclass
class EffectSource:
    """A loaded effect and where its textures and meshes can come from."""

    effect: awp.Effect
    path: Path
    archive: Path | None = None
    texture_dirs: list[Path] = field(default_factory=list)
    member: str | None = None      # the effect's name inside the archive
    #: textures that were found but could not be read: URL -> why
    unreadable: dict[str, str] = field(default_factory=dict)

    def _in_archive(self, stem: str, extensions) -> list[str]:
        if self.archive is None:
            return []
        try:
            with zipfile.ZipFile(self.archive) as zf:
                names = zf.namelist()
        except (OSError, zipfile.BadZipFile):
            return []
        found = []
        for name in names:
            base, ext = os.path.splitext(_file_name(name))
            if base.lower() == stem and ext.lower() in extensions:
                found.append(name)
        return found

    def find_texture(self, url: str) -> Image.Image | None:
        """The picture a layer's texture URL names, or None.

        A picture that is there but cannot be read (damaged, or too large)
        also gives None, and ``unreadable`` then says why.
        """
        stem = os.path.splitext(_file_name(url))[0].lower()
        if not stem:
            return None
        for member in self._in_archive(stem, tex.IMAGE_EXTENSIONS):
            try:
                with zipfile.ZipFile(self.archive) as zf:
                    data = _member(zf, member)
                return _picture(tex.TextureSource(data=data, label=member))
            except _UNREADABLE as exc:
                self.unreadable[url] = f"{member}: {exc}"
        path = tex.resolve_url(url, self.texture_dirs)
        if path is not None:
            try:
                image = _picture(tex.TextureSource(path=path))
            except _UNREADABLE as exc:
                self.unreadable[url] = str(exc) if str(path) in str(exc) else f"{path}: {exc}"
                return None
            self.unreadable.pop(url, None)
            return image
        return None

    def find_shape(self, url: str) -> tuple[tuple, tuple] | None:
        """The lowest and highest corner of the mesh a layer's shape names, or None.

        The mesh is looked for by its name, as an AWD or OBJ file, in the
        archive, next to the effect and in the texture folders.
        """
        stem = os.path.splitext(_file_name(url))[0].lower()
        if not stem:
            return None
        for member in self._in_archive(stem, MESH_EXTENSIONS):
            try:
                with zipfile.ZipFile(self.archive) as zf:
                    box = _mesh_box(_member(zf, member), member)
            except _UNREADABLE:
                continue
            if box is not None:
                return box
        for directory in self.texture_dirs:
            try:
                names = sorted(os.listdir(directory))
            except OSError:
                continue
            for extension in MESH_EXTENSIONS:
                for name in names:
                    base, ext = os.path.splitext(name)
                    if base.lower() != stem or ext.lower() != extension:
                        continue
                    try:
                        box = _mesh_box((Path(directory) / name).read_bytes(), name)
                    except _UNREADABLE:
                        continue
                    if box is not None:
                        return box
        return None


def list_effects(path: str | os.PathLike) -> list[str]:
    """Names of the ``.awp`` files inside an archive."""
    try:
        with zipfile.ZipFile(path) as zf:
            return [m for m in zf.namelist() if m.lower().endswith(".awp")]
    except (OSError, zipfile.BadZipFile) as exc:
        raise AwpError(f"{path}: not a readable zip archive ({exc})") from exc


def open_effect(path: str | os.PathLike, member: str | None = None,
                texture_dirs: list[Path] | None = None) -> EffectSource:
    """Load an ``.awp`` file, or one from a ``.zip`` archive.

    In an archive with several effects, ``member`` picks one: by its whole
    name in the archive, or else by its name without the folder and the
    ``.awp`` extension. Without ``member`` the effect named like the archive
    is used, or the only one there is; an archive with several effects and
    none named like it is refused.
    """
    path = Path(path)
    dirs = [path.parent, *(Path(d) for d in texture_dirs or ())]
    if path.suffix.lower() != ".zip":
        source = EffectSource(effect=awp.load(path), path=path, texture_dirs=dirs)
        source.effect.find_shape = source.find_shape
        return source
    members = list_effects(path)
    if not members:
        raise AwpError(f"{path}: the archive holds no .awp file")

    def whole(m: str) -> str:
        return m.replace("\\", "/").lstrip("/")

    def base(m: str) -> str:
        return os.path.splitext(m.replace("\\", "/").rsplit("/", 1)[-1])[0].casefold()

    if member:
        # the member's whole name first: two folders may hold an effect of one name
        named = [m for m in members if whole(m) == whole(member)] or \
            [m for m in members if base(m) == base(member)]
        if not named:
            raise AwpError(f"{path}: no effect named '{member}' (has {', '.join(members)})")
        if len(named) > 1:
            raise AwpError(f"{path}: {len(named)} effects are named '{member}'; give the "
                           f"folder too ({', '.join(named)})")
        chosen = named[0]
    else:
        like_archive = [m for m in members if base(m) == path.stem.casefold()]
        if like_archive:
            chosen = like_archive[0]
        elif len(members) == 1:
            chosen = members[0]
        else:
            raise AwpError(f"{path}: holds {len(members)} effects; pick one with --effect "
                           f"({', '.join(members)})")
    try:
        with zipfile.ZipFile(path) as zf:
            raw = _member(zf, chosen, MAX_EFFECT_BYTES)
    except _UNREADABLE as exc:
        raise AwpError(f"{path}: cannot read {chosen} ({exc})") from exc
    effect = awp.loads(raw, base(chosen) if member else path.stem)
    source = EffectSource(effect=effect, path=path, archive=path, texture_dirs=dirs,
                          member=chosen)
    effect.find_shape = source.find_shape
    return source


def warnings_of(source: EffectSource, drawing: Drawing,
                duration: float | None = None) -> list[str]:
    """What a drawing of ``source`` shows differently from what the effect asks for.

    Complete once every frame of ``drawing`` has been drawn. ``duration`` is
    the length that was asked for, None for the effect's own.
    """
    warnings = []
    for url in drawing.missing:
        why = source.unreadable.get(url)
        warnings.append(f"texture cannot be read: {url} ({why})" if why
                        else f"texture not found: {url}")
    warnings.extend(drawing.warnings)
    if duration is None and source.effect.duration_from == "layers" \
            and source.effect.duration > LONG_EFFECT:
        warnings.append(f"the effect names no end; its layers make it "
                        f"{source.effect.duration:g} seconds long (set a duration to draw "
                        "less of it)")
    return warnings


def render(path: str | os.PathLike, out_dir: str | os.PathLike, *, frames: int = 30,
           resolution: int = 256, margin: float = 1.2, effect: str | None = None,
           texture_dirs: list[Path] | None = None, name: str | None = None,
           crop: bool = False, padding: int = 4, sheet_columns: int | None = None,
           animated: str | None = None, fps: float | None = None, loop: bool = True,
           matte: str | None = None, duration: float | None = None,
           elevation: float = ELEVATION,
           cancel: threading.Event | None = None, progress=None) -> RenderResult:
    """Render an effect to ``<name>_0001.png ...`` in ``out_dir``.

    The frames are spread evenly over the effect's length, or over the first
    ``duration`` seconds of it. ``elevation`` is how many degrees the camera
    stands above the front view (90 looks straight down on the effect).

    ``animated`` (``gif``, ``apng`` or ``webp``) also writes the frames as
    one animated picture, ``<name>_anim``. It plays at the speed of the
    effect unless ``fps`` says otherwise, starts again at its end unless
    ``loop`` is off, and has the colour ``matte`` (``#rrggbb``) behind it,
    or nothing.

    Each frame is written as soon as it is drawn, so the frames are never
    all held at once. ``progress(done, frames)`` is called as they are
    drawn. An option that cannot be used is refused before anything is
    written; the result's ``warnings`` say what was drawn differently from
    what the effect asks for.
    """
    from .. import animated as movie
    from ..render import check_sheet, clean_frames, frame_name

    check_options(frames, resolution, margin, duration, elevation)
    if isinstance(padding, bool) or not isinstance(padding, int):
        raise OptionError("padding must be a whole number of pixels")
    if padding < 0:
        raise OptionError("padding cannot be negative")
    if sheet_columns is not None and (isinstance(sheet_columns, bool)
                                      or not isinstance(sheet_columns, int)
                                      or sheet_columns < 1):
        raise OptionError("sheet columns must be at least 1")
    if animated is not None:
        movie.check(animated)
    movie.check("gif", fps, matte)
    if not crop:       # cropped frames are smaller: those are checked once their size is known
        if animated is not None:
            movie.check_size(frames, (resolution, resolution))
        if sheet_columns:
            check_sheet(frames, (resolution, resolution), sheet_columns)
    source = open_effect(path, effect, texture_dirs)
    name = name or source.effect.name

    def check() -> None:
        if cancel is not None and cancel.is_set():
            from ..blender import Cancelled
            raise Cancelled("cancelled")

    drawing = Drawing(source.effect, source.find_texture, frames, resolution, margin,
                      duration=duration, elevation=elevation, cancel_check=check,
                      progress=progress)
    drawing.prepare()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    clean_frames(out, name)
    paths = []
    try:
        for index, image in enumerate(drawing, start=1):
            target = out / frame_name(name, index)
            image.save(target)
            paths.append(target)
    except BaseException:
        clean_frames(out, name)       # half an effect is of no use
        raise
    size = (resolution, resolution)
    if crop:
        box = crop_box(paths, {}, padding)
        if box is not None:
            for target in paths:
                with Image.open(target) as image:
                    cropped = image.crop(box)
                cropped.save(target)
            size = (box[2] - box[0], box[3] - box[1])

    result = RenderResult(frames=paths, size=size, warnings=warnings_of(source, drawing, duration),
                          fps=fps or own_speed(drawing.duration, len(paths)))
    if sheet_columns and paths:
        try:
            result.sheet = write_sheet(paths, out / f"{name}_sheet.png", sheet_columns)
        except OptionError as exc:
            result.warnings.append(f"no sprite sheet was written: {exc}")
    if animated and paths:
        try:
            result.animated = movie.write(
                paths, out / movie.file_name(name, animated), animated,
                fps=result.fps, loop=loop, matte=matte)
        except OptionError as exc:
            result.warnings.append(f"no animated picture was written: {exc}")
    return result


def own_speed(duration: float, frames: int) -> float:
    """The frames a second at which ``frames`` frames last as long as the effect does."""
    from ..animated import FASTEST, SLOWEST

    if duration <= 0:
        return 12.0
    return min(max(frames / duration, SLOWEST), FASTEST)
