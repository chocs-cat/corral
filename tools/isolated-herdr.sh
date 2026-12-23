#!/bin/bash
# Run a command against a throwaway herdr server, never the user's.
#
#   tools/isolated-herdr.sh bash my-check.sh      # or `bash`, to look around
#
# The command gets a clean environment (no HERDR_* variable gets through), its
# own HOME, XDG directories and herdr session, an empty project root in $ROOT,
# and on PATH:
#   herdr     the installed one, on this server only
#   herdr-up  start the server; after `herdr server stop`, that is a restart
#   corral    this checkout's, from .venv (run `uv sync` first)
#   claude    a stand-in that reports itself idle, with a session of its own;
#             `touch ~/no-session` first for a herdr without its integration
# To run corral as a pane's session, set HERDR_PANE_ID=<pane id> for it.
#
# It checks nothing by itself: the command does, and its exit code is returned.
# It exits 1 if the user's plugin list changed meanwhile. The stand-in never
# works or asks anything, so use `herdr pane report-agent` for other states.
# The server is stopped and its directory removed at the end.
set -euo pipefail

[ $# -gt 0 ] || { echo "usage: $0 COMMAND [ARG]..." >&2; exit 2; }
repo=$(cd "$(dirname "$0")/.." && pwd)
real=$(command -v herdr) || { echo "herdr is not on PATH" >&2; exit 2; }
corral=$repo/.venv/bin/corral
[ -x "$corral" ] || { echo "$corral is missing; run uv sync" >&2; exit 2; }

plugins=$(herdr plugin list 2>&1 || true)
dir=$(mktemp -d /tmp/herdr.XXXXXX) # short: a socket path has room for about 100 bytes
mkdir -p "$dir"/{home,config,state,data,run,bin,code}
clean=(env -i HOME="$dir/home" XDG_CONFIG_HOME="$dir/config" XDG_STATE_HOME="$dir/state"
  XDG_DATA_HOME="$dir/data" XDG_RUNTIME_DIR="$dir/run" ROOT="$dir/code"
  PATH="$dir/bin:/usr/bin:/bin" SHELL=/bin/bash TERM=xterm-256color LANG=en_US.UTF-8)

printf '#!/bin/sh\nexec "%s" --session isolated "$@"\n' "$real" >"$dir/bin/herdr"
printf '#!/bin/sh\nexec "%s" --root "$ROOT" "$@"\n' "$corral" >"$dir/bin/corral"
cat >"$dir/bin/herdr-up" <<'UP'
#!/bin/bash
nohup herdr server >>"$HOME/server.log" 2>&1 &
for _ in $(seq 100); do
  herdr status --json 2>/dev/null | grep -q '"running": *true' && exit 0
  sleep 0.1
done
echo "the isolated herdr didn't start:" >&2
cat "$HOME/server.log" >&2
exit 1
UP
cat >"$dir/bin/claude" <<'STUB'
#!/bin/bash
# corral also runs `claude --help` and `claude plugin …`: those must exit.
[ -n "${HERDR_PANE_ID:-}" ] || exit 1
case "${1:-}" in --help | --version | plugin) exit 1 ;; esac
id=$(uuidgen)
while [ $# -gt 0 ]; do
  [ "$1" = --resume ] && id=${2:-$id}
  shift
done
session=(--agent-session-id "$id")
[ -e "$HOME/no-session" ] && session=()
herdr pane report-agent --source herdr:claude --agent claude --state idle \
  "${session[@]}" "$HERDR_PANE_ID"
while :; do sleep 5; done
STUB
chmod +x "$dir"/bin/*

finish() {
  code=$?
  "${clean[@]}" herdr server stop >/dev/null 2>&1 || true
  for _ in $(seq 50); do
    "${clean[@]}" herdr status --json 2>/dev/null | grep -q '"running": *true' || break
    sleep 0.1
  done
  rm -rf "$dir"
  if [ "$(herdr plugin list 2>&1 || true)" != "$plugins" ]; then
    echo "the user's herdr plugin list changed" >&2
    code=1
  fi
  exit "$code"
}
trap finish EXIT
"${clean[@]}" herdr-up
"${clean[@]}" "$@"
