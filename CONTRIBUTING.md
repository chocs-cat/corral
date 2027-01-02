# Contributing

## Setup

```sh
uv sync
make check                    # everything to run before a push: `make lint`, then `make test`
uv run pytest tests/test_x.py # some of the tests, in parallel (pytest-xdist); -n0 for one process
uv run corral --help          # the dev install
```

`make lint` runs ruff's linter and format check, and ty (pinned: it's pre-1.0).
CI runs the same two targets, so a check added to the `Makefile` runs in both
places. CI's packaging check is its own: `make check` doesn't build the package.

The code is laid out in layers, each depending only on the ones above it:

| Module | Role |
|---|---|
| `herdr.py` | typed wrapper over the `herdr` CLI; raises `HerdrError(code, message)` |
| `config.py` | XDG TOML config over built-in defaults, including the built-in models read from Claude Code, Codex and Antigravity CLI (cached on disk); `save` writes it back, keeping comments (tomlkit) |
| `labels.py` | `Model•effort[-N]` tab labels and agent names (an orchestrator's tab name is a setting, applied in `ops.py`) |
| `projects.py` | scanning the root, workspace matching |
| `tools.py` | the program a pane's command runs and whether it's installed; installing yazi and lazygit |
| `harnesses.py` | the agent CLIs (Claude Code, Codex, Antigravity CLI): versions, install method, upgrading them |
| `releases.py` | corral's own releases (DEC-43): what catkit-py, which looks for them and installs them, has to know of corral; it goes by `crew.py`'s state folder |
| `plugin.py` | corral's agent plugin in each harness (Claude Code, Codex, Antigravity CLI), read and changed through the harness's own plugin commands; the folder it is installed from (DEC-33), and the record of which corral keeps it and what Codex and Antigravity CLI last took; what the TUI's and CLI's automatic offer does, and the cache of the CLI's last look, at it and at herdr |
| `closing.py` | reading the `DONE:` or `BLOCKED:` line that ends an agent's last message off its screen (DEC-58), as Claude Code, Codex and Antigravity CLI draw it |
| `crew.py` | the records of each orchestrator's crew (DEC-40): the locked state file, and following herdr's panes through moves and restarts |
| `goals.py` | an orchestrator's long goal, handed over in a file (DEC-50): writing it, the text that points to it, and clearing out old ones |
| `sidebar.py` | what herdr's sidebar shows of the crews (DEC-41): each agent's name and values and each workspace's values, worked out from the records and a look at herdr; the order of the list; the layout for herdr's config; what earlier releases printed (`EARLIER`: a released part that changes goes there); and the text of corral's herdr plugin (DEC-42) |
| `herdr_config.py` | corral's text in herdr's config (DEC-42): adding the layout's missing parts and replacing an earlier corral's, each addition proved against the old file; the record of what was added; taking exactly that out; reading, backing up and replacing the file; and the lock that lets one corral at a time connect or disconnect |
| `ops.py` | the operations: `up`, `tab`, `add_agent`, `stop`, `close`, `reveal`, `fresh`, `close_inactive`, `teardown`, `favorite`, `move_favorite`, and an orchestrator's crew: `crews`, `crew_goal`, `crew_add`, `crew_report`, `crew_wait`, `crew_finish`, `crew_end`; `herdr_sync`, the only way corral reports to herdr's sidebar, but for `herdr_remove` clearing it (the toasts come from the crew commands), `herdr_status`, `herdr_install`, `herdr_remove`, `herdr_look` and `herdr_refresh` for what corral does unasked, and `write_herdr_plugin` |
| `cli.py` | argparse front end, human and `--json` output |
| `tui/app.py` | the Textual app, on the look it shares with other tools, `catkit_py.tui` (DEC-62): the themes, the header, the keys bar and `?` panel, the stylesheet, the statuses; calls `ops` in worker threads |
| `tui/dialogs.py` | modal dialogs: agent picker, favorite command picker, stop picker, confirm, the offers of the agent plugin and of connecting herdr; and what every dialog is built from: the base of those that ask a question, and the editors' foot |
| `tui/connect.py` | connecting herdr, or disconnecting it, from the TUI: the change made in a thread that waits for the answer to the dialog showing it |
| `tui/keys.py` | what the main screen's keys bar and `?` panel show of the bindings in `app.py`: the groups, the keys always in the bar, the mouse |
| `tui/settings.py` | the settings screen (`,`) over `ops.save_settings` |
| `tui/upgrades.py` | the upgrades screen (`U`): corral's and the harnesses' versions, and upgrading them; herdr's integrations for the harnesses (DEC-55); after its own upgrade the app exits and `cli.py` starts the new corral in its place (DEC-43) |

The agent plugin ships in the package, in `src/corral/agent-plugin/`:
`.claude-plugin/` holds the marketplace and plugin manifest for Claude Code and
Codex, `.antigravity-plugin/plugin.json` holds the manifest for Antigravity
CLI, and `skills/` holds its skills (`corral`, `orchestrator`), which all three
discover there. Each skill keeps its `SKILL.md` body (without frontmatter)
under Antigravity CLI's 24,000-byte limit by moving reference detail into
`references/*.md` beside it, linked from `SKILL.md` (DEC-14); `tests/test_plugin.py`
checks both the size limit and every link. A skill only the user may invoke
says so to each harness: `disable-model-invocation: true` in its `SKILL.md` for
Claude Code and Antigravity CLI, `agents/openai.yaml` with
`allow_implicit_invocation: false` for Codex. corral copies these files to a
folder under its XDG data directory, and the harnesses install the plugin from
there; the repo itself is no marketplace (DEC-14, DEC-33). To try a changed
skill, run `uv run corral plugin install`: your own agents then have the
checkout's, until another corral installs its own.

The CLI and the TUI both go through `ops`, so put behaviour changes there.
Tests use `tests/fake_herdr.py`, an in-memory herdr with the same methods as
`Herdr`.

Two scripts in `tools/` try corral with the real herdr, by hand and never on
yours: each run starts a herdr of its own in a temporary folder, with stand-ins
for the agents.

- `tools/isolated-herdr.sh COMMAND` runs a command, or `bash` to look around, there.
- `python3 tools/crew-check.py` checks crews in herdr's sidebar from end to end:
  connecting, a crew over two projects, a herdr restart, disconnecting. It needs
  tmux and takes about a minute. Run it after changing `sidebar.py`,
  `herdr_config.py` or the layout, and when a new herdr comes out.

## Roadmap and decisions

Planned work and ideas are [GitHub issues](https://github.com/chocs-cat/corral/issues);
look there before starting something, and open one for anything you won't
finish now. Settled design questions are in [docs/decisions.md](docs/decisions.md).
Coding agents also follow [AGENTS.md](AGENTS.md).

Work on a branch and open a pull request; `master` only takes merges, and only
once the **CI passed** check is green. That check needs lint (ruff and ty), the
tests on Linux with Python 3.11 and 3.15 (the oldest and newest supported), and
a packaging check that installs the built wheel and sdist and runs `corral`; a
PR that only changes paths no check can fail on (`docs/`, agent instructions,
this file, but not README.md, whose config example a test loads; `SKIP` in
`ci.yml` lists them) skips them, and the check passes. After the merge, CI on
`master` skips them too for the same paths, or when they all passed in the PR's
own run on exactly the same files (`scripts/already_passed.py`, DEC-39).
Re-running that workflow by hand runs them unless only those paths changed. PR
titles must be Conventional Commits. Dependabot opens grouped update PRs weekly
(`ci(deps)`, `build(deps)`), which don't trigger a release on their own.

## Commits

Use [Conventional Commits](https://www.conventionalcommits.org/). The
version and changelog are generated from them:

- `feat: …` → minor bump
- `fix: …` → patch bump
- `feat!: …` or a `BREAKING CHANGE:` footer → major bump (minor while < 1.0)
- `docs:`, `refactor:`, `test:`, `ci:`, `build:`, `chore:` → no release on their own, and not listed in the changelog

Pull request titles are checked for this format in CI.

## Releasing

Releases are automated with [release-please](https://github.com/googleapis/release-please):

1. Merge conventional commits to `master`.
2. release-please opens or updates a **release PR** that bumps the version
   (in `pyproject.toml`, `uv.lock`, `src/corral/__init__.py`,
   `src/corral/agent-plugin/.claude-plugin/plugin.json` and
   `src/corral/agent-plugin/.antigravity-plugin/plugin.json`, the plugin's
   version in all three harnesses) and adds a section to `CHANGELOG.md`. A
   plugin or marketplace manifest that carries a version must be in
   `release-please-config.json`'s `extra-files`; `tests/test_plugin.py` fails
   otherwise.
3. Merging that PR tags `vX.Y.Z` and creates the GitHub release. The
   `publish` job then builds the package and uploads it to PyPI, and the
   `formula` workflow writes the Homebrew formula, installs, audits and tests
   it on Linux, and, if that passes, pushes it to
   [chocs-cat/homebrew-tap](https://github.com/chocs-cat/homebrew-tap).

Don't edit versions or `CHANGELOG.md` by hand. To force a specific version,
add a `Release-As: 1.0.0` footer to a commit.

### One-time setup

- **PyPI trusted publishing:** on pypi.org, add a pending publisher for
  project `corral-herdr`: owner `chocs-cat`, repo `corral`, workflow `release.yml`,
  environment `pypi`.
- **GitHub environment:** create an environment named `pypi` in the repo
  settings. Optionally require approval there.
- **Actions permissions:** in Settings → Actions → General, allow GitHub
  Actions to create pull requests.
- **Homebrew tap:** a `TAP_TOKEN` secret, a fine-grained personal access token
  for `chocs-cat/homebrew-tap` only, with **Contents** read/write. It's an
  organization secret, shared with the other repos whose releases write to
  the tap.
- **CI on release PRs:** a PR opened with the built-in `GITHUB_TOKEN` waits
  for a maintainer to approve its CI run ("action required"). The release
  workflow uses the `RELEASE_PLEASE_TOKEN` secret instead when it exists: a
  fine-grained personal access token for this repo only, with **Contents**
  and **Pull requests** read/write. Release PRs are then opened under your
  name and CI runs on them by itself. Renew the token before it expires; if
  it lapses, release-please fails until you replace it or delete the secret.

### Homebrew

The formula is `Formula/corral-herdr.rb` in
[chocs-cat/homebrew-tap](https://github.com/chocs-cat/homebrew-tap), written by
`scripts/formula.py`: don't edit it in the tap, change the script's template.
It builds from the PyPI sdist, with a `resource` for each runtime dependency
at the version the release's `uv.lock` pins. A resource is the dependency's
pure-Python wheel, which installs in about a second; one without such a wheel
is its sdist, and pip then builds it and its build tools from source.

To redo a version's formula, run the **Formula** workflow by hand with that
version. Locally, point `--root` at a checkout of its tag, which the lock comes
from:
`uv run --script scripts/formula.py X.Y.Z --root ../corral-vX.Y.Z > corral-herdr.rb`.

Before it pushes the formula, the workflow checks it from a tap made on the
runner: `brew install`, `brew audit --strict`, the installed version and
`brew test`. A formula that fails is never pushed, and the tap keeps the
previous one. The check is on Linux only (DEC-38). Nothing checks the formula
on macOS any more, so a formula that fails to install or run only there isn't
caught by a release. To check one on a Mac by hand:
`brew install chocs-cat/tap/corral-herdr && brew test chocs-cat/tap/corral-herdr`.
