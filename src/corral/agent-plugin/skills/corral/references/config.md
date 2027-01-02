# Configuration, utility tab, Control Center and models reference

Detailed keys, JSON shapes and examples for `corral config`, `corral tools`,
and `corral models`.

## Config file keys

`corral config path` prints the file location: `$CORRAL_CONFIG`, else
`$XDG_CONFIG_HOME/corral/config.toml`, else `~/.config/corral/config.toml`,
on macOS too. `corral config init` writes a commented starter file, and
`corral config show` prints the settings in effect. The root can also come
from `--root` or `$CORRAL_ROOT`.

- `scan_depth` sets how deep below each top-level folder `ls` looks for nested
  repos, and `nested_folders = true` also lists the plain folders there.
- `favorites` is the list of favorite projects, in order, as absolute or `~`
  paths (`favorites = ["~/Code/shop/api"]`, a top-level key, so above the first
  table); a relative entry exits 2, and one that matches no project is ignored.
  `corral favorite` changes it, and `corral config show` prints it as written.
- `orchestrator_tab` (also top-level) is the label of an orchestrator's tab,
  `""` to leave those tabs' labels alone; one that reads as `<Model>•<effort>`
  exits 2.
- `favorite_commands` (top-level too) lists the first prompts the TUI offers
  for a new agent (`a` and `c` there), in order, `["/corral:orchestrator"]`
  without the setting and `[]` for none; each is one line of text, and anything
  else exits 2. The CLI doesn't use it: pass `--prompt`.
- `agent_timeout_ms` is how long an agent gets to start, and then to be ready
  for its prompt (`--timeout` overrides it), and `shell_timeout_ms` how long a
  new tab's shell gets to reach its prompt; both are top-level, from 1000 to
  300000.
- `[crew] finished` (`"close"`, or `"keep"`) says whether `corral crew finish`
  closes the worker's tab, `group` whether herdr's agents list keeps crews
  together, and `pr_toasts` whether herdr announces a new pull request.
- `[tui] theme` (`"dark"`, or `"light"`) is the TUI's theme, which people pick
  in its command palette (`ctrl+p`).

They can change every other setting from the TUI's settings screen (press `,`),
so point a user there rather than changing the file for them unless they ask.

## `corral config get` and `corral config set`

When they ask, `corral config set KEY VALUE` changes one setting that holds a
single value, checked and saved as the settings screen does it, and
`corral config get KEY` reads one. The keys: `root`, `scan_depth`,
`nested_folders`, `orchestrator_tab`, `refresh_seconds`, `agent_timeout_ms`,
`shell_timeout_ms`, `utility.enabled`, `control_center.prefix`,
`control_center.name`, `harnesses.claude.command`,
`harnesses.codex.command`, `harnesses.agy.command`, `plugin.install`,
`herdr.offer`, `upgrade.check`, `tui.theme` (`dark` or `light`),
`crew.finished`, `crew.group` and `crew.pr_toasts`. A switch is `true` or
`false`; `""` empties a text setting. Lists are left out, and asking for one
says where to change it. Both read the file's value (or the default), not a
`--root` or `$CORRAL_ROOT`, which is never saved. `get --json` prints `{key,
value, file, override}`: `file` is null when there is no config file, and
`override` is the root this run uses instead of the file's, else null.
`set --json` adds `before` and `action` (`changed` or `unchanged`). An unknown
key or a refused value exits 2 and changes nothing.

## Utility tab and tools

`[[utility.panes]]` lists the utility tab's panes in the order they're built:
each has a `name` and a `command` (`""` is a plain shell), and every pane after
the first `split`s an earlier one by name, `right` or `down`, taking `percent`
(10 to 90) of it. `focus = true` marks the pane that starts focused (else the
first plain shell, else the first pane), and a `git_only = true` pane opens a
plain shell when the project isn't in a git work tree. The older `[utility]`
keys (`top`, `bottom_left`, `bottom_right`, `top_percent`,
`bottom_left_percent`) are a shorthand for the default shape, a pane on top and
two below, with its lazygit pane git-only; a file uses them or `panes`, not
both, and a bad layout exits 2. `corral config show` prints `utility` as
`{"enabled": …, "panes": [{"name", "command", "split", "direction", "percent",
"focus", "git_only"}, …]}`, the shorthand expanded and `split`, `direction` and
`percent` null on the first pane.

