# `importpatch` — public API header

Header-file-style reference for the `importpatch` package: every public export with
its signature, arguments, contract and gotchas, so the package can be used without
reading its source. It ships inside the package and is self-contained. Development
documentation lives with the source at <https://github.com/jose-pr/importpatch>.

Every public name is imported from `importpatch`; there are no public submodules.

`pip install importpatch`; no extras and no dependencies. The wheel also installs
`importpatch.pth` into site-packages, which runs `importpatch.bootstrap()` at the
start of every interpreter of that environment.

`importpatch.__version__` is the installed version (read from the package metadata
when first asked for).

## Patchers and targets

A **target** is a module name (`"requests"`, `"urllib.request"`). A **patcher** is a
dotted name, resolved with `pkgutil.resolve_name`. A function is called as
`function(module)`; a module is called through its `importpatch(name, module)`, with
the target's name and the module, so one module can serve several targets. It runs
right after the target's code has run, and its return value is ignored.
`pkg.mod:function` (the entry-point spelling) is stored as `pkg.mod.function`, so
either spelling enables or disables the same patcher. A patcher's module is imported only when its target is imported.

## Registering from a package (entry points)

```toml
[project.entry-points.importpatch]
requests = "mypkg.hooks.patch_requests"
"urllib.request" = "mypkg.hooks.patch_urllib"
```

- Group `importpatch`; entry-point name = target, value = patcher (`[extras]` ignored).
- Read by `bootstrap()` from every `*.dist-info` / `*.egg-info` directory on `sys.path`
  (directly, not through `importlib.metadata`); for a distribution present twice, the
  first on `sys.path` wins.
- The entry point is inert where importpatch is not installed, so a package can
  declare it unconditionally and depend on importpatch only through an extra.

## Functions

```python
importpatch.add(target: str, patcher: str) -> None
```

Run `patcher` on `target` each time it is imported from now on. If `target` is
already in `sys.modules`, `patcher` runs on it immediately. Adding the same pair again
does nothing. Installs the import hook if `bootstrap()` has not.

```python
importpatch.remove(target: str, patcher: str | None = None) -> None
```

Stop running `patcher` — every patcher of `target` when `None` — on future imports.
Patches already applied stay applied. Unknown names are ignored.

```python
importpatch.patches() -> dict[str, tuple[str, ...]]
```

A copy of the registry: each target with its patchers in registration order.

```python
importpatch.bootstrap() -> None
importpatch.inject  # the same function, kept for .pth files written by 0.1
```

Install the hook (first on `sys.meta_path`) and register every entry-point and
configuration-file patcher. Runs once per interpreter (from `importpatch.pth`); later
calls do nothing. Does nothing when `IMPORTPATCH_DISABLE` is true.

## How a module is patched

- For a registered target, the hook asks the other finders on `sys.meta_path` for the
  module's spec and wraps the spec's loader; the module is loaded exactly as it would
  have been, then its patchers run in registration order. `__loader__` is the wrapper,
  which forwards every other attribute (`get_source`, resource readers) to the real
  loader.
- `importlib.reload(module)` runs the patchers again.
- Modules that are not registered are not touched; the hook costs one dict lookup per
  import.

## Configuration file

`pyimportpatch.cfg`, UTF-8: a `[<target>]` section per module to patch, then one
line per patcher: `<patcher>` or `<patcher> = true` enables it, `<patcher> = false`
disables it (booleans `1`/`0`, `true`/`false`, `yes`/`no`, `on`/`off`, any case).
Blank lines and lines starting with `#` or `;` are ignored; a section may repeat.

`bootstrap()` applies, in order, the entry points, the system file, then the user
file; each line enables or disables relative to everything before it, so a file can
switch off a package's entry point.

- System files: `$IMPORTPATCH_SYSTEM_CONFIG`, else `%PROGRAMDATA%\pyimportpatch.cfg`
  on Windows and `/etc/pyimportpatch.cfg` elsewhere. Always read.
- User files: `$IMPORTPATCH_CONFIG`, else `%APPDATA%\pyimportpatch.cfg` on Windows and
  `$XDG_CONFIG_HOME/pyimportpatch.cfg` (default `~/.config`) elsewhere. Not read in
  isolated mode (`python -I`) or with `-s`.

A missing file is not an error. A line outside a section, a patcher holding spaces,
or a value that is not a boolean is logged with the file and line number and
skipped.

## Environment variables

- `IMPORTPATCH_DISABLE` — `1`/`true`/`yes`/`on` (any case) makes `bootstrap()` do
  nothing; empty or `0`/`false`/`no`/`off` leaves it on. Any other value is logged and
  the hooks stay on.
- `IMPORTPATCH_CONFIG` — the user configuration files, separated by `os.pathsep`
  (`:`, or `;` on Windows), applied in order.
- `IMPORTPATCH_SYSTEM_CONFIG` — the system configuration files, the same way.

## Gotchas

- **Failures are logged, never raised.** A patcher whose module is missing, whose
  attribute is absent, or that raises is logged at WARNING on the `importpatch`
  logger (with the traceback) and skipped; later patchers still run and the import
  succeeds. An unreadable configuration file or line is logged with its place. With no logging
  configured, Python prints WARNING records to stderr.
- A module imported before `bootstrap()` (by `sitecustomize`, an earlier `.pth`) is
  patched when its hook is registered, not before.
- Registering a module while it is still executing (from inside its own import) runs
  the patcher on the partly initialised module.
- The hook is per environment: every program run with that interpreter gets the
  patches. Use `IMPORTPATCH_DISABLE=1` for a program that must not.
