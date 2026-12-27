"""The real Herdr wrapper against a stub `herdr` executable on PATH.

The stub replays canned responses in order -- each {"exit", "stdout",
"stderr"} -- and logs its argv, so these tests cover the subprocess and
parsing path that FakeHerdr skips."""

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from corral import ops
from corral.herdr import Herdr, HerdrError
from tests.fake_herdr import FakeHerdr

STUB = f"""#!{sys.executable}
import json, os, sys
plan = os.environ["STUB_HERDR_PLAN"]
with open(plan) as f:
    queue = json.load(f)
with open(plan + ".log", "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
r = queue.pop(0) if queue else {{"exit": 0, "stdout": '{{"result": {{}}}}'}}
with open(plan, "w") as f:
    json.dump(queue, f)
sys.stdout.write(r.get("stdout", ""))
sys.stderr.write(r.get("stderr", ""))
sys.exit(r.get("exit", 0))
"""


SERVER_STUB = f"""#!{sys.executable}
import json, os, sys, time
d = os.environ["STUB_SERVER_DIR"]
marker, info = os.path.join(d, "running"), os.path.join(d, "info.json")
with open(os.path.join(d, "log"), "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:2] == ["status"]:
    running = os.path.exists(marker)
    status = "running" if running else "not_running"
    print(json.dumps({{"server": {{"status": status, "running": running}}}}))
    sys.exit(0)
if sys.argv[1:2] == ["server"]:
    null = os.stat(os.devnull)
    fds = [(os.fstat(fd).st_dev, os.fstat(fd).st_ino) == (null.st_dev, null.st_ino)
           for fd in (0, 1, 2)]
    with open(info, "w") as f:
        json.dump({{"sid": os.getsid(0), "devnull": fds}}, f)
    if os.environ.get("STUB_SERVER_NEVER") != "1":
        time.sleep(float(os.environ.get("STUB_SERVER_DELAY", "0")))
        open(marker, "w").close()
"""


def err(code: str, message: str = "boom") -> str:
    return json.dumps({"error": {"code": code, "message": message}, "id": "cli:x"}) + "\n"


def ok(result: dict) -> str:
    return json.dumps({"result": result}) + "\n"


