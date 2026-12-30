from __future__ import annotations

import json
import sys
import time

import pytest
from orberad.testing.web import HttpSession, InProcessServer

from engineapp import FAKE
from fleetfix import FakeBackend
from orberad_concierge import app, contributor, stream

BASE = "/api/x/concierge"


def config(tmp_path, **plugin):
    script = tmp_path / "script.json"
    script.write_text(json.dumps([{"text": "half"}, {"sleep": 30}]))
    plugin = {
        "claude_command": [sys.executable, FAKE],
        "env": {"CC_FAKE_SCRIPT": str(script)},
        **plugin,
    }
    return {"plugins": {"concierge": plugin}}


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def server(tmp_path, backend):
    with InProcessServer([contributor], backend=backend, settings=config(tmp_path)) as made:
        yield made
    app.set_app(None)


@pytest.fixture
def owner(server):
    return server.session()


def ask(session, text="who needs me right now?", **body):
    return session.post(f"{BASE}/ask", {"text": text, "via": "click", **body})


def frames(session, query, headers=None):
    """[(seq, type, data)] of one stream, read to its end."""
    response = session.stream(f"{BASE}/stream?{query}")
    assert response.status == 200
    text = response.read().decode()
    response.connection.close()
    out = []
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        if "event" in fields:
            out.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return out


def finished(owner, turn_id):
    for _ in range(200):
        turns = owner.get(f"{BASE}/state").json()["thread"]["turns"]
        turn = next(t for t in turns if t["id"] == turn_id)
        if turn["state"] != "running":
            return turn
        time.sleep(0.05)
    raise AssertionError("the turn did not finish")


def test_state_of_a_fresh_thread(owner):
    out = owner.get(f"{BASE}/state").json()
    assert set(out) == {
        "thread",
        "running",
        "avail",
        "settings",
        "today",
        "plans_open",
        "command_hosts",
    }
    assert isinstance(out["command_hosts"], list)
    assert out["thread"]["turns"] == [] and out["running"] is None and out["plans_open"] == []
    assert out["avail"] == {"engine": "offline", "model": "", "reason": "model use is off"}
    assert out["settings"]["models_on"] is False
    assert out["today"]["turns"] == 0 and out["today"]["caps"]["turns"] == 200


def test_ask_stream_and_replay(owner):
    reply = ask(owner, ctx={"route": "agents"})
    assert reply.status == 202
    turn_id = reply.json()["turn"]
    assert reply.json()["stream"] == f"{BASE}/stream?turn={turn_id}"
    found = frames(owner, f"turn={turn_id}")
    types = [type for _, type, _ in found]
    assert types[0] == "turn" and types[-1] == "done" and "segment" in types
    assert [seq for seq, _, _ in found] == list(range(1, len(found) + 1))
    assert frames(owner, f"turn={turn_id}&after=2") == found[2:]
    assert finished(owner, turn_id)["engine"] == "offline"


def test_an_old_turn_is_a_snapshot(owner):
    turn_id = ask(owner).json()["turn"]
    finished(owner, turn_id)
    app.get().book._rings.clear()
    found = frames(owner, f"turn={turn_id}")
    assert [type for _, type, _ in found] == ["snapshot", "done"]
    assert found[0][2]["turn"]["id"] == turn_id


@pytest.mark.parametrize(
    "body",
    [
        {"text": "q", "ctx": {"x": 1}},
        {"text": "q", "refs": [{"kind": "doc", "id": "1"}]},
        {"text": "q", "refs": [{"kind": "group", "id": "g"}] * 11},
        {"text": "q", "model": "big"},
        {"text": ""},
    ],
)
def test_ask_validates(owner, body):
    reply = owner.post(f"{BASE}/ask", {"via": "click", **body})
    assert reply.status == 400 and reply.json()["code"] == "bad_request"


def test_only_a_person_asks(owner):
    reply = owner.post(f"{BASE}/ask", {"text": "q"})
    assert reply.status == 403 and reply.json()["code"] == "human_only"


def test_viewers_and_strangers_get_nothing(server):
    viewer = server.session(role="viewer")
    for path in ("state", "archive", "stream?turn=ct-0000000000"):
        assert viewer.get(f"{BASE}/{path}").status == 403
        assert server.session().raw("GET", f"{BASE}/{path}").status == 401
    for path in ("ask", "topic", "settings", "turns/ct-0000000000/stop", "archive/all/delete"):
        assert viewer.post(f"{BASE}/{path}", {"via": "click"}).status == 403


def test_what_a_caller_says_about_itself_opens_nothing(server, owner):
    """The routes behind `openPlans()`, `stop()` and `promoted()` of the page's service."""
    name = owner.cookie.partition("=")[0]
    claims = (
        {"x-orberad-via": "click", "x-orberad-agent": "box1/claude-1", "x-orberad-role": "owner"},
        {"authorization": "Bearer " + "0" * 64, "x-orberad-via": "click"},
        {"cookie": f"{name}={'0' * 64}", "x-orberad-via": "click"},
    )
    unknown = HttpSession(server.url)
    calls = (("GET", "state"), ("GET", "plans/cp-0000000000"), ("POST", "turns/ct-0000000000/stop"))
    for claim in claims:
        for method, path in calls:
            sent = {**claim, "origin": unknown.origin, "content-type": "application/json"}
            reply = unknown.raw(method, f"{BASE}/{path}", b"{}", sent)
            assert reply.status in (401, 403), (method, path, claim)


