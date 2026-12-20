"""The desktop application's files agree with the package and with each other.

The application itself is built and tried in CI (``.github/workflows/desktop.yml``);
these checks catch the slips that a build does not: a version that was not
bumped everywhere, or a command the page may call that was not granted.
"""
import json
import re
from pathlib import Path

import awd2gltf

DESKTOP = Path(__file__).resolve().parents[1] / "desktop"
TAURI = DESKTOP / "src-tauri"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_the_version_is_the_same_everywhere():
    cargo = re.search(r'^version = "([^"]+)"', read(TAURI / "Cargo.toml"), re.MULTILINE).group(1)
    lock = re.search(r'name = "awd2gltf-desktop"\nversion = "([^"]+)"', read(TAURI / "Cargo.lock")).group(1)
    versions = {
        "desktop/package.json": json.loads(read(DESKTOP / "package.json"))["version"],
        "desktop/package-lock.json": json.loads(read(DESKTOP / "package-lock.json"))["version"],
        "desktop/src-tauri/tauri.conf.json": json.loads(read(TAURI / "tauri.conf.json"))["version"],
        "desktop/src-tauri/Cargo.toml": cargo,
        "desktop/src-tauri/Cargo.lock": lock,
    }
    assert versions == dict.fromkeys(versions, awd2gltf.__version__)


def test_every_command_of_the_page_is_declared_and_granted():
    handled = re.search(r"generate_handler!\[([^\]]+)\]", read(TAURI / "src" / "main.rs")).group(1)
    handled = {name.strip() for name in handled.split(",")}
    declared = re.search(r"\.commands\(&\[([^\]]+)\]\)", read(TAURI / "build.rs")).group(1)
    declared = {name.strip().strip('"') for name in declared.split(",")}
    capability = json.loads(read(TAURI / "capabilities" / "main.json"))
    granted = {name.removeprefix("allow-").replace("-", "_") for name in capability["permissions"]}
    assert handled == declared == granted
    # what the page calls, by name
    called = set(re.findall(r"invoke(?:<[^>]+>)?\('(\w+)'", read(DESKTOP.parent / "frontend/src/lib/desktop.ts")))
    called |= set(re.findall(r"invoke\('(\w+)'", read(DESKTOP / "splash" / "index.html")))
    assert called == handled


def test_the_page_is_trusted_on_this_machine_only():
    capability = json.loads(read(TAURI / "capabilities" / "main.json"))
    assert capability["remote"]["urls"] == ["http://127.0.0.1:*"]
    assert all(name.startswith("allow-") and ":" not in name for name in capability["permissions"])
    config = json.loads(read(TAURI / "tauri.conf.json"))
    assert config["app"]["security"]["capabilities"] == ["main"]


def test_the_application_is_offered_for_files_the_page_can_show():
    from awd2gltf.server import LISTED

    config = json.loads(read(TAURI / "tauri.conf.json"))
    offered = [ext for kind in config["bundle"]["fileAssociations"] for ext in kind["ext"]]
    assert sorted(offered) == ["atf", "awd", "awp"]
    assert all(f".{ext}" in LISTED for ext in offered)
    # a file opened with the application reaches the page as a path it accepts
    pickers = read(DESKTOP.parent / "frontend/src/components/Pickers.tsx")
    openable = re.search(r"OPENABLE = \[([^\]]+)\]", pickers).group(1)
    assert all(f"'{ext}'" in openable for ext in offered)


def test_the_packed_backend_carries_the_files_read_at_run_time():
    spec = read(DESKTOP / "backend" / "awd2gltf-backend.spec")
    assert 'data("web", "**/*")' in spec
    assert 'data("blender", "*.py", "importer/*")' in spec
    # the installer takes the backend from where build.py leaves it
    bundle = json.loads(read(TAURI / "tauri.bundle.conf.json"))
    assert bundle["bundle"]["resources"] == {"../backend/dist/awd2gltf-backend/": "backend/"}
