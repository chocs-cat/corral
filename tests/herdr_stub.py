"""A stub `herdr` for `corral herdr install` and `remove`: it keeps its plugin
list in files, checks a config by looking for BAD in it, and answers a reload
as told. It never starts the real one."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from corral import sidebar

SCRIPT = """\
#!/bin/sh
cd "{state}" || exit 9
echo "$*" >>log
fail() {{ echo '{{"error":{{"code":"'"$1"'","message":"'"$2"'"}}}}' >&2; exit 1; }}
case "$*" in
--version) echo "herdr $(cat version)" ;;
"status --json")
  if [ -e server ]; then
    echo '{{"server":{{"running":true,"version":"'"$(cat server)"'","socket":"{state}/sock"}}}}'
  else
    echo '{{"server":{{"running":false,"version":null,"socket":"{state}/sock"}}}}'
  fi ;;
"config check")
  echo "$HERDR_CONFIG_PATH" >>checked
  ls -l "$HERDR_CONFIG_PATH" | cut -c1-10 >>modes
  if grep -q BAD "$HERDR_CONFIG_PATH"; then echo "unknown config key BAD"; exit 1; fi
  if [ -e refuse ] && grep -q corral_ "$HERDR_CONFIG_PATH"; then
    echo "$HERDR_CONFIG_PATH: no thanks"; exit 1
  fi ;;
"plugin list --json")
  [ ! -e list-fails ] || fail "" "unrecognized subcommand"
  if [ -e root ]; then
    printf '{{"result":{{"plugins":[{{"plugin_id":"{id}","enabled":%s,"plugin_root":"%s"}}]}}}}' \\
      "$(cat enabled)" "$(cat root)"
  else echo '{{"result":{{"plugins":[]}}}}'; fi ;;
"plugin link "*)
  [ ! -e link-fails ] || fail "" "can't link"
  [ -e "$3/herdr-plugin.toml" ] || fail "" "no manifest"
  printf %s "$3" >root; echo true >enabled; echo '{{"result":{{}}}}' ;;
"plugin unlink {id}")
  [ -e server ] || fail server_not_running "no server"
  [ ! -e unlink-fails ] || fail "" "can't unlink"
  rm -f root; echo '{{"result":{{"removed":true}}}}' ;;
"plugin uninstall {id}")
  [ -e root ] || {{ echo "plugin not installed: {id}" >&2; exit 1; }}
  rm root; echo "Uninstalled {id}." ;;
"server reload-config")
  [ -e server ] || fail server_not_running "no server"
  [ ! -e on-reload ] || sh ./on-reload
  if [ -e reload ] && grep -q "$(cat reload)" "$HERDR_CONFIG_PATH" 2>/dev/null; then
    echo '{{"result":{{"status":"partial","diagnostics":["not that"]}}}}'
  else echo '{{"result":{{"status":"applied","diagnostics":[]}}}}'; fi ;;
*) echo '{{"result":{{}}}}' ;;
esac
"""


class StubHerdr:
    """`set(name, text)` tells the stub something, `unset` takes it back."""

    def __init__(self, folder: Path) -> None:
        self.state = folder / "herdr-state"
        self.state.mkdir()
        self.bin = folder / "herdr-bin"
        self.bin.mkdir()
        exe = self.bin / "herdr"
        exe.write_text(SCRIPT.format(state=self.state, id=sidebar.PLUGIN_ID))
        exe.chmod(0o755)
        self.set("version", "0.9.5")

    def set(self, name: str, text: str = "") -> None:
        (self.state / name).write_text(text)

    def unset(self, name: str) -> None:
        (self.state / name).unlink()

    def said(self, name: str = "log") -> list[str]:
        file = self.state / name
        return file.read_text().splitlines() if file.exists() else []

    @property
    def root(self) -> str:
        """Where corral's plugin is linked from, "" when it isn't."""
        return "".join(self.said("root"))


def tree(*folders: Path) -> dict[str, tuple]:
    """Everything in the folders: contents, permissions, where links lead."""
    out = {}
    for folder in folders:
        for f in sorted(folder.rglob("*")):
            if f.is_symlink():
                out[str(f)] = (str(f.readlink()),)
            else:
                out[str(f)] = (f.stat().st_mode, f.read_bytes() if f.is_file() else None)
    return out


def change(capsys, main, *argv: str) -> tuple[int, dict]:
    """Run a `corral herdr` command with --json: its exit code and result."""
    capsys.readouterr()
    code = main(["herdr", *argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def newer(*names: str) -> list[sidebar.Part]:
    """corral's layout with the named parts changed, as a later release might."""

    def change(p: sidebar.Part) -> sidebar.Part:
        text = p.toml.replace("row_gap = 1", "row_gap = 2").replace("seconds = 5", "seconds = 6")
        assert text != p.toml or p.name not in names
        return replace(p, toml=text) if p.name in names else p

    return [change(p) for p in sidebar.layout()]
