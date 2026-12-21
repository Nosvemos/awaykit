"""The description of the package on PyPI: the README, with its links made whole.

The README writes its links and pictures relative to the repository. That is
right on GitHub and leads nowhere on PyPI, so here they are pointed at the
files of the version being built. Everything else is in ``pyproject.toml``.
"""
from __future__ import annotations

import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGES = "https://github.com/Nosvemos/awaykit"
FILES = "https://raw.githubusercontent.com/Nosvemos/awaykit"
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")

#: the target of a Markdown link or picture that names no site and no heading
RELATIVE = re.compile(r"\]\((?![a-z][a-z0-9+.-]*:|#)([^)\s]+)\)", re.IGNORECASE)


def version() -> str:
    text = (HERE / "src" / "awaykit" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "(.+?)"', text).group(1)


def long_description(readme: str | None = None, tag: str | None = None) -> str:
    """The README with every relative link pointed at the tagged repository."""
    if readme is None:
        readme = (HERE / "README.md").read_text(encoding="utf-8")
    tag = tag or f"v{version()}"

    def whole(match: re.Match) -> str:
        target = match.group(1)
        if target.lower().endswith(PICTURES):
            return f"]({FILES}/{tag}/{target})"
        kind = "tree" if target.endswith("/") else "blob"
        return f"]({PAGES}/{kind}/{tag}/{target})"

    return RELATIVE.sub(whole, readme)


if __name__ == "__main__":
    # imported here so that the tests can read this file where setuptools is not installed
    from setuptools import setup

    setup(long_description=long_description(), long_description_content_type="text/markdown")
