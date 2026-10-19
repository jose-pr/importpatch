"""Post-import hooks: run a function on a module right after it is imported.

Hooks come from three places, merged: the ``importpatch`` entry-point group
of every installed distribution (name = the module to patch, value = the
patcher, ``package.module.function``), the configuration files, and
:func:`add`. The wheel installs ``importpatch.pth``, so :func:`bootstrap`
runs at the start of every interpreter in the environment;
``IMPORTPATCH_DISABLE=1`` turns it off.

A hook that cannot be imported or that raises is logged on the
``importpatch`` logger and skipped: it never fails the import of the module
it patches.
"""

from __future__ import annotations

import _thread
import os
import sys
from types import ModuleType

__all__ = ("add", "bootstrap", "inject", "patches", "remove")

_GROUP = "importpatch"

# target module name -> patchers (dotted names of a function or a module; see
# _call), in registration order.
_registry: "dict[str, list[str]]" = {}
_lock = _thread.allocate_lock()
_bootstrapped = False
_TRUE = ("1", "true", "yes", "on")
_FALSE = ("", "0", "false", "no", "off")


def _log(message: str, *args: object, exc_info: bool = False) -> None:
    # logging is imported only when there is something to report, to keep
    # interpreter start-up cheap.
    import logging

    logging.getLogger("importpatch").warning(message, *args, exc_info=exc_info)


def _normalise(patcher: str) -> str:
    # The entry-point form "pkg.mod:function" names the same patcher as
    # "pkg.mod.function"; one spelling lets a file disable either.
    return patcher.strip().replace(":", ".")


def _call(patcher: str, name: str, module: ModuleType) -> None:
    """``pkg.mod.function`` is called as ``function(module)``; a patcher that
    names a module is called as ``importpatch(name, module)`` from it."""
    from pkgutil import resolve_name

    found = resolve_name(patcher)
    if isinstance(found, ModuleType):
        found.importpatch(name, module)
    else:
        found(module)


def _run(name: str, module: ModuleType, patchers: "list[str]") -> None:
    # The import system binds a submodule on its package only after its loader
    # returns; bind it now, so a patcher (or a module it imports) can reach
    # the target as package.child.
    package, _, child = name.rpartition(".")
    if package in sys.modules and sys.modules[package] is not None:
        setattr(sys.modules[package], child, module)
    for patcher in patchers:
        try:
            _call(patcher, name, module)
        except Exception:
            _log("patcher %s for module %s failed", patcher, name, exc_info=True)


class _Loader:
    """Delegates to the loader that would have loaded the module, then runs
    its patchers once the module has executed."""

    __slots__ = ("_loader",)

    def __init__(self, loader) -> None:
        self._loader = loader

    def __getattr__(self, name: str):
        return getattr(self._loader, name)

    def __repr__(self) -> str:
        return f"<importpatch loader for {self._loader!r}>"

    def exec_module(self, module: ModuleType) -> None:
        self._loader.exec_module(module)
        with _lock:
            patchers = list(_registry.get(module.__name__, ()))
        _run(module.__name__, module, patchers)


class _LegacyLoader:
    """The same for a loader with only ``load_module`` (Python 3.9's
    ``zipimporter``)."""

    __slots__ = ("_loader",)

    def __init__(self, loader) -> None:
        self._loader = loader

    def __getattr__(self, name: str):
        return getattr(self._loader, name)

    def __repr__(self) -> str:
        return f"<importpatch loader for {self._loader!r}>"

    def load_module(self, fullname: str) -> ModuleType:
        module = self._loader.load_module(fullname)
        with _lock:
            patchers = list(_registry.get(fullname, ()))
        _run(fullname, module, patchers)
        return module


class _Finder:
    """First on ``sys.meta_path``: for a module with patchers, asks the other
    finders for its spec and wraps that spec's loader."""

    def __init__(self) -> None:
        self._busy: "set[str]" = set()

    def __repr__(self) -> str:
        return "<importpatch finder>"

    def find_spec(self, fullname: str, path=None, target=None):
        if fullname not in _registry or fullname in self._busy:
            return None
        self._busy.add(fullname)
        try:
            spec = None
            for finder in list(sys.meta_path):
                find_spec = getattr(finder, "find_spec", None)
                if finder is self or find_spec is None:
                    continue
                spec = find_spec(fullname, path, target)
                if spec is not None:
                    break
        finally:
            self._busy.discard(fullname)
        if spec is not None and hasattr(spec.loader, "exec_module"):
            spec.loader = _Loader(spec.loader)
        elif spec is not None and hasattr(spec.loader, "load_module"):
            spec.loader = _LegacyLoader(spec.loader)
        return spec


