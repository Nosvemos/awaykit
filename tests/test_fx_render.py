"""Tests for the fx_render orchestrator helpers (no Blender)."""
import os
import zipfile

from do3d import config, fx_render


def test_ensure_awp_uses_zip_when_named_directly(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FX_DIR", str(tmp_path))
    with zipfile.ZipFile(tmp_path / "foo.zip", "w") as zf:
        zf.writestr("foo.awp", "{}")
    p = fx_render.ensure_awp("foo")
    assert p.endswith("foo.awp") and os.path.exists(p)


def test_ensure_awp_falls_back_to_mismatched_name(tmp_path, monkeypatch):
    # zip is foo.zip but the .awp inside is bar.awp (real assets do this)
    monkeypatch.setattr(config, "FX_DIR", str(tmp_path))
    with zipfile.ZipFile(tmp_path / "foo.zip", "w") as zf:
        zf.writestr("bar.awp", "{}")
    p = fx_render.ensure_awp("foo")
    assert p.endswith("bar.awp") and os.path.exists(p)


def test_write_awp_skips_identical_cache_and_refreshes_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "FX_DIR", str(tmp_path))
    with zipfile.ZipFile(tmp_path / "foo.zip", "w") as zf:
        zf.writestr("foo.awp", '{"v": 1}')
    first = fx_render.ensure_awp("foo")
    os.utime(first, (1000, 1000))  # sentinel: an unchanged cache is not rewritten
    assert fx_render.ensure_awp("foo") == first
    assert os.stat(first).st_mtime == 1000

    with zipfile.ZipFile(tmp_path / "foo.zip", "w") as zf:
        zf.writestr("foo.awp", '{"v": 22}')
    assert fx_render.ensure_awp("foo") == first
    with open(first, encoding="utf-8") as f:
        assert f.read() == '{"v": 22}'
    leftovers = [n for n in os.listdir(os.path.dirname(first)) if n.endswith(".tmp")]
    assert leftovers == []


def test_ensure_awp_cached_fallback_in_bracketed_fx_dir(tmp_path, monkeypatch):
    fx_dir = tmp_path / "fx[old]"
    monkeypatch.setattr(config, "FX_DIR", str(fx_dir))
    cache = fx_dir / "awp" / "by_archive" / "foo"
    cache.mkdir(parents=True)
    (cache / "inner.awp").write_text("{}", encoding="utf-8")
    assert fx_render.ensure_awp("foo") == str(cache / "inner.awp")


def test_extract_all_counts_archives_in_bracketed_fx_dir(tmp_path, monkeypatch):
    fx_dir = tmp_path / "fx[1]"
    fx_dir.mkdir()
    monkeypatch.setattr(config, "FX_DIR", str(fx_dir))
    with zipfile.ZipFile(fx_dir / "a.zip", "w") as zf:
        zf.writestr("a.awp", "{}")
    (fx_dir / "broken.zip").write_bytes(b"not a zip")
    assert fx_render.extract_all() == (1, 2)
