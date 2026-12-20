"""Sprite frames written as one animated picture: GIF, APNG and WebP."""
import pytest
from PIL import Image, ImageDraw, ImageSequence

from awd2gltf import animated
from awd2gltf.errors import OptionError


def _frames(folder, count=4, size=(24, 16)):
    """A dot that moves right over a half-clear bar, as numbered PNG files."""
    paths = []
    for index in range(count):
        image = Image.new("RGBA", size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rectangle((index * 4, 2, index * 4 + 5, 7), fill=(255, 60 * index, 0, 255))
        draw.rectangle((0, 12, size[0] - 1, 15), fill=(0, 0, 255, 100))
        path = folder / f"dot_{index + 1:04d}.png"
        image.save(path)
        paths.append(path)
    return paths


def _read(path):
    """Every frame of an animated picture as (RGBA image, milliseconds shown)."""
    with Image.open(path) as image:
        return [(frame.convert("RGBA"), frame.info.get("duration"))
                for frame in ImageSequence.Iterator(image)], dict(image.info), image.format


@pytest.mark.parametrize(("fmt", "kind", "name"), [
    ("gif", "GIF", "dot_anim.gif"), ("apng", "PNG", "dot_anim.png"),
    ("webp", "WEBP", "dot_anim.webp"),
])
def test_every_frame_is_written_in_each_format(tmp_path, fmt, kind, name):
    frames = _frames(tmp_path)
    assert animated.file_name("dot", fmt) == name
    path = animated.write(frames, tmp_path / name, fmt, fps=10, quality=100)
    shown, info, written = _read(path)
    assert path == tmp_path / name and written == kind and len(shown) == 4
    assert info["loop"] == 0
    assert [time for _, time in shown] == [100, 100, 100, 100]
    for index, (frame, _) in enumerate(shown):
        assert frame.size == (24, 16)
        assert frame.getpixel((index * 4 + 2, 4)) == (255, 60 * index, 0, 255)
        assert frame.getpixel((23, 0))[3] == 0                # nothing left of the frame before
    assert not list(tmp_path.glob(".*"))                       # no half-written file is left


def test_the_format_comes_from_the_suffix_when_it_is_not_named(tmp_path):
    frames = _frames(tmp_path, 2)
    for name, kind in (("a.gif", "GIF"), ("a.png", "PNG"), ("a.apng", "PNG"), ("a.WEBP", "WEBP")):
        assert _read(animated.write(frames, tmp_path / name))[2] == kind
    with pytest.raises(OptionError, match="unknown animated format"):
        animated.write(frames, tmp_path / "a.mp4")


def test_a_gif_pixel_is_clear_or_solid_and_a_matte_fills_it(tmp_path):
    frames = _frames(tmp_path, 2)
    clear, _, _ = _read(animated.write(frames, tmp_path / "clear.gif"))
    assert clear[0][0].getpixel((2, 13))[3] == 0                # 100 of 255: less than half solid
    assert clear[0][0].getpixel((2, 4)) == (255, 0, 0, 255)
    for name in ("matte.gif", "matte.png", "matte.webp"):
        shown, _, _ = _read(animated.write(frames, tmp_path / name, matte="#204060", quality=100))
        assert shown[0][0].getpixel((23, 0)) == (32, 64, 96, 255), name
        red, green, blue, alpha = shown[0][0].getpixel((2, 13))    # the bar, over the matte
        assert alpha == 255 and blue > 96 > green > red, name


def test_playing_once(tmp_path):
    frames = _frames(tmp_path, 2)
    assert "loop" not in _read(animated.write(frames, tmp_path / "once.gif", loop=False))[1]
    assert _read(animated.write(frames, tmp_path / "once.png", loop=False))[1]["loop"] == 1
    assert _read(animated.write(frames, tmp_path / "once.webp", loop=False))[1]["loop"] == 1


def test_frame_times_keep_the_length_of_the_run():
    assert animated.durations(5, 12) == [83, 84, 83, 83, 84]
    assert sum(animated.durations(12, 12)) == 1000
    # A GIF counts in hundredths of a second, and nothing quicker than 20 ms plays as written.
    assert animated.durations(6, 30, unit=10) == [30, 40, 30, 30, 40, 30]
    assert animated.durations(3, 100, unit=10) == [20, 20, 20]
    assert animated.durations(2, 0.1) == [10000, 10000]


def test_one_frame_is_a_still_picture(tmp_path):
    frames = _frames(tmp_path, 1)
    for name in ("one.gif", "one.png", "one.webp"):
        shown, _, _ = _read(animated.write(frames, tmp_path / name))
        assert len(shown) == 1


@pytest.mark.parametrize("options", [
    {"fmt": "mp4"}, {"fps": 0}, {"fps": 500}, {"fps": float("nan")}, {"fps": "fast"},
    {"fps": True}, {"matte": "black"}, {"matte": 0}, {"quality": 0},
])
def test_what_cannot_be_written_is_refused(tmp_path, options):
    frames = _frames(tmp_path, 2)
    with pytest.raises(OptionError):
        animated.write(frames, tmp_path / "x.gif", **{"fmt": "gif", **options})
    assert not (tmp_path / "x.gif").exists()


def test_no_frames_is_an_error(tmp_path):
    with pytest.raises(OptionError, match="no frames"):
        animated.write([], tmp_path / "x.gif")


def test_more_frames_than_can_be_held_at_once_are_refused(tmp_path, monkeypatch):
    # an animated picture is put together in memory: that has a limit, said in pixels
    assert animated.MAX_PIXELS >= 100 * 1024 * 1024
    animated.check_size(1000, (256, 256))
    with pytest.raises(OptionError, match="5000 frames of 4096 x 4096 pixels are too many"):
        animated.check_size(5000, (4096, 4096))
    frames = _frames(tmp_path, 4)                         # 24 x 16 pixels each
    monkeypatch.setattr(animated, "MAX_PIXELS", 4 * 24 * 16 - 1)
    with pytest.raises(OptionError, match="4 frames of 24 x 16 pixels"):
        animated.write(frames, tmp_path / "x.gif")
    assert not (tmp_path / "x.gif").exists()
    monkeypatch.setattr(animated, "MAX_PIXELS", 4 * 24 * 16)
    assert animated.write(frames, tmp_path / "x.gif").is_file()