_finder = _Finder()


def _install_finder() -> None:
    if _finder not in sys.meta_path:
        sys.meta_path.insert(0, _finder)


def add(target: str, patcher: str) -> None:
    """Run ``patcher`` on module ``target`` after it is imported, or now if it
    already is. ``patcher`` is a dotted name: a function, called as
    ``function(module)``, or a module, whose ``importpatch(target, module)``
    is called. ``pkg.mod:function`` (the entry-point spelling) is the same
    patcher as ``pkg.mod.function``. Adding the same pair twice has no
    effect."""
    patcher = _normalise(patcher)
    _install_finder()
    with _lock:
        patchers = _registry.setdefault(target, [])
        if patcher in patchers:
            return
        patchers.append(patcher)
    module = sys.modules.get(target)
    if module is not None:
        _run(target, module, [patcher])


def remove(target: str, patcher: "str | None" = None) -> None:
    """Stop running ``patcher`` (every patcher when ``None``) on future imports
    of ``target``. Patches already applied stay applied."""
    with _lock:
        if patcher is None:
            _registry.pop(target, None)
        elif _normalise(patcher) in _registry.get(target, ()):
            _registry[target].remove(_normalise(patcher))


def patches() -> "dict[str, tuple[str, ...]]":
    """Every registered target and its patchers, in registration order."""
    with _lock:
        return {target: tuple(found) for target, found in _registry.items() if found}


def _entry_points() -> "list[tuple[str, str]]":
    """``(target, patcher)`` for every ``importpatch`` entry point of the
    distributions on ``sys.path``; the first distribution of a name wins.

    Reads ``*.dist-info/entry_points.txt`` (and ``*.egg-info``) directly:
    ``importlib.metadata`` would add tens of milliseconds to every
    interpreter start.
    """
    found: "list[tuple[str, str]]" = []
    seen: "set[str]" = set()
    for entry in sys.path:
        try:
            names = os.listdir(entry or ".")
        except OSError:
            continue
        for name in names:
            stem, dot, suffix = name.rpartition(".")
            if not dot or suffix not in ("dist-info", "egg-info"):
                continue
            distribution = stem.split("-")[0].lower().replace("_", "-").replace(".", "-")
            if distribution in seen:
                continue
            seen.add(distribution)
            try:
                with open(os.path.join(entry or ".", name, "entry_points.txt"), encoding="utf-8") as stream:
                    text = stream.read()
            except OSError:
                continue
            if f"[{_GROUP}]" in text:
                found.extend(_parse_group(text))
    return found


def _parse_group(text: str) -> "list[tuple[str, str]]":
    """The ``importpatch`` section of an ``entry_points.txt`` (an INI file of
    ``name = module:attribute [extras]`` lines)."""
    pairs = []
    in_group = False
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            in_group = line == f"[{_GROUP}]"
            continue
        if in_group and "=" in line:
            name, _, value = line.partition("=")
            pairs.append((name.strip(), _normalise(value.split("[")[0])))
    return pairs


_CONFIG_NAME = "pyimportpatch.cfg"


def _path_list(variable: str) -> "list[str] | None":
    """The files a variable lists, separated by ``os.pathsep`` (``:``, or
    ``;`` on Windows); ``None`` when it is unset or empty."""
    value = os.environ.get(variable, "")
    paths = [path for path in value.split(os.pathsep) if path.strip()]
    return paths or None


def _system_config_paths() -> "list[str]":
    explicit = _path_list("IMPORTPATCH_SYSTEM_CONFIG")
    if explicit:
        return explicit
    if os.name == "nt":
        base = os.environ.get("PROGRAMDATA")
        return [os.path.join(base, _CONFIG_NAME)] if base else []
    return [os.path.join("/etc", _CONFIG_NAME)]


