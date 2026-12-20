"""Textures in other formats: DDS, WebP, JPEG and TGA files, and WebP and JPEG in models."""
import io
import json
import struct

import numpy as np
import pytest
from PIL import Image

from awd2gltf import atf, pictures
from awd2gltf.atf import dds
from awd2gltf.build import ConvertOptions
from awd2gltf.cli import main
from awd2gltf.convert import convert
from awd2gltf.errors import AtfError, OptionError
from awd2gltf.gltf import read_glb_json
from tests import builders as synth
from tests.builders import QUAD_INDICES, QUAD_POSITIONS, QUAD_UVS, AwdBuilder

RED, BLUE, WHITE, BLACK = 0xF800, 0x001F, 0xFFFF, 0x0000


def read_dds(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))


def header(data: bytes) -> dict:
    """The fields of a DDS header that say what the file holds."""
    assert data[:4] == b"DDS " and struct.unpack_from("<I", data, 4)[0] == 124
    flags, height, width, size, _depth, levels = struct.unpack_from("<6I", data, 8)
    pf_size, pf_flags, fourcc, bits = struct.unpack_from("<II4sI", data, 76)
    caps, caps2 = struct.unpack_from("<2I", data, 108)
    assert pf_size == 32
    return {"flags": flags, "size": (width, height), "linear": size, "levels": levels,
            "fourcc": fourcc, "bits": bits, "pf_flags": pf_flags, "caps": caps, "caps2": caps2}


# --- DDS --------------------------------------------------------------------

def test_plain_dxt_blocks_go_into_the_file_as_they_are():
    red, blue = synth.dxt1_block(RED, BLACK, [0] * 16), synth.dxt1_block(BLUE, BLACK, [0] * 16)
    raw = synth.atf_blocks_file(3, 8, 8, [[red * 4, b"", b""], [blue, b"", b""]])
    data, what = dds.to_dds(raw)
    assert what == {"width": 8, "height": 8, "levels": 2, "encoding": "DXT1"}
    head = header(data)
    assert (head["size"], head["levels"], head["fourcc"], head["linear"]) == ((8, 8), 2, b"DXT1", 32)
    assert head["flags"] & 0x20000 and head["caps"] & 0x400000 and head["caps2"] == 0
    assert data[128:] == red * 4 + blue
    assert np.array_equal(read_dds(data), atf.decode(raw))


def test_one_level_of_a_file():
    red, blue = synth.dxt1_block(RED, BLACK, [0] * 16), synth.dxt1_block(BLUE, BLACK, [0] * 16)
    raw = synth.atf_blocks_file(3, 8, 8, [[red * 4, b"", b""], [blue, b"", b""]])
    data, what = dds.to_dds(raw, mip=1)
    assert what == {"width": 4, "height": 4, "levels": 1, "encoding": "DXT1"}
    head = header(data)
    assert head["levels"] == 1 and not head["flags"] & 0x20000 and data[128:] == blue
    with pytest.raises(AtfError, match="no mip level 4"):
        dds.to_dds(raw, mip=4)


def test_levels_that_are_missing():
    red, blue = synth.dxt1_block(RED, BLACK, [0] * 16), synth.dxt1_block(BLUE, BLACK, [0] * 16)
    empty = [b"", b"", b""]
    # the first level is left out, as in a file meant for streaming
    late = synth.atf_blocks_file(3, 8, 8, [empty, [blue, b"", b""], [red, b"", b""]])
    data, what = dds.to_dds(late)
    assert (what["width"], what["levels"]) == (4, 2) and data[128:] == blue + red
    # the chain ends at the first level without data
    gap = synth.atf_blocks_file(3, 16, 16, [[red * 16, b"", b""], empty, [red, b"", b""]])
    assert dds.to_dds(gap)[1]["levels"] == 1
    with pytest.raises(AtfError, match="mip level 1 holds no image data"):
        dds.to_dds(gap, mip=1)
    with pytest.raises(AtfError, match="no image data"):
        dds.to_dds(synth.atf_blocks_file(3, 8, 8, [empty]))
    with pytest.raises(AtfError, match="unsupported ATF format 9"):
        dds.to_dds(synth.atf_blocks_file(9, 8, 8, [empty]))


