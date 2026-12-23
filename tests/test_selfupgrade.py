"""How corral was installed, and the newest version that install can get (DEC-43)."""

from __future__ import annotations

import itertools
import json

import pytest

from corral import selfupgrade
from corral.harnesses import _fetch_json
from corral.selfupgrade import LookupFailed
from tests import install_layouts as layouts


def test_homebrew(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "none"))
    install = layouts.homebrew(tmp_path).detect()
    assert install.via == "homebrew"
    assert install.commands == (
        ("brew", "update"),
        ("brew", "upgrade", "chocs-cat/tap/corral-herdr"),
    )
    # The keg goes away with the upgrade; this link moves to the new one.
    top = tmp_path.resolve()
    assert install.ask[0] == str(top / "opt/corral-herdr/bin/corral")

    # Another Homebrew on PATH doesn't have this install.
    for prefix in (top, tmp_path / "other"):
        (prefix / "bin").mkdir(parents=True)
        (prefix / "bin/brew").write_text("")
        (prefix / "bin/brew").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "other/bin"))
    assert layouts.Layout(tmp_path / "Cellar/corral-herdr/0.17.0/libexec").detect().commands[0] == (
        str(top / "bin/brew"),
        "update",
    )


def test_uv_tool(tmp_path):
    at = layouts.uv_tool(tmp_path)
    install = at.detect()
    assert (install.via, install.commands) == ("uv", (("uv", "tool", "upgrade", "corral-herdr"),))
    assert install.ask[0] == str(at.prefix / "bin/corral")
    # As uv has it now, or it would upgrade another one, or move the command.
    where = {"UV_TOOL_DIR": str(at.prefix.parent), "UV_TOOL_BIN_DIR": str(tmp_path / "bin")}
    assert install.env == where
    (at.prefix / "uv-receipt.toml").write_text("[tool]\n")
    assert at.detect().env == {"UV_TOOL_DIR": str(at.prefix.parent)}
    other = layouts.uv_tool(tmp_path, "textual-dev").detect()
    assert other.via is None
    assert "textual-dev" in other.reason


def test_pipx(tmp_path, monkeypatch):
    install = layouts.pipx(tmp_path).detect()
    assert (install.via, install.commands) == ("pipx", (("pipx", "upgrade", "corral-herdr"),))
    assert install.env == {"PYTHONSAFEPATH": "1", "PIPX_HOME": str(tmp_path / "pipx")}
    # `pipx install --suffix @old` names the environment, and the upgrade takes that name.
    install = layouts.pipx(tmp_path, "corral-herdr@old").detect()
    assert install.commands == (("pipx", "upgrade", "corral-herdr@old"),)
    monkeypatch.setenv("PIPX_GLOBAL_HOME", str(tmp_path / "pipx"))
    install = layouts.pipx(tmp_path, "corral-herdr@all").detect()
    assert install.commands == (("pipx", "upgrade", "--global", "corral-herdr@all"),)
    assert install.env == {"PYTHONSAFEPATH": "1", "PIPX_GLOBAL_HOME": str(tmp_path / "pipx")}

    injected = layouts.pipx(tmp_path, "ipython", package="ipython").detect()
    assert injected.via is None
    assert "ipython" in injected.reason
    once = layouts.pipx(tmp_path, "0a1b2c", venvs="cache").detect()
    assert once.via is None
    assert "pipx run" in once.reason
    assert "(cd / && pipx install corral-herdr)" in once.reason  # not in a project's folder


def test_pip(tmp_path, monkeypatch):
    at = layouts.environment(tmp_path / "venv", "pip\n")
    python = str(at.python)
    install = at.detect()
    assert install.via == "pip"
    assert install.commands == (
        (python, "-P", "-m", "pip", "install", "--upgrade", "corral-herdr"),
    )
    assert install.ask[0] == python
    monkeypatch.setattr("site.getusersitepackages", lambda: str(at.package.parent.resolve()))
    install = selfupgrade.detect_in(at.prefix, at.package.resolve(), at.python)
    assert "--user" in install.commands[0]


@pytest.mark.parametrize(
    ("installer", "direct_url", "reason"),
    [
        ("uv", {"url": "file:///src/corral", "dir_info": {"editable": True}}, "editable"),
        ("pip", {"url": "file:///src/corral", "dir_info": {}}, "/src/corral"),
        ("pip", {"url": "file:///dl/c.whl", "archive_info": {}}, "/dl/c.whl"),
        ("pip", {"url": "https://example.org/c.whl", "archive_info": {}}, "https://example.org"),
        ("uv", {"url": "https://example.org/c", "vcs_info": {"vcs": "git"}}, "from git"),
        ("pip", "not json", "can't be read"),
        ("uv", None, "(cd / && uv pip install --python "),  # and `uvx`
        ("debian", None, "debian"),
        (None, None, "nothing says"),
    ],
)
def test_not_recognized(tmp_path, installer, direct_url, reason):
    install = layouts.environment(tmp_path / "env", installer, direct_url).detect()
    assert install.via is None
    assert install.commands == ()
    assert reason in install.reason


