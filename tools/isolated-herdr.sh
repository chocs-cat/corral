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
#   corral    this checkout's, from .venv (run `uv sync` first), or the one at
#             $CORRAL_BIN
#   claude    a stand-in, idle at first, with a session of its own;
#             `touch ~/no-session` first for a herdr without its integration
#   agent-is  PANE working|blocked|idle [TOPIC]: put the stand-in in PANE in that
#             state, optionally with TOPIC in its title, and wait until herdr
#             shows it; fails if herdr doesn't
#   agent-says PANE MESSAGE: end the stand-in's turn with MESSAGE, drawn as
#             Claude Code draws it; long lines aren't wrapped
# To run corral as a pane's session, set HERDR_PANE_ID=<pane id> for it.
#
# herdr reads a claude's state from its screen and title, so the stand-in draws
# what herdr looks for; `herdr pane report-agent` can't change it. It is idle
# again after a herdr restart.
#
# It checks nothing by itself: the command does, and its exit code is returned.
# It exits 1 if the user's plugin list changed meanwhile. The server is stopped
# and its directory removed at the end.
set -euo pipefail

[ $# -gt 0 ] || { echo "usage: $0 COMMAND [ARG]..." >&2; exit 2; }
repo=$(cd "$(dirname "$0")/.." && pwd)
real=$(command -v herdr) || { echo "herdr is not on PATH" >&2; exit 2; }
corral=${CORRAL_BIN:-$repo/.venv/bin/corral}
[ -x "$corral" ] || { echo "$corral is missing; run uv sync, or fix CORRAL_BIN" >&2; exit 2; }

plugins=$(herdr plugin list 2>&1 || true)
dir=$(mktemp -d /tmp/herdr.XXXXXX) # short: a socket path has room for about 100 bytes
mkdir -p "$dir"/{home/stand-ins,config,state,data,run,bin,code}
clean=(env -i HOME="$dir/home" XDG_CONFIG_HOME="$dir/config" XDG_STATE_HOME="$dir/state"
  XDG_DATA_HOME="$dir/data" XDG_RUNTIME_DIR="$dir/run" ROOT="$dir/code"
  CORRAL_CONFIG="$dir/config/corral/config.toml" HERDR_CONFIG_PATH="$dir/config/herdr/config.toml"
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
# Its file is named after its terminal, which a pane keeps when it moves.
wish=$HOME/stand-ins/$(herdr pane current --current | grep -o '"terminal_id": *"[^"]*"' | cut -d'"' -f4)
echo idle >"$wish"
shown=
while :; do
  now=$(cat "$wish")
  if [ "$now" != "$shown" ]; then
    state=${now%% *} topic=
    [ "$now" = "$state" ] || topic=${now#* }
    printf '\033[2J\033[H'
    case $state in
      working) printf '\033]0;⠋ %s\007Working…\n' "${topic:-Fixing}" ;;
      blocked)
        printf '\033]0;✳ %s\007' "${topic:-Fixing}"
        printf '%s\n' ──────────────────────────────────────── 'Do you want to proceed?' \
          '❯ 1. Yes' '  2. No' '' 'Enter to confirm · Esc to cancel'
        ;;
      says)
        rule=$(printf '─%.0s' $(seq 80))
        printf '\033]0;✳ Claude Code\007'
        sed -e '1s/^/⏺ /' -e '2,$s/^\(.\)/  \1/' "$wish.message"
        printf '\n✻ Worked for 1s\n\n%s\n❯ \n%s\n' "$rule" "$rule"
        ;;
      *) printf '\033]0;✳ %s\007Ready.\n' "${topic:-Claude Code}" ;;
    esac
    shown=$now
  fi
  sleep 0.2
done
STUB
cat >"$dir/bin/agent-is" <<'STATE'
#!/bin/bash
pane=${1:-} state=${2:-} topic=${3:-}
case $state in working | blocked) shows=$state ;; idle) shows='idle\|done' ;; *) pane= ;; esac
[ -n "$pane" ] || { echo "usage: agent-is PANE working|blocked|idle [TOPIC]" >&2; exit 2; }
terminal=$(herdr pane get "$pane" | grep -o '"terminal_id": *"[^"]*"' | cut -d'"' -f4)
wish=$HOME/stand-ins/$terminal
for _ in $(seq 50); do # a stand-in just started may not be listening yet
  [ -n "$terminal" ] && [ -e "$wish" ] && break
  sleep 0.1
done
[ -n "$terminal" ] && [ -e "$wish" ] || { echo "no stand-in agent in $pane" >&2; exit 1; }
if [ -n "${SAYS:-}" ]; then
  printf '%s\n' "$SAYS" >"$wish.message"
  state=says topic=$(uuidgen) # another message is a change, too
fi
echo "$state${topic:+ $topic}" >"$wish.new" && mv "$wish.new" "$wish"
for _ in $(seq 100); do
  herdr agent get "$pane" 2>/dev/null | grep -q "\"agent_status\": *\"\($shows\)\"" && exit 0
  sleep 0.1
done
echo "herdr doesn't show $pane as $state:" >&2
herdr agent get "$pane" >&2
exit 1
STATE
cat >"$dir/bin/agent-says" <<'SAY'
#!/bin/bash
[ $# = 2 ] && [ -n "$2" ] || { echo "usage: agent-says PANE MESSAGE" >&2; exit 2; }
SAYS=$2 exec agent-is "$1" idle
SAY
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
