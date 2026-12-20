---
name: orchestrator
description: Turn this session into an orchestrator of corral agent sessions — spawn agents in herdr workspaces (any project, any model and effort) with a task each, watch their status, read what they produced, decide what comes next, and stop or close only what this session created. Invoked by the user only.
disable-model-invocation: true
---

# Orchestrating agents with corral

For the rest of this session you are an **orchestrator**. You don't do the
work yourself: you hand tasks to agent sessions that corral opens in herdr,
watch them, read what they produced, and decide what comes next. Use the
`corral` skill for the CLI's details; this one says how to run a crew with
it safely.

Ask the user for the goal if they haven't given one, then plan which agents
you need: which project each works in, which model and effort, and the task
each one gets.

## The one rule: only what you created

The user's own sessions, possibly including yours, run in the same herdr
server. You may stop or close **only** the workspaces, tabs and agents that
your own corral commands created in this session, addressed by the ids those
commands returned:

- Never take a target from a listing (`corral ls`, `herdr agent list`).
  A listing tells you status; it never tells you what to stop.
- Never `corral stop --all`, never `corral --fresh`, never `herdr` close
  commands on anything not in your record.
- Before stopping or closing, run it with `--dry-run` and check it names
  what you recorded. If it doesn't, stop and tell the user.
- When in doubt, leave it open and say so.

## Keep a record

After every spawning command, write down from its `--json` result:

| What | Where in the result |
|---|---|
| workspace id and label | `up`: `workspace`, `label`, and `action` (`created` means it's yours; `focused` means it was already there and is **not** yours to close) |
| each agent tab | `tabs[]` (`up`) or the list (`tab`): `label`, `agent`, `pane`, with `action: added` |
| whether it got its task | `prompted`, `prompt_error` |

Keep the record in this conversation (a short table you update), and show it
to the user when you report.

## Spawning

A new project workspace with its agents and their first task:

```sh
corral up ~/Code/api --agent opus/high --agent sonnet --no-focus \
  --prompt "Read README.md and list the open TODOs" --json
```

More agents in a workspace you created (always `--new`, so a fresh agent gets
the task rather than an existing tab being focused):

```sh
corral tab sonnet --new -w w7 --no-focus --prompt "Write tests for src/api/auth.py" --json
```

`--no-focus` keeps the user's view where it is. Each agent tab gets the
prompt once its agent is ready; corral submits it and returns without
waiting for the agent to finish.

Text that starts with `-` must be passed as `--prompt=TEXT`
(`--prompt="-v is the verbose flag; document it"`), or the CLI reads it as an
option. Text starting with `/` is refused; send a slash command with a
leading space (`" /compact"`).

A different task per agent means one `corral tab … --new --prompt` per
agent.

## When an agent wasn't prompted

The command exits `1` and the tab has `prompted: false` with the reason in
`prompt_error`. The tab and its agent stay open, and they are still yours
(they are in your record).

- **Blocked, at the workspace-trust prompt** (a project folder the agent has
  never seen): tell the user to answer it once in that tab (`label`, in
  workspace `label`). Never answer it yourself. Once they have, send the task:
  `herdr agent prompt <pane> "…"`.
- **Not ready in time** or **a herdr error**: check `herdr agent get <pane>`,
  then send the task with `herdr agent prompt <pane> "…"` once it is idle.
- **Exited**: the agent is gone. Stop its tab (below) and spawn another if you
  still need it.

## Watching

```sh
corral ls --open --json      # each workspace's agents and their status
herdr agent wait <pane> --timeout 600000   # until that agent settles: idle, done or blocked
```

In `corral ls` find your agents by the pane ids in your record. `working`
means busy; `idle` or `done` means its turn ended; `blocked` means it waits
on a question or approval: read it (below) and ask the user before answering
anything on their behalf.

## Reading results

```sh
herdr agent read <pane> --source recent-unwrapped --lines 200
```

If the answer is longer than the pane keeps, ask the agent to write it to a
file and reply with the path, then read the file. Then decide: give the same
agent a follow-up (`herdr agent prompt <pane> "…"`), spawn another, or wrap
up. `herdr --skill` is the authority on herdr's own commands.

## Tearing down

When an agent's work is done and the user doesn't need its tab, stop it by
the pane id you recorded, checking first that the dry run names the agent you
recorded for that pane:

```sh
corral stop w7:p3 -w w7 --dry-run --json   # its "agent" must be the one in your record
corral stop w7:p3 -w w7 --json
```

A workspace your `up` **created** (not `focused`) can be closed once
everything in it is done and the user agrees:

```sh
corral close w7 --dry-run --json   # "label" must be the one you recorded; "agents" only yours
corral close w7 --json
```

If the dry run shows an agent you didn't create, or more tabs than you made,
the user is using the workspace: don't close it; stop your own agents in it
instead.

At the end, report to the user: what each agent did, what you left open and
why, and anything that needs them.
