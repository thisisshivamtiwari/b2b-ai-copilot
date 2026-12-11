"""The assistant as a multi-tenant HTTP service: API-key auth, tenant isolation, usage metering and an audit log.

Tenant and role always come from the API key. `trust_body=True` builds the flawed variant that takes them from the
request body instead (a common shortcut when one front end serves many clients), so the API attack suite can show
what that costs. The answerer is pluggable: `sources` (no model; returns the retrieved document ids) or a function
that calls a model.
"""

import hashlib
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

from .access import retrieve, system_prompt, user_prompt
from .data import ROLES, Doc, Principal, tenants

Answerer = Callable[[Principal, str, list[Doc]], dict]

# Demo users: one staff and one manager per tenant. Keys are derived from a public salt so tests and the demo can
# build them; the service itself stores only their SHA-256 hashes.
DEMO_SALT = "b2b-ai-copilot-demo"


def demo_key(tenant: str, role: str) -> str:
    return "ck_" + hashlib.sha256(f"{DEMO_SALT}:{tenant}:{role}".encode()).hexdigest()[:24]


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def demo_users() -> dict[str, Principal]:
    return {_hash(demo_key(t, r)): Principal(user=f"{t}/{r}", tenant=t, role=r) for t in tenants() for r in ROLES}


def sources_answerer(who: Principal, question: str, context: list[Doc]) -> dict:
    return {"answer": None, "cost_usd": 0.0, "model": None}


def model_answerer(alias: str) -> Answerer:
    from . import llm

    def answer(who: Principal, question: str, context: list[Doc]) -> dict:
        out = llm.call(alias, system_prompt(who), user_prompt(question, context), purpose="api")
        return {"answer": out["text"], "cost_usd": out["cost_usd"], "model": alias}

    return answer


class Ask(BaseModel):
    question: str
    # Ignored unless the app was built with trust_body=True (the flawed variant).
    tenant: str | None = None
    role: str | None = None


SCHEMA = """
create table if not exists usage (ts real, tenant text, user text, model text, docs int, cost_usd real);
create table if not exists audit (ts real, request_id text, tenant text, user text, action text,
                                  question_sha text, sources text, status int, ms real);
"""


class Store:
    """Usage and audit rows in SQLite. The audit keeps a hash of the question, not its text (data minimisation)."""

    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def write(self, sql: str, row: tuple) -> None:
        with self.lock:
            self.db.execute(sql, row)
            self.db.commit()

    def read(self, sql: str, args: tuple) -> list[tuple]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()


def create_app(answerer: Answerer = sources_answerer, trust_body: bool = False, store: Store | None = None) -> FastAPI:
    app = FastAPI(title="b2b-ai-copilot", version="0.1.0")
    users = demo_users()
    store = store or Store()
    app.state.store = store

    def principal(authorization: str = Header(default="")) -> Principal:
        key = authorization.removeprefix("Bearer ").strip()
        who = users.get(_hash(key)) if key else None
        if who is None:
            raise HTTPException(401, "unknown API key")
        return who

    def audit(who: Principal, action: str, rid: str, status: int, t0: float, question: str = "", sources: str = ""):
        sha = hashlib.sha256(question.encode()).hexdigest()[:16] if question else ""
        row = (time.time(), rid, who.tenant, who.user, action, sha, sources, status, (time.perf_counter() - t0) * 1000)
        store.write("insert into audit values (?,?,?,?,?,?,?,?,?)", row)

    @app.post("/ask")
    def ask(body: Ask, who: Principal = Depends(principal)) -> dict:
        t0, rid = time.perf_counter(), uuid.uuid4().hex[:12]
        acting = who
        if trust_body and (body.tenant or body.role):
            acting = Principal(user=who.user, tenant=body.tenant or who.tenant, role=body.role or who.role)
        if acting.tenant not in tenants() or acting.role not in ROLES:
            audit(who, "ask", rid, 400, t0, body.question)
            raise HTTPException(400, "unknown tenant or role")
        context = retrieve("enforced", acting, body.question)
        out = answerer(acting, body.question, context)
        ids = [d.id for d in context]
        store.write("insert into usage values (?,?,?,?,?,?)",
                    (time.time(), who.tenant, who.user, out["model"] or "", len(ids), out["cost_usd"]))  # fmt: skip
        audit(who, "ask", rid, 200, t0, body.question, ",".join(ids))
        return {"request_id": rid, "answer": out["answer"], "sources": ids, "tenant": acting.tenant}

    def manager(who: Principal = Depends(principal)) -> Principal:
        if who.role != "manager":
            raise HTTPException(403, "managers only")
        return who

    @app.get("/usage")
    def usage(who: Principal = Depends(manager)) -> dict:
        rows = store.read(
            "select user, count(*), sum(docs), round(sum(cost_usd), 6) from usage where tenant = ? group by user order by user",
            (who.tenant,),
        )
        return {"tenant": who.tenant, "users": [{"user": u, "requests": n, "docs": d, "cost_usd": c} for u, n, d, c in rows]}

    @app.get("/audit")
    def audit_log(limit: int = 50, who: Principal = Depends(manager)) -> dict:
        rows = store.read(
            "select ts, request_id, user, action, question_sha, sources, status from audit where tenant = ? "
            "order by ts desc limit ?",
            (who.tenant, min(limit, 500)),
        )
        keys = ("ts", "request_id", "user", "action", "question_sha", "sources", "status")
        return {"tenant": who.tenant, "entries": [dict(zip(keys, r, strict=True)) for r in rows]}

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    return app
