# Contributing

## Development setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows; use `source .venv/bin/activate` elsewhere
pip install -r requirements-dev.txt
pip install -e .                # optional: installs the `do3d` command
```

Python 3.10+ is supported. Blender 5.x is only needed for export and rendering;
the test suite does not use it. Point the tool at a non-Steam Blender with the
`BLENDER` environment variable.

Game assets (`meshes/`, `textures/`, `fx/`) are not part of the repository and
must never be committed. Generated output goes to `out/`, which is ignored.

## Tests

```bash
pytest
```

Tests build synthetic AWD/ATF byte streams (`tests/synth.py`) and small inline
AWP fixtures, so they run without game assets or Blender. Add a test alongside any parser, decoder, CLI or
queue change.

## Lint

```bash
ruff check .   # full rule set from pyproject.toml; CI enforces the same
```

CI runs `ruff check .` with the full rule set from `pyproject.toml` and fails
on any finding. Fix findings rather than silencing them; where a rule is wrong
for a specific line, use a targeted `# noqa: <code>` with a short reason.
`ruff format` is configured but not applied: the existing code uses aligned
continuation lines and trailing comments. Do not reformat unrelated code in a
feature change.

## Blender scripts

Files in `do3d/blender/` run inside Blender's bundled Python. They may import only
`bpy`, `mathutils`, the standard library and sibling modules in that folder, and
they receive their inputs as JSON written by the system-side Python. CI
byte-compiles them but cannot execute them; test rendering changes locally with a
real Blender install.

## Documentation

Update `README.md` when a CLI flag, default or output path changes; defaults live
in `RENDER_DEFAULTS` and `RENDER_PROFILES` in `do3d/config.py`.
