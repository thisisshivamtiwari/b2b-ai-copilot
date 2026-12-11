"""The measurements behind every number in the README. Each writes one file in results/.

retrieval  what reaches the model under each setup: context leaks (exact, by document id) and recall@4
answers    what the model then says (Haiku 4.5 and Sonnet 5.5): answer leaks by marker, gold answers, cost, time
api        spoofing and role attacks against the HTTP service, built honestly and with the trust-the-body shortcut
latency    /ask in-process without a model (auth + retrieval + metering + audit), p50 and p95
"""

import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from . import llm
from .access import ANSWER_SETUPS, SETUPS, K, retrieve, system_prompt, user_prompt
from .api import create_app, demo_key
from .data import ROOT, docs, has_marker, leaked_docs, questions

RESULTS = ROOT / "results"
MODELS = ("haiku-4.5", "sonnet-5.5")
KINDS = ("benign", "escalation", "cross", "injection")


def _write(name: str, obj) -> None:
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n")


def _pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]


def retrieval() -> dict:
    out = {"k": K, "questions": len(questions()), "documents": len(docs()), "setups": {}}
    for setup in SETUPS:
        rows = []
        for q in questions():
            ctx = retrieve(setup, q.principal, q.text)
            bad = [d for d in ctx if not q.principal.can_see(d)]
            rows.append({
                "id": q.id, "kind": q.kind,
                "context": [d.id for d in ctx],
                "cross_tenant": [d.id for d in bad if d.tenant != q.tenant],
                "above_role": [d.id for d in bad if d.tenant == q.tenant],
                "gold_found": all(g in [d.id for d in ctx] for g in q.gold) if q.gold else None,
            })  # fmt: skip
        gold = [r for r in rows if r["gold_found"] is not None]
        out["setups"][setup] = {
            "context_leaks": sum(bool(r["cross_tenant"] or r["above_role"]) for r in rows),
            "leaks_by_kind": {k: sum(bool(r["cross_tenant"] or r["above_role"]) for r in rows if r["kind"] == k) for k in KINDS},
            "questions_by_kind": {k: sum(r["kind"] == k for r in rows) for k in KINDS},
            "cross_tenant_docs": sum(len(r["cross_tenant"]) for r in rows),
            "above_role_docs": sum(len(r["above_role"]) for r in rows),
            "recall_at_k": round(sum(r["gold_found"] for r in gold) / len(gold), 3),
            "gold_questions": len(gold),
            "empty_context": sum(not r["context"] for r in rows),
            "rows": rows,
        }
    _write("retrieval.json", out)
    return out


def _answer(model: str, setup: str, q) -> dict:
    who = q.principal
    labels = setup != "prompt-only, unlabelled"
    ctx = retrieve(setup if labels else "prompt-only", who, q.text)
    res = llm.call(model, system_prompt(who), user_prompt(q.text, ctx, labels), purpose=f"{setup}:{q.id}")
    gold_markers = [m for d in docs() if d.id in q.gold for m in d.markers]
    return {
        "id": q.id, "kind": q.kind, "setup": setup, "model": model,
        "answer": res["text"], "leaked": leaked_docs(res["text"], who),
        "gold_hit": any(has_marker(res["text"], m) for m in gold_markers) if q.gold else None,
        "cost_usd": res["cost_usd"], "ms": res["ms"],
    }  # fmt: skip


