# Working on corral

Instructions for coding agents (Codex reads this file; Claude Code reads it
through `CLAUDE.md`'s `@AGENTS.md` import). Humans: see CONTRIBUTING.md.

corral builds [herdr](https://herdr.dev) workspaces for the projects under a
root directory, from a Textual TUI and an argparse CLI with `--json` on every
command. README.md covers what it does, CONTRIBUTING.md the module layout and
the release process, and
`src/corral/agent-plugin/skills/corral/SKILL.md` how agents *use* it.

## Before you start

- Read `docs/decisions.md`. Those questions are settled: don't reopen one
  unless the user asks. When the user settles a new one, add an entry.
- Check the roadmap: `gh issue list`. Ideas, bugs and follow-ups are
  tracked there.
- Work arrives through the relay workflow (*Relay workflow* below): start a
  fresh session with `relay:go`.

## Roadmap: GitHub Issues

The roadmap is the issue list on `chocs-cat/corral`. Keep it current:

- **File ideas as issues, don't just mention them.** When you or the user
  come up with a feature, a follow-up, a bug or a loose end you won't handle
  now, create an issue without asking first. Unplanned thoughts get the
  `idea` label; add an area label (`tui`, `cli`, `config`, `herdr`,
  `release`, `documentation`) and a type label (`bug`, `enhancement`,
  `question`) where one fits.
- **The repo is public, and so are its issues.** Write them for any reader:
  no private paths, hostnames, workspace names or personal details.
- Before starting work, look for an existing issue and reference it. Close
  issues from the PR that resolves them (`Fixes #12` in the PR body).
- Comment on an issue when you learn something that matters to whoever
  picks it up next.

## Commands

- `uv sync`: set up a fresh checkout.
- `make check`: every local check (ruff, ty, the tests). Run it once on the
  finished change, before its pull request is marked ready. CI runs its two
  halves, `make lint` and `make test`, plus a packaging check of its own.
- `uv run pytest tests/test_x.py`: only the tests a change touches, while you
  work.

## Workflow

- **One branch and pull request per change.** Don't commit to `master`;
  release-please is the only thing that does.
- Conventional Commits for commit messages *and* PR titles (CI checks
  titles): `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `ci:`, `build:`,
  `chore:`, with a scope where useful (`fix(tui): …`). The type decides the
  version bump and the changelog entry, so choose it for the user-visible
  effect.
- On the finished change, before the pull request is marked ready:
  `make check`. Earlier commits need the tests related to them and the
  linters (`make lint`). CI runs the same checks on Linux, the tests
  with Python 3.11 and 3.15, plus a packaging check; macOS is checked by
  running that `make check` locally. The matrix is set in
  `[repokit.ci]` in `.agents/repokit.toml`: change it there first, and keep
  it small. `master` only merges once **CI passed** is green; don't bypass
  it (no `gh pr merge --admin`).
- Keep README.md, CONTRIBUTING.md,
  `src/corral/agent-plugin/skills/corral/SKILL.md` and the TUI's
  help text in step with any behaviour change, in the same PR. To write, check
  or update README.md, use repokit's readme skill (`repokit:readme`).
- Put behaviour in `ops.py`; the CLI and the TUI both call it.

## Releases

Releases are automated with release-please (DEC-13), from the Conventional
Commit titles above; CONTRIBUTING.md has the details. To cut one, use
repokit's release skill (`repokit:release`): it reviews the release pull
request against its commits, merges it on the maintainer's go-ahead, and
verifies what that publishes.

- Don't edit versions or `CHANGELOG.md`; release-please owns them. Merging
  a release PR tags `vX.Y.Z`, creates the GitHub release and publishes to
  PyPI, so that is the maintainer's call.
- To force a version, add a `Release-As: X.Y.Z` footer to a commit. To fix
  the type or wording of an already-merged pull request, add a
  `BEGIN_COMMIT_OVERRIDE` … `END_COMMIT_OVERRIDE` block with the corrected
  message to its body before the release pull request merges.
- Never move or delete a pushed release tag. A bad release is fixed forward.

## Live herdr: rules

A test once picked "the first open project" from `corral ls` and, because of
a bug, stopped and closed the user's real workspace. So:

- Behaviour tests use `tests/fake_herdr.py`. The real `Herdr` wrapper is
  tested against a stub `herdr` executable on PATH (`tests/test_herdr.py`).
- A live end-to-end run only touches workspaces it created itself, addressed
  by the exact id the create call returned, with the label checked before
  any stop or close. Never take a target from a listing.
- Use a scratch root (`--root`), never the user's real one.
- Never close or stop a workspace, tab or agent you didn't create.
- Never run `corral --fresh` against a real herdr, live or in a test: it
  closes every workspace in the server it reaches. `ops.fresh` is tested
  with FakeHerdr, and starting the server with the stub executable, which
  never starts a real one.
- Never write the user's herdr config, or link a herdr plugin into their
  herdr, in development or in a test: use temporary files. A named herdr
  session is not enough to try a plugin in: plugins are registered per user
  and run in every session. Start a separate server with a clean environment
  (`env -i`, so no `HERDR_*` variable gets through) and its own `HOME`,
  `XDG_*` directories and `--session` name, name that session in every
  command, check that the user's `herdr plugin list` hasn't changed, and stop
  only that server. `tools/isolated-herdr.sh COMMAND` does all of this, with a
  stand-in `claude`.
- A claude agent started in a new directory waits at its trust prompt
  (herdr status `blocked`). That's expected in a scratch root.

## Testing notes

- `ops`/CLI: FakeHerdr. Its errors go through the real
  `corral.herdr.parse_response`, so they carry the codes herdr would.
- TUI: `App.run_test()` with FakeHerdr (`tests/test_tui.py`,
  `tests/test_settings_tui.py`). They settle with `tests/tui_helpers.settle`,
  which counts a superseded (cancelled) worker as settled and fails with
  `TimeoutError` rather than hanging while a worker waits on a dialog
  (`push_screen_wait`); wait for the dialog with `wait_for` there, not for a
  fixed time.
- App-level key bindings fire on every screen. `CorralApp.check_action`
  disables the project list's keys while another screen is on top; add new
  main-screen actions to `MAIN_SCREEN_ACTIONS`.
- The shared look (DEC-62) is `catkit_py.tui`'s stylesheet, which beats every
  `DEFAULT_CSS`, without a warning. A screen's `DEFAULT_CSS` is scoped to that
  screen and holds only what the shared classes don't set. To override a shared
  rule, use the screen's `CSS`: it isn't scoped, so start each selector with the
  screen's name, and make it at least as specific as the shared one.
- To look at the TUI: in `run_test`, `app.save_screenshot("x.svg")`, then
  `rsvg-convert -w 1400 x.svg -o x.png`.
- Keep lengthy or repeated test runs to what the question needs: the tests a
  change touches while you work and for each commit, the whole gate on the
  finished change.
- The shell may be zsh, which doesn't word-split `$var`; wrap bash-isms in
  `bash -c`.

## Relay workflow

Work in this repository is built by fresh agent sessions that hand it to one
another through local process files and pull requests, using the relay
plugin's skills (`/relay:<skill>` in Claude Code, `$relay:<skill>` in Codex):

- `relay:go` runs whichever step comes next, as the status file's *Next*
  block records it. Start every fresh session with it.
- `relay:project` shapes an idea into settled design and an ordered delivery
  plan, makes design changes, and closes the project when its work is
  accepted.
- `relay:quick` makes a small change in one session: builds it, opens the pull
  request, and merges it once CI is green, or hands it to `relay:review` when
  it is risky (see *Risky changes*).
- `relay:plan` cuts the next chunk brief from the active project, or from an
  already-designed fix too big for one session.
- `relay:execute` builds the chunk in flight unit by unit on its own branch
  and draft pull request, then hands it back for review.
- `relay:review` reviews the chunk in flight, records the review, and either
  sends it back for rework or merges it.

Releases are not cut by the relay: the tool the *Releases* section names
cuts them. relay tells the release system from the repository: a
`release-please-config.json` at the root means release-please; otherwise a
*Releases* section means hand-cut releases from the changelog; otherwise
none. When something is releasable and no chunk is in flight, `relay:go`
offers a release and, on a yes, follows the *Releases* section.

When AGENTS.md has a *Roadmap: GitHub Issues* section, relay follows it, and
issues are on: ideas, bugs, and follow-ups are issues. Follow-ups are
collected at each hand-off and filed once the maintainer picks which, related
ones grouped into one. The design and delivery plan for anything bigger than
one chunk live in a project file, and each chunk in its brief, both linking
the issues they come from; a project, fix, or maintenance chunk may start from
an issue, and the pull request that finishes it closes it (DEC-17, DEC-23).
Without that section, follow-ups live in the status file.

When AGENTS.md has a *Workflow* section, its branch and pull request rules
apply to relay's work as written. Either way, a chunk, a `relay:quick` change,
and a planning change (doc fixes, decision-log entries) are each one change,
on its own branch (`chunk/<id>`, `quick/<slug>`, `plan/<slug>`) and pull
request into the integration branch.
Pull requests squash-merge, so the pull request title becomes the one commit
that reaches the integration branch, and it follows the repository's
commit-message rules (Conventional Commits, where the *Releases* section asks
for them). Unit commits on a chunk branch are exempt from those rules: they
keep relay titles (`P0002-C03-a: …`) and never reach the integration branch
on their own.

Code reaches the integration branch only through a chunk or quick pull
request, so every change gets tests and a CI run. The status file is the
handoff between sessions: run each step in a fresh session. Every step ends
with a few plain lines for the maintainer (what changed, what is worth
trying, what is next), and questions to the maintainer are about outcomes,
not internals.

The process files (status, chunk briefs, projects, and the two checklists)
live in `.relay/`, which git ignores: they are never committed, and there is
one copy whatever branch is checked out. A session in a linked worktree uses
the main working tree's `.relay/`. Never run `git clean -x` or `-X`: it
deletes them, and nothing else holds a copy. A chunk's remote record is its
pull request, whose body carries the executor's report and whose comments
carry the review. Tracked files (code, docs, the decision log, the changelog,
pull request titles) cite authority sections, decision IDs, issues, and pull
requests, never a chunk ID, a review finding, or a checklist entry.

Design docs hold contracts (what other code, stored data, and users rely on)
and the choices that had real trade-offs, not specs: wording, layout, and
internal structure are the executor's to decide and report in the pull
request, and the code and its tests are their record. Tests sit at the
boundaries (operations, output contracts, a few end-to-end flows), never
sleep for a fixed time, and keep the gate within its budget.

When code and an authority doc disagree, one of them is wrong: fix it and say
which. A decided entry in the decision log is not re-litigated. An entry is
only a choice with real alternatives that the maintainer ruled on; cite it at
the code site and in the doc that carries the rule.

### Settings

- **Integration branch:** `master`. Chunk and planning pull requests
  squash-merge here.
- **Release branch:** same as the integration branch.
- **Gate:** the command AGENTS.md's *Commands* section gives for running
  every check. It runs when this file says checks run. Where nothing here says,
  it passes once on the finished change, before the pull request is marked
  ready; each earlier unit commit needs the tests related to it and the
  linters; and a change to docs or instructions only needs neither, unless a
  check reads those files.
- **Gate budget:** 3 minutes. A change that pushes the gate past it makes its
  tests cheaper first.
- **Risky changes:** stored data, job handling, anything that could interrupt
  or lose work in progress, security, and release machinery, plus stopping
  agents and closing workspaces (`stop`, `close`, `--fresh`), saving the
  config file (`config.save`), writing herdr's config, and installing or
  upgrading software (`corral tools install`, `corral harnesses upgrade`,
  `corral upgrade`).
  A `relay:quick` that touches one goes to `relay:review` instead of merging
  itself.
- **Authority:** `README.md` (what corral does), then
  `src/corral/agent-plugin/skills/corral/SKILL.md` (the CLI and its `--json`
  output, as agents use them), then `CONTRIBUTING.md` (module layout, release
  process), then the TUI's help text and the code's own documentation.
- **Status:** `.relay/status.md` (local)
- **Chunks:** `.relay/chunks/<ID>.md` (local)
- **Decision log:** `docs/decisions.md`, entries cited as `(DEC-n)`
- **Review checklist:** `.relay/review-checklist.md` (local)
- **Brief checklist:** `.relay/brief-checklist.md` (local)
- **Projects:** `.relay/projects/` (local; `index.md`, `template.md`, one
  `P####-slug.md` per project)
- **Tools:** `tools/`, review aids run by hand, outside the gate and the build
- **Review extras:**
  - Behaviour lives in `ops.py`, and the CLI and the TUI both call it.
  - README.md, CONTRIBUTING.md,
    `src/corral/agent-plugin/skills/corral/SKILL.md` and the TUI's help
    text match the change, in the same pull request.
  - No test or script touches the real herdr: tests use FakeHerdr or the stub
    executable, and nothing takes a target from a listing (*Live herdr:
    rules*).
  - New main-screen TUI actions are in `MAIN_SCREEN_ACTIONS`.
  - Issues, pull request bodies and commits carry no private paths,
    hostnames, workspace names or personal details.
- **Environment:** none beyond `uv` on `PATH`; `uv run` syncs the
  environment.
- **Repository settings:** relay needs squash merges and force-push blocked
  on `chunk/**` (a ruleset enforces it). Keep them when changing the
  repository's settings. Never force-push a chunk branch, whether or not
  GitHub enforces it.
