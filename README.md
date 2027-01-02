<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/chocs-cat/corral/master/docs/logo-dark.svg">
  <img alt="corral" src="https://raw.githubusercontent.com/chocs-cat/corral/master/docs/logo-light.svg" height="64">
</picture>

Round up your projects into [herdr](https://herdr.dev) workspaces.

corral sets up a herdr workspace for any project under a root directory. Each
workspace gets a utility tab (file manager, shell and git UI by default) and
one or more agent tabs, each named for the model and effort it runs:
`Sonnet•medium`, `Opus•high`, `Sol•xhigh`. Use the TUI to browse projects
and act with single keys, or the CLI (with `--json`) for scripts and coding
agents.

```
                                   Ω corral 0.4.0 • ~/Code
────────────────────────────────────────────────────┬───────────────────────────────────────────
  Project               WS  Agents        Branch    │ shop/api
○   ~                                               │ ~/Code/shop/api
●   blog                w2  ● Sonnet med  main      │
○ ▾ shop                                  main      │ kind     git repo, nested in the shop repo
◐ ├─ api                w1  ◐ Opus xhi    develop   │ branch   develop  2 changed
○ ├─ infra                                main      │
○ └─ web                                  feat/cart │ workspace w1 'shop/api'  2 tabs
○ ▸ Archive/ · 3 repos                              │   ◐ Opus•xhigh  working  claude-opus-xhigh
○   dotfiles                              master    │
────────────────────────────────────────────────────┴───────────────────────────────────────────
$ up blog --no-focus
workspace w2 'blog' -> /Users/you/Code/blog
  added  blog (yazi / shell / lazygit)
  added  Sonnet•medium (claude-sonnet-medium, w2:p4)
ready: w2
  ✓ done
────────────────────────────────────────────────────────────────────────────────────────────────
o Go a Add agent s Stop x Close WS c Command                            ? Keys , Settings q Quit
```

## Install

corral needs herdr 0.8 or later. Install it one of two ways; either gives you
the `corral` command.

### Homebrew

```sh
brew install chocs-cat/tap/corral-herdr
```

The formula lives in the `chocs-cat/tap` tap and brings its own Python. It's
named `corral-herdr` because homebrew/core's `corral` is the Pony package
manager, which also installs a `corral` command, so the two can't be installed
together.

### PyPI

```sh
uv tool install corral-herdr
```

This installs the `corral-herdr` package from PyPI into its own environment.
It needs Python 3.11 or later; `pipx install corral-herdr` works the same way.

### Upgrading corral

```sh
corral upgrade              # get the newest release, the way you installed corral
corral upgrade --dry-run    # only show the commands and the version
```

corral works out how it was installed and upgrades itself with that tool:
Homebrew (after `brew update`, so it knows the release), uv, pipx or pip. It
looks for a newer release first, in the tap's formula for Homebrew and on PyPI
for the others, and does nothing when there is none your install can get.

It exits `1` with the reason when the upgrade fails, or when the version
hasn't changed afterwards, as for an install pinned to a version: corral leaves
the pin to you. It can't upgrade a checkout, an install from git, a file or a
URL, one made some other way, such as `uv pip install`, or a corral that runs from
outside the environment it would upgrade, as with `PYTHONPATH`, and says so.

What counts is the installed version. When corral was upgraded since the one you
run was started, as under a TUI left open, there is nothing to install: `corral
upgrade` and the upgrades screen then say that this is an older copy, and which
version is installed.

Ctrl-C goes to the installer. corral waits for it to end, starts no further
command, and says which version is installed.

In the TUI, `U` opens the upgrades screen, with corral first. After its own
upgrade the TUI restarts as the new version, in the same terminal and with the
same options; your agents and workspaces aren't touched. If the TUI is still
working on something, such as opening a project, the upgrade waits for that and
says so. *Upgrade all* does corral last. When the upgrade fails, the TUI says
why and stays open. It installs or upgrades one thing at a time: while an upgrade
or a tool's install runs in the background, it doesn't start another.

corral also looks for a newer release by itself, once a day and in the
background, where it can upgrade your install. When one is out, the TUI says so
once and keeps `↑` and the new version in its header, and a command at a terminal
ends with one line about it, at most once a day. corral never upgrades unasked. A
`--json` run, or one with its input, output or errors redirected, neither looks
nor says anything. To turn this off, set `check = false` under `[upgrade]` in
the config file, or use the settings screen (Advanced); `corral upgrade` still
works.

### The utility tab's tools

The default utility tab runs two programs corral doesn't bundle:
[yazi](https://yazi-rs.github.io), a terminal file manager (browse, preview,
open and rename the project's files), and
[lazygit](https://github.com/jesseduffield/lazygit), a terminal UI for git
(stage, commit, branch, rebase and push with single keys). A pane whose
program isn't installed opens a plain shell, and so does lazygit's pane when
the project isn't in a git repo. corral looks the program up on `PATH`, then
asks your shell, so an alias or a function from its startup files works too;
a shell that takes more than 3 seconds to answer counts as a no. A command
that herdr fails to launch is a failure: `corral up` reports it and exits `1`,
and the workspace stays open with that pane at a shell. corral can install the
two programs for you, with Homebrew, pacman, or `go install` for lazygit:

```sh
corral tools            # what each does, and whether it's installed
corral tools install    # install the missing ones
```

The TUI's settings screen (`,`, then the Utility tab) has an Install button for
each, and the TUI mentions them at start-up when they're missing.

### Upgrading Claude Code, Codex and Antigravity CLI

The agent CLIs corral starts, its harnesses, are Claude Code (`claude`),
Codex (`codex`) and Antigravity CLI (`agy`). corral upgrades each the way it
was installed: a Homebrew cask or formula with `brew upgrade`, an npm global
package with `npm install -g` (Claude Code and Codex), otherwise its own
`update` command.

It checks for a newer version where the upgrade would come from: Homebrew's
API for a cask or formula, Antigravity's release feed
(`https://antigravity.google/api/releases.json`) for a native Antigravity CLI
install, and the npm registry otherwise (for a native Claude Code install, on
the update channel in its settings).

```sh
corral harnesses             # installed and latest versions, how each was installed
corral harnesses upgrade     # upgrade them (or name one: corral harnesses upgrade codex)
```

A harness already on the latest version is left alone. After upgrading
Antigravity CLI, corral asks `agy models` again, keeping its saved model list
if `agy` can't answer. The TUI's upgrades screen (`U`) lists all three under
corral itself, each with its installed and latest version, how it was
installed, the upgrade command and an Upgrade button, and one button for all.
The settings screen's Harnesses tab sets your own upgrade command for a harness
(`[harnesses.<name>] command` in the config file). Agents already running keep
their version until restarted.

After a restart, herdr can resume an agent's own conversation only when its
integration for that agent is installed: a hook that reports the agent's session
to herdr. When the one for Claude Code, Codex or Antigravity CLI is missing or
out of date, `corral harnesses` and the upgrades screen say so and offer to
install it, which runs `herdr integration install` (`antigravity-cli` for `agy`)
and changes that harness's settings. corral always asks first. It says nothing
when herdr's config has `resume_agents_on_restore = false`.

```sh
corral harnesses integrate   # install or update herdr's integration (or name one)
```

Without a terminal, or with `--json`, `corral harnesses` only reports it, and
`corral harnesses integrate` needs `--yes`.

## Use

```sh
corral                                  # the TUI
corral --fresh                          # start over: close every workspace, open Control Center
corral up ~/Code/api                    # build the workspace, or focus it if it exists
corral up ~/Code/api --agent opus/high --agent sol/xhigh
corral tab opus/high                    # an agent tab in the workspace you're in
corral tab sonnet --new                 # another one: Sonnet•medium-2
corral tab opus/high --prompt "fix the failing tests"   # and give its agent a first task
corral name-orchestrator                # make this session an orchestrator; name its tab 💎
corral crew                             # orchestrators, their agents and what each is on
corral herdr                            # whether herdr's sidebar shows them
corral herdr install                    # make it: shows the change and asks first
corral herdr remove                     # take that out again
corral stop "Opus•high"                 # by tab label, agent name or pane id
corral close courses --dry-run          # what closing would take with it
corral close w5 --only-mine             # for an orchestrator: only if it opened all of it
corral reveal shop/api                  # open its folder in Finder (xdg-open on Linux)
corral ls                               # projects, workspaces, agents
corral favorite shop/api                # mark a favorite; `corral ls --favorites` lists them
corral models                           # the models and their effort levels
corral harnesses upgrade                # upgrade Claude Code, Codex and Antigravity CLI
corral harnesses integrate              # herdr's integration in them, to resume conversations
corral plugin install                   # corral's agent plugin in Claude Code, Codex and Antigravity CLI
corral upgrade                          # upgrade corral itself
corral config set scan_depth 4          # change one setting; `config get` reads one
```

Every command takes `--json`: the result goes to stdout as JSON, progress to
stderr. Exit codes: `0` ok, `1` a target failed, `2` usage/config error, `3`
herdr not running or out of reach. `--json`, `--root` and `--config` go before or after the
command (`corral --root ~/Work ls`).

`--prompt TEXT` on `up` and `tab` gives each agent tab the command opens
the text as its first prompt, once its agent is ready, and returns without
waiting for the agent's answer. A tab only focused gets nothing. An agent
waiting at the folder-trust prompt, or not ready in time, isn't prompted, and
the command exits `1`. `--timeout MS` sets how long an agent gets to start, and
then to be ready for the prompt (default: `agent_timeout_ms`, 60 seconds).
Text starting with `-` goes as `--prompt=TEXT` (`--prompt="-v is verbose"`),
or it's read as an option.

The text is sent exactly as you write it, and only an empty one is refused, so
the agent reads it as if you had pasted it and pressed enter:

- A slash command runs (`--prompt "/compact"`). Don't put a space before it:
  Codex then takes it for plain text.
- `prompted` in the result means delivered, not started. A mistyped command
  starts nothing, and Codex leaves it in its input box. It does the same with
  text that starts with a one-part path, such as `/tmp is full`.
- A long or multi-line command may arrive as plain text. corral handles that
  for the orchestrator's goal only (below).
- Text starting with `!` runs as a shell command.

A new agent tab whose first prompt is the [orchestrator](#agent-skill)
command (`"/corral:orchestrator …"` for Claude Code and Antigravity CLI,
`'$corral:orchestrator …'` for Codex) is named `💎` instead of `Model•effort`,
or whatever
`orchestrator_tab` says. It doesn't count as that model's tab: asking for the
model opens a new one, and `corral stop --all` leaves the orchestrator
running and says so. When two agent tabs share a name, `corral stop` refuses
it; give the pane id.

The orchestrator's goal can be as long as you like
(`--prompt "/corral:orchestrator unattended $(cat brief.md)"`). An agent may
not run a command that arrives in a long or multi-line text, so if there is
a line break or more than 500 characters, corral writes the goal to a file in
`~/.local/state/corral/goals` (`$XDG_STATE_HOME/corral/goals`) that only you can
read, and sends one line that points to it. The orchestrator deletes the file
at the end of its run, unless an agent is still open; corral deletes any older
than 30 days when it writes the next one.

### An orchestrator's crew

A session that has run `corral name-orchestrator`, as the
[orchestrator skill](#agent-skill) does, heads a *crew*: corral records every
agent it then opens with `corral up` or `corral tab`, in any project, and the
workspaces it creates. `--issue N` and `--pr N` on both say what the new
agents work on. The records are kept apart for each herdr session, in
`~/.local/state/corral/crews` (`$XDG_STATE_HOME/corral/crews`), and follow an
agent whose pane moves or whose herdr server restarts. Agents you open yourself
are in no crew. A record that can't be written is reported, and the agent opens
all the same.

`corral crew`, from anywhere, lists each crew: the run's goal, and each agent's
issue, pull request and status, the question it left for you, and whether its
result is recorded. The orchestrator keeps it up to date from its own pane, and
only for its own crew:

```sh
corral crew goal "Release 0.18"         # what the run is for
corral crew add w5:p3                   # an agent it opened before it headed a crew
corral crew report w5:p3 --issue 149 --pr 168
corral crew report w5:p3 --needs-you "Shall I push?"   # a question for you
corral crew wait w5:p3 --idle 300000    # wait until it stops, and say why
corral crew finish w5:p3                # its result is recorded: close its tab
corral crew end                         # the run is over
```

An agent in the crew can `report` on itself, without a pane id. An empty value
(`--needs-you ""`) clears one; a question also clears once its agent works
again.

A Codex agent usually can't: its sandbox keeps commands from herdr's socket, and
corral then says that it isn't allowed to connect. The orchestrator reports for
it instead. Codex can allow a single socket, but don't allow herdr's: whatever
can connect to it can type into any pane, and so run commands outside the
sandbox. An Antigravity CLI agent is asked to report its own numbers like
Claude Code, but its terminal sandbox can also block herdr's socket (asking for
permission outside the sandbox in `accept-edits` mode, or failing when the
sandbox can't be bypassed); then the orchestrator reports them instead.

`wait` returns as soon as it knows why the agent stopped: `done` or `blocked`
when its last message ends with a `DONE:` or `BLOCKED:` line, as the orchestrator
skill asks of its agents; `dialog` when it waits at one; `idle` when it stayed
settled for the `--idle` time, in milliseconds, without such a line; `gone` when
its pane or agent is; or `timeout`, after `--timeout` (ten minutes by default).
Each of these exits `0`. `--idle` has no default, because only the caller knows
how long a task can go quiet, such as while it waits on CI. corral reads the line
off the agent's screen, in Claude Code, Codex and Antigravity CLI, and gives
each turn's back only once. When it can't tell, as after a herdr restart, the
answer is `idle`, with the last lines of the screen.

`finish` closes the agent's tab by default, but not a pane you split beside it.
`finished = "keep"` under `[crew]` (settings screen: Agents) leaves it open, and
`--keep` or `--close` overrides that. It refuses an agent that is working,
blocked, waiting on you or has unfinished agents of its own, and never closes
one put in with `add`. After a herdr restart it closes only an agent back in the
same session, which herdr can tell when its integration for that agent is
installed (`herdr integration status`). An agent kept open and given more work
counts as unfinished again.

herdr doesn't close a repository's main workspace while its linked worktrees
(`herdr worktree create`) have open workspaces. `corral close` then fails, closes
nothing you didn't name, and says which ones they are, with `--dry-run` too. Name
them as well, in any order, and it closes them first.

`corral stop` and `corral close` stop and close whatever you name. With
`--only-mine`, which the orchestrator skill always passes, they refuse what the
records don't show the calling session opened: an agent that isn't in its crew
or was put in with `add`, a workspace it didn't create, and one it created that
now also holds a tab, a pane or an agent of someone else's. They refuse too when
the records can't tell, as after a herdr restart, and in a session that has headed
no crew. A refusal says why, and the command exits `1`.

After `end`, a crew is no longer listed once its last agent's tab closes. corral
keeps its workspaces on record while they and the orchestrator's pane are open, so
the orchestrator can still close them with `--only-mine`, also after it starts
another run. The record ends after a herdr restart, and when the pane gets another
agent session: another agent, or a new conversation (`/clear`). Compacting the
conversation, or resuming the same one, keeps it. herdr reports sessions only with
its integration for that agent; without it, the pane alone decides. If the
orchestrator's own tab closes first, its agents stay a crew without an
orchestrator.

### Crews in herdr's sidebar

With herdr 0.9.5 or later, corral can show its crews in herdr's agents list,
spaces list and tab bar. Until you [connect it](#connecting-herdr), it changes
nothing in herdr.

In the agents list, a crew looks like this:

```
● 💎 · chocs-cat/corral
Release 0.18

● └ Opus•high · api
#149 · PR #168
Fix the done status
BLOCKED

● └ ✓ Sonnet•med · corral
PR #170
Bump the lock file
```

The third line is the session's own title. The rest is corral's:

- An agent takes its tab's name when that is `Opus•high` (`Sonnet•medium` is
  shortened to `Sonnet•med`) or an orchestrator's; otherwise it keeps herdr's.
- An agent in a crew is marked `└`, with the issue and pull request it is on:
  `#149 · PR #168`.
- `BLOCKED` says it waits at a dialog, and `NEEDS YOU: …` gives the question it
  left for you.
- `✓` marks one whose result is recorded.
- `no orchestrator` is on the first agent of a crew whose orchestrator is gone:
  its tab was closed, or it exited. If an agent runs in that tab's pane again,
  the crew is back under it.

While there is a crew, the list shows crews first: each orchestrator, then its
agents in the order it opened them, whatever project they are in. An
orchestrator opened by another comes last among that one's agents, as `└ 💎`,
with its own agents right after it. The other agents follow in the order herdr's
`agent_panel_sort` gives. herdr allows one such order at a time, so this replaces
another plugin's until the crew is gone. `group = false` under `[crew]` (settings
screen: Agents) leaves the order alone; an agent then says whose it is, `for 💎
chocs-cat/corral`, instead of `└`.

In the spaces list, an orchestrator's space and one it opened look like this:

```
● 💎 · chocs-cat/corral
master · ↑2
1 blocked
2 working · 1 idle
3 finished
Release 0.18

● api
feat/auth
for 💎 chocs-cat/corral
```

- The counts cover the orchestrator's agents in every project. `blocked` also
  counts those with a question for you, `idle` those that stopped without a
  recorded result, and `finished`, until the run ends, those whose tab has
  closed too. Zeros are left out.
- The last line is the run's goal. Once the run is over it reads `✓ Release
  0.18`, until the last of its agents' tabs closes.
- Two orchestrators in one space share its counts. Of the runs still going there,
  the goal set last shows; `✓` appears only once all of them are over.
- An orchestrator whose tab closed, or that exited, marks no space.

Control Center's space, and no other, sums up all crews:

```
● 🟪 Control Center
2 blocked
1 question for you
3 working · 1 idle
4 finished
```

- The counts are those of an orchestrator's space, over every crew, including
  agents whose orchestrator is gone. With an orchestrator in Control Center they
  still cover every crew, beside its goal.
- `1 question for you` is how many agents have a question left for you. Those
  count as `blocked` too, as does an agent at a dialog, which isn't a question.
- With no crew it shows nothing.

The right end of the tab bar has one total over all crews, such as `💎 1 blocked
· 2 working · 1 idle · 3 finished`, up to 5 seconds late. It also counts agents
whose orchestrator is gone. With no crew it is empty.

The lists are laid out for herdr's default sidebar of 26 columns, and herdr cuts
what doesn't fit. corral leaves the width to you: `sidebar_width` under `[ui]` in
herdr's config gives the lines more room, up to its `sidebar_max_width` (36
unless you set it).

Codex puts the project in its title, not what the session is about. To see that
instead, set this in `~/.codex/config.toml`:

```toml
[tui]
terminal_title = ["activity", "thread-title"]
```

herdr also shows a notification, if its `[ui.toast]` settings allow them, when
an orchestrator says its run is over, and when an agent is left with a question
for you that it asked in text: herdr announces dialogs itself. With `pr_toasts =
true` under `[crew]` (settings screen: Agents), so does each new pull request an
agent reports. herdr drops one that comes right after another, so none says
anything the lists don't.

#### Connecting herdr

corral offers to connect herdr when the TUI starts, or a command runs at a
terminal: it shows the exact change and asks. Install, not now (asked again next
time), or don't ask again, which saves `offer = false` under `[herdr]`. Nothing
is written without a yes, and a `--json` or piped run never asks. In the TUI, the keys for install
and don't ask again count only after a second without typing, as the question
opens by itself; a command drops what you typed before its question showed. A
command looks at most once a day and after an upgrade, and
corral asks one thing at a time: if it has just offered its [agent
plugin](#agent-skill), herdr's turn is the next start or command.

You can also connect it yourself at any time, in one of two ways:

- **`corral herdr install`**, or Install in the settings screen (Agents), does it
  all. It links corral's own small herdr plugin, which keeps the values up to
  date, and adds the layout that shows them to herdr's config. It shows the exact
  change and asks first (`--dry-run` only shows it, `--yes` doesn't ask).
- **By hand**, if you manage herdr's config yourself: `corral herdr install
  --plugin-only` links the plugin and leaves the config alone, and `corral herdr
  print` outputs the layout. Put it in herdr's `config.toml` (`corral herdr` says
  where that is), in place of any
  `[ui.sidebar.agents]` and `[ui.sidebar.spaces]` there, and run `herdr server
  reload-config`. If the file has a `[ui]` table already, don't paste the
  printed one: add its `tab_bar_right` there, or only the entry if you have that
  list too. herdr ignores a whole file that has two `[ui]` tables.

`install` is careful with your config, which it finds as herdr does, by
`$HERDR_CONFIG_PATH` or else the default path, through a symlink too:

- It changes only text of its own. A list or tab bar you have set yourself stays
  as it is, and so does a file with no place for a part, such as one with an
  inline `ui = {…}`. It says so, and `corral herdr print` has that part.
- `herdr config check` has to accept the result before it is written, so a
  problem already in the file stops it too.
- The file as it was is kept beside it, as `config.toml.bak-corral-<time>`. If
  herdr doesn't take the new one, the old one is put back.
- After an upgrade with a new layout, running it again replaces the parts an
  earlier corral added. One you edited, or put there yourself, stays.
- If the file, its permissions or corral's plugin change while it asks, it
  changes nothing and says so. Two corrals never do this at the same time: the
  second waits for the first.

`corral herdr` says what is connected and changes nothing: herdr's version,
whether the plugin is linked, and whether herdr's config has each part of the
layout (`current`), has it as an earlier corral did (`outdated`), has something
of yours there (`customized`), or nothing (`missing`).

The commands that change a crew report at once. The plugin runs `corral herdr
sync` when an agent's state changes, a tab is renamed or closes, and after a
herdr restart, which forgets the values. You can run it too: it reports only
what differs.

#### Upgrades

After an upgrade corral rewrites its own herdr plugin's file where it would
otherwise offer, without asking; that touches nothing else. If the layout changed,
it shows the change and asks. If you put the layout in place yourself, it says that
`corral herdr print` has a new one. Only the corral that the plugin runs does any
of this, not, say, a checkout you try once, and none of it happens with `offer =
false`; `corral herdr install` does it at any time.

#### Disconnecting herdr

`corral herdr remove`, or Remove in the settings screen, takes out what
`install` added and clears what corral showed in herdr, with the same questions,
checks and backup. corral keeps a record of the text it added and removes only
that: a part you have edited since, or a layout you put there yourself, stays,
and `remove` names it. The records of your crews stay too. It clears the lists of
the herdr session it reaches; any other loses the values when it restarts.

### Starting fresh

`corral --fresh`, run from a plain terminal, starts herdr over. It starts the
herdr server if it isn't running, builds a workspace labelled
`🟪 Control Center` (you can [change that](#control-center)) in your home directory
with a `Corral` tab running the TUI, followed by any tabs you configure, closes
every other workspace, and attaches to herdr with Control Center focused. When an
agent is working or blocked, it names them and asks before changing anything;
`--yes` skips the question. With `--json`, or no terminal to ask on, it
can't ask, so it stops there (exit 1) unless `--yes` is given. `--dry-run` shows what it would do and changes
nothing. It refuses to run inside herdr. Nothing it closes comes back: corral
doesn't restore workspaces.

Inside herdr, the TUI has two keys for clearing up, whichever workspace it runs
in. Both ask first.

`T`, stop and teardown, does what `--fresh` does: it opens a new Control Center,
closes every other workspace with the agents in it, whatever they are doing, and
leaves you in the new one. The question lists every workspace and every running
agent; if more have opened by the time you say yes, it asks again. corral's own
workspace goes last. If something else doesn't close, corral stays where it is
and says so.

`X`, close inactive, closes only the workspaces with no open agent session. An
agent counts as open whatever its state: idle, working, done or blocked. It
keeps the selected project's workspace and corral's own too, and the question
lists what it closes, what it keeps and why. A repository's main workspace also
stays while a worktree's does. One that an agent starts in before you say yes is
kept.

Neither runs while corral is still working on something else, such as opening a
project, and nothing else starts while they close workspaces.

### Projects and labels

Every directory in the root is a project. So is every git repo nested up to
`scan_depth` levels inside one (`shop/api`), along with the plain folders
that lead to one (`Archive/2024/`). With `nested_folders = true` (or
*Nested folders* in the settings), every other folder up to `scan_depth`
levels below a top-level folder is a project too (`scratch/drafts/`), except
folders inside a git repo, which belong to that repo's project. A project's
workspace is labelled with its path relative to the root, so two nested repos
that share a name don't collide. A symlink in the root to a directory
elsewhere is a project under the link's name, and `corral up` uses that name
for the directory it leads to as well. Hidden directories and dependency/build
folders (`node_modules`, `vendor`, `dist`, …) are skipped.

A linked git worktree (`git worktree add`) whose main checkout is in the list
is left out, unless it has a workspace or is a favorite. `corral up DIR` opens
one like any other directory, and it is listed while its workspace is open.

Your home directory is a project too: it heads the list as `~`, and its
workspace is labelled `~` (quote it on the command line: `corral close '~'`).

### Favorites

Any project can be a favorite: a top-level folder, a nested repo, a parent
folder or `~`. `corral favorite shop/api courses` adds favorites, last, and
`corral favorite --remove shop/api` takes one off; a target is a project label
as `corral ls` lists it, or the project's folder. `corral ls` marks favorites
with `★` without moving them, and `corral ls --favorites` lists only them.

Favorites are the config file's `favorites` list, in the order they are
shown, so they follow your config to other machines. Each is an absolute or
`~` path; one that matches no project here (not cloned, under another root)
is ignored, and `corral favorite --remove` takes its path to clean it up.
Changing them rewrites only that list in the file, never a `--root` you gave
for the session.

In the TUI, favorites have their own section at the top of the list, marked
`★`, in the list's order and under their full labels (`shop/api`). Each
project shows once: a favorite leaves its usual place, and a favorite parent
folder brings its tree, less any folder in it that is a favorite itself. An
open workspace doesn't move a favorite. Press `f` to make the selected project
a favorite or stop it being one, and `K` / `J` (or shift+↑ / shift+↓) to move
a favorite up or down; the order is saved to the file, so `corral ls
--favorites` and your next session agree. While a filter is on, it moves among
the favorites the filter shows, and the hidden ones keep their places. A
refresh (`g`) picks up changes made with `corral favorite` or an editor. The
CLI doesn't reorder: use the TUI or edit the file.

### TUI keys

The bar at the bottom shows the main keys, plus those that do something on the
selected row: Stop with running agents, Close WS on an open workspace, and so
on, as far as they fit. `?` lists every key; they all work whether or not the
bar shows them. While you type a filter, the bar shows only the keys that work
there. The keys in the bar and at the foot of a dialog can be clicked too.

In the project list, a click selects a project, a double click builds its
workspace, and a click on `▸` or `▾` unfolds or folds it. The wheel scrolls the
log, which never takes the keys from the list, and the details beside the list,
which `ctrl+d` and `ctrl+u` scroll too. On a terminal of fewer than 30 rows the log is shorter,
to leave them more room. In the list only the left mouse button opens or folds a
project, so a paste or a menu click in the terminal doesn't start agents.

`ctrl+p` opens the command palette: *Theme* there switches between a dark and a
light theme. corral saves the one you pick at once, as `theme` under `[tui]` in
the config file, and starts in it from then on.

In `a` and `c`, esc goes back one step, with what you picked still selected, and
cancels on the first.

While corral asks you to confirm something, its messages wait until you have
answered. If you open another dialog or screen before the question for `x`,
`X` or `T` is ready, corral drops the question, closes nothing and says so in the log.

| Key | Action |
|---|---|
| enter | open: build the workspace, and stay in corral; one that is already open is left alone |
| `o` | go: switch to the project's open workspace |
| `a` | add an agent tab: pick a model, an effort, then a [favorite command](#favorite-commands) or none (always a new tab) |
| `c` | send a favorite command to a new agent: pick the command, then the model and effort |
| `u` | open with only the utility tab; like enter, it stays in corral |
| `s` | stop running agents: tick them with space, or all with `a`, then `s` |
| `x` | close the workspace: shows what goes with it, runs on `y` |
| `X` | close inactive: close the workspaces with no open agent session, except the selected project's and corral's own; only inside herdr, asks first |
| `T` | stop and teardown: stop every agent, close every workspace and open a new Control Center; only inside herdr, asks first |
| `r` | reveal: open the folder in Finder (xdg-open on Linux), with or without a workspace |
| `f` | make the project a favorite, or stop it being one |
| `K` `J` (shift+↑ ↓) | move a favorite up or down in the favorites section |
| `→` `←` space | unfold / fold / toggle the tree |
| `/` | filter the list by path: enter or `↓` goes to the list, esc clears the filter |
| `ctrl+d` `ctrl+u` | scroll the project's details down or up |
| `g` | refresh |
| `q` | quit; `ctrl+q` does so from any screen, and asks first when Settings has unsaved changes. Favorites and a theme you just chose are saved first. corral doesn't quit while it is installing or upgrading something |
| `?` | list every key |
| `U` | upgrades: corral's, Claude Code's, Codex's and Antigravity CLI's versions, and upgrading them; herdr's integrations when missing or out of date |
| `,` | settings |
| `ctrl+p` | command palette: the theme, screenshots and more |

### Favorite commands

A favorite command is a first prompt you send often. The TUI sends one to a
new agent session in two ways: `a` ends with a step to pick a command, with
*No command* selected, and `c` picks the command first, then the model and
effort. Either always opens a new agent tab, even beside one of the same model
and effort, and never types into a session that is already open. In a project
without a workspace it builds one, with that agent instead of your default
ones.

The list is `favorite_commands` in the config file, in order; the settings
screen (Agents) adds, changes, removes and reorders them; there a click
selects one, and enter or a double click edits it. Without the setting
it holds `/corral:orchestrator`; an empty list means none, and `a` then skips
the step. Write a slash command as you would type it. The orchestrator command
is sent in the form the agent you pick reads, `/corral:orchestrator` or
`$corral:orchestrator`, so one entry works for Claude Code, Codex and
Antigravity CLI, and its tab gets the orchestrator's name. Any other command
goes as you wrote it.

When the command can't be delivered (the agent waits at the folder-trust
prompt, or isn't ready in time), the TUI says so and the tab stays open.

## Configure

Press `,` in the TUI for the settings screen. Its tabs cover the project root
(with a folder browser), the agent tabs a new workspace gets, the name of
an orchestrator's tab, whether its finished agents' tabs close, your favorite commands, the utility tab's layout, commands and sizes, Control
Center's tabs, the model matrix and effort levels, the commands that upgrade
Claude Code, Codex and Antigravity CLI, whether corral offers its agent plugin and looks for its
own new releases, and a few advanced options.
Saving writes the config file and keeps its comments and layout, any keys
corral doesn't know, its line endings and its permissions. It changes
only the settings you edited, so a change made to the file while the screen
was open is kept; if both changed the same setting, the screen's value wins.
If the file can't be read any more, or the result wouldn't be valid, nothing
is saved and the screen stays open with your edits. If the root
doesn't exist when the TUI starts, the settings screen opens so you can
choose one.

From the command line:

```sh
corral config init      # writes a commented ~/.config/corral/config.toml
corral config show      # the settings in effect
corral config get scan_depth          # one setting
corral config set crew.finished keep  # change one
```

`config get` and `config set` take the settings that hold a single value;
`corral config set --help` lists them. `set` checks a value as the settings
screen does and saves it the same way, and both are about the file: a `--root`
or `$CORRAL_ROOT` is never saved. Lists (favorites, commands, agents, models,
panes, tabs, skipped folders) are changed in the settings screen, in the file,
or, for favorites, with `corral favorite`.

The file lives at `$CORRAL_CONFIG`, else `$XDG_CONFIG_HOME/corral/config.toml`,
else `~/.config/corral/config.toml` (on macOS too). Every key is optional.

```toml
root = "~/Code"                     # also --root / $CORRAL_ROOT
scan_depth = 3
nested_folders = false              # also list plain nested folders
default_agents = ["sonnet/medium"]
orchestrator_tab = "💎"             # an orchestrator session's tab name; "" = don't rename
favorite_commands = ["/corral:orchestrator", "/review"]  # offered by a and c in the TUI
hide_models = ["5.6-sol"]           # built-in models you don't want offered
favorites = ["~/Code/shop/api", "~"]  # favorite projects, in order
agent_timeout_ms = 60000            # for an agent to start, then to be ready for a prompt
shell_timeout_ms = 90000            # for a new tab's shell to reach its prompt

[[utility.panes]]                   # the utility tab, built in this order
name = "top"
command = "yazi"                    # "" or none = plain shell

[[utility.panes]]
name = "bottom_left"
command = ""
split = "top"                       # splits an earlier pane...
direction = "down"                  # ...right or down,
percent = 50                        # taking this share of it
focus = true                        # starts focused

[[utility.panes]]
name = "bottom_right"
command = "lazygit"
split = "bottom_left"
direction = "right"
percent = 65
git_only = true                     # a plain shell outside a git repo

[control_center]                    # the workspace `corral --fresh` opens
prefix = "🟪"                       # in front of its name; can't be blank
name = "Control Center"             # "" = the prefix alone

[[control_center.tabs]]             # a tab it gets after Corral
name = "Notes"
command = "nvim todo.md"
folder = "~/notes"                  # default: your home directory

[[control_center.tabs]]
agent = "opus/high"                 # an agent instead of a command

[[models]]                          # a custom model; any herdr agent kind
key = "gem"
tool = "gemini"
display = "Gemini"
args = ["--model", "gemini-3-pro"]
efforts = ["low", "high"]           # the levels offered, lowest first

[plugin]
install = false                     # don't offer or update corral's agent plugin

[herdr]
offer = false                       # don't offer to connect herdr or update the connection

[upgrade]
check = false                       # don't look for new releases of corral

[tui]
theme = "light"                     # the TUI's theme; default "dark"

[crew]
finished = "keep"                   # leave a finished worker's tab open; default "close"
group = false                       # keep herdr's own order in its agents list; default true
pr_toasts = true                    # herdr announces each new pull request; default false
```

`scan_depth` goes from 0 to 10, `refresh_seconds` from 0.5 to 3600, and
`agent_timeout_ms` and `shell_timeout_ms` from 1000 to 300000 (1 to 300
seconds). corral still starts with a value outside its range; the settings
screen shows it, and saves once it's corrected.

An agent can start only once its tab's shell is at its prompt. When an agent
tab fails because the shell wasn't there in time, look for something slow in
your shell's startup files (`pyenv rehash` can wait a minute for its lock), or
raise `shell_timeout_ms`.

### The utility tab's layout

`[[utility.panes]]` lists the utility tab's panes in the order they're built,
so any layout of right and down splits works. The first pane is the tab's
own; every other one names the earlier pane it `split`s, a `direction`
(`right` or `down`) and a `percent` (10 to 90), its share of the pane it
splits. Names must be unique. `focus = true` on one pane picks the pane that
starts focused; without it, the first plain shell does, else the first pane. A
workspace built without switching to it (from the TUI, or with `--no-focus`)
starts on its first pane instead: herdr can't focus another one without switching.
A `git_only` pane opens a plain shell when the project isn't in a git repo.
A `command` can be anything your shell runs, such as `cd web && npm run dev`,
`$EDITOR notes.md` or a script in the project. `enabled = false` under
`[utility]` drops the tab.

The older keys, `top`, `bottom_left`, `bottom_right`, `top_percent` and
`bottom_left_percent` under `[utility]`, still work: they describe the
default shape, a pane on top and two below, with the top pane's share of the
height and the bottom-left pane's share of the bottom row, and a lazygit pane
there is git-only. Use them or `panes`, not both. A layout corral can't build
(an empty list, a repeated name, a `split` naming no earlier pane, another
direction, a size out of range, a second `focus`) is a config error, and
corral exits with status 2.

The settings screen's Utility tab offers six layouts: one pane, side by
side, stacked, top and two below (the default), left and two on the right,
and a grid of four. Each pane gets a command, a size and a *git only* switch,
and a diagram draws the layout to scale. Switching layouts keeps the
commands, sizes and switches by position; going back to the file's own layout
also brings back its focus and any pane the other layout had no room for. A
layout from the file that is none
of the six shows as *Custom*: its commands, sizes and switches are editable
there, and its shape is changed in the file. Saving keeps the older keys
while the layout fits them; otherwise it writes `[[utility.panes]]`.

### Control Center

`[control_center]` sets the label of the workspace `corral --fresh` opens:
`prefix`, a space and `name`, so `🟪 Control Center` by default. The prefix can't be
blank or have a space in it. With `name = ""` the label is the prefix alone, which
then has to be a symbol: `~`, letters or digits could be a project's label.

`[[control_center.tabs]]` lists the tabs `corral --fresh` opens in Control
Center after its `Corral` tab, in that order. Each is one pane that runs a
shell `command` or an `agent` (a `model/effort` spec, as in
`default_agents`), not both; with neither, it's a plain shell. `name` is the
tab's label: it must be unique, can't be `Corral`, and is required unless the
tab runs an agent, which is otherwise labelled `Opus•high`. `folder` is where
the tab starts, an absolute or `~` path; without it, your home directory. An
entry that breaks these rules is a config error, and corral exits with status
2.

When a tab can't be opened (its folder is gone, its agent doesn't start), corral
says so, opens the rest and finishes starting over; it exits with status 1 if it
doesn't attach to herdr. A command whose program isn't installed, or that corral
can't parse (an unclosed quote), opens a plain shell.

When corral runs inside herdr, saving in the settings screen's Control Center
tab, or changing these settings and saving from another tab, also brings the
Control Center that is open up to date: it gets the new label, and the
configured tabs that aren't open are opened after the others. A tab that is
open is left alone, whether or not its program still runs, and only takes its
entry's new `name`. An orchestrator's tab there can count as the open tab of an
agent entry with the same harness, so that no second agent starts beside it.
Nothing is closed, so a tab you take out of the list stays open. Changed any
other way (in the file, or with `corral config set`), the settings apply at the
next `corral --fresh` or `T`, and corral knows Control Center by its prefix: after
a new one, an open Control Center shows no crew counts in herdr's sidebar until
then.

The settings screen's Control Center tab has the prefix and the workspace name at
the top, and edits the list below them: add, change, remove
and reorder the tabs after `Corral`, which stays first. It points out a folder
that doesn't exist, a program that isn't installed or a command it can't parse
(in full under the list, for the highlighted tab), and refuses an entry the
file couldn't hold. Hiding or deleting a model in the Models tab takes the
tabs that run it out of the list, as it does the default agent tabs, and
renaming a model's key updates them; nothing is written until you save.

### Models

**Built-in models** come from the agent CLIs installed on the machine, so
they keep up with new releases without a corral update:

- **Claude Code**: its model aliases, `opus`, `sonnet`, `fable` and `haiku`
  (each always means the latest model of that name), plus any other alias
  `claude --help` names, with the effort levels `claude --help` lists.
- **Codex**: the models `codex debug models` lists, each with its own effort
  levels. The newest of each family gets the short key (`sol`, `astra`,
  `luna`); older ones keep their version (`5.6-sol`).
- **Antigravity CLI**: the adjustable Gemini models `agy models` lists,
  each family grouped into one model (`neon`, `carbon`, `helium`, `hydrogen`,
  keeping version prefixes on repeats or collisions). Because `agy models`
  takes about a second and requires being signed in, corral caches the parsed
  list in its XDG state directory (`agy-models.json`) per `agy` version for
  24 hours; `corral models` and `corral harnesses upgrade agy` refresh it. When `agy` can't answer (not
  installed, signed out, offline), the last list it gave stays in use
  whatever its age or version until it answers again, and a failed query is
  remembered for an hour so commands don't each wait for it; `corral models`
  always asks.

When a CLI isn't installed or can't be read (and, for Antigravity CLI, no
list was ever saved), corral's packaged list stands in: the same Claude
aliases with `low` to `max`; GPT-6.1 Sol, GPT-6 Astra and GPT-6 Luna; and
Antigravity's Neon, Carbon (`low` to `high`), Helium and Hydrogen (`low` to
`xhigh`). `hide_models` drops built-ins you don't use.

**Custom models** are the file's `[[models]]`, offered after the built-ins.
One with a built-in's key replaces that built-in. A custom model's `efforts`
default to those of its agent's first built-in model. `corral models` shows
where each model comes from; the settings screen's Models tab lists the two
kinds separately.

## Agent skill

The `corral` plugin gives coding agents two skills:

- [`corral`](src/corral/agent-plugin/skills/corral/SKILL.md) teaches them to drive corral through
  its `--json` CLI. The agent uses it whenever you ask for workspaces, agent
  tabs and the like.
- [`orchestrator`](src/corral/agent-plugin/skills/orchestrator/SKILL.md) turns a session into an
  orchestrator: it spawns agent sessions through corral with a task each,
  watches them, reads what they produced and decides what comes next. It
  stops and closes only the workspaces and agents it created, which corral
  checks (`--only-mine`). It runs only
  when you invoke it: `/corral:orchestrator` in Claude Code and Antigravity
  CLI, `$corral:orchestrator` in Codex. Before it spawns anything it writes one
  rules file for the run, which every agent reads first: the goal, what you
  approved, and the limits. It is in `~/.local/state/corral/rules`
  (`$XDG_STATE_HOME/corral/rules`), and the orchestrator deletes it at the end
  of the run, unless an agent is still open. It is attended by default, and
  asks you before it answers an agent's question, except a request to read
  that file. Start it with
  `/corral:orchestrator unattended <goal>` to leave it running: it answers
  what the goal clearly covers, accepts the folder-trust prompt only for
  project folders you named, leaves workspaces open, and reports what it
  decided and what still waits for you. In both modes it keeps
  [its crew's record](#an-orchestrators-crew) up to date, and closes a finished
  agent's tab once it has the result, unless `[crew] finished` is `"keep"`. The
  word `keep` or `close` before the goal overrides that for one run
  (`/corral:orchestrator unattended keep <goal>`). An agent waiting on you is
  never closed. The orchestrator's tab is named `💎` so you can find it, also
  when you start it in a session that is already open: the skill runs
  `corral name-orchestrator`, which only ever renames the tab it runs in.
  `orchestrator_tab` in the config (settings screen: Agents) changes the name;
  `""` turns it off.

corral installs the plugin for you. When the TUI starts, or a command runs at a
terminal, corral offers it to each of Claude Code, Codex and Antigravity CLI
that lacks it:
install, not now (asked again next time), or don't ask again. A command drops
what you typed before its question showed. The plugin is
installed at user level with the harness's own plugin commands. The plugin
ships with corral, which installs it from its own copy in
`~/.local/share/corral/agent-plugin` (under `$XDG_DATA_HOME` if set), so the
skills describe the commands you have and nothing is downloaded.

After you upgrade corral, it updates the plugin without asking, and a plugin
installed from GitHub, as earlier versions of corral did, moves over to
corral's own copy; corral says so in one line. It leaves alone:

- a `corral` marketplace added from a local checkout, even one that is gone (corral
  then says that it couldn't read Codex's plugins);
- in Antigravity CLI, a symlink (live or dangling), a marketplace install, or a
  copy corral didn't install (such as one reinstalled from a checkout since);
- a plugin you disabled in Codex, whose commands can't update it without turning
  it on (in Claude Code and Antigravity CLI it is updated and stays disabled);
- the plugin another corral installed, such as when you try a checkout, as long
  as that corral is still there. `corral plugin install` hands it to the corral
  you run it from.

A command looks at most once a day (and after an upgrade), keeping the time of
its last look, and what it installed, in `~/.local/state/corral`
(`$XDG_STATE_HOME/corral`). A `--json` run, or one with its input, output or
errors redirected, never looks, so scripts and agents change nothing.

"Don't ask again" saves `install = false` under `[plugin]` in the config
file; the settings screen's Harnesses tab turns it back on. With it off,
corral neither offers, installs nor updates the plugin.

`corral plugin install` installs or updates it now, whatever the setting, in
all installed harnesses (or only the ones you name), and replaces a `corral`
marketplace or Antigravity CLI install from anywhere else, including a symlink
(without touching its target) or a marketplace Codex can no longer load.
`corral plugin` shows, for each, whether the plugin is installed, at which
version and where from.

## Develop

```sh
uv sync
make check   # lint, types and tests
```

Tests run against an in-memory fake herdr (`tests/fake_herdr.py`); nothing
touches a real herdr session. See [CONTRIBUTING.md](CONTRIBUTING.md) for
commit conventions and the release process, the
[issues](https://github.com/chocs-cat/corral/issues) for the roadmap, and
[docs/decisions.md](docs/decisions.md) for settled design questions.

## License

MIT
