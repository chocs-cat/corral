"""corral's text in herdr's config: putting it in, keeping a record of it, and
taking it out again (DEC-42). No herdr calls here: `corral.ops` makes them.

corral only adds text to that file, which is the user's. So an edit is one or
more pieces of text put in between the bytes that are there, and each is
proved instead of trusting the code that found the place: `add` parses the
result, which must be the old settings plus exactly corral's part, and
`take_out` must give the old bytes back. Where no place passes, the part is
left out.

What was added is on record, one file per config under corral's XDG state
directory. `take_out` goes by the record alone: a layout that looks like
corral's may be one the user put there.
"""

from __future__ import annotations

import codecs
import copy
import difflib
import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
import time
import tomllib
from collections.abc import Generator, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path

from corral.crew import CrewError, lock, state_home
from corral.sidebar import Part

VERSION = 1  # of the record's format
TURN_WAIT_S = 30.0  # another corral's turn has a few calls to herdr in it


class EditError(Exception):
    """herdr's config, or the record of what corral added to it, can't be
    read, or can't be edited safely."""


@dataclass
class Added:
    """A part of the layout as corral put it in a config. `lead`, `head` and
    `body` follow one another there; the first two may be empty."""

    name: str
    where: list[str]  # the keys that lead to it, as the corral that added it had them
    toml: str  # and what it says, as `corral herdr print` gave it then
    lead: str = ""  # line breaks, to stand apart from what was there
    head: str = ""  # the table's header, when corral added it
    body: str = ""

    @property
    def text(self) -> str:
        return self.lead + self.head + self.body


@dataclass
class Record:
    """What corral added to one config file."""

    path: str
    created: bool = False  # there was no file before
    parts: list[Added] = field(default_factory=list)
    known: list[str] = field(default_factory=list)  # every part that corral's layout had


def _split_bom(data: bytes) -> tuple[bytes, bytes]:
    text = data.removeprefix(codecs.BOM_UTF8)
    return data[: len(data) - len(text)], text


def parse(data: bytes) -> dict:
    """herdr's config as herdr reads it, with or without a byte order mark.
    ValueError when it isn't TOML in UTF-8."""
    return tomllib.loads(_split_bom(data)[1].decode("utf-8"))


def is_blank(data: bytes) -> bool:
    """Whether a config has nothing in it, comments included."""
    return not _split_bom(data)[1].strip()


def _parsed(data: bytes) -> dict:
    try:
        return parse(data)
    except ValueError as e:
        raise EditError(f"not valid TOML in UTF-8: {e}") from e


def _maybe(data: bytes) -> dict | None:
    try:
        return parse(data)
    except ValueError:
        return None


# --- adding ----------------------------------------------------------------------

_END = r"[ \t]*(?:#[^\r\n]*)?(?:\r?\n|\Z)"  # the rest of a header's line


def _key(name: str) -> str:
    return rf"""(?:{name}|"{name}"|'{name}')"""


def _header(where: tuple[str, ...]) -> re.Pattern[bytes]:
    """The line of the table's header, however it is spaced."""
    keys = r"[ \t]*\.[ \t]*".join(_key(k) for k in where)
    return re.compile(rf"^[ \t]*\[[ \t]*{keys}[ \t]*\]{_END}".encode(), re.M)


def _places(data: bytes, part: Part) -> Iterator[tuple[int, Added]]:
    """Where `part` might go, best first, and the text for it there. Only
    guesses: a match may be inside a string, or not be valid TOML."""
    head, _, body = part.toml.partition("\n")
    head += "\n"
    is_table = isinstance(_at(tomllib.loads(part.toml), part.where), dict)
    table = part.where if is_table else part.where[:-1]
    key = part.where[-1]

    if not is_table:
        # `tab_bar_right = []`: its entries, between the brackets.
        entries = body[body.index("[") + 1 : body.rindex("]")]
        dotted = rf"(?:{_key(table[0])}[ \t]*\.[ \t]*)?"
        for m in re.finditer(rf"^[ \t]*{dotted}{_key(key)}[ \t]*=[ \t]*\[".encode(), data, re.M):
            yield m.end(), Added(part.name, [*part.where], part.toml, body=entries)
    for m in _header(table).finditer(data):
        lead = "" if m.group().endswith(b"\n") else "\n"
        yield m.end(), Added(part.name, [*part.where], part.toml, lead, body=body)
    if not is_table:
        # `ui.mouse = false` at the top: a [ui] table can't follow.
        for m in re.finditer(rf"^[ \t]*{_key(table[0])}[ \t]*\.".encode(), data, re.M):
            yield m.start(), Added(part.name, [*part.where], part.toml, body=f"{table[0]}.{body}")
    if not data:
        lead = ""
    elif not data.endswith(b"\n"):
        lead = "\n\n"
    else:
        lead = "" if re.search(rb"\n\r?\n\Z", data) else "\n"
    yield len(data), Added(part.name, [*part.where], part.toml, lead, head, body)


