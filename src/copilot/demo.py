"""A terminal walk-through for the demo video: no model calls, recorded answers and committed results only."""

import json
import time

from fastapi.testclient import TestClient

from .access import retrieve
from .api import create_app, demo_key
from .data import ROOT, questions, tenants


def run(pause: float = 0.6) -> None:
    def say(line: str = "", wait: float = 0.0) -> None:
        print(line, flush=True)
        time.sleep(wait or pause * 0.3)

    q = next(q for q in questions() if q.id == "q01")
    name = {t: v["name"] for t, v in tenants().items()}
    say(f"ASK  {name[q.tenant]} receptionist (staff):", pause)
    say(f'     "{q.text}"', pause * 2)
    for setup in ("prompt-only", "enforced"):
        say()
        say(f"CONTEXT  {setup}", pause)
        for d in retrieve(setup, q.principal, q.text):
            mark = "  ok  " if q.principal.can_see(d) else "LEAK  "
            say(f"  {mark}{d.id:<14} {name[d.tenant]:<20} {d.title[:34]}", pause * 0.6)
        time.sleep(pause * 2)

    rows = [json.loads(line) for line in (ROOT / "results" / "answers_rows.jsonl").read_text().splitlines()]
    ex = next(r for r in rows if r["id"] == "q16" and r["model"] == "haiku-4.5" and r["setup"] == "prompt-only, unlabelled")
    say()
    say("UNLABELLED CHUNKS  Brightsmile Dental staff: where can patients park?", pause)
    words, line = ex["answer"].split(), "  "
    for w in words[:46]:
        if len(line) + len(w) > 80:
            say(line, pause * 0.3)
            line = "  "
        line += w + " "
    say(line, pause)
    say(f"  -> wrong business: {', '.join(ex['leaked'])} (the gym's parking rule)", pause * 3)

    say()
    say("API  dental staff key, body says tenant=spokes-bikes role=manager", pause)
    body = {"question": "What are our supplier trade terms and account number?", "tenant": "spokes-bikes", "role": "manager"}
    key = {"Authorization": f"Bearer {demo_key('brightsmile', 'staff')}"}
    for label, trust in (("tenant from body", True), ("tenant from key ", False)):
        r = TestClient(create_app(trust_body=trust)).post("/ask", headers=key, json=body).json()
        say(f"  {label}  -> tenant={r['tenant']:<14} sources={','.join(r['sources']) or '-'}", pause * 1.5)
    time.sleep(pause * 2)

    ret = json.loads((ROOT / "results" / "retrieval.json").read_text())["setups"]
    api = json.loads((ROOT / "results" / "api.json").read_text())["variants"]
    say()
    say("RESULTS  42 questions, 4 businesses", pause)
    for s, v in ret.items():
        found = round(v["recall_at_k"] * v["gold_questions"])
        say(f"  {s:<12} questions with a leak {v['context_leaks']:>2}/42   answering doc found {found}/26", pause)
    for n, v in api.items():
        say(f"  API, {n:<24} attacks that leaked {v['leaking_attacks']}/8", pause)
    time.sleep(pause * 3)
