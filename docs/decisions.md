# Decisions

Settled questions, so they aren't reopened by accident. Each entry says what
was decided and why, and is cited from the docs and the code as `(DEC-n)`.

- An entry is a choice that had real alternatives and that the maintainer
  ruled on. Implementation details (wording, layout, internal structure) are
  not entries: the code and its tests record them.
- Add new entries at the end, numbered one past the greatest existing ID,
  with the month they were settled.
- To change one, discuss it first, then edit the entry in place (don't delete
  it) and add one line: "Changed YYYY-MM: … because …". Update every doc and
  code site that cites it. Never give a changed decision a new ID, and never
  append "clarified" paragraphs: if the wording was unclear, fix the wording.

## DEC-1: Name: corral (2026-09)

The tool, command, repo and Python package are `corral`: it rounds up
projects into herdr workspaces. It replaced the author's earlier
`herdr-workspace` scripts (bash plus a Textual commander) and their `hw`
command, which is gone.

## DEC-2: All Python (2026-09)

One language for the CLI, the TUI (Textual) and the herdr wrapper, instead
of the earlier mix of bash scripts and Python. Python 3.11+ (`tomllib`).

## DEC-3: Published as corral-herdr (2026-09)

PyPI rejects `corral` as too similar to the existing `corrai` (it treats
`l` and `i` as look-alikes), and homebrew/core's `corral` is the Pony package
manager. So the PyPI distribution and the Homebrew formula
(`chocs-cat/tap/corral-herdr`) are `corral-herdr`; the command, the import
package, the repo and the config path stay `corral`. The formula declares a
conflict with core's `corral`, since both install `bin/corral`.

## DEC-4: Config at the XDG path, on macOS too (2026-09)

`$CORRAL_CONFIG`, else `$XDG_CONFIG_HOME/corral/config.toml`, else
`~/.config/corral/config.toml`. Not `~/Library/Application Support`: dotfile
managers and people expect `~/.config`.

## DEC-5: --root overrides a session, never the file (2026-09)

`--root`, `$CORRAL_ROOT` and `corral tui DIR` change the root for that run
only. The settings screen edits the file's own value (`config.load_file`)
and says when an override is active.

## DEC-6: Saving settings keeps the file's comments (2026-09)

`config.save` uses tomlkit to change only what differs, keeping comments and
layout; saving unchanged settings leaves the file byte-for-byte alone. A new
file starts from the commented `DEFAULT_TOML`.

The settings screen re-reads the file when it saves and changes only the
settings edited there; everything else stays as the file now has it. A list
(models, panes, favorite commands, Control Center tabs) is one setting. When
the file and the screen both changed a setting, the screen's value wins: the
user has just pressed Save. When the file can't be read or the result isn't
valid, nothing is saved and the screen keeps its edits.

Changed 2026-12: added what happens to changes made to the file while the
screen is open, because saving used to undo them.

## DEC-7: The settings screen ignores dotfile managers (2026-09)

Saving writes the config file (through a symlink, if it is one) and nothing
else. corral doesn't detect chezmoi or run `chezmoi re-add`; re-adding is
the user's business.

## DEC-8: No resume (2026-09)

Restarting a workspace's earlier agent sessions was deliberately removed and
stays out. corral builds and manages workspaces; it doesn't restore them.

## DEC-9: Tab labels: compact Model•effort (2026-09)

Agent tabs are `<Model>•<effort>` with U+2022 and no spaces (`Opus•high`);
repeats get `-2`, `-3`. The old spaced form (`Opus • high`) is still parsed,
so existing workspaces keep matching.

## DEC-10: herdr is not a Homebrew dependency (2026-09)

Declaring `depends_on "herdr"` would make `brew install` upgrade a running
herdr. The formula says to install herdr in its caveats instead.

## DEC-11: The release writes the Homebrew formula (2026-09)

After publishing, the release workflow generates the formula with
`scripts/formula.py` and pushes it to `chocs-cat/homebrew-tap` with the
organization's `TAP_TOKEN`, as tack's release does, rather than having the
tap poll PyPI. The resources are the release's `uv.lock` pins, so Homebrew
installs what CI tested, not whatever newer versions PyPI has; and the script
reads PyPI directly, since `brew update-python-resources` skips uploads under
a day old.

## DEC-12: Tests use a fake herdr; live runs touch only their own workspaces (2026-09)

Behaviour tests run against the in-memory `tests/fake_herdr.py`; the real
wrapper is tested against a stub executable. A live run only acts on
workspaces it created, by the returned id, after checking the label. This
followed a test that took its target from a listing and closed a real
workspace. See AGENTS.md.

## DEC-13: Releases: release-please, Conventional Commits, trusted publishing (2026-09)

Versions and `CHANGELOG.md` come from commit types; merging the release PR
tags, creates the GitHub release and publishes to PyPI through a trusted
publisher (no stored PyPI token). release-please runs with the
`RELEASE_PLEASE_TOKEN` secret, a fine-grained token, so release PRs trigger
CI. It also bumps `uv.lock`'s version, which CI's `uv sync --locked` needs.
Below 1.0, `feat` bumps the minor version.

## DEC-14: The agent skill and plugin ship in this repo (2026-09)

`skills/corral/SKILL.md` teaches agents the `--json` CLI, and the repo is a
Claude Code plugin marketplace (`.claude-plugin/`), so the skill versions
with the code.

Changed 2026-12: the one `corral` plugin is also a Codex plugin from the same
marketplace, and holds every corral skill (`corral`, and `orchestrator`,
DEC-34), because corral now installs it into both harnesses (DEC-33). A
second plugin was turned down: its skills couldn't be `/corral:…`.