A pane whose program isn't installed, whose command can't be parsed (an
unclosed quote), or that is git-only outside a repo, gets a plain shell, and
`corral up` reports it. A name not on `PATH` still runs when the user's shell
(`$SHELL`) knows it: an alias or a function. Shell syntax, builtins and
variables run as written (`cd web && npm run dev`, `$EDITOR notes.md`), and a
relative path is looked up from the project's folder. `corral tools --json`
says which `panes` (by name) run each program, whether yazi and lazygit are
installed and how corral would install them; it leaves out panes that run shell
syntax, an alias or function of the user's shell, or a relative path.
`corral tools install [yazi|lazygit]` installs them with Homebrew, pacman or
go. It installs software on the user's machine (pacman runs under sudo), so
ask before running it.

## Control Center

`[control_center]` has the label of the workspace `corral --fresh` opens:
`prefix` (`"🟪"`; not blank, no spaces) and `name` (`"Control Center"`; `""`
leaves the prefix alone, which must then be a symbol), joined by a space.
`[[control_center.tabs]]` lists the tabs `corral --fresh` opens in Control
Center after its `Corral` tab, in order. The settings screen's Control Center
tab edits the same list. When the user asks you for a tab, edit the file:

```toml
[[control_center.tabs]]        # a command
name = "Monitor"
command = "btop"

[[control_center.tabs]]        # an agent, labelled Opus•high
agent = "opus/high"

[[control_center.tabs]]        # a plain shell in a folder
name = "Notes"
folder = "~/notes"
```

- `command` (a shell command) or `agent` (a `model[/effort]` spec), never both;
  with neither, the tab is a plain shell. One pane per tab.
- `name` is the label: unique, not `Corral`, and required unless the tab runs
  an agent. Unnamed agent tabs of the same spec get `-2`, `-3`.
- `folder` is an absolute or `~` path, the home directory when absent. It is
  checked only when the tab is opened, so make sure it exists.
- Append entries at the end of the file. Above top-level keys such as `root`,
  they would take those keys in: a key below a table header belongs to it.

Check the edit with `corral config show --json`: a bad entry exits 2 with a
message naming it, else `control_center` is `{"prefix", "name", "tabs":
[{"name", "command", "agent", "folder"}, …]}`, `""` for a tab's unset key. An
edit of the file, or `corral config set`, applies the next time the user runs
`corral --fresh`, which you don't run. To have it in the Control Center that is
open, the user can save in the settings screen's Control Center tab, in a
corral running inside herdr: that relabels it and opens the configured tabs
that aren't open, and closes nothing. A tab that can't be opened is reported
and doesn't stop the rest, and a program that isn't installed leaves a plain
shell.

## Models

`corral models --json` lists the models, each with its `source` and effort
levels; check it rather than guessing a key. Built-in models come from the
installed CLIs (`claude-code`: the aliases `opus`, `sonnet`, `fable`, `haiku`
and any other `claude --help` names, with its effort levels; `codex`: `codex
debug models`; `antigravity-cli`: adjustable Gemini models from `agy models`,
cached in corral's XDG state directory per `agy` version for 24 hours, kept in
use while `agy` can't answer with failed queries remembered for an hour, and
always refreshed by `corral models`), or from corral's `packaged` list when a
CLI can't say (and, for Antigravity CLI, no list was ever saved). For Codex and
Antigravity CLI, the first model of each family has the short key (`sol`,
`astra`, `luna`; `neon`, `carbon`, `helium`, `hydrogen`) and repeats or
collisions keep their version (`5.6-sol`). Effort levels differ by model (Luna
has no `ultra`; Carbon has no `xhigh`).

Built-ins update themselves, so don't copy them into the file. To drop one,
add its key to `hide_models`. To add a model, add a `[[models]]` entry (a
`custom` model) with `key`, `tool` (the herdr agent kind: claude, codex,
gemini, opencode, …), `display` and `args` (`{effort}` is substituted), and
`efforts` for its levels (without it, those of its agent's first built-in
model). A custom model with a built-in's key replaces that built-in. The old
`[efforts]` table is no longer read.