def _config_paths() -> "list[str]":
    explicit = _path_list("IMPORTPATCH_CONFIG")
    if explicit:
        return explicit
    if os.name == "nt":
        base = os.environ.get("APPDATA")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return [os.path.join(base, _CONFIG_NAME)] if base else []


def _read_config(path: str) -> "list[tuple[str, str, bool]]":
    """``(target, patcher, enabled)`` from an INI-style file: each ``[target]``
    section lists one patcher per line, alone (enabled) or as ``patcher =
    <boolean>``; ``#`` and ``;`` start a comment line. A missing file has
    none."""
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as stream:
            lines = stream.read().splitlines()
    except (OSError, ValueError) as exc:
        _log("cannot read %s: %s", path, exc)
        return []
    entries = []
    target = None
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("[") and line.endswith("]"):
            target = line[1:-1].strip() or None
            if target is None:
                _log("%s:%d: empty section name", path, number)
            continue
        patcher, has_value, value = (part.strip() for part in line.partition("="))
        value = value.lower()
        if target is None or not patcher or any(c.isspace() for c in patcher):
            _log("%s:%d: expected [module], or a patcher per line, got %r; skipped", path, number, line)
        elif has_value and (not value or value not in _TRUE + _FALSE):
            _log("%s:%d: %r is not a boolean (1/0, true/false, yes/no, on/off); skipped", path, number, value)
        else:
            entries.append((target, _normalise(patcher), not has_value or value in _TRUE))
    return entries


def _merge(entries: "list[tuple[str, str, bool]]") -> "list[tuple[str, str]]":
    """Apply ``(target, patcher, enabled)`` in order: an enabled entry adds
    the patcher, a disabled one removes it, so a later source overrides an
    earlier one."""
    merged: "dict[str, list[str]]" = {}
    for target, patcher, enabled in entries:
        found = merged.setdefault(target, [])
        if enabled and patcher not in found:
            found.append(patcher)
        elif not enabled and patcher in found:
            found.remove(patcher)
    return [(target, patcher) for target, found in merged.items() for patcher in found]


def _disabled() -> bool:
    value = os.environ.get("IMPORTPATCH_DISABLE", "").strip().lower()
    if value in _TRUE:
        return True
    if value not in _FALSE:
        _log("IMPORTPATCH_DISABLE=%r is not a boolean (1/0, true/false, yes/no, on/off); hooks stay on", value)
    return False


def bootstrap() -> None:
    """Install the import hook and register the patchers of the entry
    points, then the system configuration file, then the user's, each able
    to enable or disable what the earlier ones registered. Run once per
    interpreter by ``importpatch.pth``; repeated calls do nothing.

    System files: ``$IMPORTPATCH_SYSTEM_CONFIG``, else
    ``%PROGRAMDATA%\\pyimportpatch.cfg`` on Windows and
    ``/etc/pyimportpatch.cfg`` elsewhere. User files:
    ``$IMPORTPATCH_CONFIG``, else ``%APPDATA%\\pyimportpatch.cfg`` on Windows
    and ``$XDG_CONFIG_HOME/pyimportpatch.cfg`` (default ``~/.config``)
    elsewhere; not read in isolated mode (``python -I``) or with ``-s``.
    Either variable may list several files separated by ``os.pathsep``,
    applied in order.
    """
    global _bootstrapped
    if _bootstrapped or _disabled():
        return
    _bootstrapped = True
    _install_finder()
    entries: "list[tuple[str, str, bool]]" = []
    try:
        entries.extend((target, patcher, True) for target, patcher in _entry_points())
    except Exception:
        _log("cannot read the %s entry points", _GROUP, exc_info=True)
    paths = _system_config_paths()
    if not (sys.flags.isolated or sys.flags.no_user_site):
        paths += _config_paths()
    for path in paths:
        entries.extend(_read_config(path))
    for target, patcher in _merge(entries):
        add(target, patcher)


# importpatch 0.1 wrote a .pth calling inject().
inject = bootstrap


def __getattr__(name: str):
    # PEP 562: the version comes from the installed metadata, read only when
    # asked for, so start-up never loads importlib.metadata.
    if name == "__version__":
        from importlib.metadata import version

        return version("importpatch")
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
