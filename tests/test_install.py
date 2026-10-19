"""The installed wheel, in real interpreters: importpatch.pth runs bootstrap(),
entry points patch modules in programs that never import the patcher, and
nothing is printed or broken by the hook. The uninstall test runs last."""

import os

PATCHED = "import csv; print(getattr(csv, 'PATCHED_BY', None))"


def test_the_pth_file_is_installed(interpreter):
    assert (interpreter.site_packages() / "importpatch.pth").is_file()


def test_an_entry_point_patches_a_module_the_program_imports(interpreter):
    result = interpreter.run(PATCHED)
    assert (result.stdout.strip(), result.stderr) == ("ip_helper", "")
    result = interpreter.run("import urllib.request as u, sys; print(u.PATCHED_BY, 'ip_helper' in sys.modules)")
    assert result.stdout.split() == ["ip_helper", "True"]


def test_an_idle_interpreter_prints_nothing(interpreter):
    result = interpreter.run("pass")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_a_stale_config_entry_is_logged_and_the_import_works(interpreter):
    config = interpreter.write_config({"csv": ["missing_pkg.sub.f"]})
    result = interpreter.run(PATCHED, IMPORTPATCH_CONFIG=str(config))
    assert result.returncode == 0
    assert result.stdout.strip() == "ip_helper"
    assert "patcher missing_pkg.sub.f for module csv failed" in result.stderr


def test_the_config_file_adds_patchers(interpreter):
    config = interpreter.write_config({"csv": ["ip_helper.mark"], "json": ["ip_helper.mark"]})
    result = interpreter.run("import json; print(json.PATCHED_BY)", IMPORTPATCH_CONFIG=str(config))
    assert (result.stdout.strip(), result.stderr) == ("ip_helper", "")


def test_the_default_config_location_is_read(interpreter):
    target = interpreter.config_home / "pyimportpatch.cfg"
    target.write_text("[json]\nip_helper.mark\n", encoding="utf-8")
    try:
        result = interpreter.run("import json; print(json.PATCHED_BY)")
        assert result.stdout.strip() == "ip_helper"
        isolated = interpreter.run("import json; print(getattr(json, 'PATCHED_BY', None))", "-I")
        assert isolated.stdout.strip() == "None"
    finally:
        target.unlink()


def test_the_system_file_then_the_user_file_override_the_entry_points(interpreter):
    system = interpreter.write_config({"csv": ["ip_helper.mark = false"], "json": ["ip_helper.mark"]}, "system.cfg")
    code = "import csv, json; print(getattr(csv, 'PATCHED_BY', None), getattr(json, 'PATCHED_BY', None))"
    try:
        result = interpreter.run(code)
        assert (result.stdout.split(), result.stderr) == (["None", "ip_helper"], "")
        user = interpreter.write_config({"csv": ["ip_helper.mark = on"], "json": ["ip_helper.mark = 0"]})
        result = interpreter.run(code, IMPORTPATCH_CONFIG=str(user))
        assert (result.stdout.split(), result.stderr) == (["ip_helper", "None"], "")
        isolated = interpreter.run(code, "-I", IMPORTPATCH_CONFIG=str(user))
        assert isolated.stdout.split() == ["None", "ip_helper"]
    finally:
        system.unlink()


def test_several_user_files_are_applied_in_order(interpreter):
    first = interpreter.write_config({"json": ["ip_helper.mark"]}, "first.cfg")
    second = interpreter.write_config({"json": ["ip_helper.mark = no"]}, "second.cfg")
    code = "import json; print(getattr(json, 'PATCHED_BY', None))"
    result = interpreter.run(code, IMPORTPATCH_CONFIG=os.pathsep.join([str(first), str(second)]))
    assert result.stdout.strip() == "None"
    result = interpreter.run(code, IMPORTPATCH_CONFIG=os.pathsep.join([str(second), str(first)]))
    assert result.stdout.strip() == "ip_helper"


def test_isolated_mode_keeps_entry_points_but_skips_the_config(interpreter):
    config = interpreter.write_config({"json": ["ip_helper.mark"]})
    result = interpreter.run(
        "import csv, json; print(csv.PATCHED_BY, getattr(json, 'PATCHED_BY', None))", "-I", IMPORTPATCH_CONFIG=str(config)
    )
    assert result.stdout.split() == ["ip_helper", "None"]


def test_importpatch_disable_turns_the_hook_off(interpreter):
    result = interpreter.run(PATCHED, IMPORTPATCH_DISABLE="1")
    assert (result.stdout.strip(), result.stderr) == ("None", "")


def test_zz_uninstall_leaves_nothing_behind(interpreter):
    interpreter.pip("uninstall", "-y", "importpatch")
    assert not (interpreter.site_packages() / "importpatch.pth").exists()
    result = interpreter.run(PATCHED)
    assert (result.stdout.strip(), result.stderr) == ("None", "")
