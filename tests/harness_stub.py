"""Stub `claude`, `codex` and `agy` executables for the plugin tests (DEC-33).

Each keeps its plugin state in a JSON file (and, for `agy`, its installed
files under `~/.gemini/config/plugins/corral`) and answers the plugin commands
corral runs the way the real one does (seen with Claude Code 2.1.357, Codex
0.180.0 and agy 1.6.4), logging its argv. PATH holds only the stubs, so a
harness left out is missing however the machine is set up.

What differs between them, and corral relies on: Claude Code reads a folder
marketplace in place, and Codex keeps a copy; Claude Code re-points a
marketplace added from elsewhere, and Codex refuses; Codex lists nothing at all
while its marketplace's folder is missing, and no plugin while the marketplace
is removed; both turn a disabled plugin on when told to install it; and Codex
can take minutes to list every marketplace's plugins (#134): the stub refuses.
Antigravity CLI (`agy`) has no local marketplace: `install <folder>` makes a
verbatim copy (dropping removed files) and preserves a disabled state, refuses
to replace a symlink (live or dangling), and `uninstall` removes only the link
but forgets that the plugin was disabled."""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from corral import plugin as corral_plugin

STUB = f"""#!{sys.executable}
import json, os, shutil, sys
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

def die(why):
    sys.stderr.write(why + "\\n")
    done(1)

def fail(what):
    if what in st["fail"]:
        die(what + " failed")

def is_folder(source):
    return source.startswith("/")

def readable(source):
    return not is_folder(source) or os.path.isfile(
        os.path.join(source, ".claude-plugin", "marketplace.json"))

def files(source):
    \"\"\"What a harness gets from a marketplace: a folder's files, or a tag's.\"\"\"
    if not is_folder(source):
        return {{"from": source}}
    found = {{}}
    for d, _, names in os.walk(source):
        for n in names:
            with open(os.path.join(d, n)) as f:
                found[os.path.relpath(os.path.join(d, n), source)] = f.read()
    return found

def version():
    m = st["market"]
    if not is_folder(m["source"]):
        return (m["ref"] or "v9.9.9").lstrip("v")
    with open(os.path.join(m["source"], ".claude-plugin", "plugin.json")) as f:
        return json.load(f)["version"]

def agy_dest():
    return os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "corral")

def agy_manifest_version(folder):
    for rel in ((".antigravity-plugin", "plugin.json"), (".claude-plugin", "plugin.json")):
        mp = os.path.join(folder, *rel)
        if os.path.isfile(mp):
            with open(mp) as f:
                return json.load(f).get("version")
    return None

if args[:1] != ["plugin"]:
    done(2)
args = args[1:]
if name == "agy":
    dest = agy_dest()
    plugin = st["plugin"]
    if args[:1] == ["list"]:
        fail("list")
        if not os.path.exists(dest):
            done(0, "[]")
        ver = agy_manifest_version(dest) or (plugin["version"] if plugin else None)
        row = {{
            "name": "corral",
            "enabled": bool(plugin["enabled"]) if plugin else True,
            "version": ver,
            "path": dest,
            "skills": ["corral", "orchestrator"],
        }}
        src = plugin.get("source") if plugin else None
        if src is not None and not os.path.islink(dest):
            row["source"] = src
        done(0, json.dumps([row]))
    if args[:1] == ["install"]:
        fail("install")
        src_folder = args[1]
        if os.path.islink(dest):
            die("Error: plugin 'corral' is a symlink; uninstall it first")
        if "install-partial" in st["fail"]:
            os.makedirs(dest, exist_ok=True)
            with open(os.path.join(dest, "partial.txt"), "w") as f:
                f.write("half-written")
            die("install failed partway")
        manifest = os.path.join(src_folder, ".antigravity-plugin", "plugin.json")
        if not os.path.isfile(manifest):
            die("Error: no .antigravity-plugin/plugin.json in " + src_folder)
        if os.path.isdir(dest):
            shutil.rmtree(dest)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copytree(src_folder, dest)
        was_enabled = bool(plugin["enabled"]) if plugin else True
        st["plugin"] = {{
            "version": agy_manifest_version(dest),
            "enabled": was_enabled,
            "source": "antigravity",
        }}
        done(0)
    if args[:1] == ["uninstall"]:
        fail("uninstall")
        if os.path.islink(dest):
            os.unlink(dest)
        elif os.path.isdir(dest):
            shutil.rmtree(dest)
        else:
            die("Error: plugin 'corral' is not installed")
        st["plugin"] = None  # uninstall forgets disabled state
        done(0)
    if args[:1] == ["disable"]:
        fail("disable")
        if not os.path.exists(dest):
            die("Error: plugin 'corral' is not installed")
        if not plugin:
            ver = agy_manifest_version(dest)
            st["plugin"] = {{"version": ver, "enabled": False, "source": None}}
        else:
            plugin["enabled"] = False
        done(0)
    if args[:1] == ["enable"]:
        fail("enable")
        if not os.path.exists(dest):
            die("Error: plugin 'corral' is not installed")
        if not plugin:
            ver = agy_manifest_version(dest)
            st["plugin"] = {{"version": ver, "enabled": True, "source": None}}
        else:
            plugin["enabled"] = True
        done(0)
    done(2)
m, plugin = st["market"], st["plugin"]
if "list" in args:
    fail("list")
    if name == "codex" and m and not readable(m["source"]):
        die("Error: failed to load marketplace(s):\\n- `corral` at " + m["source"]
            + ": marketplace root does not contain a supported manifest")
if args[:2] == ["marketplace", "list"]:
    local = bool(m) and is_folder(m["source"])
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
    if name == "claude":
        rows = [{{"id": "other@x", "version": "1", "scope": "user", "enabled": True}}]
        if plugin:
            row = {{"id": "corral@corral", "version": plugin["version"], "scope": "user",
                    "enabled": plugin["enabled"]}}
            if m and is_folder(m["source"]) and readable(m["source"]):
                row |= {{"readFromFolder": m["source"], "folderVersion": version()}}
            rows.append(row)
        done(0, json.dumps(rows))
    if args[1:3] != ["--marketplace", "corral"]:
        die("still downloading catalogs")
    rows = [] if not plugin or not m else [{{"pluginId": "corral@corral", "installed": True,
        "version": plugin["version"], "enabled": plugin["enabled"]}}]
    done(0, json.dumps({{"installed": rows, "available": []}}))
if args[:2] == ["marketplace", "add"]:
    fail("add")
    src, ref = args[2], None
    if "#" in src:
        src, ref = src.split("#", 1)
    if "--ref" in args:
        ref = args[args.index("--ref") + 1]
    if not readable(src):
        die("no marketplace file in " + src)
    new = {{"source": src, "ref": ref}}
    if name == "codex" and m and m != new:
        die("marketplace 'corral' is already added from a different source")
    st["market"] = new
    done(0, "{{}}")
if args[:2] == ["marketplace", "remove"]:
    fail("remove")
    if not m:
        die("no such marketplace")
    st["market"] = None
    if name == "claude" and plugin and not plugin["enabled"]:
        st["plugin"] = None  # it uninstalls a disabled one (#142)
    done(0)
if args[:1] in (["install"], ["add"]):
    fail("install")
    if not m:
        die("no such marketplace")
    if name == "codex" or not plugin:
        st["plugin"] = {{"version": version(), "files": files(m["source"])}}
    # Claude Code leaves an installed plugin at its version, but turns it on.
    st["plugin"]["enabled"] = True
    done(0, "{{}}")
if args[:1] == ["update"] and name == "claude":
    fail("update")
    if not m or not plugin:
        die("nothing to update")
    if plugin["version"] != version():  # the same version is "already at the latest"
        plugin |= {{"version": version(), "files": files(m["source"])}}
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
        enabled: bool = True,
        fail: tuple[str, ...] = (),
    ) -> None:
        """Put a stub `name` on PATH with this plugin state: the corral
        marketplace added from `source` (at `ref`; an absolute path is a folder,
        listed as each harness lists one), the plugin at version `plugin`, and
        the commands in `fail` failing."""
        exe = self.dir / name
        exe.write_text(STUB)
        exe.chmod(0o755)
        if name == "agy":
            plugin_state = (
                {"version": plugin, "enabled": enabled, "source": source} if plugin else None
            )
            self._put(name, {"market": None, "plugin": plugin_state, "fail": list(fail), "log": []})
            if plugin:
                dest = self.agy_dir
                if dest.is_symlink():
                    dest.unlink()
                elif dest.is_dir():
                    shutil.rmtree(dest)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(corral_plugin.SHIPPED, dest)
                manifest = dest / ".antigravity-plugin" / "plugin.json"
                data = json.loads(manifest.read_text(encoding="utf-8"))
                data["version"] = plugin
                manifest.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return
        self._put(
            name,
            {
                "market": {"source": source, "ref": ref} if source else None,
                "plugin": {"version": plugin, "enabled": enabled, "files": {"from": source}}
                if plugin
                else None,
                "fail": list(fail),
                "log": [],
            },
        )

    @property
    def agy_dir(self) -> Path:
        return Path.home() / ".gemini" / "config" / "plugins" / "corral"

    def _put(self, name: str, state: dict) -> None:
        (self.dir / f"{name}.json").write_text(json.dumps(state))

    def set(self, name: str, **state) -> None:
        """Change parts of a stub's state, such as which commands fail."""
        self._put(name, self.state(name) | state)

    def disable(self, name: str) -> None:
        self.set(name, plugin=self.state(name)["plugin"] | {"enabled": False})

    def state(self, name: str) -> dict:
        return json.loads((self.dir / f"{name}.json").read_text())

    def calls(self, name: str) -> list[list[str]]:
        return self.state(name)["log"]

    def changes(self, name: str) -> list[list[str]]:
        """The commands that change something: all but the listings."""
        return [a for a in self.calls(name) if "list" not in a]

    def reads(self, name: str) -> dict[str, str]:
        """The plugin's files as the harness's sessions get them."""
        if name == "agy":
            return text(self.agy_dir)
        st = self.state(name)
        source = Path(st["market"]["source"])
        if name == "claude" and source.is_absolute():
            return text(source)
        return st["plugin"]["files"]


