"""corral's text in herdr's config (DEC-42): what goes in where, the record of
it, and taking it out. No herdr here; tests/test_herdr_install.py runs the
commands."""

import tomllib

import pytest

from corral import herdr_config as hc
from corral import sidebar
from tests.herdr_stub import newer

LAYOUT = sidebar.layout()
AGENTS, SPACES, TAB_BAR = LAYOUT
ENTRY = tomllib.loads(TAB_BAR.toml)["ui"]["tab_bar_right"][0]
ADDED = ["added"] * 3
KEYS = (("ui", "sidebar", "agents"), ("ui", "sidebar", "spaces"), ("ui", "tab_bar_right"))


def add(data: bytes) -> tuple[bytes, list[str], list[hc.Added]]:
    out, states, added = hc.add(data, LAYOUT)
    assert list(states) == ["agents", "spaces", "tab_bar"]
    return out, list(states.values()), added


def take_out(data: bytes, added: list[hc.Added]) -> tuple[bytes, list[str]]:
    out, states = hc.take_out(data, added, LAYOUT)
    return out, [states[p.name] for p in LAYOUT]


def merged(data: bytes, states: list[str]) -> dict:
    """The old settings plus the parts that were added, and nothing else."""
    config = hc.parse(data)
    for part, state, (*path, last) in zip(LAYOUT, states, KEYS, strict=True):
        if state == "added":
            table = config
            value = tomllib.loads(part.toml)
            for key in path:
                table, value = table.setdefault(key, {}), value[key]
            table[last] = value[last]
    return config


FILES = {
    "no file": b"",
    "blank lines": b"\n\n",
    "commented": b"# mine\n\n# [ui]\n# tab_bar_right = []\n",
    "other tables": b'onboarding = false\n[keys]\nprefix = "ctrl+b"\n\n',
    "a bare [ui]": b"[ui]",
    "[ui] and more": b"[ ui ] # look\nmouse = true\n\n[keys]\n",
    "[ui.sidebar] alone": b"[ui.sidebar]\nwidth = 30\n",
    "[ui.sidebar] first": b"[ui.sidebar]\nwidth = 30\n[ui]\nmouse = true\n",
    "dotted at the top": b"# mine\nui.mouse = true\nui.sidebar.width = 30\n[keys]\n",
    "dotted under [ui]": b"[ui]\nsidebar.width = 30\nmouse = true\n",
    "empty tables": b"[ui.sidebar.agents]\n# later\n\n[ui.sidebar.spaces]",
    "empty list": b"[ui]\ntab_bar_right = [ # nothing\n]\nmouse = true\n",
    "empty dotted list": b"ui.tab_bar_right = []\n",
    "[ui] in a string": b'x = """\n[ui]\nui.a = 1\ntab_bar_right = []\n"""\n[ui]\nmouse = true\n',
    "[ui] in a list": b'x = [\n"""\n[ui]\n""",\n]\n',
    "crlf": b"# mine\r\n[ui]\r\nmouse = true\r\n",
    "bom": b"\xef\xbb\xbfui.mouse = true\n",
    "bom alone": b"\xef\xbb\xbf",
    "no final newline": b"[ui]\nmouse = true",
    "ends in a comment": b"mouse = 1 # caf\xc3\xa9",
}


@pytest.mark.parametrize("data", FILES.values(), ids=FILES)
def test_every_part_goes_in_and_comes_out(data):
    out, states, added = add(data)
    assert states == ADDED
    assert hc.parse(out) == merged(data, states)
    rest = out
    for a in reversed(added):  # without corral's text, the file is as it was
        assert rest.count(a.text.encode()) == 1
        rest = rest.replace(a.text.encode(), b"")
    assert rest == data
    assert take_out(out, added) == (data, ["removed"] * 3)
    if b"\r\n" in data:
        assert b"\n" not in out.replace(b"\r\n", b"")
    # A second time there is nothing to add, and without a record nothing to take out.
    assert add(out) == (out, ["current"] * 3, [])
    assert take_out(out, []) == (out, ["not-corrals"] * 3)


