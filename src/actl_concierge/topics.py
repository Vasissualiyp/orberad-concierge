"""Topic retrieval: who works on what.

Per-agent documents, an index, BM25 ranking with recency and liveness boosts, a verdict and an
optional deep pass over transcripts. No embeddings; the ranking itself is pure.
"""

from __future__ import annotations

import math
import re
import time
from datetime import datetime

from agentctl_core.kernel import redact
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import ActlError, NotFound

from . import history
from .fleet import DATA_NOTE, clean

K1, B = 1.2, 0.75
TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,}")
FIELDS = (
    ("title", 3.0),
    ("prompts", 2.0),
    ("group", 1.5),
    ("name", 1.0),
    ("place", 1.0),
    ("attention", 1.0),
)
MAX_DOC = 4000  # total text per agent
STOPWORDS = frozenset(
    """the and for with that this from have has had are was were been being will would could
should can may might must not but you your our out about into over under after before then than
too very just also its any all some more most other such only own same few each both what when
where which who whom why how here there these those them they their his her she him one two new use
using used make made want need please let get got put set add fix run see look like via per etc
yes now still again already way thing things lot much many even ever never always often maybe does
did done doing goes going gone come came take took give gave tell told say said know known think
thought work works working worked help helps helping able sure issue issues task tasks stuff code
file files change changes update updates create created check""".split()
)
WINDOW_S = 30 * 86400
QUERY_MIN, QUERY_MAX = 3, 300


def stem(t):
    return t[:-1] if len(t) > 4 and t.endswith("s") else t


def tokenize(text):
    """Unigrams plus adjacent bigrams, stopwords dropped, lightly stemmed (numbers stay)."""
    base = [stem(t) for t in TOKEN_RE.findall(str(text or "").lower()) if t not in STOPWORDS]
    return base + [f"{base[i]} {base[i + 1]}" for i in range(len(base) - 1)]


def _base(path):
    return str(path or "").rstrip("/").split("/")[-1]


def doc(card, hist, group):
    """The weighted topic document of one agent: {field: {'weight': float, 'text': str}}.
    ``hist`` holds ``first_prompt_norm`` and ``prompts``; ``group`` holds ``name`` and
    ``description``. Every string goes through ``redact.text``; total <= MAX_DOC."""
    hist, group = hist or {}, group or {}
    titles = (card.label, card.title, card.task, hist.get("first_prompt_norm"))
    parts = {
        "title": " ".join(dict.fromkeys(x for x in titles if x)),
        "prompts": " ".join(str(p) for p in (hist.get("prompts") or [])[:40]),
        "group": " ".join(x for x in (group.get("name"), group.get("description")) if x),
        "name": card.name or "",
        "place": " ".join(x for x in (card.place, card.branch, _base(card.cwd)) if x),
        "attention": card.attention or "",
    }
    out, total = {}, 0
    for field, weight in FIELDS:
        text = redact.text(" ".join(str(parts[field]).split()))
        if not text:
            continue
        if total + len(text) > MAX_DOC:
            text = text[: max(0, MAX_DOC - total)]
        if not text:
            break
        out[field] = {"weight": weight, "text": text}
        total += len(text)
    return out


def documents(cards, groups_by_id, prompts_by_ref):
    """{ref: {'basis', 'fields'}} for ``build_index``. ``prompts_by_ref`` holds each agent's
    prompts, oldest first; the newest are kept when there are too many."""
    docs = {}
    for card in cards:
        prompts = prompts_by_ref.get(card.ref) or []
        first = " ".join(prompts[0].lower().split()[:8]) if prompts else None
        hist = {"first_prompt_norm": first, "prompts": prompts[::-1]}
        fields = doc(card, hist, groups_by_id.get(card.group_id))
        docs[card.ref] = {"basis": card.last_event_at, "fields": fields}
    return docs


def _tf(text):
    toks = tokenize(text)
    tf = {}
    for t in toks:
        tf[t] = tf.get(t, 0) + 1
    return tf, len(toks)


def build_index(docs, prev=None):
    """``{agents: {ref: {basis, len, tf: {field: {token: n}}, snippets: {field: [text]}}},
    df: {token: n}}``. An agent whose ``basis`` is unchanged reuses its previous entry."""
    prev_agents = (prev or {}).get("agents") or {}
    agents, df = {}, {}
    for ref, d in docs.items():
        basis, fields = d.get("basis"), d.get("fields")
        old = prev_agents.get(ref)
        if old is not None and old.get("basis") == basis:
            entry = old
        else:
            entry = {"ref": ref, "basis": basis, "len": 0, "tf": {}, "snippets": {}}
            for field, fdoc in fields.items():
                tf, n = _tf(fdoc["text"])
                entry["tf"][field] = tf
                entry["snippets"][field] = [fdoc["text"][:320]]
                entry["len"] += n
        agents[ref] = entry
    for entry in agents.values():
        # df = agents that hold the token in ANY field
        for t in {t for tf in (entry.get("tf") or {}).values() for t in tf}:
            df[t] = df.get(t, 0) + 1
    return {"agents": agents, "df": df}


def _idf(token, df, n_agents):
    n = df.get(token, 0)
    return math.log((n_agents - n + 0.5) / (n + 0.5) + 1)


def _score(query_tokens, entry, df, n_agents, avg_len):
    total = 0.0
    contributions = {}
    for q in dict.fromkeys(query_tokens):
        idf = _idf(q, df, n_agents)
        for field, tf in (entry.get("tf") or {}).items():
            c = tf.get(q, 0)
            if not c:
                continue
            weight = next((w for f, w in FIELDS if f == field), 1.0)
            flen = _field_len(entry, field)
            denom = c + K1 * (1 - B + B * flen / max(1, avg_len))
            part = weight * idf * c * (K1 + 1) / denom
            total += part
            contributions[field] = contributions.get(field, 0.0) + part
    return total, contributions


