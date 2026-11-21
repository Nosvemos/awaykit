"""Tests for the asset-root resolution rule in do3d.config."""
import ast
import os

import pytest

from do3d import config
from do3d.errors import UserError


def _fake_install(tmp_path, pyproject=None):
    """Create <tmp>/parent/do3d (+ optional parent/pyproject.toml); return the package dir."""
    package_dir = tmp_path / "parent" / "do3d"
    package_dir.mkdir(parents=True)
    if pyproject is not None:
        (tmp_path / "parent" / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return str(package_dir)


def test_env_var_wins_over_checkout(tmp_path):
    package_dir = _fake_install(tmp_path, '[project]\nname = "darkorbit-3d-model-tool"\n')
    assets = tmp_path / "assets"
    root = config.resolve_root({"DO3D_ROOT": str(assets)}, package_dir, cwd=str(tmp_path))
    assert root == os.path.abspath(str(assets))


def test_env_var_relative_and_user_paths_are_absolutised(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = config.resolve_root({"DO3D_ROOT": "work"}, _fake_install(tmp_path))
    assert root == os.path.join(str(tmp_path), "work")
    home = config.resolve_root({"DO3D_ROOT": "~"}, _fake_install(tmp_path / "x"))
    assert root != home and home == os.path.abspath(os.path.expanduser("~"))


def test_blank_env_var_is_ignored(tmp_path):
    package_dir = _fake_install(tmp_path, '[project]\nname = "darkorbit-3d-model-tool"\n')
    root = config.resolve_root({"DO3D_ROOT": "  "}, package_dir, cwd=str(tmp_path))
    assert root == str(tmp_path / "parent")


def test_source_checkout_uses_repo_root(tmp_path):
    package_dir = _fake_install(tmp_path, '[project]\nname = "darkorbit-3d-model-tool"\n')
    root = config.resolve_root({}, package_dir, cwd=str(tmp_path / "elsewhere"))
    assert root == str(tmp_path / "parent")


def test_installed_package_uses_cwd(tmp_path):
    # site-packages: no pyproject.toml next to the package directory.
    package_dir = _fake_install(tmp_path)
    cwd = tmp_path / "project"
    assert config.resolve_root({}, package_dir, cwd=str(cwd)) == str(cwd)


def test_unrelated_pyproject_is_not_a_checkout(tmp_path):
    package_dir = _fake_install(tmp_path, '[project]\nname = "someone-else"\n')
    cwd = tmp_path / "project"
    assert config.resolve_root({}, package_dir, cwd=str(cwd)) == str(cwd)


def test_this_checkout_resolves_to_repo_root():
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert config.resolve_root({}) == repo
    meshes = os.path.join(config.ROOT, "meshes")
    assert meshes == config.MESHES_DIR


def test_shipped_files_resolve_from_package():
    for path in (config.BUILD_SCENE_SCRIPT, config.RENDER_SCRIPT,
                 os.path.join(config.WEB_DIR, "index.html")):
        assert os.path.isfile(path), path
        assert os.path.commonpath([path, config.PACKAGE_DIR]) == config.PACKAGE_DIR


@pytest.mark.parametrize("name", [
    "fx", "FX", "effects", "Effects.png", "NUL", "nul.txt", "con", "Con.glb",
    "PRN", "aux", "COM1", "com9.json", "LPT1", "lpt9"])
def test_safe_output_name_rejects_reserved_names(name):
    with pytest.raises(UserError, match="reserved"):
        config.safe_output_name(name, "kristallon")


def test_safe_output_name_rejects_reserved_fallback():
    with pytest.raises(UserError):
        config.safe_output_name(None, "fx")


@pytest.mark.parametrize("name", ["fx2", "my-fx", "effects_v2", "console", "com10", "nullable"])
def test_safe_output_name_allows_similar_ordinary_names(name):
    assert config.safe_output_name(name, "x") == name


def _module_constant(path, name):
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not found in {path}")


@pytest.mark.parametrize("script", ["build_scene.py", "render_sprites.py"])
def test_blender_script_point_prefixes_match_config(script):
    """The Blender scripts cannot import do3d, so they keep their own copy."""
    path = os.path.join(config.PACKAGE_DIR, "blender", script)
    assert tuple(_module_constant(path, "POINT_PREFIXES")) == config.POINT_PREFIXES


def test_awd_model_uses_config_point_prefixes():
    from do3d.awd import model
    assert model.POINT_PREFIXES is config.POINT_PREFIXES
