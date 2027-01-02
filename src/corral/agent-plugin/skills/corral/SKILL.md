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
In a sandboxed agent, as Codex's are by default (and Antigravity CLI's when its
terminal sandbox blocks sockets), `3` with "isn't allowed to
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
corral plugin --json        # corral's agent plugin in Claude Code, Codex and Antigravity CLI: installed?, version, source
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
(`"/corral:orchestrator <goal>"` for claude and agy,
`'$corral:orchestrator <goal>'` for codex), the new tab's `label` is
`orchestrator_tab` and its agent is named like `claude-orch-opus-high` or
`agy-orch-neon-high`. Start one only when the user asks. The words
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

When using `corral crew` subcommands or reading their JSON shapes, read
[references/crew.md](references/crew.md) first (also covers `corral herdr
sync`).

`corral herdr --json` reports whether corral's sidebar integration is connected
to herdr; `corral herdr print --json` prints the layout for herdr's config.
`corral herdr install` and `corral herdr remove` connect or disconnect it:
**run either only when the user asks**, showing `--dry-run --json` first and
passing `--yes` once they agree. Before running any `corral herdr` command,
read [references/herdr.md](references/herdr.md) for its JSON shapes and rules.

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

## Configuration, upgrades and plugin

`corral config path` prints the config file location (`$CORRAL_CONFIG`, else
`$XDG_CONFIG_HOME/corral/config.toml`, else `~/.config/corral/config.toml`, on
macOS too). `corral config init` writes a starter file, `corral config show`
prints the settings in effect, and `corral config get KEY` / `corral config set
KEY VALUE` read or change single-value settings. Point users to the TUI's
settings screen (`,`) rather than editing the file unless they ask.

- **Config keys, `config get`/`set`, utility tab (`[[utility.panes]]`),
  `corral tools`, Control Center (`[[control_center.tabs]]`), and `corral
  models`**: read [references/config.md](references/config.md) before reading or
  changing config keys, editing `config.toml`, installing utility tools, or
  adding custom models. Ask before running `corral tools install [yazi|lazygit]`.
- **Upgrading harnesses (`corral harnesses upgrade`), herdr integrations
  (`corral harnesses integrate`), upgrading corral (`corral upgrade`), and
  corral's agent plugin (`corral plugin`, `corral plugin install`)**: read
  [references/maintenance.md](references/maintenance.md) before running any of
  these. Run `--dry-run` first and ask before installing, upgrading, or
  integrating: they change software or harness settings on the user's machine.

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

A claude, codex or agy agent started in a directory it has never seen stops at
the "do you trust this folder" dialog. herdr reports the agent as `blocked`,
not `idle`, even though starting it succeeded (for `agy`, `herdr agent start`
can also fail right away with `agent_not_ready` while the trust dialog is up),
so check `status` in `corral ls --json` after building a workspace in a new
place. Nothing pre-accepts the dialog: permission-mode flags don't, running
`claude -p` there first doesn't, and editing `~/.claude.json` gets overwritten
by running sessions. Tell the user to answer it once in that tab. It is
remembered per directory. (Only an orchestrator the user started unattended may
accept it, and only for folders the user named: the `orchestrator` skill.)

`--prompt` never answers it: an agent blocked there is reported as not
prompted (`prompted: false`, exit `1`), or for `agy` fails to start with
`agent_not_ready` before prompting. Once the user has answered, send the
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