def test_plain_dxt5_blocks():
    block = synth.dxt5_block(255, 0, [0, 1] * 8, RED, BLUE, [0, 1, 2, 3] * 4)
    raw = synth.atf_blocks_file(5, 4, 4, [[block, b"", b""]])
    data, what = dds.to_dds(raw)
    assert what["encoding"] == "DXT5" and header(data)["fourcc"] == b"DXT5"
    assert data[128:] == block
    assert np.abs(read_dds(data).astype(int) - atf.decode(raw)).max() <= 1


def test_packed_dxt1_blocks_are_put_back_together():
    """Colours from the picture, choices from the stream, both as the file has
    them: a block whose first colour is not the larger one has three colours,
    here and on a graphics card, so nothing is turned round."""
    ends = np.array([[[0, 0, 0], [31, 0, 0], [9, 9, 9]],          # first colours of three blocks
                     [[31, 63, 31], [0, 0, 31], [9, 9, 9]]])      # their second colours
    rows = bytes([0b00000000, 0b01010101, 0b10101010, 0b11111111])
    raw = synth.atf_blocks_file(2, 16, 4, [[synth.lzma_raw_block(rows * 4),
                                           synth.jxr_packed(np.pad(ends, ((0, 0), (0, 1), (0, 0))),
                                                            565)] + [b""] * 6])
    data, what = dds.to_dds(raw)
    assert what == {"width": 16, "height": 4, "levels": 1, "encoding": "DXT1"}
    blocks = np.frombuffer(data[128:], np.uint8).reshape(4, 8)
    first, second = blocks[:, :2].copy().view("<u2")[:, 0], blocks[:, 2:4].copy().view("<u2")[:, 0]
    assert first[0] == BLACK and second[0] == WHITE                # the smaller one first: kept
    assert first[1] == RED and second[1] == BLUE
    assert first[2] == second[2] == 9 << 11 | 9 << 5 | 9
    assert all(block[4:].tobytes() == rows for block in blocks)
    ours = atf.decode(raw)
    theirs = read_dds(data).astype(int)
    assert np.abs(theirs[..., :3] - ours[..., :3]).max() <= 1
    # the fourth colour of a three-colour block is black; a DDS reader also
    # shows it transparent, which a texture without alpha is not
    assert (ours[..., 3] == 255).all()
    assert (theirs[:3, :, 3] == 255).all() and (theirs[3, 4:8, 3] == 255).all()
    assert not theirs[3, :4, 3].any() and not theirs[3, 8:, 3].any()
    assert ours[:, 0].tolist() == [[0, 0, 0, 255], [255, 255, 255, 255],
                                   [127, 127, 127, 255], [0, 0, 0, 255]]
    assert ours[:, 4].tolist() == [[255, 0, 0, 255], [0, 0, 255, 255],
                                   [170, 0, 85, 255], [85, 0, 170, 255]]


def test_packed_dxt5_blocks_are_put_back_together():
    imagecodecs = pytest.importorskip("imagecodecs")
    rng = np.random.default_rng(3)
    ends = rng.integers(0, 32, (4, 2, 3)) * (1, 2, 1)             # 2 x 2 blocks, 5-6-5 values
    alpha = np.array([[250, 10], [30, 200], [20, 240], [220, 40]], np.uint8)
    colour_choices = rng.integers(0, 256, 16, dtype=np.uint8).tobytes()
    alpha_choices = rng.integers(0, 256, 24, dtype=np.uint8).tobytes()
    raw = synth.atf_blocks_file(4, 8, 8, [[
        synth.lzma_raw_block(alpha_choices), imagecodecs.jpegxr_encode(alpha, level=1.0),
        synth.lzma_raw_block(colour_choices), synth.jxr_packed(ends, 565)] + [b""] * 6])
    data, what = dds.to_dds(raw)
    assert what["encoding"] == "DXT5" and len(data) == 128 + 4 * 16
    ours = atf.decode(raw)
    assert len(np.unique(ours[..., 3])) > 4                        # the alpha really varies
    assert np.abs(read_dds(data).astype(int) - ours).max() <= 1


