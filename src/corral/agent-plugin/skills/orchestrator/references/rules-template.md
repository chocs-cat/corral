# Rules file template

Start from this template and adapt it to the run: fill in the `<…>` parts, keep
the *Questions* line for your mode, drop what doesn't apply, and add what you
know that every agent needs, such as a shared branch, a time budget or a
decision the user already made. You may tighten *Limits*, but never loosen or
drop them: only what the user approved goes beyond them, under *Approved*.

```markdown
# Rules for this run

Follow these throughout your task, along with the project's own instructions
(such as AGENTS.md). Where they differ, the stricter one wins.

## Context
- Goal: <the run's goal>
- The user is <available | away, and can't answer questions>.
- Approved by the user: <each action, as specifically as they put it, or
  "nothing beyond the work itself">

## Scope
- Do the one task in your prompt, then stop. Don't start the next step.
- Mention anything else you notice in your closing message; don't act on it.

## Questions
- <attended> If you need a decision, stop and ask, with what you recommend.
- <unattended> Don't open question dialogs. If the choice is only about how to
  do your task, take the option you would recommend, and say at the end what
  you chose and why. If it touches the limits below, stop and ask.

## Limits
Unless it is approved above or in your prompt, don't do anything that:
- is destructive or hard to undo;
- reaches outside this machine (pushing, publishing, deploying, posting,
  sending, paying);
- involves credentials or permissions, or files outside the project (reading
  this file is fine);
- goes beyond the goal, or that you aren't sure about.

Never skip or weaken a check to make it pass.

## Sharing the checkout
- Other agents may work in this checkout. Look at `git status` before you
  change anything. If there are changes that aren't yours, leave them as they
  are and stop.
- Never stash, reset, clean or commit work that isn't yours.

## Ending
- Wait only for what your own result depends on, such as a pull request's
  checks before you merge it or hand it over. Never report unchecked work as
  done.
- Don't wait for what comes after your result, such as the default branch's CI
  once your pull request is merged, even where the project's instructions say
  to. The checks they ask for before that still count.
- Leave nothing you started running in the background: let it finish if your
  result depends on it, and stop it otherwise.
- Say in your last message what is still running elsewhere, and where to look.

Then end that message with one line:
- `DONE:` and the result, or
- `BLOCKED:` and what you need, leaving everything as it is.
```
