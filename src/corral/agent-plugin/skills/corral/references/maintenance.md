# Harnesses, upgrades and plugin reference

Detailed JSON shapes and rules for `corral harnesses`, `corral upgrade`, and
`corral plugin`.

## Harnesses

`corral harnesses upgrade [claude|codex|agy]` upgrades Claude Code, Codex and
Antigravity CLI, each the way it was installed (`brew upgrade`, `npm install -g`
for Claude Code and Codex, or its own `update`), or with the config's
`[harnesses.<name>] command`. With no name it upgrades every installed one,
skipping one already on the latest version (`outdated: false` in `corral
harnesses --json`; `latest` is null when it couldn't check). After upgrading
`agy`, corral refreshes its cached model list (keeping the saved list if `agy`
can't answer). Run it with `--dry-run` first to show the commands and versions,
and ask before upgrading: it changes software on the user's machine. Agents
already running keep their version until restarted.

In `corral harnesses --json`, `integration` is herdr's integration for that
harness, the hook that lets herdr resume its conversations after a restart:
`current`, `outdated` or `missing`; null when the harness isn't installed, herdr
can't say, or the user turned resuming off (`resume_agents_on_restore`), when
you shouldn't bring it up. `corral harnesses integrate [claude|codex|agy]`
installs or updates it (for `agy`, running `herdr integration install
antigravity-cli`). It changes the harness's settings: show the user what
`--dry-run` prints, and pass `--yes` only once they agree. `--json` gives one
`{name, action, command, before, after, error}` per harness, `action` one of
`installed`, `current`, `planned`, `needs-yes` (without `--yes` it changes
nothing and exits 1), `cancelled`, `not-installed`, `unknown`, `failed`. Agents
already running need it from their next start.

## Upgrading corral

`corral upgrade` upgrades corral itself to its newest release, with the tool
that installed it: Homebrew, uv, pipx or pip. As with the harnesses, run it with
`--dry-run` first to show the commands and versions, and ask before upgrading.
`--json` gives one object, `{action, commands, before, after, latest, via, error}`:

- `action`: `upgraded`, `current` (nothing newer than the installed corral is
  out; nothing was run), `planned` (`--dry-run`), `failed` or `unsupported`. The
  last two exit 1, and `error` says why.
- `commands`: what it ran, or would run, in order, each an argv list; `[]` for
  `current` and `unsupported`. When it couldn't look for a newer version it ran
  nothing, `latest` is null, and `error` gives the same commands to run by hand,
  as a shell line. Run that line, not the argv lists: it also sets the
  environment variables they need, and changes to `/` first, as corral does. In
  a project's folder, an installer could run that project's code.
- `before` and `after`: the version installed before, and the one installed now
  (null when `planned`, or when the installed corral doesn't say). `before` can
  be newer than the corral you ran, when that is an older copy.
- `latest`: the newest version this install can get, null when unknown.
- `via`: `homebrew`, `uv`, `pipx` or `pip`; null when `unsupported`, as for a
  checkout, or a corral run from outside the environment it would upgrade.

An install the user pinned to a version stays as it is and is `failed`: leave
the pin alone unless they ask.

By itself corral only looks for a newer release, once a day in the background,
and says so in one line on stderr after a command at a terminal. A `--json` or
non-terminal run never does either, so your commands don't. The config's
`[upgrade] check = false` turns it off; `corral upgrade` works either way. The
user can also upgrade corral from the TUI (`U`), which then restarts as the new
version. A TUI already open when you run `corral upgrade` stays the old version
until the user restarts it.

## Agent plugin

`corral plugin --json` reports corral's agent plugin (these skills) per harness:
`{version, folder, harnesses: [{name, title, installed, plugin_installed,
plugin_version, enabled, source, local, current, error}]}`. corral ships the
plugin and installs it from `folder`, its own copy of the files: Claude Code
and Codex add `folder` as the `corral` marketplace, while Antigravity CLI
(`agy`) copies `folder` directly into `~/.gemini/config/plugins/corral`.
`installed` is the harness. For Claude Code and Codex, `source` is where the
`corral` marketplace comes from (null when it isn't added) and `local` whether
that is a path (`folder` or a checkout). For Antigravity CLI, `source` is
`folder` for corral's own copy, the link's target for a symlink (live or
dangling), the marketplace for a marketplace install, and null for any other
copy or none; `local` is true for the first two. `current` says the harness has
the plugin from `folder` with the files of the corral you ran. `error` says why
a harness's plugins couldn't be read. The command changes nothing, not even a
missing `folder`, which `corral plugin install` writes again.

`corral plugin install [claude|codex|agy]` installs the plugin at user level,
or updates it, from this corral's own files; nothing is downloaded. A `corral`
marketplace or Antigravity CLI install from anywhere else is replaced — a local
checkout, a symlink (without touching its target), a marketplace install, an
untracked copy, or a marketplace Codex can't load because its folder is gone
(`corral plugin` gives that as `error`). One already `current` is left alone.
With no name it does all installed harnesses, skipping (`action: "skipped"`)
any that isn't installed; a named one that isn't is `not-installed` and exits
1. `--json` gives one `{name, action, commands, before, after, error, note}`
per harness, `action` one of `installed`, `updated`, `current`, `planned`
(`--dry-run`), `skipped`, `not-installed`, `failed`; a failure in one harness
exits 1 with the others still done. `commands` can be empty when only `folder`
changes, which Claude Code reads in place. A plugin the user disabled stays
disabled in Claude Code and Antigravity CLI, but Codex turns it on to update
it: `note` says which. It changes the harnesses' settings: run it with
`--dry-run` first and ask before installing. A running session picks the plugin
up when restarted.

On its own, corral offers the plugin when the TUI starts and when a command
runs at a terminal (at most daily), updates a stale one and moves one installed
from GitHub to its own `folder` without asking. It leaves alone a checkout's
marketplace, a plugin disabled in Codex, any Antigravity CLI symlink (live or
dangling), marketplace install or copy corral didn't install, and everything
while the corral that last installed the plugin is another one and still there.
A `--json` or non-terminal run never does any of that, so your commands change
no harness setup. The config's `[plugin] install = false` turns it off;
`corral plugin install` works either way.
