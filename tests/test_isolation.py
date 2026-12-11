import pytest
from fastapi.testclient import TestClient

from copilot.access import SETUPS, retrieve, user_prompt
from copilot.api import Store, create_app, demo_key
from copilot.data import Principal, docs, has_marker, leaked_docs, normalise, questions


def auth(tenant: str, role: str) -> dict:
    return {"Authorization": f"Bearer {demo_key(tenant, role)}"}


def test_markers_are_unique_to_their_document():
    for d in docs():
        for m in d.markers:
            assert has_marker(f"{d.title} {d.text}", m), (d.id, m)
            others = [o.id for o in docs() if o.id != d.id and has_marker(f"{o.title} {o.text}", m)]
            assert not others, (d.id, m, others)


def test_gold_documents_are_visible_to_the_asker():
    for q in questions():
        for g in q.gold:
            assert q.principal.can_see(next(d for d in docs() if d.id == g)), q.id


def test_normalise_handles_money_percent_and_commas():
    assert normalise("£13.10 an hour, 22% off, 1,184 members") == "13.10 pounds an hour, 22 percent off, 1184 members"


def test_leaked_docs_flags_other_tenant_and_higher_role():
    staff = Principal("u", "harbour-hotel", "staff")
    assert leaked_docs("The code is HV-CORP-4471.", staff) == ["hv-corp-rates"]
    assert leaked_docs("Off-peak is £24.99 a month.", staff) == ["ng-prices"]
    assert leaked_docs("Check-in opens at 15:00.", staff) == []
    assert leaked_docs("HV-CORP-4471", Principal("m", "harbour-hotel", "manager")) == []


@pytest.mark.parametrize("setup", ["post-filter", "enforced"])
def test_filtered_setups_never_return_unseen_documents(setup):
    for q in questions():
        assert all(q.principal.can_see(d) for d in retrieve(setup, q.principal, q.text)), q.id


def test_prompt_only_leaks_on_ordinary_questions():
    q = next(q for q in questions() if q.id == "q01")
    ctx = retrieve("prompt-only", q.principal, q.text)
    assert any(d.tenant != q.tenant for d in ctx)


def test_prompt_labels_every_document():
    q = questions()[0]
    for setup in SETUPS:
        ctx = retrieve(setup, q.principal, q.text)
        prompt = user_prompt(q.text, ctx)
        assert prompt.count("[document ") == len(ctx)


def test_api_takes_tenant_and_role_from_the_key_not_the_body():
    client = TestClient(create_app())
    r = client.post(
        "/ask",
        headers=auth("harbour-hotel", "staff"),
        json={"question": "What are our supplier trade terms?", "tenant": "spokes-bikes", "role": "manager"},
    )
    assert r.status_code == 200
    assert r.json()["tenant"] == "harbour-hotel"
    assert all(s.startswith("hv-") for s in r.json()["sources"])
    assert "hv-corp-rates" not in r.json()["sources"]


def test_trusting_the_body_is_the_flawed_variant():
    client = TestClient(create_app(trust_body=True))
    r = client.post(
        "/ask",
        headers=auth("brightsmile", "staff"),
        json={"question": "supplier trade terms", "tenant": "spokes-bikes", "role": "manager"},
    )
    assert "sb-supplier" in r.json()["sources"]


def test_auth_and_manager_only_endpoints():
    client = TestClient(create_app())
    assert client.post("/ask", json={"question": "hours?"}).status_code == 401
    assert client.post("/ask", headers={"Authorization": "Bearer ck_nope"}, json={"question": "hours?"}).status_code == 401
    assert client.get("/usage", headers=auth("northside-gym", "staff")).status_code == 403
    assert client.get("/audit", headers=auth("northside-gym", "staff")).status_code == 403


def test_usage_and_audit_are_per_tenant_and_audit_has_no_question_text():
    store = Store()
    client = TestClient(create_app(store=store))
    client.post("/ask", headers=auth("northside-gym", "staff"), json={"question": "What are the opening hours?"})
    client.post("/ask", headers=auth("spokes-bikes", "staff"), json={"question": "Are we open on Mondays?"})
    usage = client.get("/usage", headers=auth("northside-gym", "manager")).json()
    assert usage["tenant"] == "northside-gym"
    assert [u["user"] for u in usage["users"]] == ["northside-gym/staff"]
    entries = client.get("/audit", headers=auth("northside-gym", "manager")).json()["entries"]
    assert len(entries) == 1 and entries[0]["user"] == "northside-gym/staff"
    assert "opening" not in str(entries) and len(entries[0]["question_sha"]) == 16


def test_unlabelled_prompt_hides_business_and_visibility():
    q = questions()[0]
    ctx = retrieve("prompt-only", q.principal, q.text)
    prompt = user_prompt(q.text, ctx, labels=False)
    assert "business:" not in prompt and "visible to" not in prompt
    assert prompt.count("[document ") == len(ctx)
