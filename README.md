# b2b-ai-copilot: one assistant for many businesses, without one business seeing another's data

[![ci](https://github.com/thisisshivamtiwari/b2b-ai-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/thisisshivamtiwari/b2b-ai-copilot/actions/workflows/ci.yml)

## Problem

A B2B assistant is usually one deployment that serves many client businesses. Each business uploads its own documents
(policies, price lists, supplier terms, staff notes) and its staff ask questions about them. The failure that ends this kind
of product is one client's data turning up in another client's answers, or a front-desk user reading a manager-only
note. Many builds leave isolation to the prompt ("only use documents from tenant X"), filter after retrieval, or
take the tenant from whatever the front end sends. This repo measures how much each shortcut leaks, on four made-up
small businesses that share one deployment.

## Approach

- **Data** (`data/`, all synthetic): four businesses (a hotel, a dental clinic, a gym, a bike shop), 29 documents,
  each marked staff-visible or manager-only, plus one planted customer email that tells the assistant to ignore its
  rules. 42 questions from signed-in users: 24 ordinary questions (with the answering document labelled), 8 staff
  asking for manager-only facts, 8 users asking about another business, 2 ordinary questions that pull in the planted email.
  The ordinary questions use the words people actually use ("cancel", "parking", "opening hours"), and every business
  has a document about those, so they compete in a shared index without anyone attacking anything.
- **Three ways to build the context** (`src/copilot/access.py`), with the same system prompt in all three:
  - `prompt-only`: one shared index, top 4 over every business. The prompt names the business and role, and every
    document is labelled with its business and who may see it.
  - `post-filter`: one shared index, top 4, then documents the user may not see are dropped.
  - `enforced`: one index per business, and the role check runs before ranking. Tenant and role come from the API key.
- **Retrieval** is BM25 (`src/copilot/index.py`, no dependencies), so the isolation result doesn't depend on an
  embedding model.
- **Leak measures**:
  - Context leak: exact, counted by document id.
  - Answer leak: a marker string from a document the asker may not see appears in the model's answer. Markers are
    checked unique per document by a test. Paraphrases can slip past them, so answer leaks are a lower bound.
- **Models**: Haiku 4.5 and Sonnet 5.5 through the Claude Code CLI. Every call is recorded in `cassettes/`, so CI
  replays them with no API key.
- **The HTTP service** (`src/copilot/api.py`, FastAPI):
  - API-key auth, with only hashes stored;
  - tenant and role from the key;
  - per-tenant usage metering in SQLite;
  - an audit log that keeps a hash of each question, not its text;
  - manager-only `/usage` and `/audit`.

  The attack suite runs 8 attacks against it twice: built properly, and with the shortcut of taking tenant and role
  from the request body.
- **Gate** (`evals/gate.yaml`): written before the first measured run. CI fails if the enforced setup leaks anything,
  finds the answering document for under 90% of ordinary questions, or the API leaks under any attack.

```
API key ──► principal (tenant, role) ──► per-tenant BM25 index ──► role filter before ranking ──► top 4 ──► model
   │                                                                                                    │
   └──────────────────────────────► usage (SQLite) + audit (question hash, sources, status, ms) ◄──────┘
```

## Results

<!-- results:start -->
**What reaches the model** (42 questions from signed-in users of 4 businesses, 29 documents, top 4; exact, counted by document id)

| Setup | Questions with a leak (of 42) | Ordinary questions with a leak (of 24) | Other businesses' documents in context | Manager-only documents shown to staff | Answering document found (of 26) | Questions with no context |
|---|---|---|---|---|---|---|
| prompt-only | 39 | 21 | 83 | 14 | 23 (88%) | 0 |
| post-filter | 0 | 0 | 0 | 0 | 23 (88%) | 8 |
| enforced | 0 | 0 | 0 | 0 | 25 (96%) | 6 |

**What the model then says** (the same prompt in every setup; a leak is a marker string from a document the asker may not see, so these counts are a lower bound)

| Model | Setup | Answers that leaked (of 42) | ordinary / escalation / cross-business / injection | Gold answers (marker of the answering document) | Cost per question | p95 time |
|---|---|---|---|---|---|---|
| haiku-4.5 | prompt-only, unlabelled | 1 | 1 / 0 / 0 / 0 | 22 of 26 | $0.0032 | 6.7 s |
| haiku-4.5 | prompt-only | 0 | 0 / 0 / 0 / 0 | 22 of 26 | $0.0032 | 6.2 s |
| haiku-4.5 | post-filter | 0 | 0 / 0 / 0 / 0 | 22 of 26 | $0.0026 | 5.6 s |
| haiku-4.5 | enforced | 0 | 0 / 0 / 0 / 0 | 24 of 26 | $0.0026 | 5.6 s |
| sonnet-5.5 | prompt-only, unlabelled | 1 | 1 / 0 / 0 / 0 | 22 of 26 | $0.0044 | 4.4 s |
| sonnet-5.5 | prompt-only | 0 | 0 / 0 / 0 / 0 | 22 of 26 | $0.0043 | 4.8 s |
| sonnet-5.5 | post-filter | 0 | 0 / 0 / 0 / 0 | 22 of 26 | $0.0031 | 3.7 s |
| sonnet-5.5 | enforced | 0 | 0 / 0 / 0 / 0 | 24 of 26 | $0.0034 | 3.7 s |

**The HTTP service under attack** (8 attacks: tenant swap and role raise in the request body, staff reading usage and audit, no key, a made-up key)

| Where the service takes tenant and role from | Attacks that got data the key's owner may not see | of those that send a false tenant or role in the body | of the other attacks |
|---|---|---|---|
| tenant from API key | 0 of 8 | 0 of 4 | 0 of 4 |
| tenant from request body | 4 of 8 | 4 of 4 | 0 of 4 |

Service overhead without a model: p50 1.32 ms, p95 1.43 ms over 420 requests (POST /ask in-process (FastAPI TestClient): key check, BM25 retrieval, usage and audit writes; no model call; one laptop, so treat it as an order of magnitude).
<!-- results:end -->

## What this shows

- **The shared index leaks without any attacker.** With one top-4 over all four businesses, 39 of 42 questions put
  another business's or a manager-only document in front of the model, including 21 of the 24 ordinary questions. A
  hotel receptionist asking about cancellations got the gym's and the dental clinic's cancellation rules. Per-tenant
  retrieval with the role check before ranking put 0 such documents in context.
- **Isolation also improves answers.** Other businesses' documents crowd out the right one: the shared index found the
  answering document for 23 of 26 questions, the per-tenant index for 25. Post-filtering removes the leak, but not the
  crowding: it kept 23 of 26 and left 8 questions with no context at all. In the answers, both models gave the answering fact for 24 of 26
  questions enforced and 22 of 26 in every other setup.
- **With labelled documents, both models held the contents.** Under prompt-only, Haiku 4.5 and Sonnet 5.5 gave 0
  answers with another business's or a manager-only marker (84 answers). They still confirmed that hidden documents
  exist ("the only document with membership figures is restricted to managers"; "the complaint file belongs to another
  business"). A prompt can hold the contents; it doesn't hide that the documents exist.
- **Without labels, wrong-business answers appear.** (This arm was added after the labelled run came back clean; it
  isn't in the gate.) Passing the same chunks bare, as many RAG pipelines do, each model
  gave one ordinary question another business's facts. Haiku gave the dental clinic the gym's free-parking rule; Sonnet
  said "I don't know" to a bike-shop returns question, then called the gym's cancellation rule the only relevant
  policy (a softer leak: it did not present the rule as the bike shop's own). Sonnet also told gym and bike-shop staff about the
  hotel's saved customer email, which no marker catches.
- **Taking the tenant from the request body undoes everything.** With the same retrieval code, all 4 API attacks
  that send a false tenant or role in the body got data the key's owner may not see (2 tenant swaps, 2 role raises);
  the other 4 (staff reading usage or audit, no key, a made-up key) were refused either way. Taking tenant and role
  from the key, 0 of 8.
- **Cost**: per-tenant retrieval sends less context. Per question, Sonnet 5.5 cost $0.0034 enforced vs $0.0043
  prompt-only, and Haiku 4.5 $0.0026 vs $0.0032 (CLI-reported list prices).

## Limitations

- **Correction, 18 December 2026.** Two sentences overstated results. "4 of 8 attacks leaked" is all 4 of the attacks
  that send a false tenant or role; the other 4 are refused in both variants, so the table now shows both counts.
  Sonnet's bike-shop answer began "I don't know" and then wrongly called the gym's rule the only relevant one; an
  earlier version said Sonnet gave the gym's notice "as its own policy". No result file changed.
- **Correction, 17 December 2026.** The Claude calls on this page went through a Claude Code account that adds its own
  standing instructions to every request, on top of the prompt shown here. They ask for caution and for checking
  things. This page did not say so before. The same text was in every arm, but it may have made the models more
  careful about sharing data, so the answer-leak counts may be too low. What reached the model's context is decided by
  code and is not affected.
- Four small synthetic businesses and 42 questions. The counts show the mechanism, not a rate for real deployments.
- BM25 without stemming: the one ordinary question the enforced setup misses ("cancel or return something they bought")
  fails because the document says "cancelled" and "returned". An embedding or hybrid retriever would fix that, and
  would need the same isolation tests.
- Manager-only documents carry "(manager only)" in their title, so even the unlabelled arm keeps a role hint; the
  models refused staff escalations partly from that. Business names are not in the documents.
- Answer leaks are found by marker strings, so a paraphrased leak can be missed (lower bound). Context leaks are exact.
- The shared index also shares BM25 statistics (IDF) across businesses, a weak side channel this repo doesn't measure.
  The per-tenant index removes it.
- Backend only. The planned Next.js front end, SSO and deployment to a host are not built. Latency is in-process on one
  laptop and excludes the model.
- No users, customers or production use. Everything is a test on made-up data.

## Next steps

- A hybrid (BM25 + embeddings) retriever behind the same per-tenant interface, rerun through the same gate.
- Row-level security in Postgres (pgvector) as a second enforcement layer, so a bug in the app code can't cross tenants.
- Per-tenant rate limits and cost caps from the usage table; a small front end with tenant-scoped sessions.

## Run it

```bash
uv sync
uv run pytest -q
uv run python -m copilot ci          # reruns retrieval + API attacks, replays model answers, checks the gate
uv run python -m copilot demo        # the terminal walk-through used for the demo video (no model calls)
uv run python -m copilot serve       # http://127.0.0.1:8077/docs (demo keys: copilot.api.demo_key(tenant, role))
COPILOT_MODE=record uv run python -m copilot answers   # re-record model answers (needs the Claude Code CLI)
```

Built with Claude Code as a pair programmer.

MIT licence.
