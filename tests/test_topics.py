"""Topic retrieval: documents, ranking, verdict and ``find`` over the fixture fleet."""

from __future__ import annotations

import datetime

import pytest
from agentctl_core.kernel.errors import NotFound

from actl_concierge import topics
from fleetfix import NOW
from helpers import ALICE, HERON, SUB, app_over, card

AWARE = datetime.datetime.fromtimestamp(NOW, datetime.UTC)


def doc(ref="box1/a", group=None, **kw):
    hist = {k: kw.pop(k) for k in ("first_prompt_norm", "prompts") if k in kw}
    kw.setdefault("task", "task")
    kw.setdefault("cwd", "/srv/foo")
    kw.setdefault("branch", "main")
    return topics.doc(card(ref, **kw), hist, group)


def docs_of(pairs, now=NOW):
    return {ref: {"basis": now, "fields": fields} for ref, fields in pairs.items()}


def test_doc_fields_and_weights():
    d = doc(
        label="L",
        name="heron",
        attention="Oak or pine?",
        first_prompt_norm="sort the build logs",
        prompts=["p1"],
        group={"name": "grp", "description": "desc"},
    )
    assert d["title"]["weight"] == 3.0
    assert d["prompts"]["weight"] == 2.0
    assert d["group"]["weight"] == 1.5
    assert d["name"]["weight"] == d["place"]["weight"] == d["attention"]["weight"] == 1.0
    assert "L" in d["title"]["text"] and "desc" in d["group"]["text"]
    assert "foo" in d["place"]["text"]


def test_a_document_is_capped():
    d = doc(prompts=["word " * 2000, "more " * 2000], task="t" * 100)
    assert sum(len(f["text"]) for f in d.values()) <= topics.MAX_DOC


def test_a_number_and_a_phrase_rank_the_right_agent():
    pairs, cards = {}, []
    for i in range(6):
        ref = f"box1/claude-{i:02d}"
        prompt = (
            "rerun the suite with 40 workers on linux" if i == 3 else "rerun the suite on linux"
        )
        pairs[ref] = doc(ref, prompts=[prompt])
        cards.append(card(ref))
    idx = topics.build_index(docs_of(pairs))
    ranked = topics.rank("suite with 40 workers", idx, cards, now=NOW)
    assert ranked and ranked[0]["ref"] == "box1/claude-03"
    assert ranked[0]["score"] > ranked[1]["score"]  # the phrase beats the shared words


def test_recency_and_live_boost():
    base = doc(prompts=["kettle whistle"], first_prompt_norm="kettle whistle")
    idx = topics.build_index(docs_of({"h/recent": base, "h/old": base}))
    ranked = topics.rank(
        "kettle whistle",
        idx,
        [card("h/recent"), card("h/old", last=NOW - 30 * 86400)],
        now=NOW,
    )
    assert ranked[0]["ref"] == "h/recent" and ranked[0]["score"] > ranked[1]["score"]
    idx2 = topics.build_index(docs_of({"h/live": base, "h/dead": base}))
    cards = [card("h/live"), card("h/dead", state="dead")]
    ranked2 = topics.rank("kettle whistle", idx2, cards, now=NOW)
    assert ranked2[0]["ref"] == "h/live"
    assert ranked2[0]["score"] == pytest.approx(ranked2[1]["score"] * 1.2, rel=1e-2)
    only_live = topics.rank("kettle whistle", idx2, cards, include_dead=False, now=NOW)
    assert [c["ref"] for c in only_live] == ["h/live"]


def test_verdict_clear_unsure_none_boundaries():
    def of(*scores):
        return topics.verdict([{"score": s} for s in scores])

    assert of(5.0, 2.0) == "clear"
    assert of(2.5) == "clear"  # the only candidate at or above 2.0
    assert of(3.0, 2.5) == "unsure"
    assert of(1.0) == "none"
    assert of() == "none"
    assert of(4.5, 3.0) == "clear"  # exactly 1.5 times the second, at 4.0 or more
    assert of(4.0, 3.0) == "unsure"
    assert of(2.0, 1.9) == "clear"
    assert of(1.5, 1.4) == "unsure"
    assert of(1.49, 1.4) == "none"


def test_index_incremental_rebuild_only_changed_agents(monkeypatch):
    base = doc(prompts=["x"])
    docs = docs_of({"h/a": base, "h/b": base})
    idx = topics.build_index(docs)
    calls = {"n": 0}
    real_tf = topics._tf

    def counting(text):
        calls["n"] += 1
        return real_tf(text)

    monkeypatch.setattr(topics, "_tf", counting)
    docs2 = {"h/a": docs["h/a"], "h/b": {"basis": NOW + 1, "fields": base}}
    topics.build_index(docs2, prev=idx)  # only `b` changed its basis: `a` reuses its entry
    assert calls["n"] == len(base)


def test_redaction_in_snippets():
    secret = "sk-" + "a1b2c3d4e5f6" * 3
    d = doc(task="token " + secret)
    assert "a1b2c3d4e5f6" not in d["title"]["text"]
    idx = topics.build_index(docs_of({"h/a": d}))
    assert "a1b2c3d4e5f6" not in str(idx)


def test_login_page_ranks_alice_first_and_clear(fleet):
    app = app_over(fleet)
    out = topics.find(app.reader, app.booted, "who has the   login page?", now=AWARE)
    assert out["query"] == "who has the login page?"
    top = out["candidates"][0]
    assert (top["ref"], top["name"], top["group"]) == (ALICE, "alice", "demo-project")
    assert out["verdict"] == "clear" and out["margin"] > 0
    assert top["why"].split(" + ")[0] == "title"
    assert all(len(e["text"]) <= 160 for c in out["candidates"] for e in c["evidence"])
    assert "hunter2hunter2" not in str(out)
    assert SUB not in [c["ref"] for c in out["candidates"]]
    assert "deep_hits" not in out and out["note"] == topics.DATA_NOTE


def test_find_scopes_by_group_and_checks_the_query(fleet):
    app = app_over(fleet)
    out = topics.find(app.reader, app.booted, "install guide", group="DOCS", now=AWARE)
    assert [c["ref"] for c in out["candidates"]] == [HERON]
    with pytest.raises(NotFound):
        topics.find(app.reader, app.booted, "install guide", group="nothing", now=AWARE)
    with pytest.raises(ValueError, match=r"3\.\.300"):
        topics.find(app.reader, app.booted, "ab", now=AWARE)


def test_deep_hits_map_to_cards(fleet):
    app = app_over(fleet)
    plain = topics.find(app.reader, app.booted, "session handling", now=AWARE)
    deep = topics.find(app.reader, app.booted, "login session", deep=True, now=AWARE)
    top = deep["candidates"][0]
    assert top["ref"] == ALICE
    assert [e["field"] for e in top["evidence"]].count("transcript") == 1  # once per agent
    assert "hunter2hunter2" not in str(deep)
    assert plain["candidates"] == [] or plain["candidates"][0]["ref"] == ALICE


def test_deep_hit_of_an_unranked_agent_is_listed_apart(fleet):
    app = app_over(fleet)
    out = topics.find(app.reader, app.booted, "colour theme", deep=True, now=AWARE)
    refs = [c["ref"] for c in out["candidates"]] + [h["ref"] for h in out["deep_hits"]]
    assert "box1/claude-e5f6a1b2c3d4" in refs
    assert len(refs) == len(set(refs))