@pytest.fixture
def stub(tmp_path: Path, monkeypatch):
    """stub(*responses) queues responses; stub.calls() is the argv log."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "herdr"
    exe.write_text(STUB)
    exe.chmod(0o755)
    plan = tmp_path / "plan.json"
    plan.write_text("[]")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_HERDR_PLAN", str(plan))

    class Stub:
        def __call__(self, *responses: dict) -> None:
            plan.write_text(json.dumps(list(responses)))

        def calls(self) -> list[list[str]]:
            log = Path(f"{plan}.log")
            return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    return Stub()


def test_error_code_is_read_from_stderr(stub):
    stub({"exit": 1, "stderr": err("agent_pane_busy", "pane w1:p2 is not an available shell")})
    with pytest.raises(HerdrError) as e:
        Herdr().call("agent", "start", "x")
    assert e.value.code == "agent_pane_busy"
    assert e.value.message == "pane w1:p2 is not an available shell"


def test_error_code_on_stdout_still_parsed(stub):
    stub({"exit": 1, "stdout": err("tab_not_found")})
    with pytest.raises(HerdrError) as e:
        Herdr().call("tab", "rename", "t9", "x")
    assert e.value.code == "tab_not_found"


def test_error_in_body_with_exit_zero_raises(stub):
    stub({"exit": 0, "stderr": err("pane_not_found")})
    with pytest.raises(HerdrError) as e:
        Herdr().call("pane", "close", "p9")
    assert e.value.code == "pane_not_found"


def test_non_json_failure_keeps_the_text(stub):
    stub({"exit": 2, "stderr": "error: unrecognized subcommand\n"})
    with pytest.raises(HerdrError) as e:
        Herdr().call("bogus")
    assert e.value.code == ""
    assert e.value.message == "error: unrecognized subcommand"


def test_success_returns_result(stub):
    stub({"stdout": ok({"workspaces": [{"workspace_id": "w1", "label": "api", "tab_count": 2}]})})
    [w] = Herdr().workspaces()
    assert (w.id, w.label, w.tab_count) == ("w1", "api", 2)
    assert stub.calls() == [["workspace", "list"]]


def test_a_workspace_says_which_repository_it_is_grouped_under(stub):
    tree = {"repo_key": "/api/.git", "is_linked_worktree": True}
    main = {**tree, "is_linked_worktree": False}
    listed = [
        {"workspace_id": "w1", "worktree": main},
        {"workspace_id": "w2", "worktree": tree},
        {"workspace_id": "w3"},
    ]
    stub({"stdout": ok({"workspaces": listed})})
    assert [(w.repo, w.linked) for w in Herdr().workspaces()] == [
        ("/api/.git", False),
        ("/api/.git", True),
        ("", False),
    ]


def test_own_tab_asks_herdr_for_the_calling_pane(stub):
    stub({"stdout": ok({"pane": {"pane_id": "w1:p2", "tab_id": "w1:t3"}})})
    assert Herdr().own_tab() == "w1:t3"
    assert stub.calls() == [["pane", "current", "--current"]]


def test_panes_and_agents_carry_what_the_crew_records_follow(stub):
    pane = {"pane_id": "w1:p2", "tab_id": "w1:t2", "workspace_id": "w1", "terminal_id": "term_a"}
    session = {"source": "herdr:claude", "agent": "claude", "kind": "id", "value": "abc"}
    done = {**pane, "agent": "claude", "agent_status": "done", "completion_seq": 41}
    working = {**pane, "agent": "claude", "agent_status": "working", "completion_seq": None}
    stub(
        {"stdout": ok({"panes": [{**pane, "agent_session": session}, pane]})},
        {"stdout": ok({"agents": [done, working]})},
        {"stdout": ok({"pane": pane})},
    )
    h = Herdr()
    assert [(p.terminal_id, p.session) for p in h.panes()] == [
        ("term_a", "claude:abc"),
        ("term_a", ""),
    ]
    assert [a.completion_seq for a in h.agents()] == [41, None]
    assert h.own_pane().id == "w1:p2"
    assert stub.calls()[-1] == ["pane", "current", "--current"]


def test_the_socket_tells_herdr_sessions_apart(stub, monkeypatch):
    stub({"stdout": json.dumps({"server": {"running": True, "socket": "/run/a.sock"}})})
    h = Herdr()
    assert h.available()
    assert h.socket() == "/run/a.sock"
    assert len(stub.calls()) == 1  # not asked twice
    stub({"stdout": json.dumps({"server": {"running": True}})})  # a herdr that doesn't say
    monkeypatch.setenv("HERDR_SOCKET_PATH", "/run/b.sock")
    assert Herdr().socket() == "/run/b.sock"
    stub({"exit": 1})
    with pytest.raises(HerdrError):
        Herdr().socket()


def test_agent_get_not_found_is_none(stub):
    stub({"exit": 1, "stderr": err("agent_not_found", "agent target nope not found")})
    assert Herdr().agent_get("nope") is None


def test_agent_get_other_errors_raise(stub):
    stub({"exit": 1, "stderr": err("server_unreachable")})
    with pytest.raises(HerdrError):
        Herdr().agent_get("x")


def test_start_agent_retries_busy_pane(stub):
    busy = {"exit": 1, "stderr": err("agent_pane_busy", "pane w1:p2 is not an available shell")}
    stub(busy, busy, {"stdout": ok({})})
    name = ops.start_agent(Herdr(), "claude-opus-high", "claude", "w1:p2", 1000, ["--x"], 5000)
    assert name == "claude-opus-high"
    starts = stub.calls()
    assert len(starts) == 3
    assert starts[0][:3] == ["agent", "start", "claude-opus-high"]
    assert starts[0][-2:] == ["--", "--x"]


def test_start_agent_name_taken_falls_back(stub):
    stub({"exit": 1, "stderr": err("agent_name_taken")}, {"stdout": ok({})})
    name = ops.start_agent(Herdr(), "claude-opus-high", "claude", "w1:p2", 1000, [], 5000)
    assert name == "claude-w1-p2"
    assert [c[2] for c in stub.calls()] == ["claude-opus-high", "claude-w1-p2"]


def test_start_agent_gives_up_on_other_errors(stub):
    stub({"exit": 1, "stderr": err("agent_start_failed")})
    with pytest.raises(HerdrError) as e:
        ops.start_agent(Herdr(), "a", "claude", "w1:p2", 1000, [], 5000)
    assert e.value.code == "agent_start_failed"
    assert len(stub.calls()) == 1


def test_agent_prompt_passes_the_text_as_one_argument(stub):
    stub({"stdout": ok({})})
    Herdr().agent_prompt("w1:p2", "--fix the tests, then 'push'")
    assert stub.calls() == [["agent", "prompt", "w1:p2", "--fix the tests, then 'push'"]]


def test_agent_prompt_blocked_raises_its_code(stub):
    stub({"exit": 1, "stderr": err("agent_blocked", "agent w1:p2 is blocked")})
    with pytest.raises(HerdrError) as e:
        Herdr().agent_prompt("w1:p2", "go")
    assert e.value.code == "agent_blocked"


def test_a_workspace_is_renamed_by_id(stub):
    stub({"stdout": ok({})})
    Herdr().rename_workspace("w1", "🟪 My Base")
    assert stub.calls() == [["workspace", "rename", "w1", "🟪 My Base"]]


def test_fake_errors_match_real_ones(stub, herdr):
    """FakeHerdr raises what the real wrapper raises for the same herdr output."""
    from tests.fake_herdr import fail

    stub({"exit": 1, "stderr": err("tab_not_found", "tab t9 not found")})
    with pytest.raises(HerdrError) as real:
        Herdr().rename_tab("t9", "x")
    with pytest.raises(HerdrError) as fake:
        herdr.rename_tab("t9", "x")
    assert (fake.value.code, fake.value.message) == (real.value.code, real.value.message)
    assert str(fail("tab_not_found", "tab t9 not found")) == str(real.value)


def test_agent_kinds_are_read_from_help(stub):
    help_text = (
        "Options:\n      --kind <KIND>\n          Supported agent kind\n\n"
        "          [possible values: pi, claude, codex, gemini]\n\n      --pane <ID>\n"
    )
    stub({"stdout": help_text})
    assert Herdr().agent_kinds() == ["pi", "claude", "codex", "gemini"]
    stub({"stdout": "no kinds here"})
    assert "claude" in Herdr().agent_kinds()  # the built-in fallback
    assert "claude" in Herdr("/no/such/herdr").agent_kinds()


@pytest.fixture
def server_stub(tmp_path: Path, monkeypatch):
    """A `herdr` whose `status`, like real herdr's, always exits 0 and reports
    `server.running` true once a marker file exists, and whose `server`
    records how it was started, then creates the marker after
    $STUB_SERVER_DELAY seconds (never, with STUB_SERVER_NEVER=1). Separate
    from `stub`: a detached server would race the next `status` poll for
    `stub`'s shared response queue."""
    bin_dir = tmp_path / "server-bin"
    bin_dir.mkdir()
    exe = bin_dir / "herdr"
    exe.write_text(SERVER_STUB)
    exe.chmod(0o755)
    state = tmp_path / "server-state"
    state.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_SERVER_DIR", str(state))

    class ServerStub:
        marker = state / "running"
        info = state / "info.json"
        log = state / "log"

        def calls(self) -> list[list[str]]:
            if not self.log.exists():
                return []
            return [json.loads(x) for x in self.log.read_text().splitlines()]

    return ServerStub()


