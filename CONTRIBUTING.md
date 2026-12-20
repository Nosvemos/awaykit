# Contributing

Thanks for helping! Bug reports, files that do not convert, fixes and new
features are all welcome.

## Reporting a problem

[Open an issue](https://github.com/Nosvemos/awd2gltf/issues) with:

- the command you ran and its full output,
- `awd2gltf doctor` output,
- for a file that does not convert: `awd2gltf info --json FILE`, and the file
  itself if you are allowed to share it.

## Development setup

```bash
git clone https://github.com/Nosvemos/awd2gltf
cd awd2gltf
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Python 3.10 or newer. Blender is only needed for the render test, which is
skipped without it.

## Checks

```bash
ruff check .        # lint (CI runs the same pinned ruff version)
pytest              # all tests
pytest -m "not slow"   # skip the test that starts Blender
pytest --cov        # with a coverage report (CI requires 80%)
```

CI runs both on Linux, Windows and macOS and builds the package; a pull
request needs them to pass.

The web interface is a React app in `frontend/`. It needs Node 22.12 or newer,
and only when you change the page:

```bash
cd frontend
npm ci
npm run lint
npm run build       # type-checks, then writes src/awd2gltf/web/
```

The build in `src/awd2gltf/web/` is committed, so commit it together with the
source change. See [docs/web-ui.md](docs/web-ui.md#working-on-the-page).

The desktop application in `desktop/` is a Tauri shell around that page. It
needs Rust and PyInstaller, and only when you change the application itself:
see [docs/desktop.md](docs/desktop.md#building-it).

## Guidelines

- **Tests build their own files.** Use the builders in `tests/builders.py`
  (`AwdBuilder`, `atf_file`, `effect_json`, ...) instead of adding binary
  assets. Never commit third-party models, textures or effects.
- **README images** come from `python tools/make_readme_images.py` (needs
  Blender); regenerate them rather than editing the PNGs.
- **Add a test with every fix or feature**, next to the module it covers
  (`test_awd_parser.py`, `test_convert.py`, `test_cli.py`, ...).
- **Keep the stages separate**: parsing in `awd/`, the Away3D → glTF mapping in
  `build.py`, writing in `gltf.py`/`obj.py`. See
  [docs/architecture.md](docs/architecture.md).
- **User-facing errors** raise a subclass of `awd2gltf.errors.Awd2GltfError`
  with a message that names the file and says what is wrong.
- **Format discoveries** (new block types, exporter quirks) belong in
  [docs/formats.md](docs/formats.md).
- Update [CHANGELOG.md](CHANGELOG.md) under *Unreleased* for changes users
  will notice.

Ruff enforces style; a targeted `# noqa: CODE` with a reason is fine where a
rule does not fit. Please keep unrelated reformatting out of feature changes.

## Releases

1. Set `__version__` in `src/awd2gltf/__init__.py` and move the `Unreleased`
   notes in `CHANGELOG.md` under the new version.
2. Tag the commit `v<version>` and publish a GitHub release for it.
3. `.github/workflows/release.yml` builds the package and publishes it to PyPI
   through trusted publishing (see the setup notes at the top of that file).
