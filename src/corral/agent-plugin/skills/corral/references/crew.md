# Crew commands reference

Detailed JSON shapes and rules for `corral crew` and `corral herdr sync`.

## Listing crews

`corral crew --json` gives `{crews, error}`, each crew `{id, mine, goal, ended,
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

## Updating a crew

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

## Syncing with herdr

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
