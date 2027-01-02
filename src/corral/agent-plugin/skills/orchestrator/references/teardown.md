# Handling `corral crew finish` refusals and failures

If `corral crew finish` is `refused`, `error` says why. Deal with that, and
never `corral stop` the agent instead:

- **working**: wait for it, then start again at step 1.
- **blocked**, or **waiting on the user**: its question comes first. Leave the
  agent open for as long as the user hasn't settled it. If they have, and the
  question is still there, clear it (*Keep corral's record*).
- **heads a crew with unfinished workers**: it is waiting for them. So do you,
  unless all of those wait on the user: then it does too. Leave it open, list
  it in your report with their questions, and let the run end.
- **this session heads no crew**: corral couldn't record it at the start, which
  `name-orchestrator` says only on stderr. Run `corral name-orchestrator --json`
  once more, set the goal again, run `corral crew add <pane>` for each agent in
  your own record (never from a listing), and finish this one again. Their tabs
  then stay open. If it still fails, leave the agents open and list them.
- **not in this session's crew**: its tab is gone already, or corral no longer
  recognises it: leave it. Only if the spawning command said it couldn't record
  that agent, run `corral crew add <pane>` and finish it: its tab then stays.

If it `failed`, or the tab didn't close (`closed: false` with an `error`), try
once more, then leave the tab open and mention it.
