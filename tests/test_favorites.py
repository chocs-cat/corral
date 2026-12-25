"""Favorite projects (DEC-32): which scanned projects are favorites, and
adding and removing them, through ops with no herdr."""

import os
from dataclasses import replace
from pathlib import Path

import pytest

from corral import config, ops
from corral.config import Config
from corral.projects import scan


@pytest.fixture
def cfg_file(tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("CORRAL_ROOT", raising=False)
    return tmp_path / "config.toml"


def write(f: Path, cfg: Config, favorites: list[str]) -> None:
    f.write_text(f'root = "{cfg.root}"\nfavorites = {favorites!r}\n'.replace("'", '"'))


def favs(cfg: Config, entries) -> list[str]:
    return ops.favorite_projects(replace(cfg, favorites=tuple(entries)), scan(cfg))


def test_favorites_match_every_kind_of_project_in_list_order(cfg, root, home):
    entries = [
        str(root / "shop" / "api"),  # nested
        "~",  # home
        str(root / "Archive"),  # a parent folder
        str(root / "courses"),  # top level
        str(root / "shop" / "api"),  # a repeat counts once
        str(root / "gone"),  # matches nothing
        "~nosuchuser/x",
    ]
    assert favs(cfg, entries) == ["shop/api", "~", "Archive", "courses"]


def test_a_tilde_entry_matches_a_project_under_home(tmp_path, home):
    code = home / "Code"
    (code / "app" / ".git").mkdir(parents=True)
    cfg = Config(root=code)
    assert favs(cfg, ["~/Code/app"]) == ["app"]


def test_a_symlinked_entry_matches_its_project(cfg, root, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(root / "shop" / "api")
    assert favs(cfg, [str(link)]) == ["shop/api"]


def run(cfg, f, *targets, remove=False):
    res = ops.favorite(cfg, list(targets), remove=remove, path=f)
    return res, [(r.target, r.project, r.action) for r in res.results]


def test_adding_labels_and_paths_appends_them_as_written(cfg, cfg_file, root, home):
    write(cfg_file, cfg, ["~"])
    res, got = run(cfg, cfg_file, "shop/api", str(root / "Archive"), "~", "shop/api")
    assert got == [
        ("shop/api", "shop/api", "added"),
        (str(root / "Archive"), "Archive", "added"),
        ("~", "~", "unchanged"),
        ("shop/api", "shop/api", "unchanged"),
    ]
    assert res.ok
    want = ["~", str(root / "shop" / "api"), str(root / "Archive")]
    assert res.favorites == want
    assert config.load_file(cfg_file).favorites == tuple(want)


def test_a_relative_path_is_taken_from_the_current_directory(cfg, cfg_file, root, monkeypatch):
    monkeypatch.chdir(root / "shop")
    _, got = run(cfg, cfg_file, "web-app")
    assert got == [("web-app", "shop/web-app", "added")]


def test_a_new_favorite_under_home_is_written_with_a_tilde(cfg_file, home):
    (home / "Code" / "app" / ".git").mkdir(parents=True)
    res, _ = run(Config(root=home / "Code"), cfg_file, "app")
    assert res.favorites == ["~/Code/app"]


def test_removing_takes_every_matching_entry(cfg, cfg_file, root, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(root / "courses")
    write(cfg_file, cfg, [str(link), "~", str(root / "courses")])
    res, got = run(cfg, cfg_file, "courses", "shop", remove=True)
    assert got == [("courses", "courses", "removed"), ("shop", "shop", "unchanged")]
    assert res.favorites == ["~"]
    assert config.load_file(cfg_file).favorites == ("~",)


def test_a_deleted_folders_entry_is_removed_by_path(cfg, cfg_file, root):
    write(cfg_file, cfg, ["~/old/thing", str(root / "gone"), "~nosuchuser/x"])
    res, got = run(cfg, cfg_file, "~/old/thing", str(root / "gone"), "~nosuchuser/x", remove=True)
    assert [a for *_, a in got] == ["removed"] * 3
    assert res.favorites == []
    assert config.load_file(cfg_file).favorites == ()


def test_one_failed_target_doesnt_stop_the_others(cfg, cfg_file, root):
    res, got = run(cfg, cfg_file, "nope", "courses", "~nosuchuser/x", str(root / "shop" / "notes"))
    assert [a for *_, a in got] == ["failed", "added", "failed", "failed"]
    assert not res.ok
    assert res.results[2].error == "no such user"
    assert res.favorites == [str(root / "courses")]
    _, got = run(cfg, cfg_file, "nope", remove=True)
    assert got == [("nope", "", "failed")]


def test_a_root_override_isnt_written_and_later_edits_are_kept(cfg, cfg_file, root):
    cfg_file.write_text('root = "~/Elsewhere"  # mine\n')
    session = config.load(cfg_file, root=str(root))  # the session's --root
    cfg_file.write_text('root = "~/Elsewhere"  # mine\nscan_depth = 2\n')  # edited meanwhile
    res, _ = run(session, cfg_file, "courses")
    assert res.ok
    assert cfg_file.read_text() == (
        f'root = "~/Elsewhere"  # mine\nscan_depth = 2\nfavorites = ["{root / "courses"}"]\n'
    )


def test_a_file_that_wont_load_changes_nothing(cfg, cfg_file, root):
    cfg_file.write_text("favorites = [\n")
    cfg = replace(cfg, favorites=(str(root / "shop"),))  # as loaded before the edit
    res, got = run(cfg, cfg_file, "courses", "shop")
    assert got == [("courses", "courses", "failed"), ("shop", "shop", "unchanged")]
    assert str(cfg_file) in res.results[0].error
    assert res.favorites == [str(root / "shop")]
    assert cfg_file.read_text() == "favorites = [\n"


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_an_unwritable_file_changes_nothing(cfg, cfg_file, root):
    write(cfg_file, cfg, [])
    before = cfg_file.read_text()
    cfg_file.parent.chmod(0o500)
    try:
        res, got = run(cfg, cfg_file, "courses")
    finally:
        cfg_file.parent.chmod(0o700)
    assert got == [("courses", "courses", "failed")]
    assert res.results[0].error
    assert res.favorites == []
    assert cfg_file.read_text() == before


def move(cfg, f, project, step):
    res = ops.move_favorite(cfg, project, step, path=f)
    return res, res.results[0].action


def test_moving_a_favorite_up_and_down_among_those_shown(cfg, cfg_file, root):
    gone = str(root / "gone")  # matches no project: keeps its place
    write(cfg_file, cfg, [str(root / "courses"), gone, str(root / "shop"), "~"])
    res, action = move(cfg, cfg_file, "shop", -1)
    assert action == "moved"
    want = [str(root / "shop"), gone, str(root / "courses"), "~"]
    assert res.favorites == want
    assert config.load_file(cfg_file).favorites == tuple(want)
    _, action = move(cfg, cfg_file, "courses", 1)
    assert action == "moved"
    assert config.load_file(cfg_file).favorites == (
        str(root / "shop"),
        gone,
        "~",
        str(root / "courses"),
    )


def test_moving_among_the_favorites_a_filter_shows(cfg, cfg_file, root):
    entries = [str(root / n) for n in ("courses", "scratch", "gone", "shop", "MCPs")]
    write(cfg_file, cfg, entries)
    courses, scratch, gone, shop, mcps = entries

    def step(project, by) -> str:
        res = ops.move_favorite(cfg, project, by, path=cfg_file, among={"courses", "shop"})
        return res.results[0].action

    assert step("shop", 1) == "unchanged"  # only a hidden one is below
    assert config.load_file(cfg_file).favorites == tuple(entries)
    assert step("shop", -1) == "moved"
    assert config.load_file(cfg_file).favorites == (shop, scratch, gone, courses, mcps)
    assert step("shop", 1) == "moved"  # and back
    assert config.load_file(cfg_file).favorites == tuple(entries)


def test_at_an_end_or_not_a_favorite_nothing_is_written(cfg, cfg_file, root):
    write(cfg_file, cfg, [str(root / "courses"), str(root / "shop"), str(root / "gone")])
    before = cfg_file.read_text()
    assert move(cfg, cfg_file, "courses", -1)[1] == "unchanged"
    assert move(cfg, cfg_file, "shop", 1)[1] == "unchanged"  # past it only the unmatched entry
    res, action = move(cfg, cfg_file, "MCPs", 1)
    assert (action, res.results[0].error) == ("failed", "not a favorite")
    assert cfg_file.read_text() == before


def test_moving_keeps_a_root_override_out_of_the_file(cfg, cfg_file, root):
    cfg_file.write_text(f'root = "~/Elsewhere"  # mine\nfavorites = ["{root / "courses"}", "~"]\n')
    session = config.load(cfg_file, root=str(root))
    _res, action = move(session, cfg_file, "~", -1)
    assert action == "moved"
    assert (
        cfg_file.read_text()
        == f'root = "~/Elsewhere"  # mine\nfavorites = ["~", "{root / "courses"}"]\n'
    )


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_moving_in_an_unwritable_or_broken_file_changes_nothing(cfg, cfg_file, root):
    entries = [str(root / "courses"), str(root / "shop")]
    write(cfg_file, cfg, entries)
    before = cfg_file.read_text()
    cfg_file.parent.chmod(0o500)
    try:
        res, action = move(cfg, cfg_file, "shop", -1)
    finally:
        cfg_file.parent.chmod(0o700)
    assert action == "failed"
    assert res.results[0].error
    assert res.favorites == entries
    assert cfg_file.read_text() == before
    cfg_file.write_text("favorites = [\n")
    res, action = move(replace(cfg, favorites=tuple(entries)), cfg_file, "shop", -1)
    assert action == "failed"
    assert str(cfg_file) in res.results[0].error
    assert res.favorites == entries