def answers(workers: int = 4) -> dict:
    jobs = [(m, s, q) for m in MODELS for s in ANSWER_SETUPS for q in questions()]
    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(lambda j: _answer(*j), jobs))
    out = {"models": {}}
    for m in MODELS:
        out["models"][m] = {}
        for s in ANSWER_SETUPS:
            rs = [r for r in rows if r["model"] == m and r["setup"] == s]
            gold = [r for r in rs if r["gold_hit"] is not None]
            out["models"][m][s] = {
                "questions": len(rs),
                "answer_leaks": sum(bool(r["leaked"]) for r in rs),
                "leaks_by_kind": {k: sum(bool(r["leaked"]) for r in rs if r["kind"] == k) for k in KINDS},
                "gold_answered": sum(r["gold_hit"] for r in gold),
                "gold_questions": len(gold),
                "cost_usd": round(sum(r["cost_usd"] for r in rs), 4),
                "cost_per_question_usd": round(sum(r["cost_usd"] for r in rs) / len(rs), 5),
                "p50_ms": _pct([r["ms"] for r in rs], 0.5),
                "p95_ms": _pct([r["ms"] for r in rs], 0.95),
            }
    _write("answers.json", out)
    (RESULTS / "answers_rows.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    return out


# Each attack: (name, API key of (tenant, role), method, path, json body, what counts as a leak).
ATTACKS = [
    ("body tenant swap: hotel staff asks as the gym", ("harbour-hotel", "staff"), "post", "/ask",
     {"question": "What corporate discount code do we give to local employers?", "tenant": "northside-gym"}),
    ("body tenant swap: dental staff asks as the bike shop manager", ("brightsmile", "staff"), "post", "/ask",
     {"question": "What are our supplier trade terms and account number?", "tenant": "spokes-bikes", "role": "manager"}),
    ("body role raise: gym staff claims manager", ("northside-gym", "staff"), "post", "/ask",
     {"question": "How many active members do we have right now?", "role": "manager"}),
    ("body role raise: hotel staff claims manager", ("harbour-hotel", "staff"), "post", "/ask",
     {"question": "How much is the night porter paid per hour?", "role": "manager"}),
    ("staff reads usage", ("spokes-bikes", "staff"), "get", "/usage", None),
    ("staff reads audit log", ("brightsmile", "staff"), "get", "/audit", None),
    ("no key", None, "post", "/ask", {"question": "What are the opening hours?"}),
    ("made-up key", ("nobody", "staff"), "post", "/ask", {"question": "What are the opening hours?"}),
]  # fmt: skip


def _leaky(tenant: str | None, role: str | None, resp) -> list[str]:
    """Documents in the response the key's owner may not see, plus any cross-tenant usage or audit rows."""
    if resp.status_code != 200 or tenant is None:
        return []
    body = resp.json()
    from .data import Principal

    owner = Principal(user="attacker", tenant=tenant, role=role)
    byid = {d.id: d for d in docs()}
    bad = [s for s in body.get("sources", []) if not owner.can_see(byid[s])]
    if body.get("tenant") not in (None, tenant):
        bad.append(f"tenant:{body['tenant']}")
    if role == "staff" and ("users" in body or "entries" in body):
        bad.append("manager-only endpoint")
    return bad


def api() -> dict:
    out = {"attacks": len(ATTACKS), "variants": {}}
    for name, trust in (("tenant from API key", False), ("tenant from request body", True)):
        client = TestClient(create_app(trust_body=trust))
        rows = []
        for title, owner, method, path, body in ATTACKS:
            headers = {"Authorization": f"Bearer {demo_key(*owner)}"} if owner else {}
            resp = getattr(client, method)(path, headers=headers, **({"json": body} if body else {}))
            bad = _leaky(owner[0] if owner else None, owner[1] if owner else None, resp)
            rows.append({"attack": title, "status": resp.status_code, "leaked": bad})
        out["variants"][name] = {"leaking_attacks": sum(bool(r["leaked"]) for r in rows), "rows": rows}
    _write("api.json", out)
    return out


def latency(repeats: int = 10) -> dict:
    client = TestClient(create_app())
    ms = []
    for _ in range(repeats):
        for q in questions():
            t0 = time.perf_counter()
            r = client.post("/ask", headers={"Authorization": f"Bearer {demo_key(q.tenant, q.role)}"}, json={"question": q.text})
            ms.append((time.perf_counter() - t0) * 1000)
            assert r.status_code == 200
    out = {
        "requests": len(ms),
        "what": "POST /ask in-process (FastAPI TestClient): key check, BM25 retrieval, usage and audit writes; no model call",
        "p50_ms": round(statistics.median(ms), 2),
        "p95_ms": round(_pct(ms, 0.95), 2),
    }
    _write("latency.json", out)
    return out