def test_one_question_at_a_time_and_stop(tmp_path, backend):
    with InProcessServer(
        [contributor], backend=backend, settings=config(tmp_path, models_on=True)
    ) as server:
        owner = server.session()
        turn_id = ask(owner).json()["turn"]
        busy = ask(owner, "another")
        assert busy.status == 409 and busy.json()["code"] == "busy"
        assert owner.get(f"{BASE}/state").json()["running"] == turn_id
        assert owner.post(f"{BASE}/turns/{turn_id}/stop", {}).status == 200
        assert finished(owner, turn_id)["state"] == "stopped"
        again = owner.post(f"{BASE}/turns/{turn_id}/retry", {"via": "key"})
        assert again.status == 202
        owner.post(f"{BASE}/turns/{again.json()['turn']}/stop", {})
        finished(owner, again.json()["turn"])
    app.set_app(None)


def test_unknown_ids_are_not_found(owner):
    assert owner.post(f"{BASE}/turns/ct-0000000000/stop", {}).status == 404
    assert owner.post(f"{BASE}/turns/nonsense/stop", {}).status == 404
    assert owner.get(f"{BASE}/stream?turn=nonsense").status == 404
    assert owner.get(f"{BASE}/stream?plan=cp-0000000000").status == 404
    assert owner.get(f"{BASE}/stream").status == 400
    assert owner.get(f"{BASE}/state?before=x").status == 400


def test_a_fifth_stream_is_refused(tmp_path, backend):
    with InProcessServer(
        [contributor], backend=backend, settings=config(tmp_path, models_on=True)
    ) as server:
        owner = server.session()
        stream._open.clear()
        turn_id = ask(owner).json()["turn"]  # runs until it is stopped
        url = f"{BASE}/stream?turn={turn_id}"
        open_ones = [owner.stream(url) for _ in range(stream.STREAMS_PER_DEVICE)]
        assert [r.status for r in open_ones] == [200] * stream.STREAMS_PER_DEVICE
        for response in open_ones:
            response.readline()  # the body runs, so its place is taken
        reply = owner.get(url)
        assert reply.status == 429 and reply.json()["code"] == "rate_limited"
        owner.post(f"{BASE}/turns/{turn_id}/stop", {})
        for response in open_ones:
            assert b"event: done" in response.read()  # each ends by itself
            response.connection.close()
        finished(owner, turn_id)
        for _ in range(100):
            if not stream._open:
                break
            time.sleep(0.05)
        assert stream._open == {}  # a finished stream gives its place back
    app.set_app(None)


def test_new_topic_and_the_archive(owner):
    finished(owner, ask(owner).json()["turn"])
    old = owner.get(f"{BASE}/state").json()["thread"]["id"]
    assert owner.post(f"{BASE}/topic", {}).status == 403
    out = owner.post(f"{BASE}/topic", {"via": "click"}).json()
    assert out["thread"]["id"] != old and out["thread"]["turns"] == []
    assert [a["id"] for a in owner.get(f"{BASE}/archive").json()["archives"]] == [old]
    assert len(owner.get(f"{BASE}/archive/{old}").json()["turns"]) == 1
    assert owner.get(f"{BASE}/archive/th-000000-000000").status == 404
    assert owner.post(f"{BASE}/archive/{old}/delete", {}).status == 403
    assert owner.post(f"{BASE}/archive/all/delete", {"via": "click"}).json() == {"deleted": 1}
    assert owner.get(f"{BASE}/archive").json() == {"archives": []}


def test_settings_save_only_what_is_listed(owner, backend):
    reply = owner.post(f"{BASE}/settings", {"via": "click", "claude_model": "small-one"})
    assert reply.status == 200 and reply.json()["settings"]["claude_model"] == "small-one"
    assert backend.calls[-1][0] in ("settings_save", "settings")
    for body in (
        {"models_on": True},
        {"opencode_model": "a/b"},
        {"claude_command": ["sh"]},
        {"opencode_command": ["sh"]},
        {"env": {"A": "b"}},
        {"turns_per_day": 9999},
        {"claude_model": "x; rm"},
        {"engine_order": ["nothing"]},
        {"timezone": "No/Where"},
        {"promote_kind": "codex"},
    ):
        reply = owner.post(f"{BASE}/settings", {"via": "click", **body})
        assert reply.status == 400, body
    assert owner.post(f"{BASE}/settings", {"claude_model": "x"}).status == 403
    saved = [c for c in backend.calls if c[0] == "settings_save"]
    assert len(saved) == 1


def test_a_denied_model_cannot_be_chosen(tmp_path, backend, isolated):
    (isolated / "config").mkdir(parents=True, exist_ok=True)
    (isolated / "config" / "config.toml").write_text('[models]\ndeny = ["*big*"]\n')
    with InProcessServer([contributor], backend=backend, settings=config(tmp_path)) as server:
        reply = server.session().post(
            f"{BASE}/settings", {"via": "click", "claude_model": "very-big"}
        )
        assert reply.status == 400 and reply.json()["code"] == "denied_model"
    app.set_app(None)


@pytest.mark.parametrize("value", [False, 1, "true", None])
def test_spoken_is_true_or_left_out(owner, value):
    made = owner.post(f"{BASE}/ask", {"text": "what is new?", "via": "click", "spoken": value})
    assert made.status == 400


def test_a_spoken_question_is_kept_as_one(owner):
    made = owner.post(f"{BASE}/ask", {"text": "what is new?", "via": "click", "spoken": True})
    assert made.status == 202, made.body
    assert owner.get(f"{BASE}/state").json()["thread"]["turns"][-1]["spoken"] is True