def test_a_file_without_dxt_becomes_plain_pixels():
    imagecodecs = pytest.importorskip("imagecodecs")
    picture = np.zeros((8, 8, 3), np.uint8)
    picture[:4], picture[4:] = (200, 30, 90), (20, 180, 60)
    small = np.full((4, 4, 3), 128, np.uint8)
    raw = synth.atf_blocks_file(0, 8, 8, [[imagecodecs.jpegxr_encode(picture, level=1.0)],
                                          [imagecodecs.jpegxr_encode(small, level=1.0)]])
    data, what = dds.to_dds(raw)
    assert what == {"width": 8, "height": 8, "levels": 2, "encoding": "BGRA"}
    head = header(data)
    assert head["fourcc"] == bytes(4) and head["bits"] == 32 and head["pf_flags"] == 0x41
    assert head["linear"] == 32 and head["flags"] & 0x8 and len(data) == 128 + 8 * 8 * 4 + 4 * 4 * 4
    assert np.array_equal(read_dds(data), atf.decode(raw))
    assert data[128:132] == bytes(atf.decode(raw)[0, 0, [2, 1, 0, 3]])   # blue first


def test_cube_maps_stay_cube_maps():
    colours = {"negx": 0x8000, "posx": RED, "negy": 0x0400, "posy": 0x07E0, "negz": 0x0010,
               "posz": BLUE}
    assert tuple(colours) == atf.FACES
    blocks = {name: synth.dxt1_block(colour, BLACK, [0] * 16) for name, colour in colours.items()}
    raw = synth.atf_blocks_file(3, 4, 4, [[block, b"", b""] for block in blocks.values()], cube=True)
    data, what = dds.to_dds(raw)
    head = header(data)
    assert what["levels"] == 1 and head["caps2"] == 0xFE00 and head["caps"] & 0x8
    assert data[128:] == b"".join(blocks[name] for name in
                                  ("posx", "negx", "posy", "negy", "posz", "negz"))


# --- pictures ---------------------------------------------------------------

def test_pictures_in_every_format():
    image = Image.new("RGBA", (8, 8), (200, 40, 90, 255))
    image.putpixel((0, 0), (10, 20, 30, 0))
    for fmt, kind in (("png", "PNG"), ("webp", "WEBP"), ("jpg", "JPEG"), ("jpeg", "JPEG"),
                      (".TGA", "TGA")):
        data, written = pictures.encode(image, fmt)
        with Image.open(io.BytesIO(data)) as back:
            assert back.format == kind and back.size == (8, 8)
        assert written == pictures.format_of(fmt)
    lossless, _ = pictures.encode(image, "webp", quality=100)
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(lossless))), np.asarray(image))
    assert pictures.encode(image, "jpeg", keep_alpha=True)[1] == "png"      # it has a clear pixel
    assert pictures.encode(image.convert("RGB"), "jpeg", keep_alpha=True)[1] == "jpeg"
    assert pictures.suffix("jpeg") == ".jpg" and pictures.suffix("webp") == ".webp"
    with pytest.raises(OptionError, match="unknown image format 'bmp'"):
        pictures.encode(image, "bmp")
    for bad in (0, 101, 50.5, True):
        with pytest.raises(OptionError, match="quality"):
            pictures.encode(image, "webp", quality=bad)


def test_webp_needs_a_pillow_that_writes_it(monkeypatch):
    from PIL import features
    monkeypatch.setattr(features, "check", lambda name: False)
    with pytest.raises(OptionError, match="cannot write WebP"):
        pictures.encode(Image.new("RGB", (2, 2)), "webp")


def texture_files(tmp_path):
    red, blue = synth.dxt1_block(RED, BLACK, [0] * 16), synth.dxt1_block(BLUE, BLACK, [0] * 16)
    (tmp_path / "wall.atf").write_bytes(
        synth.atf_blocks_file(3, 8, 8, [[red * 4, b"", b""], [blue, b"", b""]]))
    (tmp_path / "sky.atf").write_bytes(
        synth.atf_blocks_file(3, 4, 4, [[red, b"", b""]] * 6, cube=True))
    return tmp_path / "wall.atf", tmp_path / "sky.atf"


def test_textures_command_writes_other_formats(tmp_path, capsys):
    wall, sky = texture_files(tmp_path)
    out = tmp_path / "out"
    for fmt, suffix, kind in (("webp", ".webp", "WEBP"), ("jpg", ".jpg", "JPEG"),
                              ("jpeg", ".jpg", "JPEG"), ("tga", ".tga", "TGA")):
        assert main(["textures", str(wall), "-o", str(out), "-f", fmt, "-q"]) == 0
        with Image.open(out / f"wall{suffix}") as image:
            assert image.format == kind and image.size == (8, 8)
            assert np.allclose(image.convert("RGB").getpixel((3, 3)), (255, 0, 0), atol=4)
    assert main(["textures", str(sky), "-o", str(out), "--format", "webp", "--quality", "100",
                 "--json"]) == 0
    item = json.loads(capsys.readouterr().out)
    assert [name.rsplit("_", 1)[-1] for name in item["faces"]] == [
        f"{face}.webp" for face in atf.FACES]
    with Image.open(out / "sky_posz.webp") as image:
        assert image.convert("RGBA").getpixel((0, 0)) == (255, 0, 0, 255)
    assert main(["textures", str(sky), "-o", str(out), "-f", "tga", "--cross"]) == 0
    assert "sky.tga  (16x12)" in capsys.readouterr().out


