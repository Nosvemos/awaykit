"""The description that the package carries to PyPI."""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import awaykit

ROOT = Path(__file__).resolve().parents[1]

#: every link or picture target of a Markdown text
TARGET = re.compile(r"\]\(([^)\s]+)\)")


def load_setup():
    """``setup.py`` as a module; it only builds when it is run."""
    spec = importlib.util.spec_from_file_location("awaykit_setup", ROOT / "setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_relative_links_point_at_the_tagged_repository():
    text = load_setup().long_description(
        "![hero](docs/images/hero.png) [guide](docs/cli.md) [demo](docs/images/demo/)\n"
        "[![CI](https://example.org/badge.svg)](pyproject.toml)\n"
        "[site](https://example.org/a.md) [part](#usage) [mail](mailto:a@example.org)\n",
        tag="v9.9.9",
    )
    assert text == (
        "![hero](https://raw.githubusercontent.com/Nosvemos/awaykit/v9.9.9/docs/images/hero.png)"
        " [guide](https://github.com/Nosvemos/awaykit/blob/v9.9.9/docs/cli.md)"
        " [demo](https://github.com/Nosvemos/awaykit/tree/v9.9.9/docs/images/demo/)\n"
        "[![CI](https://example.org/badge.svg)]"
        "(https://github.com/Nosvemos/awaykit/blob/v9.9.9/pyproject.toml)\n"
        "[site](https://example.org/a.md) [part](#usage) [mail](mailto:a@example.org)\n"
    )


def test_the_readme_leaves_no_link_that_pypi_cannot_follow():
    module = load_setup()
    assert module.version() == awaykit.__version__
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    text = module.long_description()

    targets = TARGET.findall(text)
    assert len(targets) == len(TARGET.findall(readme))
    assert all(t.startswith(("https://", "#")) for t in targets), targets
    tag = f"v{awaykit.__version__}"
    assert f"https://raw.githubusercontent.com/Nosvemos/awaykit/{tag}/docs/images/web-ui.jpg" in text

    # each file a link was pointed at is in the repository
    for target in targets:
        for start in (f"https://github.com/Nosvemos/awaykit/blob/{tag}/",
                      f"https://github.com/Nosvemos/awaykit/tree/{tag}/",
                      f"https://raw.githubusercontent.com/Nosvemos/awaykit/{tag}/"):
            if target.startswith(start):
                assert (ROOT / target[len(start):].split("#")[0]).exists(), target


def test_the_project_settings_leave_the_description_to_setup():
    settings = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'dynamic = ["version", "readme"]' in settings
    assert "\nreadme =" not in settings