Changed 2026-12: the repo is no longer a marketplace. The plugin is still
written here, but it ships in corral's package and corral installs it from
there (DEC-33), because it is of little use without corral. Keeping the
marketplace files at the root, undocumented, was turned down: an install from
them could still describe commands not yet released. (#223)

Changed 2026-12: the plugin also ships an Antigravity manifest
(`.antigravity-plugin/plugin.json`, whose version release-please bumps
alongside `.claude-plugin/plugin.json`), because corral now installs it into
Antigravity CLI too (DEC-33). Both skills (`corral` and `orchestrator`) keep
their `SKILL.md` bodies under Antigravity's 24,000-byte limit by moving
reference sections into `references/` files linked from `SKILL.md`, so
Antigravity loads the full instructions without truncation. (#330)

## DEC-15: MIT license (2026-09)

## DEC-16: docs: changes don't release on their own (2026-09)

release-please only opens a release PR for commit types with a visible
changelog section, and the two can't be set separately. The Documentation
section is hidden, so a docs-only merge doesn't propose a release; docs
changes ship with the next `feat`/`fix` release but aren't listed in the
changelog. (Before this, a README-only change became release 0.1.1.)

## DEC-17: Roadmap in GitHub Issues (2026-09)

Ideas, bugs and follow-ups are issues on the repo, not files. Agents file
ideas as issues on their own (label `idea`), keeping them free of private
details since the repo is public. The design and delivery plan of work bigger
than one chunk live in a local relay project file, and each chunk in its
brief, both linking the issues they come from. See AGENTS.md.

Changed 2026-10: planned work moved from issues to project files and briefs,
because changes now arrive in relay chunks (DEC-23).

## DEC-18: Checks: ruff and ty, gated merges (2026-09)

ruff lints and formats (rule sets E, F, W, I, UP, B, SIM, RUF, PT, C4, PERF,
PTH; not pylint's PL rules, which are mostly noise here). ty type-checks
`src` and `tests`: from the makers of ruff, chosen over pyright and mypy,
and pinned to an exact version while it is pre-1.0 so an upgrade can't
break CI unannounced. `master` requires the aggregate **CI passed** check
(lint, the test matrix and a packaging check) and a Conventional Commit PR
title.

## DEC-19: No fill or force-fill (2026-09)

`corral up --fill` (and the TUI's `f`), which added the tabs an existing
workspace lacked, and `--force-fill` (`F`), which also closed tabs that were
neither the utility tab nor an agent tab, were removed and stay out. `up` on
an existing workspace only focuses it; agent tabs are added with
`corral tab` (the TUI's `a`).

## DEC-20: yazi and lazygit: installed on request, not dependencies (2026-09)

The default utility tab runs yazi and lazygit, but neither the package nor
the Homebrew formula depends on them: a missing program's pane opens a plain
shell. corral explains what each does and installs them when asked
(`corral tools install`, or the settings screen's Install buttons), using the
first of Homebrew, pacman or (lazygit only) `go install` that it finds. The
installer runs in the user's terminal, so sudo and confirmation prompts work.

## DEC-21: Built-in models come from the agent CLIs; custom models add to them (2026-10)

corral's models are built-in or custom. The built-ins are read, once per
process, from the agent CLIs installed on the machine, so they follow new
releases without a corral release.

- Claude Code has no command that lists its models. corral ships its
  aliases (`opus`, `sonnet`, `fable`, `haiku`: each always the latest model
  of that name), adds any other alias `claude --help` names, and takes the
  effort levels from `claude --help`. Reading the model catalog Claude Code
  caches under `~/.claude` would give per-model levels and every model, but
  it is a private cache; the help text and the aliases were judged the more
  stable inputs.
- Codex: the models `codex debug models` lists, each with its own levels.
  The first model of each family gets the short key (`sol`); later ones
  keep their version (`5.6-sol`).

When a CLI is missing or can't be read, a packaged list stands in (the
Claude aliases with `low` to `max`; GPT-6.1 Sol, GPT-6 Astra, GPT-6 Luna).
There is no generic "codex" model for Codex's own default.

Every model has its own effort levels; the per-agent `[efforts]` table is
gone. A custom model without `efforts` gets those of its agent's first
built-in model, else `low medium high`.

Custom models are the file's `[[models]]`. They are added after the
built-ins rather than replacing the list, and one with a built-in's key
replaces that built-in in place; `hide_models` drops built-ins. This
replaced "defining any `[[models]]` replaces the defaults", which froze a
copy of the built-ins in each user's file. `corral config init` leaves
`[[models]]` commented out.

Changed 2026-12: added Antigravity CLI (`agy`) built-in models, because `agy`
is now a supported harness (DEC-22).

- Antigravity CLI: built-in models come from `agy models`, taking only
  Antigravity's own Gemini models with adjustable effort levels (each model's
  `<base>-<effort>` entries grouped into one model launched with
  `--model <base> --effort {effort}`, efforts ordered lightest to heaviest,
  short family keys such as `neon`, `carbon`, `helium`, `hydrogen`, keeping
  version prefixes on repeats or collisions after Claude Code and Codex;
  source `antigravity-cli`). Fixed-effort Orchestrator models and partner
  Claude models listed by `agy models` are left out: Claude Code already covers
  Claude models, and every built-in keeps the `<Model>•<effort>` contract
  (anyone who wants them can add a `[[models]]` entry).
- Unlike `claude --help` and `codex debug models`, `agy models` takes about
  1.5 seconds and fails when signed out. corral caches the parsed Antigravity
  list in its XDG state directory (`agy-models.json`), keyed by `agy`'s
  installed version, and refreshes it after 24 hours, when `agy`'s version
  changes, on `corral models`, and after `corral harnesses upgrade agy`. Querying
  on every command, and shipping only a packaged list, were turned down.
- When `agy` can't say (not installed, signed out, offline), the last list it
  gave stays in use, whatever its age or version, until `agy` answers again.
  Only when no list was ever saved does a packaged one stand in (`neon` low to
  xhigh, `carbon` low to high, `helium` low to xhigh, `hydrogen` low to xhigh).
  Going back to the packaged list after 24 hours was turned down: a config
  naming a newer model then failed every command. A failed query is remembered
  for an hour, so that commands don't each wait for it again; `corral models`
  always asks. (#330, #334)

## DEC-22: Harnesses: corral upgrades Claude Code and Codex (2026-10)

The agent CLIs corral starts, its harnesses, are Claude Code and Codex; those
two are the only ones it supports, and the only ones
`corral harnesses upgrade` and the TUI's upgrades screen (`U`) upgrade.
Each is upgraded the way it was installed, read from where its executable
really lives: a Homebrew cask or formula (`brew upgrade`), an npm global
package (`npm install -g <package>@latest`), otherwise its own `update`
command (the native installers). Running a CLI's own `update` on a Homebrew
or npm install would fight the package manager. `[harnesses.<name>]` can set
another `command`; there is no per-harness switch to leave one out of
upgrading all, which was judged more complication than it was worth.

The latest version comes from where the upgrade would: Homebrew's JSON API
(not the local `brew info`, which lags until `brew update`), else the npm
registry's dist-tags, using a native Claude Code install's
`autoUpdatesChannel`. A harness known to be on the latest version isn't
upgraded, unless it has a custom command. corral checks when asked (the
command, the upgrades screen, the Harnesses tab), never upgrades on its own.

Upgrading has its own screen, opened from the project list, rather than
buttons in the settings: the settings screen's Harnesses tab only sets the
upgrade commands, and the upgrades screen uses the saved ones.

Changed 2026-12: the upgrades screen lists corral too, which has rules of its
own (DEC-43), because corral now offers its own releases. (#224)

Changed 2026-12: added Antigravity CLI (`agy`) as a third supported harness
alongside Claude Code and Codex, with `[harnesses.agy]` in the config, the
settings screen's Harnesses tab, `corral harnesses` and the upgrades screen,
because herdr now supports it directly. It is upgraded as a Homebrew cask or
formula (`brew upgrade`) or with `agy update` (native installer); it has no
npm package. Its latest version comes from Homebrew's JSON API for a cask or
formula, and from `https://antigravity.google/api/releases.json`
(`latest.cli.version`) for a native install. (#330)

## DEC-23: Changes arrive in relay chunks (2026-10)

Agents build corral with the relay workflow (AGENTS.md, *Relay workflow*):
a planner cuts a fully specified chunk brief, a fresh executor session builds
it on a `chunk/<id>` branch and pull request, and a fresh reviewer session
reviews and squash-merges it. Planning-only changes go through `plan/<slug>`
branches. This replaced "one branch and pull request per change" with no
fixed process between sessions, so that design is settled before code is
written and every change is reviewed against the docs.

The relay's process files (status, briefs, projects, checklists) stay local
in a git-ignored `.relay/`: the public repo carries the pull requests, the
docs and this log, never a chunk ID. release-please stays: a chunk pull
request's title is the Conventional Commit it squashes to, while unit commits
on a chunk branch keep their relay titles.

Changed 2026-12: a small change whose design is settled can skip the brief
and the separate review (`relay:quick`), unless it is risky, because three
sessions were more than it needed.

*Where:* AGENTS.md.

## DEC-24: Plain nested folders are listed only when asked (2026-10)

By default a folder nested below a top-level folder of the root is a project
only when it is a git repo or leads to one. `nested_folders = true` (the
settings screen's *Nested folders* switch) also lists every other nested
folder, up to `scan_depth` levels below a top-level folder, so it can be
opened like any project; hidden and pruned folders stay skipped. A folder
with a git repo above it (at any level below the root, the top-level folder
included) stays unlisted either way: a repo's `src/` or `docs/` belongs to
that repo's project, and only the repos nested in it, with the folders that
lead to them, are listed there.

Off by default, so an existing root's list doesn't grow unasked. Top-level
folders, `~` and `corral up DIR` already accepted any directory and don't
change. (#39)

## DEC-25: corral reveal opens a project's folder in the file manager (2026-10)

`corral reveal [TARGET]` (the TUI's `r`) opens a folder in the system's file
manager. It opens the folder itself (macOS `open DIR`, not `open -R`), using
whatever the system has set as the default folder handler:

- macOS: `open DIR`.
- Linux: `xdg-open DIR`, only in a graphical session (`DISPLAY` or
  `WAYLAND_DISPLAY` set). Without one, xdg-open can fall back to a text
  browser in the terminal, so corral fails instead. A missing `xdg-open`
  fails too, naming xdg-utils.
- Anywhere else it fails as unsupported.

There is no setting for another file manager (#47).

The target is resolved in this order, so one argument covers everything
`ls` shows:

1. A workspace id.
2. A project label as `ls` lists it (`shop/api`, `~`), whether or not the
   project has a workspace.
3. The exact label of a workspace that belongs to no project. A label
   several such workspaces share is refused, as `close` refuses it.
4. A directory path (`~/…` expanded, relative to the current directory).

With no target, it reveals the workspace corral runs in
(`$HERDR_WORKSPACE_ID`), else the current directory. A workspace's folder is
the path of the project it belongs to (matched the way `ls` matches them),
else its first pane's directory. herdr is needed only to look up a
workspace. When herdr isn't reachable, steps 1 and 3 and the
`$HERDR_WORKSPACE_ID` default are skipped, and a target found no other way
fails with a message saying herdr isn't running. `reveal` never exits 3.

A target that resolves to nothing, an unsupported platform and an opener
that fails all count as a failed target (exit 1). The opener runs detached
from corral's terminal (its own session, with no stdin, stdout or stderr
shared with corral) so it can't draw over the TUI. corral waits up to five
seconds: a non-zero exit is a failure reported with the opener's last line
of stderr, and one still running then counts as opened. `--dry-run`
resolves the folder and the command without running it. The result is
`{target, path, workspace, command, action, error}`, with `action` one of
`opened`, `would-open` or `failed`.

The TUI's `r` reveals the selected project's path directly, with or without
a workspace. (#46)

## DEC-26: corral --fresh starts herdr over with one Control Center workspace (2026-10)

`corral --fresh` is for a person at a plain terminal who wants to start
over: herdr running, every old workspace gone, and one workspace from which
to open the rest. In order, it:

1. **Refuses inside herdr** (`$HERDR_WORKSPACE_ID` set, or `HERDR_ENV=1`),
   exit 2, before touching anything: it would close its own workspace and
   then attach herdr inside herdr.
2. **Starts the herdr server** when it isn't reachable: `herdr server`,
   detached from corral's terminal (its own session, no stdin, stdout or
   stderr shared), then waits up to ten seconds for herdr to answer.
   `herdr` not on PATH, or a server that doesn't answer in time, exits 3.
3. **Reads every workspace** and the agents in them. When any agent is
   `working` or `blocked`, it lists those agents and asks `y/N` before
   changing anything; `--yes` skips the question. Idle, done and exited
   agents don't prompt. Declining changes nothing (exit 1), and so does a
   run that would have to ask but can't: no terminal on stdin, or
   `--json`, without `--yes`.
4. **Builds the new workspace first**: labelled `Control Center`, in the
   home directory, with a first tab labelled `Corral` whose pane runs
   corral's TUI, then the configured tabs (DEC-31), and focuses `Corral`.
   Building before closing means herdr is never left with no workspace. When
   the workspace or its `Corral` tab can't be built, nothing is closed
   (exit 1); a configured tab that fails doesn't stop the run (DEC-31).
5. **Closes every other workspace** read in step 3, by id, an earlier
   Control Center included. A close that fails is reported and the rest
   still close; the run exits 1.
6. **Attaches**: when stdin and stdout are terminals and `--json` isn't
   given, corral replaces itself with `herdr`, so the terminal shows the
   session with Control Center focused. Otherwise, or when a step failed
   (a configured tab aside), it reports the result and exits.

The `Corral` tab runs `corral` from PATH, else the running interpreter with
`-P -m corral`. It gets `--root` when this run's root was overridden (`--root`
or `$CORRAL_ROOT`) and `--config` when the file was chosen (`--config` or
`$CORRAL_CONFIG`), since a pane started by an already-running server
doesn't inherit corral's environment. Quitting the TUI leaves a shell in the
tab.

The label is not `~`: that would make Control Center the home project's
workspace, so opening `~` would focus a one-tab workspace instead of
building the usual one. Control Center belongs to no project and `ls` lists
it under `other_workspaces`.

`--dry-run` changes nothing and doesn't start the server; it reports
whether the server would start, the workspace it would build and the
workspaces it would close. `--yes` and `--dry-run` without `--fresh`, and
`--fresh` with a command, are usage errors (exit 2). The `--json` result is
one object, `{action, started_server, workspace, tab, tabs, running, closed,
error}`: `action` is `reset`, `would-reset`, `cancelled` or `failed`;
`workspace` and `tab` are the new ids (`""` in a dry run), `tab` being the
`Corral` tab's; `tabs` holds a result per configured tab; `running` names
the working or blocked agents; `closed` holds a `close` result per
workspace. There is no TUI key for it, and agents don't run it; inside herdr,
the TUI's teardown does the same instead (DEC-60). (#56)

Changed 2026-12: Control Center also gets the tabs the config lists
(DEC-31), because people want more than corral open after starting over.

Changed 2026-12: the label is a prefix and a name, both settings (DEC-61).

## DEC-27: The utility tab is a list of panes; a pane can be git-only (2026-10)

The utility tab used to be one fixed shape, a pane on top and two below.
Now `[utility]` describes it as an ordered list of panes, `[[utility.panes]]`,
built the way herdr builds panes: the first pane is the tab's own, and each
later one splits an earlier pane `right` or `down` (the only directions herdr
has), so any layout made of such splits works.

Each pane has:

- `name`: required, non-empty and unique in the tab. It is how other panes
  refer to it and what `corral tools --json` lists under `panes`.
- `command`: what it runs; `""` or absent is a plain shell. A program that
  isn't installed still falls back to a shell (DEC-20).
- `split`, `direction`, `percent`: absent on the first pane, required on
  every other. `split` names an earlier pane, `direction` is `right` or
  `down`, and `percent` (a whole number, 10 to 90) is the new pane's share
  of the pane it splits. herdr's `--ratio` is the share the split pane
  keeps, so corral passes `1 - percent/100`.
- `focus`: at most one pane sets it. Without one, the first pane whose
  `command` is empty gets the focus, else the first pane. A workspace built
  without switching to it starts on its first pane instead (DEC-59).
- `git_only`: outside a git work tree (as `git rev-parse
  --is-inside-work-tree` sees the project's folder, a folder inside a repo
  counting as in it; no `git` on PATH counts as outside) the pane opens a
  plain shell instead, and `corral up` reports the skip as it reports a
  missing program. For lazygit, which has nothing to show outside a repo
  (#42).

**A command herdr fails to launch is a failure.** The utility tab's result is
`failed` and names the command, `corral up` exits 1 and the TUI's log ends in
"failed"; the workspace and the pane, at a shell, stay open. Keeping it a
warning, since the pane is still usable, would have let `up` report success
for a tab that isn't what the config asks for. The two plain-shell cases
above, a missing program and a git-only pane outside a repo, are intended and
don't count. (#166)

An empty list, a duplicate name, a `split` naming a missing or later pane,
another direction, a percent out of range or a second `focus` is a config
error (exit 2). `enabled = false` still drops the tab.

**The old keys are a shorthand for today's shape.** `top`, `bottom_left`,
`bottom_right`, `top_percent` and `bottom_left_percent` keep working and
expand to three panes named `top`, `bottom_left` (splits `top` down,
`percent` = 100 − `top_percent`, focused) and `bottom_right` (splits
`bottom_left` right, `percent` = 100 − `bottom_left_percent`). In the
shorthand a pane whose program is `lazygit` is `git_only`, so existing files
get #42 without an edit. A file with no layout gets the shorthand's
defaults. Setting both a shorthand key and `panes` is a config error.

**The JSON is the list.** `corral config show --json` prints `utility` as
`{enabled, panes: [...]}`, with the shorthand expanded; the old keys are no
longer in it. Each pane carries all its fields (`split`, `direction` and
`percent` null on the first).

**Saving keeps the form.** The settings screen writes the shorthand when the
file already uses it and the layout can still be said in it; otherwise it
writes `[[utility.panes]]` and removes the shorthand keys. As DEC-6 says,
saving unchanged settings leaves the file alone. `corral config init` writes
the default layout as a pane list.

**The settings screen edits presets, commands and sizes.** Its Utility tab
offers a few shapes: one pane (`main`); side by side (`left`, `right`);
stacked (`top`, `bottom`); top and two below (`top`, `bottom_left`,
`bottom_right`, the default); left and two on the right (`left`,
`top_right`, `bottom_right`); a grid of four (`top_left`, `bottom_left`,
`top_right`, `bottom_right`, built in that order). Each pane gets a command,
a size and a *git only* switch, and the diagram draws the layout to scale.
Switching shape keeps the commands by position; new panes start as plain
shells at 50%. A layout from the file that matches no preset's splits shows
as *Custom*: its commands, sizes and switches stay editable, and its shape
is changed in the file. Nothing is written until Save. (#21, #42)

## DEC-28: The settings screen's layout presets and shape switching (2026-10)

Retired 2026-12: an implementation detail; the code and its tests record it.

## DEC-29: Saving rewrites an inline table it has to restructure (2026-10)

Retired 2026-12: an implementation detail; the code and its tests record it.

## DEC-30: Saving rewrites dotted keys it has to restructure (2026-10)

Retired 2026-12: an implementation detail; the code and its tests record it.

## DEC-31: Control Center's extra tabs come from the config (2026-12)

`[[control_center.tabs]]` lists the tabs `corral --fresh` adds to Control
Center after the `Corral` tab, in order. Each has one pane and these keys:

- `command`: a shell command to run, or `agent`: a `model[/effort]` spec as
  in `default_agents`. Setting both is a config error; with neither, the tab
  is a plain shell.
- `name`: the tab's label. Required unless the tab runs an agent, whose
  label defaults to the usual `Model•effort` (DEC-9). Names are unique, and
  `Corral` is taken.
- `folder`: where the tab starts, an absolute or `~` path; the home
  directory when absent.

An entry that breaks these rules, or names an unknown model, is a config
error (exit 2). A folder that doesn't exist isn't: it is checked when the tab
is built, so a removed project can't stop every corral command. No list
means only the `Corral` tab, as before.

**The `Corral` tab is fixed.** It is always there, first and focused, and
isn't in the list, so no setting can leave Control Center without corral.

**One pane per tab.** Pane layouts like the utility tab's (DEC-27) were left
out: they would make the format and the settings screen much bigger.

**Saving it in the settings screen opens the tabs that are missing.** Inside
herdr, a save made in the Control Center tab, or one that changes its settings,
opens in the Control Center of that session the configured tabs that aren't open
there. An open tab is left alone, whether or not its program still runs, and
nothing is closed, stopped or restarted, a tab taken out of the list included.
A tab is known by its label, and by the one its entry had before the save: when
only the entry's name changed, the open tab is renamed. An agent's tab may have
become an orchestrator's (DEC-36), so an entry whose tab isn't found takes such a
tab of the same harness, or one whose agent has exited. It may be one opened
another way, and then the entry's own isn't opened: better than a second agent
beside a running one. An entry just added takes one only by its agent's name.
With no Control Center open, saving just saves, and no command opens one on its
own. The list used to apply only to the next `--fresh`, which is still so for a
change made any other way. (Changed 2026-12)

**A configured tab that fails doesn't stop the reset.** When its agent
doesn't start, its folder is missing or herdr refuses it, the failure is
reported, the tab (if it was created) is left at a plain shell, the old
workspaces still close and corral still attaches. Stopping instead would let
one slow shell after a reboot block the fresh start. When corral doesn't
attach, the run exits 1. A command whose program isn't installed opens a
plain shell and isn't a failure, as in the utility tab (DEC-20).

In `--fresh --json`, `tabs` holds a result per configured tab in the shape
`corral tab` uses, and a failed one leaves `action` at `reset`. `corral config
show --json` prints `control_center` as `{prefix, name, tabs: [{name, command,
agent, folder}]}` (DEC-61). The settings screen's Control Center tab edits the list: adding,
changing, removing and reordering tabs.

**A tab goes with its model.** Hiding or deleting a model in the settings
screen removes the Control Center tabs that run it from the list, with a
notice, as it removes default agent tabs, and renaming a model's key updates
them; nothing is written until Save. Refusing the change, or leaving a plain
shell in the agent's place, would have made the two lists behave differently.
A model is gone only when its key is no longer offered: deleting a custom
model that replaced a built-in brings the built-in back, and its tabs stay.

## DEC-32: Favorites are a list in the config, shown above the projects (2026-12)

`favorites` is a top-level list of folders, in the order they are shown:
`favorites = ["~/Code/shop/api", "~/notes"]`. Any project corral lists can be
one: a top-level folder, a nested one, a parent folder or `~`. Being a
favorite doesn't add a folder to the projects (#98).

**In the config file, as paths.** Favorites follow the config to other
machines, like every other setting; a separate state file would have kept the
TUI from changing `config.toml`, but left them on one machine. Each entry is
an absolute or `~` path, compared with projects after resolving symlinks, so
changing the root or using `--root` never points one at another project. A
relative entry, or one that isn't text, is a config error (exit 2). One that
matches no listed project (not cloned here, another root, pruned) isn't: it
shows nowhere, and stays in the file until it is removed. A repeated entry
counts once.

**Adding or removing one changes only that list.** corral re-reads the file
and saves it with the new list (DEC-6), so a `--root` override is never
written (DEC-5) and edits made meanwhile are kept. A new favorite goes last.
When the file can't be read or written, corral says so and the favorites
don't change.

**The TUI shows each project once.** Favorites have their own section above
the normal list, which `~` still heads unless it is a favorite. A favorite
is a row of its own there, under its full label (`shop/api`), and leaves its
usual place; a parent folder brings its tree, less any folder in it that is
itself a favorite. Keeping favorites in both places, or only sorting them
first, was turned down: one makes the list longer and shows agents twice, the
other drags a nested favorite's whole parent to the top. The section keeps
the user's own order, changed with keys in the TUI, and an open workspace
doesn't move a favorite. With no favorites, the list looks as it did before.
With a filter on, the keys move a favorite among those the filter shows; moving
it among all of them, where nothing visible may change, was turned down (#107).

**The CLI.** `corral favorite TARGET...` adds favorites and
`corral favorite --remove TARGET...` removes them; reordering is for the TUI
or the file. A target is a project label as `ls` lists it, else a directory
path (`~/…` expanded, relative to the current directory). Adding one that
isn't a listed project fails. `--remove` also takes the path of an entry that
matches no project, so a deleted folder's can be cleaned up. Neither needs
herdr. With `--json` the result is `{favorites, results}`: the list after the
change, and for each target `{target, project, path, action, error}`, with
`action` one of `added`, `removed`, `unchanged` (already so) or `failed`.
Any failed target exits 1; the others still apply.

`corral ls` keeps its order, so scripts that read it keep working: it marks
favorites, `--favorites` lists only them, and in `--json` every project has
`favorite`, true for the projects in the list and not for what is inside
them. `corral config show --json` prints `favorites` whole, in order. (#97)

## DEC-33: corral offers to install its plugin into Claude Code and Codex (2026-12)

corral installs its own plugin (DEC-14) at user level into each harness
(DEC-22) that is installed and lacks it, using the harness's own plugin
commands: add corral's own folder as the `corral` marketplace, then install
`corral` from it. Writing the harnesses' settings files directly was not
considered: their formats are theirs.

**Asked, by default.** Installing is on by default, but corral asks first:
when the TUI starts, and when a CLI command runs interactively (a terminal on
stdin, stdout and stderr, where the question goes; no `--json`). The question
offers install, not now (asked again next time), and don't ask again. A
`--json` or non-terminal run never
asks and never installs, so an agent or a script driving corral changes no
harness setup. Installing silently on first run was turned down as too
surprising for a change to another program's settings; asking only in the TUI
was turned down because CLI-only users would never be offered it.

**The off switch is a config setting.** "Don't ask again" saves installing as
off in `config.toml` (saved as DEC-6 describes), where it can be seen, kept in
a dotfile repo and turned back on in the settings screen. A private state file
was turned down: it would hide the choice. With it off corral neither offers,
installs nor updates the plugin, and leaves an installed one alone.

**A missing plugin is just missing.** corral doesn't remember having
installed it: if the user removes it, corral offers it again, unless
installing is off.

**Shipped with corral.** The package carries the plugin's files. corral writes
them to a fixed folder under its XDG data directory, as it does for its herdr
plugin (DEC-42), and that folder is the marketplace. So the skills always come
from the same build as the CLI, and nothing is downloaded. When the folder or
the installed plugin isn't this corral's, corral refreshes it where it would
otherwise offer to install, without asking again: the user agreed to the
plugin, and a stale one describes commands that have changed. The files are
compared, not only the version, since a checkout's change without it. Claude
Code reads the folder in place; Codex keeps a copy, which corral has it take
again. A refresh that failed in a harness is tried again at the next look.

**One corral keeps it up to date.** As in DEC-42, that is the one that installed
the plugin. Another, such as a checkout tried once, leaves it alone, unless the
first is gone; `corral plugin install` hands it to the corral it is run from.
An install is one corral however it was started: it goes on record by its
command, also when run as `python -m corral`, or by its interpreter when corral
knows no command of it. (#234)
Letting whichever corral runs refresh it was turned down: two would keep
replacing each other's skills.

**The CLI.** `corral plugin` reports, per harness, whether it is installed,
whether the plugin is installed and at which version; `corral plugin install
[claude|codex]` installs or updates it now, whatever the setting, and never
asks. With `--json` both report per harness. A harness that is missing is
skipped and reported; a failed install exits 1 and leaves the other harness
done. (#118)

**What the automatic path does.** Where corral would offer (TUI start, an
interactive CLI command), with installing on, it looks at each installed
harness:

- The plugin is missing (never installed, or removed by hand): it offers.
- The plugin is installed from corral's folder but isn't current: the corral
  that keeps it up to date refreshes it without asking.
- The plugin is installed from GitHub, as corral did before it shipped the
  plugin, or by hand: the first corral to look moves it to its own folder
  without asking, says so in one line, and keeps it up to date from then on.
  Asking first was turned down: the plugin would grow stale until the answer.
- The `corral` marketplace's source is any other local path (a contributor's
  checkout): it leaves that harness alone, neither offering nor refreshing.
  Only `corral plugin install` replaces it. The same goes for a `corral`
  marketplace Codex can't load, such as a checkout that was deleted: Codex then
  lists nothing, so the automatic path says so and names the command. Having it
  remove the marketplace itself was turned down. (#230)
- The plugin is disabled: it stays disabled, whatever corral does to it. Where
  a harness's commands can't update it without turning it on, as in Codex, the
  automatic path leaves it alone until the user turns it on.
- A refresh or a move fails, or the plugin state can't be read: one line says
  so (a notification in the TUI), and the command runs on with its exit code
  unchanged.

**How often the CLI looks.** Reading both harnesses' plugin state takes over
a second, so an interactive CLI command looks at most once every 24 hours,
and whenever corral's version differs from the last look's. The time and
version of the last look are kept in a cache file under the XDG state
directory (`$XDG_STATE_HOME/corral`, else `~/.local/state/corral`); it holds
no choice, and deleting it only makes the next command look. "Not now" in
the CLI asks again at the next look. The TUI looks at every start, in the
background, without delaying the project list. Looking on every command was
turned down for the delay; looking only in `up`, `tab` and `--fresh` was
turned down because users of the other commands would never be offered it.
A `--json` or non-terminal run, `corral plugin` and `corral plugin install`,
`corral herdr` (it reads too little of the config to know whether it may ask),
`corral upgrade` (it asks nothing, DEC-43; the corral it installs looks at the
next command), and an off setting never look.

Changed 2026-12: the plugin ships with corral instead of coming from the
`chocs-cat/corral` marketplace on GitHub, pinned to the release tag, because
corral should be the only way to get it. Bundling had been turned down for
being a second marketplace, at a path that moves on every upgrade; the GitHub
one is gone (DEC-14) and the folder is fixed. With nothing pinned any more,
`corral plugin --json` drops `ref` and `pinned`. (#223)

Changed 2026-12: extended `corral plugin`, `corral plugin install
[claude|codex|agy]` and the automatic offer and refresh to Antigravity CLI
(`agy`), because `agy` is now a supported harness (DEC-22) and `agy plugin
install` installs local plugin directories directly. `agy` has no local
marketplace: `agy plugin install <folder>` copies the files into
`~/.gemini/config/plugins/corral`, replaces an existing copy on update, and
preserves a disabled state. Because `agy plugin list --json` doesn't report
the source path of a local install, corral tracks ownership through the copy
digest in its plugin record, combined with checking that the installed path is
not a symlink and `source` is not a third-party marketplace. In the automatic
path, corral offers when missing, refreshes its own install even when
disabled, and leaves symlinks, marketplace installs and untracked pre-existing
installs alone; `corral plugin install agy` replaces any of them and hands
upkeep to this corral. (#330)

## DEC-34: The orchestrator skill spawns, watches and stops only its own agents (2026-12)

`/corral:orchestrator` is the plugin's second skill. It turns the session
that runs it into an orchestrator: it spawns agent sessions through corral
(any project, any model and effort), gives each its task, watches their
status, reads what they produced, and decides what comes next. It starts
only when the user invokes it; the model never turns it on by itself, in
either harness.

**It stops and closes only what it created.** The orchestrator keeps the ids
corral returned for the workspaces, tabs and agents it created, and may stop
or close those, checking the label first; it never takes a target from a
listing, and never stops or closes anything else (the live-herdr rule,
DEC-12). Leaving teardown to the user was considered and turned down.

**The first prompt goes through corral.** `corral tab` and `corral up` take
`--prompt TEXT`: each agent tab the command opens gets the text as its first
prompt, sent once the agent is ready for it. A tab the command only focuses
gets nothing. An agent that doesn't become ready in time, or waits at the
trust prompt, is reported as not prompted, and the command exits 1. The JSON
result says, for each agent tab, whether it was prompted. Having the skill
call `herdr agent prompt` itself was turned down: the startup wait and the
trust prompt are easier to handle once, in tested code.

This first version only instructs: what orchestration needs beyond spawning,
prompting, watching and stopping comes in later changes. (#118)

Changed 2026-12: the orchestrator has two modes. **Attended**, the default,
asks the user before answering an agent, and never answers the trust prompt.
**Unattended**, which only the user turns on (`unattended` before the goal, or
by saying so during the session), doesn't stop to ask:

- It answers an agent's questions and routine approvals that the goal clearly
  covers, and logs them. Anything destructive, outward-facing or out of scope
  is left for the user, whether the agent asks in a dialog or in its text, and
  the orchestrator doesn't ask for it in a task or follow-up either.
  Answering everything, answering only questions, and never answering were
  turned down.
- It accepts the trust prompt only for project folders the user named.
  Leaving every trust prompt to the user, with or without a check before they
  leave, was turned down.
- It stops its own finished agents once their results are recorded (one still
  waiting on the user isn't finished), and leaves workspaces open to inspect.
  Closing them too, and leaving everything running, were turned down.

Unattended by default, and asking for the mode on every run, were turned down.
Stopping and closing only what it created holds in both modes. (#136)

Changed 2026-12: whether a finished worker's tab closes no longer depends on
the mode: a setting decides it, `close` by default (DEC-40), because the mode
says who answers questions, not what to keep.

Changed 2026-12: the orchestrator writes one rules file for each run, and every
prompt tells its agent to read it first, because agents otherwise get the run's
limits only as far as each prompt repeats them. It never grants more than the
user did. It lives in corral's XDG state directory, where it survives a reboot,
stays out of every repo, and serves a run over several projects. Reading it is
the one request an attended orchestrator approves without asking the user.
Turned down:

- Sending the rules whole in each prompt: a long prompt can stop a slash
  command from starting (#200), and there would be no single copy to update.
- New corral commands or shipped scripts for spawning and waiting: `corral tab`,
  `corral crew finish` and `herdr agent wait` already cover them.

Changed 2026-12: waiting gets a corral command after all, `corral crew wait`
(DEC-58), because `herdr agent wait` can't tell a result from a turn that ended
with a job still running, and scripts written during a run missed agents that
stopped without a closing line. The rules file also tells an agent to wait only
for what its own result depends on, such as a pull request's checks before
merging or handing over, not for what comes after it, such as the default
branch's CI. The agent says what is still running and leaves nothing in the
background; the orchestrator checks that itself when a later step depends on it.
(#298)

## DEC-35: The TUI closes the inactive workspaces (2026-12)

`X`, close inactive, clears away the workspaces nobody works in.

- **It closes the workspaces with no open agent session.** An agent counts
  whatever its status (idle, working, done, blocked, …), unless it exited.
- **It keeps three more:** the selected project's workspace, the one corral
  runs in, and a repository's main one while a worktree's stays open.
- **It always asks.** The question names the workspaces it would close, and
  those it keeps with the reason, their agents included.
- **A yes never stops an agent.** corral reads herdr again before closing each
  workspace, and keeps one that an agent has started in since. It closes only
  the workspaces it named; one that fails to close is reported and the rest
  still go.
- **It never runs beside another of corral's operations.** A workspace still being
  built has no agent yet, and would look inactive.
- **It runs anywhere inside herdr.** Keeping it to Control Center was turned
  down: it no longer closes anything in use.
- **TUI only.** The behaviour lives in `ops.py`, but there is no CLI command
  and no `--json` result, and agents don't run it, as with `--fresh`. (#146)

Changed 2026-12: it was "close others", only in Control Center, which also
stopped the agents in what it closed, because clearing up shouldn't end work
that is still open. Closing everything is DEC-60's.

## DEC-36: An orchestrator's tab has a name of its own (2026-12)

A session running `/corral:orchestrator` looked like any other agent tab. Its
tab now gets a recognisable name:

- **One setting holds it.** `orchestrator_tab`, default `💎`, in the config
  file and the settings screen. An empty value turns the naming off.
- **A tab opened for it is named at once.** When corral opens a new agent tab
  whose first prompt is the orchestrator command, in the form that tab's
  harness uses, the tab gets this name instead of `Model•effort`.
- **A session already open names itself.** The skill runs `corral
  name-orchestrator`, which takes no target and only ever renames the
  caller's own tab.
- **The name replaces the whole tab name.** An orchestrator's tab no longer
  counts as the plain `Model•effort` tab, so asking for that model opens a new
  one instead of focusing the orchestrator. So a name that itself reads as
  `Model•effort` is refused.
- **`corral stop --all` leaves it running.** It stops `Model•effort` tabs, and an
  orchestrator's is no longer one. Naming the tab, its agent or its pane still
  stops it, and so does the TUI's Stop, which lists it as a running agent.
- **A failed rename is reported and doesn't stop the session.** (#155)

## DEC-37: Favorite commands go to new agent sessions only (2026-12)

People start agents with the same few first prompts. corral keeps them as
favorite commands, and the TUI sends one to an agent it opens:

- **A list in the config.** `favorite_commands` is an ordered top-level list.
  Without the setting it is `/corral:orchestrator`; an empty list means none.
  The settings screen adds, changes, removes and reorders them.
- **Two routes.** Add agent (`a`) gets a last step to pick a command, with "No
  command" preselected, skipped when the list is empty. A key of its own,
  `c`, picks the command first, then the model and effort. It is in the `?`
  panel, and in the keys bar only where it pushes no other key out.
- **New sessions only.** A command always opens a new agent tab, even when
  that model and effort is already open, and is never sent to an existing
  session. A project without a workspace gets one as Add agent builds it, and
  only the new agent gets the command.
- **Sent as written.** A favorite command and a `--prompt` reach the agent
  exactly as written, a leading space included; only an empty `--prompt` is
  refused. The one exception is the orchestrator command (below, and DEC-50).
  What follows from that is documented, with no detection or warning:
  `prompted: true` means delivered, not started, so a mistyped command starts
  nothing; a long or multi-line command may arrive as plain text; a prompt
  starting with `!` runs as a shell command. Keeping the refusal, refusing only
  what looks like a mistake, and stripping a leading space were the
  alternatives.
- **The orchestrator command works for either harness.** corral sends it in
  the form the chosen agent reads, `/corral:orchestrator` or
  `$corral:orchestrator`, so the default works on a Codex model too, and the
  tab gets the orchestrator's name (DEC-36). Other commands go as written.
- **An undelivered command is reported** in the TUI (trust prompt, agent not
  ready), and the tab stays open. (#156)

Changed 2026-12: `--prompt` no longer refuses a text starting with `/`, and
corral no longer adds a space before a favorite command or the orchestrator's
goal-file line, because herdr has no rule against a leading `/`, and Codex
sends a command that follows a space to the model as plain text. Claude Code
runs it with or without the space. (#280)

Changed 2026-12: Antigravity CLI (`agy`) uses `/corral:orchestrator` like
Claude Code, so favorite-command rewriting, orchestrator tab naming (DEC-36)
and long-goal file handoff (DEC-50) apply to `agy` tabs too. (#330)

## DEC-38: Homebrew checks run on Linux, never on GitHub's macOS runners (2026-12)

The release's Homebrew check ran on a `macos-latest` runner, which GitHub is
often short of: in the 0.17.0 release and the first two tries of 0.17.1 it got
none and was cancelled after 15 minutes, for a check that took about 2. So no
workflow uses GitHub's macOS runners, and Homebrew checks run on Linux with
the runner's own Homebrew: the same install, audit, version check and `brew
test` of the release's formula (DEC-11).

What this gives up: no release installs or tests the formula on macOS, where
most Homebrew users are, so a failure only macOS has is found by whoever
installs it there. The formula has no platform-specific part, and the tests
run on macOS locally before each push, from the source tree rather than from
Homebrew.

## DEC-39: CI doesn't repeat on master what passed on the pull request (2026-12)

A pull request has to be up to date to merge, so the squash commit on
`master` usually holds exactly the files its last CI run tested, and testing
them again only spent runner time. CI on `master` now skips lint, the tests and
the packaging check when the pushed git tree is the one that a pull request run
in this repository tested with every job passing, or when the push touches
only paths no check can fail on (`SKIP` in `ci.yml`). The alternatives were to
keep repeating it, or to stop running CI on `master` at all, which would miss
a merge that combines changes nobody tested together.

- **Any doubt runs everything:** a failed lookup, no match, another tree, a
  run from a fork, or a run that skipped jobs. A push whose files can't be
  listed isn't taken for docs-only.
- **The tree is the one tested,** GitHub's merge of the branch into `master`
  at the time, not the branch's own.
- **CI passed still reports on `master`,** and pull request runs are as before.
  (#195)

Changed 2026-12: a docs-only push skips the checks on `master` too, instead of
getting a full run, because no check can fail on what it changes.

## DEC-40: corral records an orchestrator's crew (2026-12)

An orchestrator and the agents it opens (its *workers*) are a crew. corral
used to forget who opened what. It now records it, so that herdr's sidebar
(DEC-41) and the orchestrator itself can use it:

- **A session heads a crew once it runs `corral name-orchestrator`,** whether
  or not its tab is renamed. Every agent it then opens with `corral tab` or
  `corral up` is recorded as its worker, in whichever project, and a workspace
  it creates as opened for it. An orchestrator opened by another heads its own
  crew. Agents opened by any other session are in no crew.
- **What a crew holds is reported, never guessed.** The orchestrator gives the
  run's goal, each worker's result and each question it leaves for the user;
  the orchestrator or the worker gives the issue and pull request numbers.
  Reading them from branches or titles was turned down: they are often wrong.
- **`corral crew` is the command.** Bare, it lists this herdr session's crews.
  `goal TEXT` sets the goal; `add PANE` records an agent the session opened
  before it headed a crew; `report [PANE]` takes `--issue`, `--pr` and
  `--needs-you TEXT`, for the caller's own pane by default; `finish PANE`
  records a worker's result; `end` says the run is over. `corral tab` and
  `corral up` take `--issue` and `--pr` too. All take `--json`.
- **Only a crew's own orchestrator changes it,** by the pane the command runs
  in, except that a worker may `report` on itself. A command naming a pane
  that isn't in the caller's crew fails and changes nothing.
- **Finished means its result is recorded,** not that herdr says `done`. A
  worker that is working, blocked or waiting on the user can't be finished.
  One given more work is unfinished again, and a question is cleared when its
  worker starts working again.
- **`finish` closes the worker's tab by default,** in both of the
  orchestrator's modes. `[crew] finished = "keep"` leaves it open; the word
  `keep` or `close` when starting the orchestrator, or `--keep` / `--close` on
  `finish`, overrides it for a run. Keeping by default was turned down: idle
  agents pile up. Following the mode was too: it is harder to explain and to
  set. It is never asked on each run. Workspaces follow DEC-34 as before.
- **It only closes what corral saw the orchestrator open** (DEC-34). An agent
  put in the crew with `add` is only recorded as finished; its tab stays.
- **The records are state, not settings.** They live under corral's XDG state
  directory, separately for each herdr session, and survive a herdr restart,
  which keeps pane ids. Workers whose pane is gone drop out, except that
  finished ones still count until the run ends. If the orchestrator goes
  first, its workers stay a crew without an orchestrator.
- **An ended crew with no open worker shows nowhere, but its workspaces stay on
  record** while they and the orchestrator's pane are open, also once a new run
  starts in that pane. `corral crew` and herdr leave it out, and only
  `--only-mine` (DEC-54) reads it, so the orchestrator can still close them when
  the user asks after the run. Forgetting the crew at once, as corral first did,
  left that to the user. A herdr restart ends the record, as nothing then proves
  whose the workspaces are.
- **Another agent session in the orchestrator's pane ends that record too,** from
  `end` on, also while a worker is still open: a pane can outlive its agent, and
  the next one there didn't create those workspaces. A new conversation in the
  same agent (`/clear`, a fork, or resuming a different one) has a new session id
  and counts as another; compacting or resuming the same conversation keeps the
  id, and so the record. Where herdr reports no session, the pane alone decides.
  During a run a crew follows its pane whatever the session, as before. (#274)

Recording works with or without herdr connected (DEC-42). (#201)

## DEC-41: What herdr shows of a crew (2026-12)

corral reports values to herdr (`report-metadata`) and a layout in herdr's
config says where they go. In order of importance: who belongs to whom, which
issue or pull request, and what it is about.

- **Agents list.** Workers come under their orchestrator, marked `└`, with
  their project, `#issue · PR #n`, and topic. Crews come first and other agents
  after them, in the order the user's `agent_panel_sort` gives. herdr allows
  one agent view at a time, so corral sets its own only while there is a crew,
  and `[crew] group = false` turns grouping off: workers then keep herdr's
  order and name their orchestrator instead of showing `└`.
- **One shape for every agent.** herdr has one line layout for all agents and
  can't hide a built-in field for some, so agents outside crews get the same
  shape without the crew lines: name and space, then topic. The name is
  reported over herdr's own agent name, so an agent corral doesn't reach still
  shows as `claude`. Reporting all of each line, to keep herdr's default look
  for ordinary agents, was turned down: an agent corral doesn't reach would
  show only a dot.
- **The topic is the session's terminal title,** for every agent. It follows
  what the session does, which the orchestrator's wording wouldn't. Codex puts
  the project there unless its `[tui] terminal_title` says otherwise (#204).
- **Red means someone is waiting.** `BLOCKED` is herdr's own state, a dialog
  the orchestrator may answer itself. `NEEDS YOU: <question>` is a question
  the orchestrator left for the user, whether asked in a dialog or in text.
  Both are bold red, both count as blocked, and the worker stays in its place.
  One line for both was turned down: it hides which ones need the user.
- **Finished workers are dim** where corral supplies the value; herdr's own
  fields (project, topic) stay as they are.
- **A crew without an orchestrator** gets a `no orchestrator` line at the top
  of its first worker's entry, as only agents have entries.
- **Spaces list.** An orchestrator's space shows `💎`, its goal, and its
  workers in every project counted as blocked, working, idle (its result not
  recorded yet) and finished; zeros are left out. A space opened by an
  orchestrator says which one it is for. Spaces are never reordered.
- **Control Center's space** shows the same counts over all crews, and how many
  questions wait on the user, in red and hidden at zero. Nothing shows when
  there are no crews, and no other space gets the questions line. (#288) Its
  label's prefix is what tells it from the others (DEC-61).
- **Tab bar.** One total over all crews, nothing when there are none.
- **Toasts** say when an orchestrator ends its run, and when one leaves the
  user a question asked in text. herdr already announces dialogs and finished
  turns, so corral doesn't. `[crew] pr_toasts = true` adds one for each new
  pull request. A toast can be dropped, so none carries anything the sidebar
  doesn't.
- **The sidebar's width is the user's.** Widening it was turned down, as it
  takes room from every terminal; lines are laid out for herdr's default of 26
  columns, and herdr cuts longer values. (#201)

## DEC-42: corral connects to herdr only when asked (2026-12)

Installing corral changes nothing in herdr. Showing crews (DEC-41) needs two
things there: a herdr plugin, which reports the values again after a herdr
restart (herdr forgets them) and when an agent's state changes, and a layout
in herdr's config. Without the plugin corral reports nothing to herdr.

- **Offered as DEC-33 offers the agent plugin:** in the TUI at start and by
  interactive CLI commands, with install, not now, and don't ask again
  (`[herdr] offer = false`); never by `--json` or non-terminal runs. One yes
  covers the plugin, both lists and the tab bar entry. The settings screen has
  the same: the state, install, remove, and the switch for the offer. A start
  or a command asks one question at most, and the agent plugin's goes first.
- **Offered only to someone who hasn't connected.** With corral's plugin in
  herdr, a missing part of the layout or a disabled plugin is taken as the
  user's choice; `corral herdr` still names it. Offering whatever is missing was
  turned down: it would ask people who place the layout by hand at every start.
- **`corral herdr` is the command.** Bare, it says what is connected.
  `install` connects, with `--dry-run` to only show the change, `--yes` to
  skip the question, and `--plugin-only` to leave herdr's config alone;
  `print` outputs the layout; `remove` disconnects; `sync` reports the values
  again, and is what the plugin runs. A run that would have to ask but can't
  changes nothing and exits 1.
- **The plugin is corral's own files, linked locally.** corral writes them
  under its XDG data directory and runs `herdr plugin link`; they only call the
  installed corral. So nothing is downloaded, and it always matches corral.
  Installing it from GitHub pinned to the release tag, as DEC-33 then did for
  the harnesses, was turned down: it needs a download at every upgrade, and
  herdr's server may not have corral on its PATH, whereas files corral writes
  can say where it is.
- **Writing herdr's config is careful.** corral shows the exact change and
  asks; keeps the file's comments, and follows a symlink; checks a copy with
  `herdr config check` before replacing the file, and doesn't touch it when
  that fails; keeps a backup; then runs `herdr server reload-config`. It uses
  `$HERDR_CONFIG_PATH`, else herdr's own default path.
- **corral only adds text to it.** Nothing the user wrote is changed, moved or
  reformatted. Where the file leaves no place to add a part, such as an inline
  `ui` table, that part is left alone and `corral herdr print` is offered.
  Rewriting such a table, as corral does in its own config (DEC-29), was turned
  down: this file is the user's and another program's.
- **A customized part is never replaced.** The agents list, the spaces list
  and the tab bar entry are separate parts. One the user has set is left alone,
  and `corral herdr print` is offered for it.
- **`remove` takes out only what corral added,** with the plugin, the values
  and the agent view. A part edited since is left alone and named.
- **What corral added is on record:** the exact text and the file it went in,
  in corral's XDG state directory. `remove` takes out that text and no other, so
  a layout placed by hand stays, and so does everything if the record is lost;
  corral then names what is left. Recognizing corral's layout by what it says
  was turned down, as it would take out one the user placed. So were marker
  comments, which the user may have copied along with it.
- **After an upgrade** corral refreshes its plugin without asking, where it
  would otherwise offer: that rewrites only corral's own file. It asks again
  before changing the layout, and changes only a part that is still as it added
  it. Someone who placed the printed layout by hand is told that it changed;
  corral doesn't edit it. With the offer off corral does none of this by itself,
  as in DEC-33; `corral herdr install` does it at any time.
- **Only the corral that the plugin runs keeps it up to date.** Another one, such
  as a contributor's checkout or a run with another config file, neither
  refreshes the plugin nor asks about the layout, unless the one it runs is
  gone. `corral herdr install` points the plugin at the corral it is run from.
  Letting any corral refresh it was turned down: trying a checkout once would
  leave herdr running that checkout.
- **The printed layout can be shared.** It holds no path of its own to the
  user's home, so it can go in a dotfile repo; corral itself ignores dotfile
  managers (DEC-7).
- **herdr 0.9.5 or later.** corral still runs on older ones, without offering
  this. (#201)

## DEC-43: corral notices its own new releases and upgrades itself when asked (2026-12)

corral looks for a newer release of itself, says so, and upgrades only when
the user asks. (#224)

- **A notice, not a question.** The TUI shows a notification at start and a
  lasting mark on the main screen; the upgrades screen (`U`) lists corral first,
  with its Upgrade button. A question at every start, and one for each release,
  were turned down: corral releases often, and two other offers already open by
  themselves (DEC-33, DEC-42).
- **The command line says it in one line,** on stderr, at most once a day and
  only in an interactive run as DEC-33 defines it; it never asks. A `--json` or
  non-terminal run neither looks nor says anything. Leaving it to the TUI was
  turned down, as CLI-only users would never know.
- **`corral upgrade` does it,** at once, like `corral harnesses upgrade`, with
  `--dry-run` to only show the command and `--json` for the result. It is
  `current` when nothing newer than the installed corral is out, and exits 1 when
  the upgrade fails, can't be done for this install, or leaves the old version in
  place.
- **The installed version counts, not the running one.** The install may have been
  upgraded since this corral started, as under a TUI left open. Then no installer
  runs, `before` in `--json` is the installed version, and `corral upgrade` and the
  upgrades screen say that this is an older copy.
- **Upgraded the way it was installed, checked where that gets it.** Homebrew
  goes by the formula in corral's tap; uv, pipx and pip by PyPI, leaving out a
  release that was yanked or needs a newer Python than the install has. So
  corral never names a version the upgrade can't get yet. The Homebrew upgrade
  refreshes the tap first: `brew upgrade` alone may not know the release for a
  day.
- **Only for an install corral recognizes.** An editable or source install, one
  corral can't tell, or a corral that runs from outside the environment that would
  be upgraded (with `PYTHONPATH`, for example) gets no notice; the upgrades screen
  and `corral upgrade` say why they can't upgrade it.
- **Ctrl-C is the installer's to act on.** corral waits for it to end, starts no
  further command, and says which version is installed. Ending at once, as Python
  does by itself, can leave a half-made install.
- **At most once a day,** by the TUI (at start and while it stays open, as
  Control Center's does) and the command line together, in the background,
  without delaying the project list or a command. What the look found is kept
  in the XDG state directory, so a later start shows it without looking again.
  The upgrades screen and `corral upgrade` always look. A look that fails says
  nothing, except in those two.
- **The off switch** is `[upgrade] check = false`, also in the settings screen.
  Then corral never looks by itself; the upgrades screen and `corral upgrade`
  still work.
- **The TUI restarts itself** after its upgrade, as the new version, in the same
  terminal and with the same options; Homebrew may already have deleted the old
  version's files. Asking first, and quitting with a message, were turned down:
  one leaves a TUI that may fail, the other a bare shell in Control Center. The
  upgrade doesn't start while the TUI is still working on something else, and
  in "Upgrade all" corral goes last. A failed upgrade doesn't restart it.
- **The plugins follow by themselves.** The new corral refreshes its agent
  plugin and its herdr plugin as after any upgrade (DEC-33, DEC-42).
- **The shared part comes from [catkit-py](https://github.com/chocs-cat/catkit-py),**
  which corral depends on: how corral was installed, the newest version, running
  the upgrade, the restart's command, and the daily look. The wording, the setting
  and the screens stay corral's. Keeping a copy here was turned down: tack has
  nearly the same code, and each fix had to be made twice.

Changed 2026-12: the code moved to catkit-py, and with it came the rules on the
installed version, a corral running from elsewhere, and Ctrl-C, because `corral
upgrade` could upgrade another install than the running one, run an installer for
nothing, or be stopped with it midway. (#303)

## DEC-44: Linked git worktrees aren't listed by themselves (2026-12)

A linked git worktree beside its repo is usually a short-lived checkout an agent
made, not a project. `corral ls` (with `--json` too) and the TUI leave it out
when its main checkout is in the list, along with the projects inside it.

- **Listed when it is in use:** while it, or a project inside it, has a herdr
  workspace or is a favorite.
- **Only out of the list.** `corral up DIR`, `reveal` and `favorite` still take
  it, and its workspace label is the same as before.
- **Submodules and worktrees of a bare repository stay listed.** Neither is a
  second copy of a project in the list.

Nesting worktrees under their main repo was turned down: it adds rows for
something that is usually gone soon.

## DEC-45: What the mouse does in the TUI (2026-12)

- **A double click opens a project.** One click only selects its row, whatever
  the column, so a stray click can't start agents. A click on the selected row
  opening it, as before, and leaving opening to the keys were turned down. (#170)
- **A click on the fold marker** (`▸`, `▾`) folds or unfolds, and never opens.
  (#170)
- **The log never has the focus.** The project list keeps the keys, and the wheel
  still scrolls the log. A log that can be focused, with its focus shown and the
  way out documented, was turned down. (#173)
- **Only the left button** selects, opens or folds a project in the list: a double
  click there starts agents, and terminals use the other buttons to paste or for a
  menu. (#190)
- **Any button** presses a key or a button, picks in a dialog's list, switches tab
  or flips a switch, as in Textual. Changed 2026-12: these took the left button
  alone (#190, #257, #259), because that meant replacing Textual's internal
  classes, which a Textual update can break, and the shared look (DEC-62) doesn't.

## DEC-46: Ctrl+Q quits the TUI from any screen (2026-12)

- **`ctrl+q` quits wherever it is pressed,** in Settings, Upgrades or a dialog
  too. It is the usual way out of a Textual app and hard to press by accident.
  Having it say to go back to the project list first was turned down. (#174)
- **It asks first when Settings has unsaved changes,** those in an editor open
  over it included.
- **`q` stays a key of the project list** and does nothing on other screens,
  where it may be typed.
- **It never cuts off an upgrade.** While corral installs or upgrades something,
  or is about to upgrade itself (DEC-43), it says why it doesn't quit. This
  goes for `q` too, and for a yes to quitting without saving.

## DEC-47: Commands to run by hand are wrapped in `sh -c` only for fish (2026-12)

A command corral shows for upgrading it by hand runs in `/`, so that no
project's files come into it, and leaves the user's shell where it is. In most
shells that is a subshell, `(cd / && …)`, which fish doesn't have.

- **When `$SHELL` is fish, corral shows `sh -c 'cd / && …'` instead.** Showing
  that to everyone was turned down: it would work in every shell, but it is
  harder to read. (#235)

*Where:* catkit-py follows the same rule, and its code writes the command (DEC-43).

## DEC-48: How long corral waits for a new tab's shell and agent (2026-12)

- **The wait for a new pane's shell is a setting,** `shell_timeout_ms`: an agent
  can't start before the shell is at its prompt, and some shells take over a
  minute. When it runs out, the error says that the shell is what was slow. A
  longer fixed wait was the alternative. (#65)
- **`--timeout` covers the wait before the first prompt too** (DEC-34), instead
  of a fixed 30 seconds. An option or a config key of its own was turned down.
  (#122)

## DEC-49: corral asks the user's shell about a command that isn't on PATH (2026-12)

A pane's command may start with an alias or a function, which only the user's
shell knows of. When `PATH` has no such program, corral asks the shell
(`$SHELL -ic`, which runs their startup files) before it calls the program not
installed and leaves a plain shell (DEC-20).

- **Only then, and with a time limit:** a shell that doesn't answer in time
  counts as a no. The TUI asks in the background and never waits for it.
- Running the command anyway and letting the shell say that it isn't found was
  turned down: a missing yazi or lazygit would no longer be reported. (#93)

## DEC-50: A long orchestrator goal goes in a file (2026-12)

Claude Code doesn't run a slash command that arrives in a long or multi-line
paste, so an orchestrator opened with such a prompt never started, while corral
reported it as prompted.

- **corral handles it.** It writes the goal to a file and sends the orchestrator
  command on one short line that points to it. Refusing or warning about such a
  prompt, and only documenting the limit, were the alternatives. (#200)

## DEC-51: The orchestrator reports for Codex workers (2026-12)

Codex's sandbox keeps a worker's commands from herdr's socket, so `corral crew
report` fails there while herdr runs.

- **The orchestrator reports a Codex worker's issue and pull request itself,**
  and the error says that the connection was refused instead of telling the
  agent to start herdr. A Codex setting that allows the socket was to be
  documented only if there was a safe one. (#222)
- There is none for now: Codex can allow one socket by its path, but herdr's
  gives whoever connects every pane, so a command typed into a plain shell runs
  outside the sandbox.

Changed 2026-12: Antigravity CLI (`agy`) workers running inside its terminal
sandbox (`auto` mode or `--sandbox`) can also be blocked from herdr's socket;
the orchestrator reports their issue and pull request numbers itself when they
can't. (#330)

## DEC-52: The details scroll, and the log shrinks on short terminals (2026-12)

At 80x24 a project with several agents didn't fit in the details pane, which
couldn't be scrolled, while the log kept 10 of the 24 rows.

- **The details pane scrolls,** and **the log is shorter on a short terminal**.
  On a larger one the layout is as it was. Only making the pane scroll, and
  cutting each agent to one line, were the alternatives. (#171)

## DEC-53: Escape goes back one step in Add agent (2026-12)

- **Escape goes back one step** in Add agent (`a`) and in `c`, whose steps run
  the other way round, **and cancels on the first.** Having it cancel everything
  from any step, as before, was turned down. (#172)

## DEC-54: `--only-mine` holds stop and close to what the session opened (2026-12)

DEC-34 lets an orchestrator stop and close only what it created, which was only
an instruction. The crew records (DEC-40) let corral check it.

- **`corral stop` and `corral close` take `--only-mine`,** which refuses a target
  the records don't show the calling session opened. The orchestrator skill
  passes it each time. Without the flag nothing changes, for the user or for any
  other session. Turning the check on for a whole session, with an environment
  variable, was the alternative.
- **A workspace that also holds a tab or an agent the session didn't open is
  refused,** though the session created it.
- **When the records can't tell, it refuses,** such as after a herdr restart.
  (#145)
- **What a session opened includes its ended runs',** for as long as DEC-40 keeps
  the record: not once another agent session has taken the pane. A workspace of
  an earlier run may then also hold agents of the current one. What the session
  opened between two runs is in no crew, so it is refused. (#274)

## DEC-55: corral offers herdr's integrations, and asks first (2026-12)

herdr resumes an agent's conversation after a restart only with its integration
for that agent, and nothing in corral said when one was missing or out of date.

- **`corral harnesses` and the TUI's upgrades screen report it,** for Claude Code
  and Codex, **and offer to install it.** Installing changes the harness's
  settings, so corral always asks first. Only reporting it was the alternative.
- **A `--json` or non-terminal run never asks, and installs nothing** without an
  explicit command and `--yes`, as with `corral herdr install`.
- **corral says nothing about it when the user turned `resume_agents_on_restore`
  off.** (#144)

Changed 2026-12: extended to Antigravity CLI (`agy`), mapping corral's harness
name `agy` to herdr's integration target `antigravity-cli`, because herdr names
the agent kind `agy` and its integration `antigravity-cli`. `corral harnesses`,
`corral harnesses integrate [claude|codex|agy]` and the upgrades screen keep
reporting and accepting `agy`. (#330)

## DEC-56: `corral config get` and `set` take single values only (2026-12)

- **`corral config get KEY` and `corral config set KEY VALUE` cover the settings
  that hold one value,** with `--json`. Favorites, models, panes, tabs and the
  other lists stay out, and asking for one says where to change it. Verbs of
  their own for the lists, such as `config model add`, were the alternative. (#9)
- `set` checks and saves as the settings screen does (DEC-6), and a root override
  never reaches the file (DEC-5).

## DEC-57: CI runs without the uv cache (2026-12)

`setup-uv` can keep uv's downloads between runs. Over 164 jobs in 41 pull
request runs, a job that found the cache downloaded the same packages as one
that didn't and installed them no faster, because the action drops prebuilt
wheels from what it saves. Restoring it took about a second, and saving it up
to two.

- **Every job in `ci.yml` sets `enable-cache: false`.** Saving the cache on
  `master` so that pull requests find it, or keeping it as it was, were the
  alternatives. (#198)

## DEC-58: `corral crew wait` says why an agent stopped (2026-12)

An orchestrator needs to know when a worker has a result, and when it has
stopped without one. herdr's states say only that a turn ended.

- **`corral crew wait PANE` waits for one worker of the caller's own crew** and
  returns the first of these outcomes:
  - `done` or `blocked`: its latest turn ended with a `DONE:` or `BLOCKED:` line,
    also when it left a job running;
  - `dialog`: herdr shows it blocked;
  - `idle`: it stayed settled for the idle time without such a line. The result
    has its last lines;
  - `gone`: its pane or its agent no longer exists;
  - `timeout`: none of these in time.

  Each is an answer, so each exits `0`. A top-level `corral wait` for any agent
  was turned down: most agents don't end with these lines.
- **The caller gives the idle time on every call.** The command has no default
  and refuses to run without it, because only the orchestrator knows whether a
  task has quiet stretches, such as waiting on CI. A default of one, three or
  five minutes was the alternative.
- **corral remembers which turn it last reported,** by the number herdr gives
  each finished turn (`completion_seq`), and never reports that turn's closing
  line again. The line must also end the agent's last message, with no prompt
  after it. Having the orchestrator pass the number back was turned down, as one
  that forgets it gets the old result again; so was going by the screen alone,
  which shows the old line until a follow-up prompt starts.
- **Where herdr gives no turn number, a closing line isn't trusted,** such as
  after a herdr restart: the wait ends as `idle`, with the last lines to judge
  by. So does a second wait on a turn already reported. (#298)

## DEC-59: The TUI leaves corral only when asked to, with `o` (2026-12)

Opening a project used to switch herdr to its workspace, which took people out
of corral in the middle of opening several.

- **Enter, a double click and `u` build a workspace and stay in corral.** On a
  project whose workspace is already open they change nothing, and a message
  says that `o` switches to it. Having enter switch to an open workspace was
  turned down: pressing it twice would leave corral by accident.
- **`o` switches to the project's open workspace,** and builds nothing. It did
  the same as enter before.
- **The command line is unchanged:** `corral up` switches, unless `--no-focus`.
- **What isn't switched to starts on the utility tab's first pane,** not on the
  one DEC-27 picks: herdr (0.9) has no way to focus a pane without switching to
  its workspace. Switching there and back was the alternative; what is typed in
  between would go to the wrong pane.

## DEC-60: Stop and teardown starts over from inside herdr (2026-12)

`corral --fresh` refuses inside herdr (DEC-26). `T` in the TUI does the same
from there, in whichever workspace corral runs.

- **It closes every workspace, whatever its agents are doing,** after building a
  new Control Center as DEC-26 and DEC-31 describe. When that can't be built,
  nothing is closed.
- **It always asks,** listing every workspace and every running agent. A yes
  covers only what it listed: when a workspace or an agent has appeared since, it
  asks again.
- **It never runs beside another of corral's operations,** one begun since the
  yes included: what that opens would be in no question.
- **corral's own workspace goes last,** once herdr shows the new Control Center.
  That ends corral, so a process of its own closes it, and after it the main
  workspace of its repository when corral runs in a worktree's.
- **When another workspace doesn't close, corral's own stays open** and herdr
  doesn't switch, so the log can say what failed.
- **TUI only.** `--fresh` stays the way to do it from a plain terminal. A
  `corral teardown` command, beside `--fresh` or in its place, was turned down.
  Agents don't run it. Limiting it to Control Center was turned down too: there
  may be none yet.

## DEC-61: Control Center's label is a prefix and a name, both settings (2026-12)

`[control_center]` has `prefix`, `🟪` by default, and `name`, `Control Center` by
default. The workspace `corral --fresh` and `T` open is labelled with the two, a
space between them.

- **The prefix can't be blank.** An empty name leaves the prefix alone as the
  label. Going back to the default name, or refusing an empty one, was turned
  down. It is refused only when the prefix is `~` or has letters or digits: such
  a label could be a project's, which Control Center must not take (DEC-26).
- **Saving in the settings screen relabels the open Control Center,** when it
  opens the missing tabs (DEC-31). It is found by the label it had before the
  save. A prefix alone isn't enough, since another workspace can start with it:
  there has to be a `Corral` tab too. When several could be it, none is changed,
  unless corral runs in one of them. Waiting for the next `--fresh` or `T` was the
  rule at first, and still is for a change made any other way. (Changed 2026-12)
- **The prefix tells Control Center from other workspaces,** so its crew counts
  (DEC-41) stay when only the name changes. With a new prefix they go until it is
  relabelled. `Control Center` alone, its label before this, still counts.

## DEC-62: The TUI has the look catkit-py shares (2026-12)

corral's TUI takes its themes, status colours, stylesheet, header, keys bar and `?`
panel from `catkit_py.tui`, so that it and tack look alike and an improvement
reaches both. What that promises is in catkit-py's design.md, *The shared look*.
corral brings its name, its glyph `Ω` and its copper accent. (#319)

- **Two themes, dark and light,** and none of Textual's others.
- **An idle agent is grey, and green is for one that is done,** so finished work
  stands out. Working is `busy`, blocked is `error`, and idle, exited and unknown are
  `muted`, each with a glyph of its own. Idle in green too, told from done only by
  its glyph, was turned down.
- **The theme picked is saved at once in the config file,** as `theme` under
  `[tui]`: `"dark"`, the default, or `"light"`. It follows the config to other
  machines, like favorites (DEC-32), and `corral config get` and `set` take it as
  `tui.theme` (DEC-56). A state file for each machine, and always starting dark,
  were turned down. Only that setting changes in the file (DEC-6). When it can't be
  saved, corral says so and the theme stays on until it quits.
- **It is picked in the command palette only** (`ctrl+p`, *Theme*). The settings
  screen doesn't list it: nothing there applies before Save.
