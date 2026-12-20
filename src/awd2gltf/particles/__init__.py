"""Away3D particle effects (``.awp``) rendered to sprite frames, no Blender needed.

An effect can be a loose ``.awp`` file or a ``.zip`` that holds one together
with its textures. Layer textures are looked up by file name (any of ATF, PNG
or JPEG, whatever the URL's extension) inside the archive, next to the effect
and in any extra texture folders.
"""
from __future__ import annotations

import os
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from .. import textures as tex
from ..errors import AtfError, AwpError
from ..render import RenderResult, crop_box, write_sheet
from . import awp
from .simulate import render_frames

__all__ = ["Effect", "EffectSource", "list_effects", "open_effect", "own_speed", "render"]

Effect = awp.Effect


@dataclass
class EffectSource:
    """A loaded effect and where its textures can come from."""

    effect: awp.Effect
    path: Path
    archive: Path | None = None
    texture_dirs: list[Path] = field(default_factory=list)
    member: str | None = None      # the effect's name inside the archive

    def find_texture(self, url: str) -> Image.Image | None:
        stem = os.path.splitext(url.replace("\\", "/").rsplit("/", 1)[-1])[0].lower()
        if not stem:
            return None
        if self.archive is not None:
            with zipfile.ZipFile(self.archive) as zf:
                for member in zf.namelist():
                    base, ext = os.path.splitext(member.replace("\\", "/").rsplit("/", 1)[-1])
                    if base.lower() == stem and ext.lower() in tex.IMAGE_EXTENSIONS:
                        try:
                            return tex.load(tex.TextureSource(data=zf.read(member), label=member))
                        except AtfError:
                            continue
        path = tex.resolve_url(url, self.texture_dirs)
        if path is not None:
            try:
                return tex.load(tex.TextureSource(path=path))
            except AtfError:
                return None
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

    In an archive with several effects, ``member`` picks one (by its name,
    with or without the folder and the ``.awp`` extension); otherwise the one
    named like the archive is used.
    """
    path = Path(path)
    dirs = [path.parent, *(Path(d) for d in texture_dirs or ())]
    if path.suffix.lower() != ".zip":
        return EffectSource(effect=awp.load(path), path=path, texture_dirs=dirs)
    members = list_effects(path)
    if not members:
        raise AwpError(f"{path}: the archive holds no .awp file")

    def base(m: str) -> str:
        return os.path.splitext(m.replace("\\", "/").rsplit("/", 1)[-1])[0].casefold()

    wanted = base(member) if member else path.stem.casefold()
    exact = [m for m in members if base(m) == wanted or m == member]
    if exact:
        chosen = exact[0]
    elif member:
        raise AwpError(f"{path}: no effect named '{member}' (has {', '.join(members)})")
    elif len(members) == 1:
        chosen = members[0]
    else:
        raise AwpError(f"{path}: holds {len(members)} effects; pick one with --effect "
                       f"({', '.join(members)})")
    with zipfile.ZipFile(path) as zf:
        effect = awp.loads(zf.read(chosen), base(chosen) if member else path.stem)
    return EffectSource(effect=effect, path=path, archive=path, texture_dirs=dirs, member=chosen)


def render(path: str | os.PathLike, out_dir: str | os.PathLike, *, frames: int = 30,
           resolution: int = 256, margin: float = 1.2, effect: str | None = None,
           texture_dirs: list[Path] | None = None, name: str | None = None,
           crop: bool = False, padding: int = 4, sheet_columns: int | None = None,
           animated: str | None = None, fps: float | None = None, loop: bool = True,
           matte: str | None = None,
           cancel: threading.Event | None = None, progress=None) -> RenderResult:
    """Render an effect to ``<name>_0001.png ...`` in ``out_dir``.

    ``animated`` (``gif``, ``apng`` or ``webp``) also writes the frames as
    one animated picture, ``<name>_anim``. It plays at the speed of the
    effect unless ``fps`` says otherwise, starts again at its end unless
    ``loop`` is off, and has the colour ``matte`` (``#rrggbb``) behind it,
    or nothing.

    ``progress(done, frames)`` is called as the frames are drawn.
    """
    from .. import animated as movie
    from ..render import clean_frames, frame_name

    if animated is not None:
        movie.check(animated)
    movie.check("gif", fps, matte)
    source = open_effect(path, effect, texture_dirs)
    name = name or source.effect.name

    def check() -> None:
        if cancel is not None and cancel.is_set():
            from ..blender import Cancelled
            raise Cancelled("cancelled")

    images, missing = render_frames(source.effect, source.find_texture, frames, resolution,
                                    margin, cancel_check=check, progress=progress)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    clean_frames(out, name)
    paths = []
    for index, image in enumerate(images, start=1):
        target = out / frame_name(name, index)
        image.save(target)
        paths.append(target)
    size = (resolution, resolution)
    if crop:
        box = crop_box(paths, {}, padding)
        if box is not None:
            for target in paths:
                with Image.open(target) as image:
                    cropped = image.crop(box)
                cropped.save(target)
            size = (box[2] - box[0], box[3] - box[1])
    result = RenderResult(frames=paths, size=size,
                          warnings=[f"texture not found: {url}" for url in missing],
                          fps=fps or own_speed(source.effect.duration, len(paths)))
    if sheet_columns and paths:
        result.sheet = write_sheet(paths, out / f"{name}_sheet.png", sheet_columns)
    if animated and paths:
        result.animated = movie.write(
            paths, out / movie.file_name(name, animated), animated,
            fps=result.fps, loop=loop, matte=matte)
    return result


def own_speed(duration: float, frames: int) -> float:
    """The frames a second at which ``frames`` frames last as long as the effect does."""
    from ..animated import FASTEST, SLOWEST

    if duration <= 0:
        return 12.0
    return min(max(frames / duration, SLOWEST), FASTEST)
