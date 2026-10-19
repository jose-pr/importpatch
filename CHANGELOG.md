# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

Releases before 0.2.0 kept no changelog.

## [Unreleased]

Planned as 0.2.0; it changes the 0.1 API.

### Added

- Hooks registered by entry point: a distribution declares
  `[project.entry-points.importpatch]` with `<module> = "<package.module>:<function>"`,
  and the function is called with the module right after it is imported.
- The wheel ships `importpatch.pth`: installing the package activates the hook in every
  interpreter of the environment, and uninstalling removes it.
  `IMPORTPATCH_DISABLE=1` turns it off.
- A module already imported when its hook is registered is patched at once.
- `importpatch.patches()` lists the registry; `importpatch.__version__`.
- A configuration file, `$IMPORTPATCH_CONFIG`, else `%APPDATA%\importpatch\patches.json`
  (Windows) or `$XDG_CONFIG_HOME/importpatch/patches.json` (default `~/.config`); a
  patcher may be `package.module:function` or `package.module` (its `patch`).
- MIT license.

### Changed

- Modules are found by Python's own finders and their loader is wrapped, so packages,
  zip archives and other importable modules are patched; 0.1 found only `.py` files and
  package directories on `sys.path`.
- A patcher that is missing or raises is logged on the `importpatch` logger and skipped;
  it no longer fails the import of the module it patches (a missing package did) and is
  no longer ignored silently. A malformed configuration file is logged with its path.
- The configuration file is no longer read from the working directory, site-packages or
  `~/.pymodpatch.json`, and is not read under `python -I` or `-s`.
- `rm(target, patcher)` is `remove(target, patcher=None)`; `remove(target)` removes every
  patcher (in 0.1, `rm(target, None)` raised `KeyError`).
- Packaged with `pyproject.toml`; the source distribution builds (0.1.3's lacked the
  `VERSION` file it read). Requires Python 3.9 or later.

### Removed

- `python -m importpatch enable` / `disable`: installing and uninstalling do this.
- `MODULES_TO_PATCH`: use `patches()`, `add()` and `remove()`.

### Fixed

- After `enable`, every interpreter printed `NameError: name 'file' is not defined` at
  exit.

[Unreleased]: https://github.com/jose-pr/importpatch/compare/bf5beb3...HEAD