def test_textures_command_writes_dds(tmp_path, capsys):
    wall, sky = texture_files(tmp_path)
    out = tmp_path / "out"
    assert main(["textures", str(wall), str(sky), "-o", str(out), "-f", "dds"]) == 0
    said = capsys.readouterr().out
    assert "wall.dds  (8x8, DXT1, 2 levels)" in said and "sky.dds  (4x4, DXT1, 1 level)" in said
    assert header((out / "wall.dds").read_bytes())["levels"] == 2
    assert header((out / "sky.dds").read_bytes())["caps2"] == 0xFE00
    assert main(["textures", str(wall), "-o", str(out), "-f", "dds", "--mip", "1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "source": str(wall), "output": str(out / "wall.dds"), "width": 4, "height": 4,
        "levels": 1, "encoding": "DXT1"}
    (tmp_path / "broken.atf").write_bytes(b"ATF" + bytes(20))
    assert main(["textures", str(tmp_path / "broken.atf"), "-f", "dds"]) == 1
    assert "broken.atf" in capsys.readouterr().err


@pytest.mark.parametrize(("arguments", "message"), [
    (["-f", "dds", "--cross"], "leave --cross out"),
    (["-f", "webp", "--quality", "0"], "quality must be"),
])
def test_textures_command_refuses(tmp_path, capsys, arguments, message):
    wall, _ = texture_files(tmp_path)
    assert main(["textures", str(wall), *arguments]) == 2
    assert message in capsys.readouterr().err
    assert not list(tmp_path.glob("wall.[!a]*"))


def test_textures_command_knows_its_formats(tmp_path, capsys):
    wall, _ = texture_files(tmp_path)
    with pytest.raises(SystemExit):
        main(["textures", str(wall), "-f", "bmp"])
    assert "invalid choice" in capsys.readouterr().err


def test_writing_pictures_from_python(tmp_path):
    wall, sky = texture_files(tmp_path)
    assert atf.atf_to_image(wall, tmp_path / "a.webp") == (8, 8)            # by the suffix
    assert atf.atf_to_image(wall, tmp_path / "b.bin", mip=1, fmt="jpeg", quality=70) == (4, 4)
    assert Image.open(tmp_path / "a.webp").format == "WEBP"
    assert Image.open(tmp_path / "b.bin").format == "JPEG"
    faces = atf.atf_to_face_images(sky, tmp_path, fmt="tga")
    assert [face.name for face in faces] == [f"sky_{name}.tga" for name in atf.FACES]
    assert atf.atf_to_face_pngs(sky, tmp_path)[0].name == "sky_negx.png"
    assert atf.atf_to_dds(wall, tmp_path / "wall.dds")["levels"] == 2
    (tmp_path / "broken.atf").write_bytes(b"ATF" + bytes(20))
    with pytest.raises(AtfError, match="broken"):
        atf.atf_to_dds(tmp_path / "broken.atf", tmp_path / "broken.dds")
    with pytest.raises(OptionError, match="unknown image format"):
        atf.atf_to_image(wall, tmp_path / "wall.gif")


# --- textures of a model ----------------------------------------------------

def noisy(size: int = 64, alpha: bool = False) -> bytes:
    """A picture that PNG packs badly, as photographs are."""
    rng = np.random.default_rng(5)
    smooth = np.linspace(0, 200, size)[None, :, None] + rng.integers(0, 55, (size, size, 3))
    pixels = smooth.astype(np.uint8)
    if alpha:
        pixels = np.dstack([pixels, np.full((size, size), 255, np.uint8)])
        pixels[:8, :8, 3] = 0
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, "PNG")
    return out.getvalue()