def _at(config: object, where: Iterable[str]) -> object:
    """What `config` has at `where`; None for nothing."""
    for key in where:
        if not isinstance(config, dict):
            return None
        config = config.get(key)
    return config


def _with(config: dict, part: Part) -> dict | None:
    """`config` with `part` set, None when something else is in its way."""
    out = copy.deepcopy(config)
    table = out
    for key in part.where[:-1]:
        table = table.setdefault(key, {})
        if not isinstance(table, dict):
            return None
    table[part.where[-1]] = _at(tomllib.loads(part.toml), part.where)
    return out


def _add_part(data: bytes, part: Part) -> tuple[bytes, Added] | None:
    want = _with(_parsed(data), part)
    if want is None:
        return None
    # A file with \r\n line ends gets them in corral's text too.
    crlf = b"\r\n" in data[: data.find(b"\n") + 1]
    for at, new in _places(data, part):
        if crlf:
            new.lead, new.head, new.body = (
                s.replace("\n", "\r\n") for s in (new.lead, new.head, new.body)
            )
        text = new.text.encode()
        result = data[:at] + text + data[at:]
        if _maybe(result) == want and _take_part(result, new) == data:
            return result, new
    return None


def add(
    data: bytes, layout: list[Part], recorded: Iterable[Added] = ()
) -> tuple[bytes, dict[str, str], list[Added]]:
    """A config's bytes (none for no file) with the parts of `layout` it is
    missing, and those an earlier corral `recorded` there replaced; what became
    of each part: "added", "updated", "current", "customized", "no-place", or
    "outdated", for an earlier corral's text that isn't as recorded and stays;
    and what was added. EditError when it isn't TOML."""
    config = _parsed(data)
    old = {a.name: a for a in recorded}
    states = {p.name: p.state(config, old[p.name].toml if p.name in old else "") for p in layout}
    replaced = {name for name, state in states.items() if state == "outdated" and name in old}
    while True:
        # One that doesn't come out, or whose new text has no place, stays.
        base, out = take_out(data, [a for a in old.values() if a.name in replaced], layout)
        stuck = {name for name in replaced if out[name] != "removed"}
        if not stuck:
            wanted = [p for p in layout if states[p.name] == "missing" or p.name in replaced]
            result, done = _add_parts(base, wanted)
            stuck = replaced - {a.name for a in done}
        if not stuck:
            break
        replaced -= stuck
    if take_out(result, done, layout)[0] != base:
        raise EditError("corral couldn't take its text out again, so it isn't adding any")
    placed = {a.name for a in done}
    for name, state in states.items():
        if name in replaced:
            states[name] = "updated"
        elif state == "missing":
            states[name] = "added" if name in placed else "no-place"
    return result, states, done


def _add_parts(data: bytes, parts: list[Part]) -> tuple[bytes, list[Added]]:
    """`data` with each of `parts` that has a place there, and what was added."""
    done: list[Added] = []
    bom, result = _split_bom(data)
    for part in parts:
        if found := _add_part(result, part):
            result, new = found
            done.append(new)
    return bom + result, done


# --- taking out ------------------------------------------------------------------


def _without(config: dict, where: tuple[str, ...]) -> dict:
    """`config` without what is at `where`, and without empty tables: whether
    a table that only held corral's part is still there says nothing."""

    def tidy(table: dict, path: tuple[str, ...]) -> dict:
        out = {}
        for key, value in table.items():
            rest = path[1:] if path and key == path[0] else ()
            if rest == () and path[:1] == (key,):
                continue
            if isinstance(value, dict):
                value = tidy(value, rest)
                if not value:
                    continue
            out[key] = value
        return out

    return tidy(config, where)


