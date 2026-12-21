"""Stub `claude` and `codex` executables for the plugin tests (DEC-33).

Each keeps its plugin state in a JSON file and answers the plugin commands
corral runs the way the real one does (the JSON shapes come from Claude Code
2.1 and Codex 0.179), logging its argv. PATH holds only the stubs, so a
harness left out is missing however the machine is set up."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

STUB = f"""#!{sys.executable}
import json, os, sys
name = os.path.basename(sys.argv[0])
path = os.path.join(os.environ["STUB_HARNESS_DIR"], name + ".json")
with open(path) as f:
    st = json.load(f)
args = sys.argv[1:]
st["log"].append(args)

def done(code=0, out=""):
    with open(path, "w") as f:
        json.dump(st, f)
    sys.stdout.write(out)
    sys.exit(code)

def fail(what):
    if what in st["fail"]:
        sys.stderr.write(what + " failed\\n")
        done(1)

def installed_version():
    m = st["market"]
    return (m["ref"] or "v9.9.9").lstrip("v") if m else None

if args[:1] != ["plugin"]:
    done(2)
args = args[1:]
if args[:2] == ["marketplace", "list"]:
    fail("list")
    m = st["market"]
    local = bool(m) and m["source"].startswith("/")
    if name == "claude":
        if local:
            rows = [{{"name": "corral", "source": "directory", "path": m["source"],
                      "installLocation": m["source"]}}]
        else:
            rows = [] if not m else [{{"name": "corral", "source": "github", "repo": m["source"],
                                       **({{"ref": m["ref"]}} if m["ref"] else {{}})}}]
        done(0, json.dumps(rows))
    if local:
        src = {{"sourceType": "local", "source": m["source"]}}
    elif m:
        src = {{"sourceType": "git", "source": "https://github.com/" + m["source"] + ".git"}}
    rows = [] if not m else [{{"name": "corral", "root": "/x", "marketplaceSource": src}}]
    done(0, json.dumps({{"marketplaces": rows}}))
if args[:1] == ["list"]:
    fail("list")
    v = st["plugin"]
    if name == "claude":
        rows = [{{"id": "other@x", "version": "1", "scope": "user", "enabled": True}}]
        if v:
            rows.append({{"id": "corral@corral", "version": v, "scope": "user", "enabled": True}})
        done(0, json.dumps(rows))
    rows = [] if not v else [{{"pluginId": "corral@corral", "version": v, "installed": True,
                               "enabled": True}}]
    done(0, json.dumps({{"installed": rows, "available": []}}))
if args[:2] == ["marketplace", "add"]:
    fail("add")
    if st["market"]:
        done(1)  # both harnesses refuse a marketplace that is already added
    src, ref = args[2], None
    if "#" in src:
        src, ref = src.split("#", 1)
    if "--ref" in args:
        ref = args[args.index("--ref") + 1]
    st["market"] = {{"source": src, "ref": ref}}
    done(0, "{{}}")
if args[:2] == ["marketplace", "remove"]:
    st["market"] = None
    if name == "claude" and st["remove_uninstalls"]:
        st["plugin"] = None
    done(0)
if args[:1] in (["install"], ["add"]):
    fail("install")
    if not st["market"]:
        done(1)
    # Claude Code leaves an installed plugin at its version, and exits 0.
    if name == "codex" or not st["plugin"]:
        st["plugin"] = installed_version()
    done(0, "{{}}")
if args[:1] == ["update"] and name == "claude":
    fail("update")
    if not st["market"] or not st["plugin"]:
        done(1)
    st["plugin"] = installed_version()
    done(0)
done(2)
"""


@dataclass
class Stubs:
    dir: Path

    def install(
        self,
        name: str,
        *,
        source: str | None = None,
        ref: str | None = None,
        plugin: str | None = None,
        fail: tuple[str, ...] = (),
        remove_uninstalls: bool = False,
    ) -> None:
        """Put a stub `name` on PATH with this plugin state: the corral
        marketplace added from `source` (at `ref`; an absolute path is a
        local-path marketplace, listed as each harness lists a checkout), the plugin at version
        `plugin`, and the commands in `fail` failing. Removing the
        marketplace keeps the plugin, as Claude Code does when run from the
        home directory, unless `remove_uninstalls`, as it does elsewhere."""
        exe = self.dir / name
        exe.write_text(STUB)
        exe.chmod(0o755)
        market = {"source": source, "ref": ref} if source else None
        state = {
            "market": market,
            "plugin": plugin,
            "fail": list(fail),
            "remove_uninstalls": remove_uninstalls,
            "log": [],
        }
        (self.dir / f"{name}.json").write_text(json.dumps(state))

    def state(self, name: str) -> dict:
        return json.loads((self.dir / f"{name}.json").read_text())

    def calls(self, name: str) -> list[list[str]]:
        return self.state(name)["log"]

    def changes(self, name: str) -> list[list[str]]:
        """The commands that change something: all but the listings."""
        return [a for a in self.calls(name) if "list" not in a]


def make(tmp_path: Path, monkeypatch) -> Stubs:
    d = tmp_path / "harness-bin"
    d.mkdir()
    monkeypatch.setenv("PATH", str(d))
    monkeypatch.setenv("STUB_HARNESS_DIR", str(d))
    assert os.environ["PATH"] == str(d)
    return Stubs(d)