@pytest.mark.parametrize("since", [b"", b"\n[terminal]\nx = 1\n"], ids=["as left", "more since"])
@pytest.mark.parametrize("data", FILES.values(), ids=FILES)
def test_an_updated_part_comes_out_as_the_old_one_would(data, since):
    old, _, added = add(data)
    old += since
    before = take_out(old, added)[0]
    for names in [["agents"], ["spaces"], ["tab_bar"], ["agents", "spaces", "tab_bar"]]:
        layout = newer(*names)
        out, states, new = hc.add(old, layout, added)
        assert states == {p.name: "updated" if p.name in names else "current" for p in LAYOUT}
        assert [p.state(hc.parse(out)) for p in layout] == ["current"] * 3
        kept = [a for a in added if a.name not in names]
        assert hc.take_out(out, [*kept, *new], layout)[0] == before


@pytest.mark.parametrize(
    ("data", "want"),
    [
        (b"ui = { mouse = true }\n", ["no-place"] * 3),
        (b"ui = {}\n", ["no-place"] * 3),
        (b"ui = { tab_bar_right = [] }\n", ["no-place"] * 3),
        (b"[ui]\nsidebar = { width = 30 }\n", ["no-place", "no-place", "added"]),
        (b"[ui.sidebar]\nagents = {}\n", ["no-place", "added", "added"]),
        (b"ui.sidebar = { width = 30 }\n", ["no-place", "no-place", "added"]),
        (b"[[ui]]\nmouse = true\n", ["customized"] * 3),
        (b"[ui.sidebar.agents]\nrow_gap = 0\n", ["customized", "added", "added"]),
        (b"ui.sidebar.agents.row_gap = 0\n", ["customized", "added", "added"]),
        (b"[ui.sidebar.spaces]\nrows = []\n", ["added", "customized", "added"]),
        (b'[ui]\ntab_bar_right = [{ type = "zoom" }]\n', ["added", "added", "customized"]),
        (AGENTS.toml.encode(), ["current", "added", "added"]),
        (b'x = """\n' + SPACES.toml.encode() + b'"""\n', ["added", "no-place", "added"]),
    ],
)
def test_what_the_user_set_stays_and_the_rest_goes_in(data, want):
    out, states, added = add(data)
    assert states == want
    assert hc.parse(out) == merged(data, states)
    assert [a.name for a in added] == [
        p.name for p, s in zip(LAYOUT, want, strict=True) if s == "added"
    ]
    assert take_out(out, added)[0] == data


@pytest.mark.parametrize("data", [b"[ui", b"x = '\xff'\n", b"a = 1\na = 2\n"])
def test_a_file_that_isnt_toml_is_an_error(data):
    with pytest.raises(hc.EditError):
        hc.add(data, LAYOUT)
    with pytest.raises(hc.EditError):
        hc.take_out(data, [], LAYOUT)


MINE = b"# mine\n[ui]\nmouse = true\n"


@pytest.mark.parametrize(
    ("old", "new", "want"),
    [
        (b'"$corral_refs"', b'"$corral_refs", "cwd"', ["edited", "removed", "removed"]),
        (b"[ui.sidebar.agents]\nrow_gap = 1", b"[ui.sidebar.agents]\nrow_gap = 2", None),
        (b'  ["branch", "git_status"],\n', b"", ["removed", "edited", "removed"]),
        (b"interval_seconds = 5", b"interval_seconds = 9", ["removed", "removed", "edited"]),
        (b"tab_bar_right = [\n", b'tab_bar_right = [\n{ type = "zoom" },\n', None),
        # A setting more in corral's table is one more in the part.
        (b"\n[ui.sidebar.spaces]", b"mine = 1\n\n[ui.sidebar.spaces]", None),
    ],
)
def test_a_part_edited_since_stays_whole(old, new, want):
    out, _, added = add(MINE)
    assert out.count(old) == 1
    edited = out.replace(old, new)
    after, states = take_out(edited, added)
    if want:
        assert states == want
    [name] = [p.name for p, s in zip(LAYOUT, states, strict=True) if s == "edited"]
    assert states.count("removed") == 2
    rest = edited  # what is left is all but the other two's text
    for a in added:
        if a.name != name:
            rest = rest.replace(a.text.encode(), b"")
    assert after == rest


