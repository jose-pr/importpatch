import os
import subprocess
import sys
import textwrap
import venv
from pathlib import Path

import pytest

import importpatch

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """Restore importpatch's registry and sys.meta_path afterwards, and drop the
    test's ``ip_*`` modules;
    ``tmp_path`` is put first on sys.path for the test's own modules."""
    registry = {target: list(patchers) for target, patchers in importpatch._registry.items()}
    meta_path = list(sys.meta_path)
    modules = set(sys.modules)
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    importpatch._registry.clear()
    importpatch._registry.update(registry)
    sys.meta_path[:] = meta_path
    for name in set(sys.modules) - modules:
        if name.startswith("ip_"):
            del sys.modules[name]


def write_module(directory: Path, name: str, source: str) -> Path:
    path = directory.joinpath(*name.split(".")).with_suffix(".py")
    path.parent.mkdir(parents=True, exist_ok=True)
    for parent in path.parents:
        if parent == directory:
            break
        parent.joinpath("__init__.py").touch()
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def config_text(patchers: "dict[str, list[str]]") -> str:
    return "".join(f"[{target}]\n" + "".join(p + "\n" for p in found) for target, found in patchers.items())


class Interpreter:
    """A throwaway virtual environment with the built wheel installed."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        self.config_home = root / "config-home"
        self.config_home.mkdir()

    def site_packages(self) -> Path:
        out = self.run("import sysconfig; print(sysconfig.get_paths()['purelib'])")
        return Path(out.stdout.strip())

    def env(self, **extra: str) -> "dict[str, str]":
        env = {k: v for k, v in os.environ.items() if not k.startswith(("IMPORTPATCH_", "PYTHON"))}
        env.update(APPDATA=str(self.config_home), XDG_CONFIG_HOME=str(self.config_home))
        env.update(IMPORTPATCH_SYSTEM_CONFIG=str(self.root / "system.cfg"))
        env.update(extra)
        return env

    def run(self, code: str, *flags: str, **env: str) -> "subprocess.CompletedProcess[str]":
        return subprocess.run(
            [str(self.python), *flags, "-c", code],
            capture_output=True,
            text=True,
            timeout=120,
            env=self.env(**env),
            cwd=str(self.root),
        )

    def pip(self, *args: str) -> None:
        subprocess.run([str(self.python), "-m", "pip", "--disable-pip-version-check", "-q", *args], check=True, env=self.env())

    def install_helper(self, name: str, entry_points: "dict[str, str]", source: str) -> None:
        """A distribution with ``importpatch`` entry points, written directly
        into site-packages."""
        site = self.site_packages()
        write_module(site, name, source)
        info = site / f"{name}-1.0.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n", encoding="utf-8")
        lines = ["[importpatch]"] + [f"{target} = {value}" for target, value in entry_points.items()]
        (info / "entry_points.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def write_config(self, patchers: "dict[str, list[str]]", name: str = "pyimportpatch.cfg") -> Path:
        path = self.root / name
        path.write_text(config_text(patchers), encoding="utf-8")
        return path


@pytest.fixture(scope="session")
def interpreter(tmp_path_factory):
    dist = tmp_path_factory.mktemp("dist")
    subprocess.run([sys.executable, "-m", "build", "--wheel", "-o", str(dist), str(ROOT)], check=True, capture_output=True)
    wheel = next(dist.glob("importpatch-*.whl"))
    root = tmp_path_factory.mktemp("venv")
    venv.create(root, with_pip=True)
    env = Interpreter(root)
    env.pip("install", "--no-deps", str(wheel))
    env.install_helper(
        "ip_helper",
        {"csv": "ip_helper:mark", "urllib.request": "ip_helper:mark"},
        """
        def mark(module):
            module.PATCHED_BY = "ip_helper"
        """,
    )
    return env