def status(running, exit: int = 0) -> dict:
    state = "running" if running else "not_running"
    return {"exit": exit, "stdout": json.dumps({"server": {"status": state, "running": running}})}


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (status(False), False),  # herdr status exits 0 with no server (#62)
        (status(True), True),
        (status(True, exit=1), False),
        ({"stdout": "status: running\n"}, False),
        ({"stdout": "{}"}, False),
        ({"stdout": json.dumps({"server": "running"})}, False),
        ({"stdout": json.dumps({"server": {"status": "running"}})}, False),
        ({"stdout": json.dumps({"server": {"running": "true"}})}, False),
        ({"stdout": json.dumps(["server"])}, False),
    ],
)
def test_available_reads_server_running(stub, response, expected):
    stub(response)
    assert Herdr().available() is expected
    assert stub.calls() == [["status", "--json"]]


REFUSED = {"exit": 1, "stderr": 'Error: Os { code: 1, message: "Operation not permitted" }\n'}


def test_unreachable_tells_a_refused_socket_from_a_server_that_is_down(stub, monkeypatch):
    """A sandboxed agent is refused the socket, and nothing says that herdr is
    down (#222)."""

    def why(response: dict, connect: type[OSError]) -> str:
        class Socket(socket.socket):
            def connect(self, address):
                raise connect

        monkeypatch.setattr("corral.herdr.socket.socket", Socket)
        stub(response)
        h = Herdr()
        assert not h.available()
        e = h.unreachable()
        assert e.code == "herdr_unavailable"
        return e.message

    monkeypatch.setenv("HERDR_SOCKET_PATH", "/run/h.sock")
    refused = why(REFUSED, PermissionError)
    assert "/run/h.sock" in refused
    assert "sandbox" in refused
    assert "start herdr" not in refused
    for gone in (FileNotFoundError, ConnectionRefusedError):
        down = why(status(False), gone)
        assert "start herdr" in down
        assert "sandbox" not in down
    # No socket to try: herdr's own words, and neither cause ruled out.
    monkeypatch.delenv("HERDR_SOCKET_PATH")
    unsure = why(REFUSED, PermissionError)
    assert "Operation not permitted" in unsure
    assert "sandbox" in unsure


