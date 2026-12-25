# /// script
# requires-python = ">=3.11"
# dependencies = ["packaging>=24"]
# ///
"""Write corral's Homebrew formula for a version published on PyPI.

    git worktree add --detach ../corral-v0.5.1 v0.5.1
    uv run --script scripts/formula.py 0.5.1 --root ../corral-v0.5.1 > corral-herdr.rb

The formula builds from the PyPI sdist, with a `resource` for each runtime
dependency at the version `uv.lock` pins, so Homebrew installs what CI tested.
`--root` is a checkout of the release's tag (default: the checkout this script
is in): the lock comes from there, and the script refuses when its
`pyproject.toml` has another version. The template is this script's own, so a
fix to it applies when an older version's formula is redone. Each pin's URL and
hash come from PyPI: its pure-Python wheel, the file CI installed, so Homebrew
doesn't build it and its build tools from source, or its sdist when it has no
such wheel. A dependency whose markers hold on neither macOS nor Linux is left
out. Unlike `brew update-python-resources`, this doesn't skip
uploads under a day old, so it works right after a release. The release
workflow runs it after publishing; `--wait` retries while PyPI doesn't have the
version yet.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

PACKAGE = "corral-herdr"
PYTHON = "3.14"  # Homebrew's newest; the formula depends on python@PYTHON
PYPI = "https://pypi.org/pypi"
ROOT = Path(__file__).resolve().parent.parent
# The wheels Homebrew installs as they are: its Virtualenv#pip_install has this
# test, and builds anything else as a source tree.
PURE_WHEEL = re.compile(r"[.-]py3[^-]*-none-any\.whl$")

TEMPLATE = """\
class CorralHerdr < Formula
  include Language::Python::Virtualenv

  desc "Round up your projects into herdr workspaces"
  homepage "https://github.com/chocs-cat/corral"
  url "{url}"
  sha256 "{sha256}"
  license "MIT"

  depends_on "python@{python}"

  conflicts_with "corral", because: "both install a `corral` binary"
{resources}
  def install
    virtualenv_install_with_resources
  end

  def caveats
    <<~EOS
      corral drives herdr (https://herdr.dev), which is not installed as a
      dependency so that installing corral never upgrades a running herdr:
        brew install herdr

      Its utility tab runs yazi (a file manager) and lazygit (a git UI) when
      they're installed. `corral tools` shows their status, and
        corral tools install
      installs the missing ones.
    EOS
  end

  test do
    assert_match version.to_s, shell_output("#{{bin}}/corral --version")
    (testpath/"Code/demo/.git").mkpath
    ENV["XDG_CONFIG_HOME"] = testpath/"config"
    assert_match "sonnet", shell_output("#{{bin}}/corral models")
    projects = shell_output("#{{bin}}/corral ls --json --root #{{testpath}}/Code")
    assert_match "\\"project\\": \\"demo\\"", projects
  end
end
"""

RESOURCE = """
  resource "{name}" do
    url "{url}"
    sha256 "{sha256}"
  end
"""


@dataclass(frozen=True)
class Download:
    name: str
    url: str
    sha256: str


def render(package: Download, resources: list[Download], python: str = PYTHON) -> str:
    """The formula's text; resources in the alphabetical order brew audit wants."""
    blocks = "".join(
        RESOURCE.format(name=r.name, url=r.url, sha256=r.sha256)
        for r in sorted(resources, key=lambda r: r.name)
    )
    return TEMPLATE.format(url=package.url, sha256=package.sha256, python=python, resources=blocks)


def release_files(name: str, version: str, *, wait: float = 0) -> list[dict]:
    """A release's files on PyPI, retrying for up to `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        try:
            with urllib.request.urlopen(f"{PYPI}/{name}/{version}/json", timeout=30) as r:
                return json.load(r)["urls"]
        except urllib.error.HTTPError as e:
            if e.code != 404 or time.monotonic() >= deadline:
                raise SystemExit(f"formula.py: {name} {version} isn't on PyPI ({e.code})") from e
            time.sleep(10)


def pick(name: str, version: str, files: list[dict], *, wheel: bool) -> Download:
    """The file to install: the sdist, or with `wheel` a pure-Python wheel if there is one."""
    wheels = [f for f in files if wheel and PURE_WHEEL.search(f["filename"])]
    sdists = [f for f in files if f["packagetype"] == "sdist"]
    for f in wheels + sdists:
        return Download(canonicalize_name(name), f["url"], f["digests"]["sha256"])
    kind = "pure-Python wheel or sdist" if wheel else "sdist"
    raise SystemExit(f"formula.py: {name} {version} has no {kind} on PyPI")


def checkout_version(root: Path = ROOT) -> str:
    """The version in the working tree's pyproject.toml."""
    with (root / "pyproject.toml").open("rb") as f:
        return tomllib.load(f)["project"]["version"]


def pins(root: Path = ROOT) -> list[Requirement]:
    """The runtime dependencies `uv.lock` pins, for every platform."""
    r = subprocess.run(
        ["uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes",
         "--no-header", "--no-annotate"],
        cwd=root, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if r.returncode != 0:
        raise SystemExit(f"formula.py: can't read the pins from uv.lock:\n{r.stderr}")
    return [Requirement(line) for line in r.stdout.splitlines() if line.strip()]


def needed(req: Requirement, python: str) -> bool:
    """Whether a pin applies on macOS or Linux under the formula's Python."""
    if req.marker is None:
        return True
    return any(
        Marker(str(req.marker)).evaluate(
            {
                "sys_platform": platform,
                "platform_system": system,
                "python_version": python,
                "python_full_version": f"{python}.0",
            }
        )
        for platform, system in (("darwin", "Darwin"), ("linux", "Linux"))
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write corral's Homebrew formula.")
    parser.add_argument("version", help="a version of corral-herdr published on PyPI")
    parser.add_argument("--python", default=PYTHON, help=f"the formula's Python (default {PYTHON})")
    parser.add_argument("--wait", type=float, default=0, help="seconds to wait for PyPI")
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="a checkout of the release's tag (default: this)"
    )
    args = parser.parse_args(argv)

    if (here := checkout_version(args.root)) != args.version:
        raise SystemExit(f"formula.py: {args.root} is {here}, not {args.version}")
    # corral itself stays an sdist: `corral upgrade` reads the version from its name.
    files = release_files(PACKAGE, args.version, wait=args.wait)
    package = pick(PACKAGE, args.version, files, wheel=False)
    resources = []
    for req in pins(args.root):
        if not needed(req, args.python):
            continue
        (spec,) = req.specifier
        files = release_files(req.name, spec.version)
        resources.append(pick(req.name, spec.version, files, wheel=True))
    sys.stdout.write(render(package, resources, args.python))
    return 0


if __name__ == "__main__":
    sys.exit(main())