def text(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): p.read_text() for p in folder.rglob("*") if p.is_file()
    }


def make(tmp_path: Path, monkeypatch) -> Stubs:
    d = tmp_path / "harness-bin"
    d.mkdir()
    monkeypatch.setenv("PATH", str(d))
    monkeypatch.setenv("STUB_HARNESS_DIR", str(d))
    assert os.environ["PATH"] == str(d)
    return Stubs(d)


def checkout(tmp_path: Path) -> Path:
    """A folder with the plugin's files, as a contributor's checkout has them."""
    d = tmp_path / "checkout"
    shutil.copytree(corral_plugin.SHIPPED, d)
    return d


def own_files(tmp_path: Path, monkeypatch) -> Path:
    """Have this corral ship files of the test's own, which it may change."""
    d = tmp_path / "shipped"
    shutil.copytree(corral_plugin.SHIPPED, d)
    monkeypatch.setattr(corral_plugin, "SHIPPED", d)
    return d


def run_as(tmp_path: Path, monkeypatch, name: str) -> Path:
    """Be the corral installed at `name`/corral from here on."""
    exe = tmp_path / name / "corral"
    exe.parent.mkdir(exist_ok=True)
    exe.touch()
    monkeypatch.setattr(sys, "argv", [str(exe)])
    return exe
