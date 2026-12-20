"""The package that stays on PyPI as awd2gltf and passes on to awaykit."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import awaykit

ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT / "legacy" / "awd2gltf"


def run(*arguments: str) -> subprocess.CompletedProcess[str]:
    """Run Python with the old name importable, as it is once installed."""
    paths = [str(LEGACY / "src"), str(ROOT / "src"), os.environ.get("PYTHONPATH", "")]
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, paths))}
    return subprocess.run([sys.executable, *arguments], env=environment, text=True, check=False,
                          capture_output=True, stdin=subprocess.DEVNULL, timeout=120)


def test_the_old_names_are_awaykits_modules():
    done = run("-W", "ignore", "-c", """
import sys
import awd2gltf, awd2gltf.convert, awd2gltf.atf.decoder
from awd2gltf.awd import parser
import awaykit.convert, awaykit.atf.decoder, awaykit.awd.parser

assert awd2gltf.__version__ == awaykit.__version__
assert awd2gltf.convert is awaykit.convert
assert awd2gltf.atf is awaykit.atf
assert awd2gltf.atf.decoder is awaykit.atf.decoder
assert parser is awaykit.awd.parser
# awaykit's modules keep their own names: nothing is loaded a second time.
assert awaykit.convert.__spec__.name == "awaykit.convert"
assert awaykit.atf.decoder.__spec__.name == "awaykit.atf.decoder"
own = {"awd2gltf.errors"}
assert [name for name, module in sys.modules.items()
        if name.startswith("awd2gltf.") and name not in own
        and not module.__name__.startswith("awaykit.")] == []
""")
    assert done.returncode == 0, done.stderr


def test_the_base_error_keeps_its_old_name():
    done = run("-W", "ignore", "-c", """
from awd2gltf.errors import Awd2GltfError, AwdError
import awaykit.errors

assert Awd2GltfError is awaykit.errors.AwaykitError
assert AwdError is awaykit.errors.AwdError
""")
    assert done.returncode == 0, done.stderr


def test_a_module_awaykit_does_not_have_is_missing():
    done = run("-W", "ignore", "-c", """
try:
    import awd2gltf.nothing_here
except ModuleNotFoundError as error:
    assert error.name == "awd2gltf.nothing_here"
else:
    raise AssertionError("imported")
""")
    assert done.returncode == 0, done.stderr


def test_importing_the_old_name_says_where_it_went():
    done = run("-c", "import awd2gltf")
    assert done.returncode == 0, done.stderr
    assert "FutureWarning: awd2gltf is called awaykit now" in done.stderr


def test_the_old_command_runs_awaykit():
    done = run("-m", "awd2gltf", "--version")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"awaykit {awaykit.__version__}"
    assert "awd2gltf is called awaykit now" in done.stderr


def test_it_asks_for_awaykit_and_names_the_command():
    settings = (LEGACY / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "awd2gltf"' in settings
    assert '"awaykit>=2.0.0"' in settings
    assert 'awd2gltf = "awd2gltf:main"' in settings
