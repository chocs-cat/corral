# Keeping corral's crew record

Run these from the orchestrator's own session, never through an agent. If one
fails, mention it to the user once and carry on: it never stops the run.

**The goal**, before you spawn anything, and again whenever it changes. A few
words, the telling ones first, because it is shown in a narrow column:

```sh
corral crew goal 'Release 0.18 and triage bugs' --json
```

**Issue and pull request numbers.** Pass `--issue` and `--pr` when you spawn
an agent, if you know them (*Spawning*). When you read a result, report what
is still missing or has changed:

```sh
corral crew report w7:p3 --issue 149 --pr 168 --json
```

**A question left for the user**, wherever the agent asked it: in a dialog, at
the trust prompt or in its text. Report it as soon as you leave it to them,
which when attended is when you ask them; they may be looking at another tab.

```sh
corral crew report w7:p3 --needs-you 'Push the branch to origin?' --json
```

Put the question in a few words of your own, the telling ones first. Never
paste an agent's text into a command: in double quotes the shell runs any
backticks or `$(…)` in it. Use single quotes, and no apostrophes inside them;
text that starts with `-` goes as `--needs-you='-v or -q?'`.

It clears by itself once the agent works again. If it was settled without
that, clear it:

```sh
corral crew report w7:p3 --needs-you '' --json
```

**The end of the run**, once, just before your final report (*Tearing down*).

**If you lose your own record** (a long session gets summarized), this gives
back your agents, with their current pane ids, issues and questions, but not
which workspaces are yours to close. Your crew is the one with `mine: true`:

```sh
corral crew --json
```

It is a listing all the same: never a reason to stop an agent or close a
workspace, because after a herdr restart corral can't always tell what you
opened from what the user opened since. For the same reason, read a pane you
got from it before you prompt it.