def model_file(tmp_path, sky: bool = False):
    builder = AwdBuilder()
    solid = builder.material("solid", diffuse=builder.texture("solid_image", data=noisy()))
    glass = builder.material("glass", diffuse=builder.texture("glass_image",
                                                              data=noisy(alpha=True)))
    geometry = builder.geometry("quad_geom", QUAD_POSITIONS, QUAD_INDICES, QUAD_UVS)
    builder.mesh("wall", geometry, [solid])
    builder.mesh("window", geometry, [glass])
    if sky:
        builder.sky_box("heaven", builder.cube_texture("sky", images=[noisy(8)] * 6))
    path = tmp_path / "scene.awd"
    path.write_bytes(builder.build())
    return path


def test_webp_textures_in_a_glb(tmp_path):
    source = model_file(tmp_path, sky=True)
    plain = convert(source, tmp_path / "plain.glb")
    small = convert(source, tmp_path / "small.glb", options=ConvertOptions(texture_format="webp"))
    gltf = read_glb_json(small.output)
    assert {image["mimeType"] for image in gltf["images"]} == {"image/webp"}
    assert all("source" not in texture and "EXT_texture_webp" in texture["extensions"]
               for texture in gltf["textures"])
    assert "EXT_texture_webp" in gltf["extensionsUsed"]
    assert gltf["extensionsRequired"] == ["EXT_texture_webp"]
    assert small.output.stat().st_size < plain.output.stat().st_size / 2
    assert "extensionsRequired" not in read_glb_json(plain.output)
    lossless = convert(source, tmp_path / "exact.glb",
                       options=ConvertOptions(texture_format="webp", texture_quality=100))
    assert small.output.stat().st_size < lossless.output.stat().st_size


def test_jpeg_textures_keep_transparent_ones_as_png(tmp_path):
    source = model_file(tmp_path)
    result = convert(source, tmp_path / "loose" / "scene.gltf",
                     options=ConvertOptions(texture_format="jpeg", texture_quality=60))
    gltf = json.loads(result.output.read_text(encoding="utf-8"))
    names = sorted(image["uri"] for image in gltf["images"])
    assert names == ["scene_glass_base_color.png", "scene_solid_base_color.jpg"]
    assert all((result.output.parent / name).is_file() for name in names)
    assert all("source" in texture for texture in gltf["textures"])
    assert "extensionsRequired" not in gltf
    glb = read_glb_json(convert(source, tmp_path / "scene.glb",
                                options=ConvertOptions(texture_format="jpeg")).output)
    assert sorted(image["mimeType"] for image in glb["images"]) == ["image/jpeg", "image/png"]


def test_obj_textures(tmp_path):
    source = model_file(tmp_path)
    result = convert(source, tmp_path / "flat" / "scene.obj",
                     options=ConvertOptions(texture_format="jpeg"))
    names = sorted(path.name for path in result.files if path.suffix in (".jpg", ".png"))
    assert [name.rsplit(".", 1)[1] for name in names] == ["png", "jpg"]
    mtl = (tmp_path / "flat" / "scene.mtl").read_text(encoding="utf-8")
    assert all(name in mtl for name in names)
    with pytest.raises(OptionError, match="cannot name WebP"):
        convert(source, tmp_path / "flat" / "other.obj",
                options=ConvertOptions(texture_format="webp"))
    assert not (tmp_path / "flat" / "other.obj").exists()


@pytest.mark.parametrize("options", [{"texture_format": "gif"}, {"texture_quality": 0},
                                     {"texture_quality": 200}])
def test_bad_texture_options(tmp_path, options):
    with pytest.raises(OptionError):
        convert(model_file(tmp_path), tmp_path / "out.glb", options=ConvertOptions(**options))


def test_convert_command_takes_texture_formats(tmp_path, capsys):
    source = model_file(tmp_path)
    assert main(["convert", str(source), "-o", str(tmp_path / "a.glb"), "--texture-format",
                 "webp", "--texture-quality", "75", "-q"]) == 0
    assert read_glb_json(tmp_path / "a.glb")["extensionsRequired"] == ["EXT_texture_webp"]
    assert main(["convert", str(source), "-o", str(tmp_path / "b.glb"), "--texture-format",
                 "jpg", "-q"]) == 0
    assert "image/jpeg" in {i["mimeType"] for i in read_glb_json(tmp_path / "b.glb")["images"]}
    assert main(["convert", str(source), "-o", str(tmp_path / "c.glb"), "--texture-quality",
                 "0"]) == 2
    assert "quality must be" in capsys.readouterr().err
    assert main(["convert", str(source), "-o", str(tmp_path / "c.obj"), "--texture-format",
                 "webp"]) == 1
    assert "cannot name WebP" in capsys.readouterr().err