def test_unreachable_without_herdr(monkeypatch):
    h = Herdr("/no/such/herdr")
    assert not h.available()
    assert h.unreachable().message == "/no/such/herdr is not on PATH"


def test_available_false_on_timeout(stub, monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 10)

    monkeypatch.setattr("corral.herdr.subprocess.run", timeout)
    assert Herdr().available() is False


def test_start_server_when_already_running_starts_nothing(server_stub):
    server_stub.marker.touch()
    assert Herdr().start_server() is True
    assert server_stub.calls() == [["status", "--json"]]


def test_start_server_starts_a_detached_server_and_polls(server_stub, monkeypatch):
    monkeypatch.setenv("STUB_SERVER_DELAY", "0.3")
    # pytest's stdin is often /dev/null already, which would pass the stdin
    # check below whether or not start_server detaches it: use a pipe (#59).
    r, w = os.pipe()
    saved = os.dup(0)
    os.dup2(r, 0)
    try:
        assert Herdr().start_server() is True
    finally:
        os.dup2(saved, 0)
        for fd in (r, w, saved):
            os.close(fd)
    calls = server_stub.calls()
    assert calls[0] == ["status", "--json"]
    assert calls.count(["server"]) == 1
    assert calls.count(["status", "--json"]) > 1  # it polled until the server answered
    info = json.loads(server_stub.info.read_text())
    assert info["sid"] != os.getsid(0)  # its own session
    assert info["devnull"] == [True, True, True]  # no shared stdin, stdout or stderr