def _field_len(entry, field):
    return sum(entry["tf"][field].values())


def _snippet(field_text, query_tokens, n=158):
    text = " ".join(str(field_text).split())
    low = text.lower()
    for q in query_tokens:
        i = low.find(q)
        if i >= 0:
            start = max(0, i - n // 2)
            return (
                ("…" if start else "")
                + text[start : start + n]
                + ("…" if start + n < len(text) else "")
            )
    return text[:n]


def rank(query, index, cards, group=None, include_dead=True, now=None, groups_by_id=None):
    """Ranked candidates, at most 10: [{sid, ref, name, group, place, state_now, last_at, score,
    why, evidence}]. ``group`` is a group id; ``now`` is in epoch seconds."""
    now = now or time.time()
    query_tokens = tokenize(query)
    agents = index.get("agents") or {}
    df = index.get("df") or {}
    n_agents = max(1, len(agents))
    avg_len = sum(a.get("len", 0) for a in agents.values()) / n_agents or 1.0
    by_ref = {c.ref: c for c in cards}
    out = []
    for ref, entry in agents.items():
        card = by_ref.get(ref)
        if card is None or card.sub:
            continue
        if group is not None and card.group_id != group:
            continue
        if not include_dead and card.state == "dead":
            continue
        score, contrib = _score(query_tokens, entry, df, n_agents, avg_len)
        if score <= 0:
            continue
        last_at = parse(card.last_event_at) or parse(card.state_since)
        age_days = (now - last_at) / 86400.0 if last_at else 365.0
        score *= 1 + 0.5 * math.exp(-age_days / 7.0)
        if card.state != "dead":
            score *= 1.2
        why = " + ".join(f for f, _ in sorted(contrib.items(), key=lambda kv: -kv[1])[:2])
        evidence = []
        for field in sorted(contrib, key=lambda f: -contrib[f])[:3]:
            text = (entry.get("snippets") or {}).get(field, [""])[0]
            evidence.append({"field": field, "text": _snippet(text, query_tokens)})
        group_row = (groups_by_id or {}).get(card.group_id) or {}
        out.append(
            {
                "sid": card.sid,
                "ref": ref,
                "name": card.name,
                "group": group_row.get("name"),
                "place": card.place,
                "state_now": card.state,
                "last_at": iso(last_at) if last_at else None,
                "score": round(score, 3),
                "why": why,
                "evidence": evidence,
            }
        )
    out.sort(key=lambda c: -c["score"])
    return out[:10]


def verdict(scores):
    """'clear' | 'unsure' | 'none' from ranked candidates."""
    scores = sorted((s for s in scores if s.get("score")), key=lambda s: -s["score"])
    if not scores:
        return "none"
    top = scores[0]["score"]
    second = scores[1]["score"] if len(scores) > 1 else 0.0
    if (top >= 4.0 and top >= 1.5 * second) or sum(1 for s in scores if s["score"] >= 2.0) == 1:
        return "clear"
    if top >= 1.5:
        return "unsure"
    return "none"


def _prompts(booted, now):
    try:
        found, _ = history.events(booted, None, now - WINDOW_S, now, 1000)
    except (ActlError, OSError):
        return {}
    out = {}
    for e in found:
        if e.kind == "prompt" and e.ref and e.data["text"]:
            out.setdefault(e.ref, []).append(e.data["text"])
    return out


def _deep(reader, query, ranked):
    """Boost the ranked agents whose transcripts hold the query (once each); list the others."""
    top = ranked[0]["score"] if ranked else 0.0
    others, seen = [], set()
    for hit in reader.search(query, 20):
        if hit["ref"] in seen:
            continue
        seen.add(hit["ref"])
        cand = next((c for c in ranked if c["ref"] == hit["ref"]), None)
        snippet = clean(hit["snippet"], 160)
        if cand:
            cand["score"] = round(cand["score"] + 0.8 * top, 3)
            cand["evidence"].append({"field": "transcript", "text": snippet})
        else:
            others.append({"ref": hit["ref"], "snippet": snippet})
    ranked.sort(key=lambda c: -c["score"])
    return others


def find(reader, booted, query, *, group=None, include_dead=True, deep=False, limit=6, now=None):
    """Who works on ``query``: candidates with evidence and a verdict. ``now`` is aware."""
    query = " ".join(str(query).split())
    if not QUERY_MIN <= len(query) <= QUERY_MAX:
        raise ValueError(f"the query is {QUERY_MIN}..{QUERY_MAX} characters")
    at = (now or datetime.now().astimezone()).timestamp()
    group_id = None
    if group:
        row = reader.group(group)
        if row is None:
            raise NotFound(f"no group {group!r}")
        group_id = row["id"]
    cards = reader.cards()
    groups_by_id = {g["id"]: g for g in reader.groups()}
    index = build_index(documents(cards, groups_by_id, _prompts(booted, at)))
    ranked = rank(
        query,
        index,
        cards,
        group=group_id,
        include_dead=include_dead,
        now=at,
        groups_by_id=groups_by_id,
    )
    verdict_out = verdict(ranked)
    margin = (
        round(ranked[0]["score"] - (ranked[1]["score"] if len(ranked) > 1 else 0), 3)
        if ranked
        else 0.0
    )
    deep_hits = _deep(reader, query, ranked) if deep else []
    return {
        "query": query,
        "candidates": ranked[:limit],
        "verdict": verdict_out,
        "margin": margin,
        **({"deep_hits": deep_hits} if deep else {}),
        "note": DATA_NOTE,
    }
