"""Lays out an installed corral as Homebrew, uv, pipx and pip leave it (seen
with uv 0.11.29, pipx 1.16.0 and pip 26.3), and stub installers, for the tests
of upgrading corral."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from catkit_py import selfupgrade
from catkit_py.selfupgrade import Install

from corral import __version__, releases

NEW = "99.1.0"
LIB = f"python{sys.version_info[0]}.{sys.version_info[1]}"  # of the Python running the tests
ROUTES = ["brewed", "uv", "pipx", "pip"]  # the fixtures in conftest.py


@dataclass
class Layout:
    prefix: Path  # the environment
    lib: str = "python3.13"

    @property
    def package(self) -> Path:
        return self.prefix / "lib" / self.lib / "site-packages" / "corral"

    @property
    def python(self) -> Path:
        return self.prefix / "bin" / "python"

    def detect(self) -> Install:
        folder = self.package.parent
        return selfupgrade._detect_in(releases.TOOL, self.prefix, folder, self.python, [folder])


def environment(
    prefix: Path, installer: str | None, direct_url: object = None, lib: str = "python3.13"
) -> Layout:
    at = Layout(prefix, lib)
    at.package.mkdir(parents=True)
    (at.package / "__init__.py").write_text("")
    info = at.package.parent / "corral_herdr-0.17.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.4\nName: corral-herdr\nVersion: 0.17.0\n")
    if installer is not None:
        (info / "INSTALLER").write_text(installer)
    if direct_url is not None:
        text = direct_url if isinstance(direct_url, str) else json.dumps(direct_url)
        (info / "direct_url.json").write_text(text)
    return at


def homebrew(top: Path, lib: str = "python3.13") -> Layout:
    # Homebrew runs pip on the unpacked sdist, so pip notes a local path.
    built = {"url": "file:///private/tmp/corral-herdr-1/corral_herdr-0.17.0", "dir_info": {}}
    return environment(top / "Cellar/corral-herdr/0.17.0/libexec", "brew", built, lib)


def uv_tool(
    top: Path,
    tool: str = "corral-herdr",
    direct_url: object = None,
    lib: str = "python3.13",
) -> Layout:
    at = environment(top / "uv/tools" / tool, "uv", direct_url, lib)
    others = "" if tool == "corral-herdr" else f'{{ name = "{tool}" }}, '
    (at.prefix / "uv-receipt.toml").write_text(
        f'[tool]\nrequirements = [{others}{{ name = "corral-herdr" }}]\n'
        f'entrypoints = [{{ name = "corral", install-path = "{top}/bin/corral" }}]\n'
    )
    return at


def pipx(
    top: Path,
    name: str = "corral-herdr",
    package: str = "corral-herdr",
    venvs: str = "venvs",
    lib: str = "python3.13",
) -> Layout:
    at = environment(top / "pipx" / venvs / name, "uv", lib=lib)  # pipx can use uv
    (at.prefix / "pipx_metadata.json").write_text(
        json.dumps({"main_package": {"package": package, "package_or_url": package}})
    )
    return at


@dataclass
class Machine:
    """A stub logs its argv and exits as told; the last command of an upgrade
    also writes the version the installed corral then says."""

    top: Path
    bin: Path

    def script(self, path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def installer(self, path: Path, then: str = "", code: int = 0, first: str = "") -> None:
        """`first` comes before it logs that it ran."""
        log = f'echo "$(basename "$0") $*" >> "{self.top}/log"\necho "installer output"'
        log += f'\npwd -P >> "{self.top}/folders"'
        self.script(path, f"{first}\n{log}\n{then}\nexit {code}")

    def installed(self, path: Path) -> None:
        """The installed corral's command."""
        self.says(__version__)
        self.script(path, f'echo "corral $(cat "{self.top}/version")"')

    def says(self, version: str) -> None:
        (self.top / "version").write_text(version)

    @property
    def sets_new(self) -> str:
        return f'echo {NEW} > "{self.top}/version"'

    @property
    def runs(self) -> list[str]:
        log = self.top / "log"
        return log.read_text().splitlines() if log.exists() else []

    @property
    def folders(self) -> list[str]:
        """Where each of the `runs` ran."""
        return (self.top / "folders").read_text().splitlines()


def real_python(at: Layout) -> None:
    """Gives the layout's environment a Python that runs."""
    python = Path(sys.executable).resolve()
    at.python.parent.mkdir(exist_ok=True)
    at.python.symlink_to(python)
    (at.prefix / "pyvenv.cfg").write_text(f"home = {python.parent}\n")