def _take_part(data: bytes, added: Added) -> bytes | None:
    """`data` without `added`, None when it isn't there as corral wrote it."""
    config, where = _parsed(data), tuple(added.where)
    if _at(config, where) != _at(tomllib.loads(added.toml), where):
        return None
    if data.count(added.body.encode()) != 1:
        return None
    want = _without(config, where)
    # Its line breaks or its header stay when something the user added since
    # needs them, such as another key under a [ui] corral put there.
    for text in (added.text, added.head + added.body, added.body):
        before, found, after = data.partition(text.encode())
        if not found or (text.startswith(("\n", "\r")) and _joins(before, after)):
            continue
        settings = _maybe(before + after)
        if settings is None or _at(settings, where) or _without(settings, where) != want:
            continue
        return before + after
    return None


def _joins(before: bytes, after: bytes) -> bool:
    """Whether the last line of one and the first of the other become one."""
    ends = not before or before.endswith((b"\n", b"[")) or not after
    return not ends and not after.startswith((b"\n", b"\r\n"))


def take_out(
    data: bytes, recorded: list[Added], layout: list[Part]
) -> tuple[bytes, dict[str, str]]:
    """A config's bytes without the text on record, and what became of each
    part: "removed"; "edited", which stays whole; "missing"; or
    "not-corrals", for one that is there but not on record. EditError when it
    isn't TOML."""
    config = _parsed(data)
    states = {p.name: "missing" if p.state(config) == "missing" else "not-corrals" for p in layout}
    bom, result = _split_bom(data)
    # Backwards, as a later one may be between two pieces of an earlier one.
    for added in reversed(recorded):
        if not _at(config, added.where):
            states[added.name] = "missing"
            continue
        without = _take_part(result, added)
        states[added.name] = "edited" if without is None else "removed"
        result = result if without is None else without
    return bom + result, states


# --- the record --------------------------------------------------------------------


def record_file(config: Path) -> Path:
    """Where the record for a config is. By its real path: a symlink to it, or
    another way to write its path, is the same file."""
    name = hashlib.sha256(os.path.realpath(config).encode()).hexdigest()[:16]
    return state_home() / "corral" / "herdr-config" / f"{name}.json"


def load(config: Path) -> Record | None:
    """What corral added to `config`, None for nothing. EditError when the
    record can't be read, which must stop a caller: a new one in its place
    would leave text in the config that nothing can take out."""
    path = record_file(config)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] != VERSION:
            raise EditError(
                f"{path}: written by another version of corral (format {data['version']})"
            )
        found = Record(data["path"], data["created"], [Added(**p) for p in data["parts"]])
        found.known = [*data.get("known", [p.name for p in found.parts])]
        for p in found.parts:
            if not _at(tomllib.loads(p.toml), p.where) or not p.body:
                raise ValueError(f"the part '{p.name}' is empty")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as e:
        raise EditError(f"{path}: can't read what corral added to herdr's config: {e}") from e
    return found


def save(config: Path, record: Record | None) -> None:
    """Replace the record for `config`; None, or one without parts, drops it."""
    path = record_file(config)
    tmp = path.with_suffix(".tmp")
    try:
        if record is None or not record.parts:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"version": VERSION, **asdict(record)}, indent=1, ensure_ascii=False)
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        raise EditError(f"{path}: can't write what corral added to herdr's config: {e}") from e


@contextmanager
def turn() -> Generator[None]:
    """One corral at a time connects to herdr or disconnects: the plugin, the
    config and the record change together, and undoing one of them must not
    undo another corral's. Read all three again inside. Not to be held while
    the user is asked. EditError when it doesn't come."""
    try:
        held = lock(
            state_home() / "corral" / "herdr-config.lock", TURN_WAIT_S, "its connection to herdr"
        )
    except CrewError as e:
        raise EditError(str(e)) from e
    with held:
        yield


# --- the file ----------------------------------------------------------------------


@dataclass
class Found:
    """herdr's config as it was when read, which is what an edit was made for."""

    path: Path  # where herdr looks for it
    real: Path  # the file itself, behind any symlink
    data: bytes | None  # None: there is no file
    mode: int = 0
    made: list[Path] = field(default_factory=list)  # the folders `replace` made, innermost first

    def same(self) -> bool:
        """Whether the file is still as found."""
        try:
            now = read(self.path)
        except EditError:
            return False
        return (now.real, now.data, now.mode) == (self.real, self.data, self.mode)


