from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor
from agentctl_core.testing.web import InProcessServer

from actl_concierge import app, contributor, routes_plans
from fleetfix import FakeBackend
from planapp import ALICE, HERON, WRITES

BASE = "/api/x/concierge"


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def server(backend):
    with InProcessServer([contributor], backend=backend, settings={}) as made:
        yield made
    app.set_app(None)


@pytest.fixture
def owner(server):
    return server.session()


def propose(refs=(ALICE,), action="send", params=None):
    params = {"text": "status?"} if params is None else params
    args = {"action": action, "title": "t", "selector": {"refs": list(refs)}, "params": params}
    return app.get().plans.propose(args, turn_id="ct-0000000000", thread_id="th-1")


def writes(backend):
    return [c for c in backend.calls if c[0] in WRITES]


def confirm(session, plan, **body):
    body = {"rev": plan["rev"], "digest": plan["digest"], "via": "click", **body}
    return session.post(f"{BASE}/plans/{plan['id']}/confirm", body)


def frames(session, plan_id):
    response = session.stream(f"{BASE}/stream?plan={plan_id}")
    assert response.status == 200
    text = response.read().decode()
    response.connection.close()
    out = []
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        if "event" in fields:
            out.append((fields["event"], json.loads(fields["data"])))
    return out


def test_read_confirm_and_follow(owner, backend):
    plan = propose()
    assert owner.get(f"{BASE}/plans/{plan['id']}").json() == plan
    assert owner.get(f"{BASE}/state").json()["plans_open"] == []  # another thread's
    reply = confirm(owner, plan)
    assert reply.status == 202, reply.body
    assert reply.json() == {"stream": f"{BASE}/stream?plan={plan['id']}"}
    found = frames(owner, plan["id"])
    assert found[-1] == ("plan-result", {"state": "done", "done": 1, "skipped": 0, "failed": 0})
    ((_, args, _),) = writes(backend)
    actor = args[3]
    assert actor.human and actor.agent is None and actor.via == "click" and actor.device
    app.get().plans.rings.clear()  # long ago
    assert frames(owner, plan["id"])[0][1]["plan"]["state"] == "done"


@pytest.mark.parametrize(
    "body",
    [
        {"rev": "1"},
        {"rev": True},
        {"digest": "x"},
        {"digest": None},
        {"risk_ack": "yes"},
        {"force": True},
    ],
)
def test_confirm_validates(owner, backend, body):
    plan = propose()
    reply = confirm(owner, plan, **body)
    assert reply.status == 400 and reply.json()["code"] == "bad_request", reply.body
    assert writes(backend) == []


def test_confirm_refusals(owner, backend):
    plan = propose()
    url = f"{BASE}/plans/{plan['id']}/confirm"
    reply = owner.post(url, {"rev": 1, "digest": plan["digest"]})
    assert reply.status == 403 and reply.json()["code"] == "human_only"
    reply = confirm(owner, plan, digest="0" * 16)
    assert reply.status == 409 and reply.json()["code"] == "stale"
    risky = propose(params={"text": "push it"})
    reply = confirm(owner, risky)
    assert reply.status == 400 and reply.json()["code"] == "confirm_required"
    assert confirm(owner, {**plan, "id": "cp-0000000000"}).status == 404
    assert confirm(owner, {**plan, "id": "nonsense"}).status == 404
    assert writes(backend) == []


def test_an_agent_cannot_confirm(server, backend):
    plan = propose()
    body = {"rev": 1, "digest": plan["digest"], "via": "click"}
    url = f"{BASE}/plans/{plan['id']}/confirm"
    stranger = server.session()
    stranger.cookie = ""  # what a process without the owner's session has
    assert stranger.post(url, body).status == 401
    actor = Actor("web", human=True, agent="box1/x", via="click")
    request = SimpleNamespace(actor=actor, json=body, params={"id": plan["id"]})
    with pytest.raises(Refused) as error:
        routes_plans.confirm(request)
    assert error.value.code == "inside_agent" and writes(backend) == []


def test_viewers_reach_nothing(server, backend):
    plan = propose()
    viewer = server.session(role="viewer")
    for path in (f"plans/{plan['id']}", f"commands?target=agent:{ALICE}"):
        assert viewer.get(f"{BASE}/{path}").status == 403
    for path in ("edit", "replan", "cancel", "confirm"):
        assert viewer.post(f"{BASE}/plans/{plan['id']}/{path}", {"via": "click"}).status == 403
    for path in ("promote", "demote"):
        assert viewer.post(f"{BASE}/{path}", {"via": "click"}).status == 403
    assert writes(backend) == []


def test_edit_replan_cancel(owner):
    plan = propose([ALICE, HERON])
    url = f"{BASE}/plans/{plan['id']}"
    edited = owner.post(f"{url}/edit", {"rev": 1, "include": {HERON: False}, "text": "go"}).json()
    assert edited["rev"] == 2 and edited["params"]["text"] == "go"
    stale = owner.post(f"{url}/edit", {"rev": 1, "text": "x"})
    assert stale.status == 409 and stale.json()["code"] == "stale"
    old = confirm(owner, plan)
    assert old.status == 409 and old.json()["code"] == "stale"
    for body in ({"rev": 2, "include": [HERON]}, {"rev": 2, "text": 5}, {"rev": 2, "rows": []},
                 {"rev": 2, "params": "x"}, {}):  # fmt: skip
        assert owner.post(f"{url}/edit", body).status == 400, body
    again = owner.post(f"{url}/replan", {"rev": 2}).json()
    assert again["rev"] == 3 and len(again["rows"]) == 2
    assert owner.post(f"{url}/cancel", {}).json()["state"] == "cancelled"
    assert owner.post(f"{url}/cancel", {}).status == 409


def test_commands(owner):
    out = owner.get(f"{BASE}/commands?target=agent:{ALICE}&from=other").json()
    assert out["commands"][0]["cmd"] == "actl attach a1b2c"
    assert owner.get(f"{BASE}/commands?target=agent:nobody").status == 404
    assert owner.get(f"{BASE}/commands?target=x").status == 400
    assert owner.get(f"{BASE}/commands").status == 400


def test_promote_and_demote(owner, backend):
    assert owner.post(f"{BASE}/promote", {}).status == 403
    assert owner.post(f"{BASE}/promote", {"via": "click", "kind": 3}).status == 400
    reply = owner.post(f"{BASE}/promote", {"via": "click"})
    assert reply.status == 200, reply.body
    ref = reply.json()["thread"]["promoted"]["ref"]
    busy = owner.post(f"{BASE}/ask", {"text": "q", "via": "click"})
    assert busy.status == 409 and busy.json()["code"] == "busy"
    assert owner.post(f"{BASE}/demote", {}).status == 403
    back = owner.post(f"{BASE}/demote", {"via": "key"}).json()
    assert back["thread"]["promoted"] is None and back["thread"]["turns"][-1]["engine"] == "agent"
    assert backend.agent(ref).card.state != "dead"
    assert owner.post(f"{BASE}/demote", {"via": "click"}).status == 409