def test_a_uv_tool_installed_from_a_path(tmp_path):
    at = layouts.uv_tool(tmp_path, direct_url={"url": "file:///src/corral", "dir_info": {}})
    assert at.detect().via is None


def test_the_running_corral_is_what_counts(tmp_path, monkeypatch):
    """The tests' own is editable; one found on PATH doesn't matter."""
    assert "editable" in selfupgrade.detect().reason
    package = tmp_path / "copy/corral"
    package.mkdir(parents=True)
    monkeypatch.setattr("sys.path", [str(tmp_path)])
    install = selfupgrade.detect_in(tmp_path, package, tmp_path / "python")
    assert "source files" in install.reason
    monkeypatch.setattr("sys.path", [str(layouts.uv_tool(tmp_path).package.parent)])
    install = selfupgrade.detect_in(tmp_path, package, tmp_path / "python")
    assert install.via is None


def release(requires: object = ">=3.11", yanked: bool = False) -> list[dict]:
    return [{"requires_python": requires, "yanked": yanked}]


@pytest.fixture
def answer(monkeypatch):
    """What each URL answers."""
    urls: dict[str, str] = {}
    monkeypatch.setattr(selfupgrade, "_fetch", lambda url: urls[url])
    return urls


@pytest.fixture
def pip_install(tmp_path):
    return layouts.environment(tmp_path / "venv", "pip").detect()


def test_newest_on_pypi(answer, pip_install):
    releases = {
        "0.9.0": release(),
        "0.18.0": release(),
        "0.17.2": release(),
        "0.19.0": release(yanked=True),
        "0.20.0": release(">=3.99"),
        "0.21.0": release("a newer one"),
        "0.22.0rc1": release(),
        "0.23.0.dev1": release(),
        "0.24.0": [],
        "0.25.0": release(yanked=True) + release(">=3.99"),
    }
    answer[selfupgrade.PYPI_URL] = json.dumps({"releases": releases})
    assert selfupgrade.latest(pip_install) == "0.18.0"


@pytest.mark.parametrize("text", ["<html>", "[]", "{}", '{"releases": {"1.0": 3}}'])
def test_pypi_answers_something_else(answer, pip_install, text):
    answer[selfupgrade.PYPI_URL] = text
    with pytest.raises(LookupFailed):
        selfupgrade.latest(pip_install)


def test_newest_in_the_tap(answer, tmp_path):
    install = layouts.homebrew(tmp_path).detect()
    answer[selfupgrade.FORMULA_URL] = """\
class CorralHerdr < Formula
  homepage "https://github.com/chocs-cat/corral"
  url "https://files.pythonhosted.org/packages/6e/66/8b/corral_herdr-0.18.0.tar.gz"
  sha256 "78"

  resource "textual" do
    url "https://files.pythonhosted.org/packages/aa/textual-8.2.8.tar.gz"
"""
    assert selfupgrade.latest(install) == "0.18.0"
    answer[selfupgrade.FORMULA_URL] = "404: Not Found"
    with pytest.raises(LookupFailed):
        selfupgrade.latest(install)


def test_no_test_reaches_the_network(tmp_path, pip_install):
    """Nothing is stubbed here but what conftest.py blocks for every test."""
    for install in (pip_install, layouts.homebrew(tmp_path).detect()):
        with pytest.raises(LookupFailed, match="couldn't reach"):
            selfupgrade.latest(install)
    assert _fetch_json("https://pypi.org") is None


@pytest.mark.parametrize(
    ("requires", "ok"),
    [
        (None, True),
        ("", True),
        (">=3.11", True),
        (">=3.11, <4", True),
        (">3.12", True),  # 3.12.4 is newer than 3.12
        (">3.12.4", False),
        ("<3.12", False),
        ("<=3.12", False),
        ("~=3.11", True),
        ("~=3.11.2", False),
        ("==3.12.*", True),
        ("!=3.12.*", False),
        ("!=3.12.4", False),
        ("==3.12", False),
        (">=3.11,!=3.12.1", True),
        ("===3.12.4", False),
        (">=3.x", False),
        (">=3.11.*", False),
        (3, False),
    ],
)
def test_requires_python(requires, ok):
    assert selfupgrade._python_ok(requires, (3, 12, 4)) is ok


def test_version_order():
    ordered = ["0.9.0", "0.18.0.dev1", "0.18.0", "0.18.0.post1", "0.18.1", "0.18.10", "1.0"]
    pairs = list(itertools.pairwise(ordered))
    assert all(selfupgrade.is_newer(b, a) for a, b in pairs)
    assert not any(selfupgrade.is_newer(a, b) for a, b in pairs)
    assert not selfupgrade.is_newer("1.0.0", "1.0")
