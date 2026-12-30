"""The turn routes on a real server with the real backend, not the fakes."""

from __future__ import annotations

import json
import os
import time

from orberad.testing.web import ServerProcess, pair

from conftest import REPO

BASE = "/api/x/concierge"


def test_ask_offline_and_save_a_setting_on_a_real_server(isolated):
    env = {
        "ORBERAD_HOME": str(isolated),
        "ORBERAD_CONTRIB": "orberad_concierge:contributor",
        "PYTHONPATH": os.pathsep.join((str(REPO / "src"), str(REPO / "tests"))),
    }
    with ServerProcess(env=env) as server:
        owner = pair(server.url, server.pair_link)
        events = owner.stream("/api/events", timeout=20)
        reply = owner.post(f"{BASE}/ask", {"text": "who needs me?", "via": "click"})
        assert reply.status == 202, reply.body
        seen = b""
        while b"x.concierge.changed" not in seen:  # a second device reloads on this
            seen += events.readline()
        events.connection.close()
        stream = owner.stream(reply.json()["stream"])
        text = stream.read().decode()
        stream.connection.close()
        assert "event: done" in text and "0 agents" in text
        state = None
        for _ in range(100):
            state = owner.get(f"{BASE}/state").json()
            if not state["running"]:
                break
            time.sleep(0.05)
        assert state["thread"]["turns"][0]["state"] == "done"
        saved = owner.post(f"{BASE}/settings", {"via": "click", "claude_model": "small-one"})
        assert saved.status == 200, saved.body
        assert saved.json()["settings"]["claude_model"] == "small-one"
        core = owner.post(
            "/api/settings", {"via": "click", "owner": "concierge", "values": {"models_on": True}}
        )
        assert core.status == 400 and b"config file" in core.body
        assert owner.get(f"{BASE}/state").json()["settings"]["models_on"] is False
        assert json.dumps(state)
