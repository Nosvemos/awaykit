# awd2gltf is called awaykit now

This project converts Away3D AWD models, Adobe ATF textures and AWP particle
effects to glTF, pictures and sprite sheets. It was published as `awd2gltf`
up to version 1.0.0 and is published as
[`awaykit`](https://pypi.org/project/awaykit/) from version 2.0.0 on.

```console
pip uninstall awd2gltf
pip install awaykit
```

Then use `awaykit` where you used `awd2gltf`: the command, and the name you
import. The base error is `awaykit.errors.AwaykitError`.

Version 2.0.0 changes more than the name.
[The changelog](https://github.com/Nosvemos/awaykit/blob/main/CHANGELOG.md)
says what.

## What this package still does

It installs awaykit and passes everything on to it, so that what you have
keeps working while you change the name:

- the `awd2gltf` command runs `awaykit`;
- `import awd2gltf` and its modules give awaykit's modules, with a warning;
- `awd2gltf.errors.Awd2GltfError` is `awaykit.errors.AwaykitError`.

It gets no versions of its own after this one.
