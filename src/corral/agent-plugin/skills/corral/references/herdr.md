# Connecting herdr reference

Detailed JSON shapes and rules for `corral herdr`, `corral herdr print`,
`corral herdr install`, and `corral herdr remove`.

## Status and layout

`corral herdr --json` says whether it is connected, without changing anything or
needing a running server, and always exits `0`: `{connected, herdr, supported,
plugin, config, parts: [{name, state}], error}`. `herdr` is its version, or
null, and `supported` whether that is recent enough. `plugin` is `linked`,
`disabled`, `missing` or `unknown`. `config` is the path of herdr's config, and
a part's `state` there is `current`, `outdated` (as an earlier corral had it),
`missing`, `customized` (the user's own) or `unknown` (`error` says why the
file can't be read).

`corral herdr print --json` gives the layout herdr's config needs for this, as
`{parts: [{name, toml}]}` with the parts `agents`, `spaces` and `tab_bar`; it
changes nothing. A config with a `[ui]` table already takes `tab_bar`'s
`tab_bar_right` in that table, or only its entry if it has that list too: herdr
ignores a whole file that has two `[ui]` tables.

## Installing

`corral herdr install` connects corral: it links its herdr plugin and adds the
layout's missing parts to the user's herdr config. **Run it only when the user
asks for it.** Show them `corral herdr install --dry-run --json` first, then pass
`--yes`: with `--json`, or without a terminal, it can't ask, so without `--yes`
it changes nothing, answers `needs-yes` and exits `1`. `--plugin-only` leaves
herdr's config alone, for a user who puts the printed layout there. It gives
`{action, plugin, config, parts: [{name, action}], diff, backup, error}`:

- `action` is `installed`, `current` (nothing to do), `planned` (a dry run),
  `needs-yes` or `failed`, which exits `1` (`3` without herdr). With `planned`
  and `needs-yes`, the rest says what it would do.
- `plugin` is `linked` or `current`; when it `failed`, `linked` says that the
  plugin was linked all the same.
- A part is `added`, `updated` (an earlier corral's text, replaced), `current`,
  `customized` (the user's own), `outdated` (an earlier corral's text that the
  user placed or changed) or `no-place` (the file has nowhere to add it, such as
  an inline `ui` table). The last three are left alone, which isn't a failure:
  offer the user `corral herdr print`.
- `diff` is the change to the file at `config`, and `backup` the path of the
  file as it was. After `failed` the config is as it was, unless `error` says
  otherwise.

On its own, corral offers this to the user when the TUI starts and when a
command runs at a terminal, and keeps a connection up to date after an upgrade.
A `--json` or non-terminal run never does, so your commands don't.
`[herdr] offer = false` in the config turns it off; `corral herdr install` works
either way.

## Removing

`corral herdr remove` disconnects it, also **only when the user asks**, with the
same `--dry-run`, `--yes` and JSON. `action` is then `removed`, `current`
(nothing to take out), `planned`, `needs-yes` or `failed`. `plugin` is
`removed`, `missing` or `not-corrals` (linked from another folder: left alone).
A part is `removed`, `missing`, `edited` (changed since corral added it) or
`not-corrals` (the user put it there); the last two stay in the file, so tell
the user. It takes out only text corral has on record, never a layout placed by
hand. When it `failed` with `parts` filled in, the config was done and the rest
wasn't: run it again.
