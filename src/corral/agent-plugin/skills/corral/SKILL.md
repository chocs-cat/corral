---
name: corral
description: Drive herdr project workspaces with the `corral` CLI — build a workspace for a project (a utility tab plus model/effort agent tabs), open more agent tabs ("give me an Opus high tab", "another Sonnet in courses"), stop agents, close whole workspaces, open a project's folder in Finder or the Linux file manager, and list which projects have workspaces and what their agents are doing. Use this whenever the user wants to open, set up, launch or get started on a project in herdr, says "open X in herdr" or "set me up for Y", asks for a new agent tab or pane with a given model/effort, wants to stop an agent or close a workspace, asks what is running where, or wants a herdr agent prompted at a later time. Also covers upgrading corral itself, or Claude Code, Codex and Antigravity CLI through corral, corral's config (~/.config/corral/config.toml) and the herdr workspace-trust prompt.
---

# corral

corral rounds up the projects under a root directory (default `~/Code`) into
[herdr](https://herdr.dev) workspaces. herdr is a terminal agent multiplexer:
a *workspace* holds *tabs*, a tab holds *panes*, a pane is a terminal.

A corral workspace has one shape:

| Tab | Label | Contents |
|---|---|---|
| utility | the project label (`courses`, `shop/api`) | configurable panes; by default yazi (file manager) on top, a shell bottom-left (35%), lazygit (git UI) bottom-right (65%), which gives way to a shell outside a git repo |
| agent tabs | `<Model>•<effort>` (`Sonnet•medium`, `Opus•high`) | one interactive agent each |

A second tab of the same model and effort is `Sonnet•medium-2`, then `-3`.
The agent in it is named after the label (`claude-sonnet-medium-2`).

A session running the orchestrator skill has the config's `orchestrator_tab`
(default `💎`) as its whole tab label instead. It is not a `<Model>•<effort>`
tab: asking for its model opens a new tab. Several can share the label, so
address them by pane id.

**Use the CLI with `--json`, not the TUI.** Bare `corral` opens an
interactive TUI meant for the human. Every command takes `--json`: the result
is JSON on stdout, progress lines go to stderr. Exit codes: `0` ok, `1` some
target failed, `2` usage or config error, `3` herdr not running or out of reach.
In a sandboxed agent, as Codex's are by default, `3` with "isn't allowed to
connect to herdr's socket" doesn't mean that herdr is down: don't start it.
Whoever opened the agent runs the command instead.

## Look before acting

```sh
corral ls --json            # every project: path, branch, workspace, agent tabs
corral ls --open --json     # only projects that have a workspace
corral ls --favorites --json  # only the user's favorite projects
corral models --json        # model keys, tools, effort levels
corral tools --json         # the utility tab's programs: installed?, how to install
corral harnesses --json     # Claude Code, Codex and Antigravity CLI: installed and latest version, upgrade command, herdr's integration
corral plugin --json        # corral's agent plugin in Claude Code and Codex: installed?, version, marketplace
```

In `ls` output each project has `favorite` (true for the user's favorite
projects, not for the folders inside a favorite parent), and `workspace: null` or
`{id, label, status, tabs, agents: [{label, status, pane_id, name, kind}]}`.
Agent `status` is herdr's `idle` / `working` / `blocked` / `done` / `unknown`,
or `exited` for an agent tab whose agent has gone. `other_workspaces` lists
workspaces that belong to no project under the root.

Project labels are paths relative to the root: a nested repo is
`shop/api`. A plain folder nested below a top-level folder (one that isn't a
git repo and holds none) appears in `ls`, with `is_repo: false`, only when
the config's `nested_folders` is on; a folder inside a git repo never does.
A linked git worktree whose main checkout is listed appears only while it has
a workspace or is a favorite; open one with `corral up` and its path.
A symlink in the root to a directory elsewhere is a project under the link's
name; its `path` is the directory itself, and `up` with either path labels the
workspace with the link's name.
The home directory is always a project, listed first and
labelled `~` (`corral up ~`; quote the label, `'~'`, when you pass it to
`close`). Refer to projects by path when running `up`; `ls` gives you
the path.

## Opening a project

```sh
corral up ~/Code/courses --json                     # build, or focus if it exists
corral up ~/Code/api --agent opus/high --json       # choose the agent tab(s); repeatable
corral up ~/Code/notes --no-agent --json            # utility tab only
```

If the workspace exists, `up` only focuses it and changes nothing; add
agent tabs to it with `corral tab`.

`--prompt TEXT` gives every agent tab `up` builds its first task (see
*Giving a new agent its first prompt*). `--prompt` with `--no-agent` is a
usage error.

`--no-focus` leaves the user's focus where it is. Use it when acting in the
background.

## Adding agent tabs

```sh
corral tab opus/high --json                          # in the workspace you run in
corral tab sonnet -w w5 --json                       # effort defaults to medium
corral tab sonnet --new -w w5 --json                 # another one -> Sonnet•medium-2
```

Without `--new`, a model/effort that already has a tab is focused rather than
duplicated. When the user asks for *another* or *a second* agent, pass `--new`.
`-w` defaults to `$HERDR_WORKSPACE_ID`. Get other workspace ids from `corral
ls --json`.

The result is a list of `{label, action, agent, pane, error, prompted,
prompt_error}`, one per spec. `action` is `added`, `have` (an existing tab,
focused) or `failed`; `agent` and `pane` are the new agent's name and pane
id. `up`'s result carries the same objects in `tabs`, the utility tab first.
The utility tab is `failed` when a pane's command didn't launch, with `error`
naming the command and why (exit 1); the workspace, the tab and the pane stay
open, so don't build it again. A program that isn't installed, or a git-only
pane outside a git repo, is a plain shell and not a failure.
An agent tab `failed` with `agent_pane_busy` means its shell wasn't at its
prompt within `shell_timeout_ms` (90 seconds by default; `--timeout` doesn't
change it): tell the user their shell starts slowly.
With a slow shell or agent, `up` and `tab` can take several minutes, longer
with several agents. If your own command tool has a time limit, set it to
allow that: corral cut off part-way leaves a tab whose agent may not have its
prompt.
`up`'s own `action` is `created`, `focused`, `planned` (`--dry-run`) or
`failed`, with `error` saying why: the path names a `~user` that doesn't exist
(exit 1). A path that isn't a directory is a usage error (exit 2).

### Giving a new agent its first prompt

```sh
corral tab opus/high --new -w w5 --prompt "Fix the failing tests in tests/test_api.py" --json
corral up ~/Code/api --agent opus/high --agent sonnet --prompt "Read README.md and summarize it" --json
```

Each agent tab the command opens gets the text once its agent is ready
(idle, and still idle a second later). corral submits it and returns; it
doesn't wait for the agent to finish. Check progress with `corral ls --json`
(the agent's `status`). A tab the command only focuses (`have`, or `up` on a
workspace that exists) gets nothing, so pass `--new` to `tab` when the
prompt must reach a fresh agent.

In the result, `prompted` is `true` for each tab that got the prompt:
delivered, not started. An
added agent tab that didn't has `prompted: false` and the reason in
`prompt_error`: its agent is `blocked` (almost always the workspace-trust
prompt, below; nothing is typed into it), it exited, or it wasn't ready
in time (`--timeout MS`, which also covers the agent's start; default
`agent_timeout_ms`, 60 seconds). Then the command exits `1`; the tab and its
agent stay open, and you can prompt the agent later yourself with `herdr agent
prompt <pane> "…"`. Text starting with `-` must be written
`--prompt=TEXT` (`--prompt="-v is the verbose flag"`); with a space the CLI
reads it as an option and exits `2`.

The text is sent exactly as written; only an empty one is refused (exit `2`).
`herdr agent prompt` sends it the same way. So:

- Write a slash command as it is, `"/compact"`, with no space before it: Codex
  takes a command after a space for plain text.
- A mistyped command starts nothing, though `prompted` is `true`. Codex leaves
  it in its input box, and does the same with text that starts with a one-part
  path (`/tmp is full`): start with another word. Read the pane when it matters
  that a command ran.
- A long or multi-line command may arrive as plain text: keep a command and its
  arguments on one short line.
- Text starting with `!` runs as a shell command.

When the prompt is the orchestrator command in the agent's own form
(`"/corral:orchestrator <goal>"` for claude, `'$corral:orchestrator <goal>'`
for codex), the new tab's `label` is `orchestrator_tab` and its agent is named
like `claude-orch-opus-high`. Start one only when the user asks. The words
`unattended`, and `keep` or `close` (what happens to its finished agents' tabs),
go before the goal, and only if the user said them.

The goal can be of any length. An agent may not run a command that arrives in a
long or multi-line text, so when the prompt has a line break or more than 500
characters corral writes the goal to a file in
`${XDG_STATE_HOME:-$HOME/.local/state}/corral/goals/`, readable only by the
user, and sends the command on one line that points to it, those words
included. If the file can't be written, the agent isn't prompted
(`prompt_error`). `herdr agent prompt` doesn't do this: with it, keep the
command and its goal on one short line.

`corral name-orchestrator --json` makes the session it runs in an orchestrator,
the head of a *crew*, and gives its tab that name. It takes
no target; the orchestrator skill runs it, you don't need to. The result is
`{action, label, tab, error}`, `action` `renamed`, `off` (`orchestrator_tab`
is empty) or `failed` (exit `1`). Outside a herdr pane it heads no crew and exits
`2`, or `0` with `off`.

## An orchestrator's crew

corral records every agent an orchestrator opens with `corral tab` or `corral
up` as a worker of its crew, in any project, prompted or not, and each
workspace it creates. A tab only focused, a failed start and a dry run record
nothing, and neither does any other session. `--issue N` and `--pr N` on both
commands say what each agent opened works on:

```sh
corral tab opus/high --new -w w5 --issue 149 --prompt "Fix issue 149" --json
```

When a record can't be written, stderr says so and the agent opens all the
same, with the same result and exit code.

```sh
corral crew --json                                    # every crew, from anywhere
corral crew goal "Release 0.18" --json                # the run's goal
corral crew add w5:p3 --json                          # an agent opened before it headed a crew
corral crew report w5:p3 --issue 149 --pr 168 --json  # what a worker is on
corral crew report w5:p3 --needs-you "Shall I push?" --json   # a question for the user
corral crew report --pr 168 --json                    # a worker, on itself
corral crew wait w5:p3 --idle 300000 --json           # wait until a worker stops, and say why
corral crew finish w5:p3 --json                       # its result is recorded; close its tab
corral crew end --json                                # the run is over
```

Bare `crew` gives `{crews, error}`, each crew `{id, mine, goal, ended,
orchestrator, workspaces, workers}`. `mine` marks the crew of the session you
run it in. `orchestrator` is `{pane, agent, label, workspace, workspace_label,
project, status}`, or null once its pane is gone. A worker has the same keys and
`{issue, pr, question, finished, open, added, heads}`: `issue` and `pr` are
numbers or null, `question` is what it left for the user, `finished` says its
result is recorded, and `open` is false for a finished one whose tab has closed.
`added` marks one put in with `add`, and `heads` is the id of the crew a worker
heads itself. `status` is as in `ls`, or `closed`. `workspaces` lists the ones
the orchestrator created, as `{id, label}`. After a herdr restart corral can't
tell one from a project the user reopened under the same name, so this list
alone is no reason to close a workspace.

The other commands change only the crew of the session that runs them, by its
pane, so run them from the orchestrator's own session. The one exception is
`report`: any worker may run it on itself, with no pane id, and it goes to the
crew of whoever opened it. A pane that isn't in the crew is refused, nothing
changes and the exit code is `1`; outside a herdr pane they exit `2`. Their
result, but for `wait`, is `{action, pane, closed, note, left, error}`: `action`
is `set`, `added`, `reported`, `finished`, `ended`, `refused` or `failed`, and
`left` lists the panes still open at `end`.

- `add` takes the pane id of a running agent that is in no crew. Use it only
  for one this session opened itself. corral never closes it.
- `report` changes only the values given, and an empty one clears it. Numbers
  are `149` or `#149`.
- A question clears by itself once its worker starts working again. One a
  worker reports on itself stays through the end of that turn. If it was
  settled some other way, clear it with `--needs-you ""`.
- `wait` returns once a worker has stopped, as `{action, pane, line, tail,
  error}`. `action` says why, and each of these exits `0`:
  - `done` or `blocked`: its last message ended with a `DONE:` or `BLOCKED:`
    line, which is in `line`. It may have left a job running.
  - `dialog`: it waits at one.
  - `idle`: it stayed settled for the `--idle` time without such a line. `tail`
    has the last lines on its screen. It isn't a result: read the pane.
  - `gone`: its pane or its agent is.
  - `timeout`: none of these within `--timeout` (600000 by default).

  Both times are in milliseconds. `--idle` is required, and shorter than
  `--timeout`: give more than the task's quiet stretches, such as waiting on CI.
  Each turn's line is given back once; after that, and where herdr has no number
  for the turn, as after a restart, the answer is `idle`. `pane` is where the
  worker is now. `refused` and `failed` exit `1`, as with the others. Waiting
  changes nothing else on record, and other commands can run meanwhile.
- `finish` says you have a worker's result, and closes its tab (its own pane,
  as `stop` does) unless the config's `[crew] finished` is `"keep"`; `--keep`
  and `--close` override that. `closed` says whether the tab is closed. It is
  refused while the worker is `working`, `blocked` or waiting on the user (a
  `question`), or heads a crew with unfinished workers. One put in with `add` is
  recorded and stays open, and `note` says so. So does one corral can't
  recognise after a herdr restart: only the agent's session tells it from a tab
  the user opened since, and herdr knows that only with its integration for that
  agent. When the close fails, `action` is still `finished`, `error` says why
  and the exit code is `1`. Running it again tries again. With `closed` true, an
  `error` means only that the records weren't updated after the close. A worker
  left open and given more work is unfinished again.
- After `end`, workers whose tabs are open stay listed until they close.
  Opening another agent before then resumes the run. After that, or for a new
  goal, `corral name-orchestrator` starts the next one.

When corral's herdr plugin is linked, these commands also update herdr's agents
and spaces lists and its tab bar, and the plugin runs `corral herdr sync` for
the rest, so you don't need to. `corral herdr sync --json` gives `{action,
changed, workspaces, view, error}`: `action` is `synced`, `waiting` (another
sync is about to do it), `not-connected` (no plugin: nothing is reported, exit
`0`) or `failed`, and `changed` lists the panes whose line changed, and
`workspaces` the workspaces. `view` is `set` or `cleared` when it changed the
list's order, which keeps crews together unless `[crew] group` is `false`. When
they can't be updated after one of the commands above, stderr says so and the
command's result and exit code stay as they are. When connected, herdr also
shows the user a notification at `end`, for a new question from an agent that
isn't at a dialog, and, with `[crew] pr_toasts`, for a new `--pr` in `report`.
Don't count on it: herdr may drop one.

`corral herdr --json` says whether it is connected, without changing anything or
needing a running server, and always exits `0`: `{connected, herdr, supported,
plugin, config, parts: [{name, state}], error}`. `herdr` is its version, or
null, and `supported` whether that is recent enough. `plugin` is `linked`,
`disabled`, `missing` or `unknown`. `config` is the path of herdr's config, and
a part's `state` there is `current`, `outdated` (as an earlier corral had it),
`missing`, `customized` (the user's own) or
`unknown` (`error` says why the file can't be read). `corral herdr print --json`
gives the layout herdr's config needs for this, as `{parts: [{name, toml}]}`
with the parts `agents`, `spaces` and `tab_bar`; it changes nothing. A config
with a `[ui]` table already takes `tab_bar`'s `tab_bar_right` in that table, or
only its entry if it has that list too: herdr ignores a whole file that has two
`[ui]` tables.

`corral herdr install` connects corral: it links its herdr plugin and adds the
layout's missing parts to the user's herdr config. **Run it only when the user
asks for it.** Show them `corral herdr install --dry-run --json` first, then pass
`--yes`: with `--json`, or without a terminal, it can't ask, so without `--yes`
it changes nothing, answers `needs-yes` and exits `1`. `--plugin-only` leaves
herdr's config alone, for a user who puts the printed layout there. It gives
`{action, plugin, config, parts: [{name, action}], diff, backup, error}`:

- `action` is `installed`, `current` (nothing to do), `planned` (a dry run),
  `needs-yes` or `failed`, which exits `1` (`3` without herdr). With `planned` and
  `needs-yes`, the rest says what it would do.
- `plugin` is `linked` or `current`; when it `failed`, `linked` says that the
  plugin was linked all the same.
- A part is `added`, `updated` (an earlier corral's text, replaced), `current`,
  `customized` (the user's own), `outdated` (an earlier corral's text that the user
  placed or changed) or `no-place` (the file has nowhere to add it, such as an
  inline `ui` table). The last three are left alone, which isn't a failure: offer
  the user `corral herdr print`.
- `diff` is the change to the file at `config`, and `backup` the path of the file
  as it was. After `failed` the config is as it was, unless `error` says otherwise.

On its own, corral offers this to the user when the TUI starts and when a command
runs at a terminal, and keeps a connection up to date after an upgrade. A `--json`
or non-terminal run never does, so your commands don't. `[herdr] offer = false` in
the config turns it off; `corral herdr install` works either way.

`corral herdr remove` disconnects it, also **only when the user asks**, with the
same `--dry-run`, `--yes` and JSON. `action` is then `removed`, `current` (nothing
to take out), `planned`, `needs-yes` or `failed`. `plugin` is `removed`, `missing`
or `not-corrals` (linked from another folder: left alone). A part is `removed`,
`missing`, `edited` (changed since corral added it) or `not-corrals` (the user put
it there); the last two stay in the file, so tell the user. It takes out only text
corral has on record, never a layout placed by hand. When it `failed` with `parts`
filled in, the config was done and the rest wasn't: run it again.

## Stopping agents, closing workspaces

```sh
corral stop "Opus•high" -w w5 --json         # by tab label, agent name, or pane id
corral stop --all -w w5 --json               # every running <Model>•<effort> tab in w5
corral close courses --dry-run --json        # what would go: tabs, running agents
corral close w5 --json                       # by id or exact label
corral close w5 --only-mine --json           # an orchestrator: only what it opened itself
```

Stopping closes the agent's pane; herdr has no `agent stop`. When the user says
to stop something, just do it. `--all` leaves an orchestrator's tab running,
like any agent tab not named `Model•effort`, and names what it left on stderr
(stdout without `--json`), not in the JSON. A label several agent tabs share
fails (`ambiguous: ` and their pane ids): pass the pane id.

Closing a workspace takes every tab, pane and agent with it, and herdr doesn't
ask for confirmation. Run `--dry-run` first and be sure of the id. corral
refuses a label that several workspaces share, and refuses the workspace you
are running in unless `--include-self` is passed. Don't close anything the
user didn't ask you to close. Their own sessions, possibly including yours,
live in these workspaces.

A repository's main workspace can't close while its linked worktrees (`herdr
worktree create`) have open workspaces: it is `failed`, in a dry run too, and
`error` names them (`its repository's worktrees have open workspaces: w7
'fix-login'`). Tell the user which they are; close them only if the user asks.
Named in the same command, in any order, they close first.

`--only-mine`, on both, is for a session that heads a crew. It refuses
(`action: "refused"`, the reason in `error`, exit `1`) any target the crew
records don't show this session opened: an agent that isn't its worker or was put
in with `crew add`, a workspace it didn't create, and one it created that holds
any other pane or agent, even one split beside a worker. It refuses as well when
the records can't tell (after a herdr restart, or when they can't be read) and in
a session that has headed no crew; outside a herdr pane it exits `2`. `close
--only-mine` still works after `corral crew end`, and after `corral
name-orchestrator` starts another run in the same pane, though `corral crew` no
longer lists the ended crew. A herdr restart ends that, and so does another agent
session in the pane, where herdr reports sessions: another agent, or a new
conversation (`/clear`, a fork); compacting or resuming the same conversation
doesn't. What the session opens between `end` and the next
`name-orchestrator` is in no crew, so it is refused. Several targets are judged
one by one, and with `stop --all` each agent is. Never repeat a refused command
without the flag: leave the target open and tell the user.

## Starting fresh

`corral --fresh` is the user's reset button: it closes every workspace and
leaves one, labelled `🟪 Control Center` unless the config says otherwise, with a
`Corral` tab running the TUI and then the tabs the config lists
(`[control_center]`, under *Configuration*).
Don't run it. It refuses inside herdr, and it would close everything, yours included.
When the user wants to start over, tell them to run `corral --fresh` from a
plain terminal (`--dry-run` first shows what it would close). Control Center
belongs to no project: `corral ls --json` lists it under `other_workspaces`.

Inside herdr, the user has two TUI keys for this: `T` (stop and teardown) closes
everything, running agents included, and opens a new Control Center; `X` (close
inactive) closes only the workspaces with no open agent session. Neither has a
CLI command; don't try to do the same with `corral close`.

## Revealing a folder

```sh
corral reveal shop/api --json               # a project's folder, in Finder / xdg-open
corral reveal w5 --json                     # the folder of workspace w5
corral reveal --dry-run --json              # which folder and command, without opening
```

`reveal` opens a folder in the system file manager. The target is tried, in
order, as a workspace id, a project label as `ls` lists it (`shop/api`, `~`),
the exact label of a workspace that belongs to no project (refused when
several share it, as `close` refuses), then a directory path (`~` expanded,
relative paths from the current directory). With no target it reveals the
workspace you are running in (`$HERDR_WORKSPACE_ID`), else the current
directory. A workspace's folder is its project's path, else its first pane's
directory.

It works with herdr down: then only paths and project labels resolve, and a
workspace target fails saying herdr isn't running. It never exits 3; a target
that resolves to nothing, an unsupported platform or a failed opener exits 1.

The result is one object, `{target, path, workspace, command, action,
error}`. `action` is `opened`, `would-open` or `failed`; `path` is the
resolved folder (`""` when none was found) and `command` the opener
(`["open", path]`, or `[]` when there is none). `workspace` is the id of the
workspace the target named or defaulted to, and `""` for a project label or a
path, even when that project has a workspace.

It opens a window on the user's desktop: on Linux it needs a graphical
session, and on macOS over SSH it opens Finder on the Mac's own screen. Use
it only when the user asks to see a folder.

## Favorites

```sh
corral favorite shop/api courses --json     # mark favorites, appended last
corral favorite --remove shop/api --json    # unmark one
```

A target is a project label as `ls` lists it (`shop/api`, `~`), else a
directory path (`~` expanded, relative paths from the current directory).
Adding a folder `ls` doesn't list fails. `--remove` also takes the path of a
`favorites` entry that matches no project (a deleted or uncloned folder).
Neither needs herdr, and neither moves anything in `ls`, which keeps its
order and marks favorites `★` in text.

The result is `{favorites, results}`: `favorites` is the config's list after
the change, as written, and each result is `{target, project, path, action,
error}`, with `action` `added`, `removed`, `unchanged` (already so) or
`failed`. Any failed target exits 1; the others still apply. When the config
file can't be read or written, the targets that would have changed fail and
the file is left alone. Mark favorites only when the user asks.

The TUI shows favorites in a section of their own above the other projects,
in the list's order. The CLI has no command to reorder them: the user does
that in the TUI (`K` / `J` on a favorite) or in the config file. The TUI also
marks and unmarks them with `f`, and picks up `corral favorite` changes on
its next refresh.

## Configuration

`corral config path` prints the file location: `$CORRAL_CONFIG`, else
`$XDG_CONFIG_HOME/corral/config.toml`, else `~/.config/corral/config.toml`,
on macOS too. `corral config init` writes a commented starter file, and
`corral config show` prints the settings in effect. The root can also come
from `--root` or `$CORRAL_ROOT`. `scan_depth` sets how deep below each
top-level folder `ls` looks for nested repos, and `nested_folders = true`
also lists the plain folders there. `favorites` is the list of favorite
projects, in order, as absolute or `~` paths (`favorites = ["~/Code/shop/api"]`,
a top-level key, so above the first table); a relative entry exits 2, and one
that matches no project is ignored. `corral favorite` changes it, and
`corral config show` prints it as written. `orchestrator_tab` (also top-level)
is the label of an orchestrator's tab, `""` to leave those tabs' labels alone;
one that reads as `<Model>•<effort>` exits 2. `favorite_commands` (top-level
too) lists the first prompts the TUI offers for a new agent (`a` and `c`
there), in order, `["/corral:orchestrator"]` without the setting and `[]` for
none; each is one line of text, and anything else exits 2. The CLI doesn't use
it: pass `--prompt`. `agent_timeout_ms` is how long an agent gets to start, and
then to be ready for its prompt (`--timeout` overrides it), and
`shell_timeout_ms` how long a new tab's shell gets to reach its prompt; both
are top-level, from 1000 to 300000. `[crew] finished` (`"close"`, or `"keep"`)
says whether `corral crew finish` closes the worker's tab, `group` whether
herdr's agents list keeps crews together, and `pr_toasts` whether herdr
announces a new pull request. `[tui] theme` (`"dark"`, or `"light"`) is the TUI's
theme, which people pick in its command palette (`ctrl+p`). They can change every
other setting from the TUI's settings screen (press `,`), so point a user there rather than changing the file for them
unless they ask.

When they ask, `corral config set KEY VALUE` changes one setting that holds a
single value, checked and saved as the settings screen does it, and
`corral config get KEY` reads one. The keys: `root`, `scan_depth`,
`nested_folders`, `orchestrator_tab`, `refresh_seconds`, `agent_timeout_ms`,
`shell_timeout_ms`, `utility.enabled`, `control_center.prefix`,
`control_center.name`, `harnesses.claude.command`,
`harnesses.codex.command`, `harnesses.agy.command`, `plugin.install`, `herdr.offer`, `upgrade.check`,
`tui.theme` (`dark` or `light`), `crew.finished`, `crew.group` and
`crew.pr_toasts`. A switch is `true` or
`false`; `""` empties a text setting. Lists are left out, and asking for one
says where to change it. Both read the file's value (or the default), not a
`--root` or `$CORRAL_ROOT`, which is never saved. `get --json` prints `{key,
value, file, override}`: `file` is null when there is no config file, and
`override` is the root this run uses instead of the file's, else null.
`set --json` adds `before` and `action` (`changed` or `unchanged`). An unknown
key or a refused value exits 2 and changes nothing.

`[[utility.panes]]` lists the utility tab's panes in the order they're
built: each has a `name` and a `command` (`""` is a plain shell), and every
pane after the first `split`s an earlier one by name, `right` or `down`,
taking `percent` (10 to 90) of it. `focus = true` marks the pane that starts
focused (else the first plain shell, else the first pane), and a
`git_only = true` pane opens a plain shell when the project isn't in a git
work tree. The older `[utility]` keys (`top`, `bottom_left`, `bottom_right`,
`top_percent`, `bottom_left_percent`) are a shorthand for the default shape,
a pane on top and two below, with its lazygit pane git-only; a file uses them
or `panes`, not both, and a bad layout exits 2. `corral config show` prints
`utility` as `{"enabled": …, "panes": [{"name", "command", "split",
"direction", "percent", "focus", "git_only"}, …]}`, the shorthand expanded
and `split`, `direction` and `percent` null on the first pane. A pane whose
program isn't installed, whose command can't be parsed (an unclosed quote), or
that is git-only outside a repo, gets a plain shell, and `corral up` reports
it. A name not on `PATH` still runs when the user's shell (`$SHELL`) knows it:
an alias or a function. Shell syntax, builtins and variables run as written
(`cd web && npm run dev`, `$EDITOR notes.md`), and a relative path is looked
up from the project's folder. `corral tools --json` says which `panes`
(by name) run each program, whether yazi and lazygit are installed and how
corral would install them; it leaves out panes that run shell syntax, an alias
or function of the user's shell, or a relative path.
`corral tools install [yazi|lazygit]` installs them with Homebrew, pacman or
go. It installs software on the user's machine (pacman runs under sudo), so
ask before running it.

`[control_center]` has the label of the workspace `corral --fresh` opens:
`prefix` (`"🟪"`; not blank, no spaces) and `name` (`"Control Center"`; `""` leaves
the prefix alone, which must then be a symbol), joined by a space.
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

- `command` (a shell command) or `agent` (a `model[/effort]` spec), never
  both; with neither, the tab is a plain shell. One pane per tab.
- `name` is the label: unique, not `Corral`, and required unless the tab runs
  an agent. Unnamed agent tabs of the same spec get `-2`, `-3`.
- `folder` is an absolute or `~` path, the home directory when absent. It is
  checked only when the tab is opened, so make sure it exists.
- Append entries at the end of the file. Above top-level keys such as `root`,
  they would take those keys in: a key below a table header belongs to it.

Check the edit with `corral config show --json`: a bad entry exits 2 with a
message naming it, else `control_center` is `{"prefix", "name", "tabs": [{"name",
"command", "agent", "folder"}, …]}`, `""` for a tab's unset key. An edit of the
file, or `corral config set`, applies the next time the user runs `corral --fresh`,
which you don't run. To have it in the Control Center that is open, the user can
save in the settings screen's Control Center tab, in a corral running inside herdr:
that relabels it and opens the configured tabs that aren't open, and closes
nothing. A tab that can't be opened is reported and doesn't stop the rest, and a
program that isn't installed leaves a plain shell.

`corral harnesses upgrade [claude|codex|agy]` upgrades Claude Code, Codex and
Antigravity CLI, each the way it was installed (`brew upgrade`, `npm install -g`
for Claude Code and Codex, or its own `update`), or with the config's
`[harnesses.<name>] command`. With no name it upgrades every installed one,
skipping one already on the latest version (`outdated: false`
in `corral harnesses --json`; `latest` is null when it couldn't check). After
upgrading `agy`, corral refreshes its cached model list (keeping the saved list
if `agy` can't answer). Run it
with `--dry-run` first to show the commands and versions, and ask before
upgrading: it changes software on the user's machine. Agents already running keep their
version until restarted.

In `corral harnesses --json`, `integration` is herdr's integration for that
harness, the hook that lets herdr resume its conversations after a restart:
`current`, `outdated` or `missing`; null when the harness isn't installed, herdr
can't say, or the user turned resuming off (`resume_agents_on_restore`), when
you shouldn't bring it up. `corral harnesses integrate [claude|codex|agy]`
installs or updates it (for `agy`, running `herdr integration install
antigravity-cli`). It changes the harness's settings: show the user what `--dry-run`
prints, and pass `--yes` only once they agree. `--json` gives one
`{name, action, command, before, after, error}` per harness, `action` one of
`installed`, `current`, `planned`, `needs-yes` (without `--yes` it changes
nothing and exits 1), `cancelled`, `not-installed`, `unknown`, `failed`. Agents
already running need it from their next start.

`corral upgrade` upgrades corral itself to its newest release, with the tool
that installed it: Homebrew, uv, pipx or pip. As with the harnesses, run it with
`--dry-run` first to show the commands and versions, and ask before upgrading.
`--json` gives one object, `{action, commands, before, after, latest, via, error}`:

- `action`: `upgraded`, `current` (nothing newer than the installed corral is
  out; nothing was run),
  `planned` (`--dry-run`), `failed` or `unsupported`. The last two exit 1, and
  `error` says why.
- `commands`: what it ran, or would run, in order, each an argv list; `[]` for
  `current` and `unsupported`. When it couldn't look for a newer version it ran
  nothing, `latest` is null, and `error` gives the same commands to run by hand,
  as a shell line. Run that line, not the argv lists: it also sets the
  environment variables they need, and changes to `/` first, as corral does.
  In a project's folder, an installer could run that project's code.
- `before` and `after`: the version installed before, and the one installed now
  (null when `planned`, or when the installed corral doesn't say). `before` can be
  newer than the corral you ran, when that is an older copy.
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

`corral plugin --json` reports corral's agent plugin (these skills) per
harness: `{version, folder, harnesses: [{name, title, installed, plugin_installed,
plugin_version, enabled, source, local, current, error}]}`.
corral ships the plugin and installs it from `folder`, its own copy of the
files, which Claude Code and Codex have as the `corral` marketplace.
`installed` is the harness; `source` is where its corral marketplace comes from
(null when it isn't added), and `local` whether that is a path: `folder`, or a
checkout. `current` says the harness has the plugin from `folder` with the
files of the corral you ran. `error` says why a harness's plugins couldn't be
read. The command changes nothing, not even a missing `folder`, which
`corral plugin install` writes again.

`corral plugin install [claude|codex]` installs the plugin at user level, or
updates it, from this corral's own files; nothing is downloaded. A `corral`
marketplace from anywhere else, a local checkout too, is replaced, even one Codex
can't load because its folder is gone (`corral plugin` gives that as `error`). One already
`current` is left alone. With no name it does both, skipping (`action: "skipped"`)
a harness that isn't installed; a named one that isn't is `not-installed` and
exits 1. `--json` gives one `{name, action, commands, before, after, error, note}`
per harness, `action` one of `installed`, `updated`, `current`, `planned`
(`--dry-run`), `skipped`, `not-installed`, `failed`; a failure in one harness
exits 1 with the other still done. `commands` can be empty when only `folder`
changes, which Claude Code reads in place. A plugin the user disabled stays
disabled in Claude Code, but Codex turns it on to update it: `note` says which.
It changes the harnesses' settings: run it with `--dry-run` first and ask before
installing. A running session picks the plugin up when restarted.

On its own, corral offers the plugin when the TUI starts and when a command
runs at a terminal (at most daily), updates a stale one and moves one installed
from GitHub to its own `folder` without asking. It leaves alone a checkout's
marketplace, a plugin disabled in Codex, and everything while the corral that
last installed the plugin is another one and still there. A `--json` or non-terminal run never
does any of that, so your commands change no harness setup. The config's
`[plugin] install = false` turns it off; `corral plugin install` works
either way.

`corral models --json` lists the models, each with its `source` and effort
levels; check it rather than guessing a key. Built-in models come from the
installed CLIs (`claude-code`: the aliases `opus`, `sonnet`, `fable`,
`haiku` and any other `claude --help` names, with its effort levels;
`codex`: `codex debug models`; `antigravity-cli`: adjustable Gemini models
from `agy models`, cached in corral's XDG state directory per `agy` version
for 24 hours, kept in use while `agy` can't answer with failed queries
remembered for an hour, and always refreshed by `corral models`), or from
corral's `packaged` list when a CLI can't say (and, for Antigravity CLI, no
list was ever saved). For Codex and Antigravity CLI, the first model of each family
has the short key (`sol`, `astra`, `luna`; `neon`, `carbon`, `helium`,
`hydrogen`) and repeats or collisions keep their version (`5.6-sol`). Effort
levels differ by model (Luna has no `ultra`; Carbon has no `xhigh`).

Built-ins update themselves, so don't copy them into the file. To drop one,
add its key to `hide_models`. To add a model, add a `[[models]]` entry (a
`custom` model) with `key`, `tool` (the herdr agent kind: claude, codex,
gemini, opencode, …), `display` and `args` (`{effort}` is substituted), and
`efforts` for its levels (without it, those of its agent's first built-in
model). A custom model with a built-in's key replaces that built-in. The old
`[efforts]` table is no longer read.

## Prompting an agent later

For "send 'continue' to the Codex tab in the chocs workspace at 9:30", use
the system `at` command rather than a long `sleep`, cron or polling. Find
the pane **now**, at scheduling time:

```sh
corral ls --open --json   # -> the project's workspace.agents[] -> pane_id, e.g. w6:p4
```

Write the job to a small script file rather than an inline `at <<EOF`
heredoc, whose quoting breaks once the prompt has spaces or punctuation:

```sh
cat > /tmp/at-job-$$.sh <<'EOF'
herdr agent prompt w6:p4 "continue" --wait --timeout 120000
EOF
at 9:30am -f /tmp/at-job-$$.sh && rm /tmp/at-job-$$.sh
```

The `at` job captures `PATH` from the shell that queued it. `atq` lists
queued jobs and `atrm <n>` cancels one. The text goes as written, as
with `--prompt`: a slash command needs no space before it (`"/compact"`).

To give an agent its first task right as you open its tab, use `--prompt`
on `corral tab` or `corral up` instead (*Giving a new agent its first
prompt*).

## The workspace-trust prompt

A claude or codex agent started in a directory it has never seen stops at
the "do you trust this folder" dialog. herdr reports the agent as `blocked`,
not `idle`, even though starting it succeeded, so check `status` in `corral
ls --json` after building a workspace in a new place. Nothing pre-accepts the
dialog: permission-mode flags don't, running `claude -p` there first doesn't,
and editing `~/.claude.json` gets overwritten by running sessions. Tell the
user to answer it once in that tab. It is remembered per directory.
(Only an orchestrator the user started unattended may accept it, and only for
folders the user named: the `orchestrator` skill.)

`--prompt` never answers it: an agent blocked there is reported as not
prompted (`prompted: false`, exit `1`). Once the user has answered, send the
task with `herdr agent prompt <pane> "…"`, using the `pane` from the result.

## Beyond corral

For anything corral doesn't cover (sending prompts, reading pane output,
splitting panes), herdr ships its own agent instructions:

```sh
herdr --skill     # the authority on the herdr CLI, its JSON shapes and safety rules
```

Two findings it doesn't mention:
- `herdr agent list` is the authority on which panes host an agent. `pane list`
  reports `agent_status: unknown` for plain shells, so it can't tell you a pane
  has no agent.
- A pane created moments ago isn't at its prompt yet: `agent start` fails with
  `agent_pane_busy`. Retry until its shell has started: usually a second, but
  a slow one can take over a minute. herdr's `--timeout` doesn't help, because
  it governs agent detection afterwards.