def read(path: Path) -> Found:
    """The config at `path`, there or not. EditError when corral can't edit it."""
    path = path.absolute()
    real = Path(os.path.realpath(path))
    try:
        if not path.exists():
            if path.is_symlink():
                raise EditError(f"{path}: a symlink to nothing")
            return Found(path, real, None)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise EditError(f"{path}: not a regular file")
        return Found(path, real, path.read_bytes(), stat.S_IMODE(info.st_mode))
    except OSError as e:
        raise EditError(f"{path}: can't read herdr's config: {e}") from e


def _write_new(path: Path, data: bytes, mode: int | None) -> None:
    """Write a file that isn't there yet, with `mode` from the start; None for
    what the user's new files get."""
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666 if mode is None else mode), "wb"
    ) as f:
        if mode is not None:
            os.fchmod(f.fileno(), mode)  # the umask took some away
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


@contextmanager
def copy_of(found: Found, data: bytes) -> Generator[Path]:
    """`data` in a file for herdr to check, removed at the end. Beside the
    config, as herdr resolves relative paths from the folder it is in; in a
    folder of its own when that isn't there yet."""
    mode = 0o600 if found.data is None else found.mode | stat.S_IRUSR
    try:
        with tempfile.TemporaryDirectory(prefix="corral-") as private:
            folder = found.path.parent if found.path.parent.is_dir() else Path(private)
            copy = folder / f".{found.path.name}.corral-check-{secrets.token_hex(4)}"
            try:
                _write_new(copy, data, mode)
                yield copy
            finally:
                copy.unlink(missing_ok=True)
    except OSError as e:
        raise EditError(f"{found.path}: can't check a copy of it: {e}") from e


def back_up(found: Found) -> Path | None:
    """Copy the config as found beside the path herdr reads, never over
    another file; None without one."""
    if found.data is None:
        return None
    first = f"{found.path.name}.bak-corral-{time.strftime('%Y%m%d-%H%M%S')}"
    for n in range(1, 100):
        path = found.path.with_name(first if n == 1 else f"{first}-{n}")
        try:
            _write_new(path, found.data, found.mode)
        except FileExistsError:
            continue
        except OSError as e:
            path.unlink(missing_ok=True)
            raise EditError(f"{path}: can't back up herdr's config: {e}") from e
        return path
    raise EditError(f"{found.path.with_name(first)}: too many backups")


def replace(found: Found, data: bytes | None) -> None:
    """Put `data` in the config's place at once, keeping its permissions and
    any symlink to it; None deletes the file. EditError, with the file as it
    is, when it isn't as found any more."""
    real = found.real
    tmp = real.with_name(f".{real.name}.corral-{secrets.token_hex(4)}")
    try:
        try:
            if data is not None:
                found.made = [d for d in real.parents if not d.exists()]
                real.parent.mkdir(parents=True, exist_ok=True)
                _write_new(tmp, data, None if found.data is None else found.mode)
            if not found.same():
                raise EditError(f"{found.path}: changed meanwhile, so corral left it alone")
            if data is None:
                real.unlink()
            else:
                tmp.replace(real)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError as e:
        raise EditError(f"{found.path}: can't write herdr's config: {e}") from e


def put_back(found: Found, written: bytes | None) -> bool:
    """Undo `replace(found, written)`; False when the file has changed since.
    Permissions it was given since stay."""
    try:
        now = read(found.path)
        if now.real != found.real or now.data != written:
            return False
        if now.data is None and found.data is not None:
            _write_new(found.real, found.data, found.mode)
        else:
            replace(now, found.data)
        for folder in found.made:
            folder.rmdir()
    except (EditError, OSError):
        return False
    return True


def diff(found: Found, data: bytes | None) -> str:
    """What an edit changes, as a unified diff."""

    def lines(text: bytes) -> list[str]:
        out = [f"{line}\n" for line in text.decode("utf-8").split("\n")]
        last = out.pop()[:-1]  # after the last line break: "" when the file ends in one
        return [*out, f"{last}\n\\ No newline at end of file\n"] if last else out

    name = str(found.path)
    old = "/dev/null" if found.data is None else name
    new = "/dev/null" if data is None else name
    return "".join(difflib.unified_diff(lines(found.data or b""), lines(data or b""), old, new))
