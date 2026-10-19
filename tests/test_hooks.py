"""The hook in this interpreter: finding the real loader, running patchers,
failures that never break an import, and the registry API."""

import importlib
import inspect
import os
import logging
import zipfile

import pytest

import importpatch
from conftest import write_module

PATCHER = """
calls = []

def mark(module):
    calls.append(module.__name__)
    module.PATCHED = getattr(module, "VALUE", None)

def importpatch(name, module):
    module.DEFAULT_PATCHED = name

def boom(module):
    raise RuntimeError("boom")
"""


@pytest.fixture
def modules(isolated):
    write_module(isolated, "ip_patcher", PATCHER)
    write_module(isolated, "ip_target", "VALUE = 41\n")
    return isolated


def test_a_patcher_runs_after_the_module_executes(modules):
    importpatch.add("ip_target", "ip_patcher.mark")
    import ip_target

    assert ip_target.PATCHED == 41
    assert "importpatch" in repr(ip_target.__spec__.loader)


def test_a_module_patcher_gets_importpatch_name_module(modules):
    importpatch.add("ip_target", "ip_patcher")
    import ip_target

    assert ip_target.DEFAULT_PATCHED == "ip_target"


def test_the_entry_point_colon_form_is_accepted(modules):
    importpatch.add("ip_target", "ip_patcher:mark")
    import ip_target

    assert ip_target.PATCHED == 41


def test_an_already_imported_module_is_patched_at_once(modules):
    import ip_target

    importpatch.add("ip_target", "ip_patcher.mark")
    assert ip_target.PATCHED == 41


def test_adding_the_same_pair_twice_runs_it_once(modules):
    importpatch.add("ip_target", "ip_patcher.mark")
    importpatch.add("ip_target", "ip_patcher.mark")
    import ip_patcher
    import ip_target  # noqa: F401

    assert ip_patcher.calls == ["ip_target"]
    assert importpatch.patches()["ip_target"] == ("ip_patcher.mark",)


def test_a_patcher_reaches_its_submodule_target_as_a_package_attribute(modules):
    # The import system binds ip_pkg2.inner on ip_pkg2 only after the loader
    # returns; a patcher module that reads it attribute-style must still work.
    write_module(modules, "ip_pkg2.inner", "VALUE = 5\n")
    write_module(
        modules,
        "ip_attr_patcher",
        "import ip_pkg2.inner\nSEEN = ip_pkg2.inner.VALUE\n\ndef mark(module):\n    module.PATCHED = SEEN\n",
    )
    importpatch.add("ip_pkg2.inner", "ip_attr_patcher.mark")
    import ip_pkg2.inner

    assert ip_pkg2.inner.PATCHED == 5


def test_a_submodule_of_a_package_is_patched(modules):
    write_module(modules, "ip_pkg.inner", "VALUE = 7\n")
    importpatch.add("ip_pkg.inner", "ip_patcher.mark")
    from ip_pkg import inner

    assert inner.PATCHED == 7


def test_a_module_inside_a_zip_is_patched(modules, monkeypatch):
    archive = modules / "lib.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("ip_zipped.py", "VALUE = 3\n")
    monkeypatch.syspath_prepend(str(archive))
    importpatch.add("ip_zipped", "ip_patcher.mark")
    import ip_zipped

    assert ip_zipped.PATCHED == 3


def test_the_real_loader_still_answers(modules):
    importpatch.add("ip_target", "ip_patcher.mark")
    import ip_target

    assert "VALUE = 41" in inspect.getsource(ip_target)


def test_a_reload_runs_the_patchers_again(modules):
    importpatch.add("ip_target", "ip_patcher.mark")
    import ip_patcher
    import ip_target

    importlib.reload(ip_target)
    assert ip_patcher.calls == ["ip_target", "ip_target"]


@pytest.mark.parametrize("patcher", ["ip_patcher.boom", "missing_pkg.sub.f", "ip_missing", "ip_patcher.absent"])
def test_a_failing_patcher_is_logged_and_never_fails_the_import(modules, caplog, patcher):
    importpatch.add("ip_target", patcher)
    with caplog.at_level(logging.WARNING, logger="importpatch"):
        import ip_target

    assert ip_target.VALUE == 41
    assert [r.getMessage() for r in caplog.records] == [f"patcher {patcher} for module ip_target failed"]


def test_one_failing_patcher_does_not_stop_the_next(modules, caplog):
    importpatch.add("ip_target", "ip_patcher.boom")
    importpatch.add("ip_target", "ip_patcher.mark")
    with caplog.at_level(logging.WARNING, logger="importpatch"):
        import ip_target

    assert ip_target.PATCHED == 41


def test_remove_one_patcher_or_all(modules):
    importpatch.add("ip_target", "ip_patcher.mark")
    importpatch.add("ip_target", "ip_patcher")
    importpatch.remove("ip_target", "ip_patcher")
    assert importpatch.patches()["ip_target"] == ("ip_patcher.mark",)
    importpatch.remove("ip_target")
    assert "ip_target" not in importpatch.patches()
    importpatch.remove("never-registered")
    import ip_target

    assert not hasattr(ip_target, "PATCHED")


def test_an_unregistered_module_is_left_to_the_other_finders(modules):
    importpatch.add("ip_other", "ip_patcher.mark")
    import ip_target

    assert "importpatch" not in repr(ip_target.__spec__.loader)


