"""Lays out an installed corral as Homebrew, uv, pipx and pip leave it (seen
with uv 0.11.29, pipx 1.16.0 and pip 26.3), for the tests of `corral upgrade`."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from corral import selfupgrade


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

    def detect(self) -> selfupgrade.Install:
        return selfupgrade.detect_in(self.prefix, self.package, self.python)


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


def uv_tool(top: Path, tool: str = "corral-herdr", direct_url: object = None) -> Layout:
    at = environment(top / "uv/tools" / tool, "uv", direct_url)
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