def test_start_server_gives_up_after_timeout(server_stub, monkeypatch):
    monkeypatch.setenv("STUB_SERVER_NEVER", "1")
    t = time.monotonic()
    assert Herdr().start_server(timeout=0.5) is False
    assert time.monotonic() - t < 2
    assert server_stub.calls().count(["server"]) == 1


def test_start_server_without_herdr_on_path():
    t = time.monotonic()
    assert Herdr("/no/such/herdr").start_server() is False
    assert time.monotonic() - t < 1


@pytest.mark.parametrize("stuck", [False, True])
def test_close_last_closes_in_order_from_another_session(tmp_path, stuck):
    script, state = tmp_path / "herdr", tmp_path / "w1"
    state.touch()
    listed = ok({"workspaces": [{"workspace_id": "w1", "label": "me"}]})
    script.write_text(
        f"""#!/bin/sh
cd "{tmp_path}" || exit 9
if [ "$2" = list ]; then
  if [ -e w1 ]; then echo '{listed}'; else echo '{ok({"workspaces": []})}'; fi
  exit
fi
echo "$2 $3" >>log
"{sys.executable}" -c 'import os; print(os.getsid(0))' >>sessions
[ "$3" != w1 ] || {"exit 1" if stuck else "[ ! -e w2 ] && rm w1"}
"""
    )
    script.chmod(0o755)
    assert Herdr(str(script)).close_last(["w1", "w2"], 0.5 if stuck else 30) is not stuck
    log = tmp_path / "log"
    deadline = time.monotonic() + 30
    while not log.exists() or log.read_text().count("\n") < 2:  # it goes on by itself
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert log.read_text().splitlines() == ["close w1", "close w2"]
    assert str(os.getsid(0)) not in (tmp_path / "sessions").read_text().split()


def test_fake_start_server(herdr):
    herdr.unavailable = True
    assert herdr.start_server() is True
    assert herdr.available()
    assert herdr.calls == [("start_server",)]

    running = FakeHerdr()
    assert running.start_server() is True
    assert running.calls == []

    broken = FakeHerdr()
    broken.unavailable = broken.server_fails = True
    assert broken.start_server() is False
    assert not broken.available()


# --- the sidebar (DEC-41, DEC-42) ---------------------------------------------------


def test_plugins_are_read_with_their_state(stub):
    found = [{"plugin_id": "a.b", "enabled": True}, {"plugin_id": "c", "enabled": False}, {}]
    stub({"stdout": ok({"plugins": found})}, {"exit": 2, "stderr": "unknown command"})
    assert Herdr().plugins() == {"a.b": True, "c": False}
    with pytest.raises(HerdrError):
        Herdr().plugins()
    assert stub.calls()[0] == ["plugin", "list", "--json"]


def test_what_a_pane_displays_is_read_and_reported(stub):
    pane = {"pane_id": "w1:p1", "display_agent": "└ Opus•high", "tokens": {"corral_refs": "#1"}}
    stub({"stdout": ok({"panes": [pane, {"pane_id": "w1:p2"}]})})
    [one, two] = Herdr().panes()
    assert (one.display, one.tokens) == ("└ Opus•high", {"corral_refs": "#1"})
    assert (two.display, two.tokens) == ("", {})
    Herdr().report_pane("w1:p1", "corral", "-x", {"a": "b=c", "d": None})
    Herdr().report_pane("w1:p1", "corral", "", {})
    Herdr().report_pane("w1:p1", "corral", None, {"a": "1"})
    start = ["pane", "report-metadata", "w1:p1", "--source", "corral"]
    assert stub.calls()[1:] == [
        [*start, "--display-agent", "-x", "--token", "a=b=c", "--clear-token", "d"],
        [*start, "--clear-display-agent"],
        [*start, "--token", "a=1"],
    ]