def test_a_missing_module_still_raises_modulenotfounderror(modules):
    importpatch.add("ip_nowhere", "ip_patcher.mark")
    with pytest.raises(ModuleNotFoundError):
        import ip_nowhere  # noqa: F401


# ---- configuration file -------------------------------------------------------------


CONFIG = """
# patchers per module
[csv]
a.f
b = true

; another module
[urllib.request]
pkg.mod.patch = Off
[csv]
c.d.e.f
"""


def test_config_sections_list_patchers_with_an_optional_boolean(tmp_path):
    path = tmp_path / "pyimportpatch.cfg"
    path.write_text(CONFIG, encoding="utf-8")
    assert importpatch._read_config(str(path)) == [
        ("csv", "a.f", True),
        ("csv", "b", True),
        ("urllib.request", "pkg.mod.patch", False),
        ("csv", "c.d.e.f", True),
    ]
    assert importpatch._read_config(str(tmp_path / "missing.cfg")) == []


@pytest.mark.parametrize(
    "text, message",
    [
        ("a.f\n[csv]\nb\n", ":1: expected [module]"),
        ("[csv]\na.f extra\nb\n", ":2: expected [module]"),
        ("[csv]\na.f = maybe\nb\n", ":2: 'maybe' is not a boolean"),
        ("[csv]\na.f =\nb\n", ":2: '' is not a boolean"),
        ("[]\nb\n", ":1: empty section name"),
    ],
)
def test_a_bad_config_line_is_logged_with_its_place(tmp_path, caplog, text, message):
    path = tmp_path / "pyimportpatch.cfg"
    path.write_text(text, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="importpatch"):
        entries = importpatch._read_config(str(path))
    assert entries in ([("csv", "b", True)], [])
    assert str(path) + message in caplog.text


def test_an_undecodable_config_is_logged(tmp_path, caplog):
    path = tmp_path / "pyimportpatch.cfg"
    path.write_bytes(b"[csv]\ncaf\xe9:f\n")
    with caplog.at_level(logging.WARNING, logger="importpatch"):
        assert importpatch._read_config(str(path)) == []
    assert "cannot read" in caplog.text and str(path) in caplog.text


def test_later_sources_enable_and_disable_earlier_ones():
    entries = [
        ("csv", "from.entry:point", True),
        ("csv", "system:one", True),
        ("json", "system:two", True),
        ("csv", "from.entry:point", False),
        ("json", "system:two", False),
        ("json", "system:two", True),
        ("csv", "never:added", False),
    ]
    assert importpatch._merge(entries) == [("csv", "system:one"), ("json", "system:two")]


def test_config_locations(monkeypatch, tmp_path):
    files = [str(tmp_path / "a.cfg"), str(tmp_path / "b.cfg")]
    monkeypatch.setenv("IMPORTPATCH_CONFIG", os.pathsep.join(files + [""]))
    assert importpatch._config_paths() == files
    monkeypatch.setenv("IMPORTPATCH_CONFIG", "")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert importpatch._config_paths() == [str(tmp_path / "pyimportpatch.cfg")]


def test_system_config_locations(monkeypatch, tmp_path):
    files = [str(tmp_path / "s1.cfg"), str(tmp_path / "s2.cfg")]
    monkeypatch.setenv("IMPORTPATCH_SYSTEM_CONFIG", os.pathsep.join(files))
    assert importpatch._system_config_paths() == files
    monkeypatch.delenv("IMPORTPATCH_SYSTEM_CONFIG")
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    expected = str(tmp_path / "pyimportpatch.cfg") if os.name == "nt" else "/etc/pyimportpatch.cfg"
    assert importpatch._system_config_paths() == [expected]


@pytest.mark.parametrize("value, disabled", [("1", True), ("On", True), ("", False), ("0", False), ("no", False)])
def test_disable_values(monkeypatch, value, disabled):
    monkeypatch.setenv("IMPORTPATCH_DISABLE", value)
    assert importpatch._disabled() is disabled


def test_a_non_boolean_disable_value_is_logged(monkeypatch, caplog):
    monkeypatch.setenv("IMPORTPATCH_DISABLE", "maybe")
    with caplog.at_level(logging.WARNING, logger="importpatch"):
        assert importpatch._disabled() is False
    assert "IMPORTPATCH_DISABLE" in caplog.text


def test_the_entry_point_section_is_parsed():
    text = (
        "[console_scripts]\ntool = a:main\n\n"
        "# comment\n[importpatch]\ncsv = pkg.mod.patch [extra]\n; note\nurllib.request=pkg.mod\n"
        "[other]\nx = y:z\n"
    )
    assert importpatch._parse_group(text) == [("csv", "pkg.mod.patch"), ("urllib.request", "pkg.mod")]


def test_entry_points_are_read_from_dist_info_once_per_distribution(tmp_path, monkeypatch):
    for directory in ("a", "b"):
        info = tmp_path / directory / "ip_dist-1.0.dist-info"
        info.mkdir(parents=True)
        (info / "entry_points.txt").write_text(f"[importpatch]\ncsv = from_{directory}:f\n", encoding="utf-8")
    other = tmp_path / "a" / "plain-2.0.dist-info"
    other.mkdir()
    monkeypatch.setattr("sys.path", [str(tmp_path / "a"), str(tmp_path / "b"), str(tmp_path / "missing")])
    assert importpatch._entry_points() == [("csv", "from_a.f")]


def test_inject_is_bootstrap():
    assert importpatch.inject is importpatch.bootstrap