def test_a_part_the_user_took_out_is_missing_and_a_second_copy_stops_it():
    out, _, added = add(MINE)
    assert take_out(MINE, added) == (MINE, ["missing"] * 3)
    twice = out + b'\n[notes]\nold = """\n' + added[0].body.encode() + b'"""\n'
    assert take_out(twice, added)[1] == ["edited", "removed", "removed"]


@pytest.mark.parametrize(
    ("data", "since", "kept"),
    [
        # Under the [ui] corral added: the header has to stay.
        (b"", b"mouse = true\n", b"[ui]\nmouse = true\n"),
        (b"x = 1", b"[keys]\na = 1\n", b"x = 1\n\n[keys]\na = 1\n"),
        (b"# note", b"[keys]\n", b"# note\n\n[keys]\n"),
        (b"x = 1\n", b"[keys]\na = 1\n", b"x = 1\n[keys]\na = 1\n"),
    ],
)
def test_settings_put_beside_it_since_keep_their_meaning(data, since, kept):
    out, _, added = add(data)
    now = out + since
    after, states = take_out(now, added)
    assert states == ["removed"] * 3
    assert after.replace(b"\n", b"") == kept.replace(b"\n", b"")
    want = hc.parse(now)
    del want["ui"]["sidebar"], want["ui"]["tab_bar_right"]
    assert hc.parse(after) == {k: v for k, v in want.items() if v != {} or k != "ui"}
    # herdr writes at the top itself.
    first, states = take_out(b"onboarding = false\n" + out, added)
    assert (first, states) == (b"onboarding = false\n" + data, ["removed"] * 3)


def test_the_record_is_per_real_file_and_never_guessed(tmp_path):
    real, link, other = tmp_path / "real.toml", tmp_path / "link.toml", tmp_path / "other.toml"
    real.touch()
    link.symlink_to(real)
    assert hc.load(link) is None
    _, _, added = add(b"")
    record = hc.Record(str(real), True, added)
    hc.save(link, record)
    assert hc.load(real) == record
    assert hc.load(other) is None

    file = hc.record_file(real)
    text = file.read_bytes()
    for bad in (b"{", b"[]", b'{"version": 2}', text.replace(b'"body"', b'"bodies"'), b"\xff"):
        file.write_bytes(bad)
        with pytest.raises(hc.EditError, match=str(file)):
            hc.load(real)
        assert file.read_bytes() == bad
    hc.save(real, None)
    assert not file.exists()


def test_an_older_layout_on_record_still_comes_out():
    """The layout may change in a later corral (and take_out goes by the record)."""
    older = sidebar.Part(
        "agents", "agents list", '[ui.sidebar.agents]\nrows = [["agent"]]\n', AGENTS.where
    )
    out, _, added = hc.add(MINE, [older, SPACES, TAB_BAR])
    assert add(out)[1] == ["customized", "current", "current"]
    assert take_out(out, added) == (MINE, ["removed"] * 3)


def test_a_comment_or_setting_put_inside_corrals_table_stays():
    out, _, added = add(b"")
    now = out.replace(b"[ui]\n", b"[ui]\n# mine\nmouse = true\n")
    after, states = take_out(now, added)
    assert states == ["removed"] * 3
    assert after.strip() == b"[ui]\n# mine\nmouse = true"