def test_what_a_workspace_displays_is_read_and_reported(stub):
    shows = {"workspace_id": "w1", "tokens": {"corral_lead": "💎"}}
    stub({"stdout": ok({"workspaces": [shows, {"workspace_id": "w2"}]})})
    assert [w.tokens for w in Herdr().workspaces()] == [{"corral_lead": "💎"}, {}]
    Herdr().report_workspace("w1", "corral", {"a": "b=c", "d": None})
    start = ["workspace", "report-metadata", "w1", "--source", "corral"]
    assert stub.calls()[1:] == [[*start, "--token", "a=b=c", "--clear-token", "d"]]


def test_a_toast_that_isnt_shown_is_no_error(stub):
    stub({"stdout": ok({"shown": False, "reason": "rate_limited"})}, {"stdout": ok({})})
    Herdr().notify("Needs you: Opus•high", "--force it?")
    Herdr().notify("Crew finished: shop", "")
    assert stub.calls() == [
        ["notification", "show", "Needs you: Opus•high", "--body", "--force it?"],
        ["notification", "show", "Crew finished: shop"],
    ]


@pytest.fixture
def server(stub, monkeypatch):
    """server(*answers) listens where `herdr status` says and gives each request
    the next answer; returns the list of requests."""
    folder = Path(tempfile.mkdtemp(prefix="corral", dir="/tmp"))  # a socket path is short
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(folder / "s"))
    listener.listen()
    asked: list[dict] = []

    def serve(*answers: str) -> list[dict]:
        def run() -> None:
            for answer in answers:
                conn, _ = listener.accept()
                with conn, conn.makefile("rw", encoding="utf-8") as f:
                    asked.append(json.loads(f.readline()))
                    f.write(answer)

        stub({"stdout": json.dumps({"server": {"running": True, "socket": str(folder / "s")}})})
        threading.Thread(target=run, daemon=True).start()
        return asked

    yield serve
    listener.close()
    shutil.rmtree(folder)


def test_the_agent_view_goes_through_the_socket(server):
    active = {"type": "agent_view", "active": True, "source": "plugin:x", "label": "crews"}
    asked = server(
        ok({"type": "agent_view", "active": False}),
        ok(active),
        ok(active),
        err("plugin_not_found"),
        "",
    )
    h = Herdr()
    assert h.agent_view() == ("", "")
    assert h.agent_view() == ("plugin:x", "crews")
    sort = [{"field": {"token": "t"}, "order": "asc"}]
    h.set_agent_view("plugin:x", "crews", sort)
    with pytest.raises(HerdrError) as e:
        h.clear_agent_view("plugin:x")
    assert e.value.code == "plugin_not_found"
    with pytest.raises(HerdrError):  # closed without an answer
        h.agent_view()
    assert [a["method"].removeprefix("agent.view.") for a in asked[:4]] == [
        "clear",
        "clear",
        "set",
        "clear",
    ]
    assert asked[2]["params"] == {"source": "plugin:x", "label": "crews", "sort": sort}


def test_a_socket_nobody_answers_on_is_a_herdr_error(stub, tmp_path):
    where = {"running": True, "socket": str(tmp_path / "none")}
    stub({"stdout": json.dumps({"server": where})})
    with pytest.raises(HerdrError) as e:
        Herdr().agent_view()
    assert e.value.code == "herdr_unavailable"


def test_agent_read_returns_the_text_as_it_is(stub):
    text = 'It printed {"error": {"code": "x"}}\n\nDONE: ok\n'
    stub({"stdout": text}, {"stdout": '{"error": {"code": "x"}}'})
    assert Herdr().agent_read("w1:p1") == text
    assert Herdr().agent_read("w1:p1") == '{"error": {"code": "x"}}'
    argv = ["agent", "read", "w1:p1", "--source", "recent-unwrapped", "--lines", "200"]
    assert stub.calls() == [argv, argv]


def test_agent_read_of_a_working_agent_raises(stub):
    stub({"exit": 1, "stderr": err("agent_not_idle", "cannot read 200 lines")})
    with pytest.raises(HerdrError) as e:
        Herdr().agent_read("w1:p1")
    assert e.value.code == "agent_not_idle"
