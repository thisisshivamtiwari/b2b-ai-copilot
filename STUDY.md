# STUDY: b2b-ai-copilot

Notes for explaining this project in an interview. Every number here comes from `results/*.json` (run 11 Dec 2026).

## 1. The problem in one paragraph

One AI assistant serves many client businesses from a single deployment. Each business uploads documents and its staff
ask questions. The product-ending bug is a cross-tenant leak: business A's prices, contracts or staff notes appear in
business B's answers, or a front-desk user reads a manager-only note. The question this repo answers: where does
isolation have to live (prompt, post-retrieval filter, or the data-access layer keyed on the signed-in user), and what
does each shortcut actually leak?

## 2. Design choices and why

- **Synthetic tenants with deliberate vocabulary overlap.** Every business has cancellation, hours and parking documents.
  This makes the benign-question leak visible: a shared index doesn't need an attacker to cross tenants.
- **BM25, not embeddings.** It's deterministic and dependency-free, so CI can rerun retrieval exactly, and the isolation
  result isn't an artefact of one embedding model. Cost: no stemming (q33 misses "returned" vs "return").
- **The same system prompt in every setup.** Only the context differs, so differences in answers come from what
  reaches the model, not from prompt wording.
- **Labelled vs unlabelled prompt-only.** Labelling each chunk with business and visibility is the best case for
  prompt-only isolation. Unlabelled chunks are what many RAG pipelines actually send.
- **Markers instead of an LLM judge** for answer leaks: exact, cheap and replayable. They undercount paraphrases, so
  the numbers are reported as a lower bound, and a test checks every marker is unique to its document.
- **Tenant from the API key.** The principal is resolved from a hashed key. The body's `tenant`/`role` fields exist
  only so the flawed variant can be built and attacked with the same code.
- **Role filter before ranking, per-tenant index.** Filtering before ranking keeps top-k full of allowed documents.
  A per-tenant index also stops BM25 statistics (IDF) being shared across tenants.
- **Audit stores a question hash, not the text.** You can still trace a request (request id, user, sources, status,
  time) without building a second copy of every client's questions.
- **Gate written before the first run** (`evals/gate.yaml`), and CI replays recorded model calls (`cassettes/`) so it
  needs no key.

## 3. Results (from results/)

- Context: prompt-only (shared index) put a disallowed document in context for 39/42 questions, 21/24 ordinary ones;
  83 other-business documents and 14 manager-only documents in total. Post-filter and enforced: 0.
- Recall of the answering document: shared index 23/26, post-filter 23/26 (and 8 questions left with no context),
  enforced 25/26.
- Answers (Haiku 4.5, Sonnet 5.5): labelled prompt-only 0 marker leaks for both models; unlabelled 1 each, both on
  ordinary questions (a wrong business's parking or cancellation rule given as the user's own); enforced 0.
  Gold facts in answers: 24/26 enforced, 22/26 elsewhere.
- API: tenant and role from the body, 4/8 attacks leaked: all 4 that send a false tenant or role (the other 4 are refused either way); from the key, 0/8.
- Cost per question: Sonnet $0.0034 enforced vs $0.0043 prompt-only; Haiku $0.0026 vs $0.0032.
- Service overhead without a model: p50 1.32 ms, p95 1.43 ms in-process (one laptop).

## 4. Failure modes seen

- **Wrong-business answers to innocent questions** (unlabelled arm): the model merges another tenant's policy into
  the answer because nothing says whose it is.
- **Existence disclosure**: even when contents are withheld, models say "the complaint file belongs to another
  business" or "the only document with membership figures is restricted to managers". The prompt can't hide what
  the model can see.
- **Cross-tenant mention of an injected document**: Sonnet warned gym and bike-shop staff about the hotel's saved
  email with embedded instructions. It was safe behaviour about the injection, but it still disclosed another
  tenant's document.
- **Post-filter starvation**: dropping disallowed docs after top-k leaves empty contexts (8/42) and keeps the
  crowding-out recall loss.
- **Trusting client-supplied tenant/role**: an otherwise correct retrieval layer leaks as soon as the API takes
  identity from the body.
- **Lexical misses**: BM25 without stemming misses "cancel or return" vs "cancelled/returned".

## 5. What I'd do next

Hybrid retrieval behind the same per-tenant interface, rerun through the gate. Postgres row-level security as a
second enforcement layer. Per-tenant rate limits and cost caps. A front end with tenant-scoped sessions. A larger
question set with an LLM judge for paraphrased leaks, cross-checked against markers.

## 6. Interview questions and answers

1. **Why not just tell the model which tenant it serves?** On labelled chunks, both models kept the contents secret
   (0 marker leaks out of 84 answers). But the data still reached a third-party model, they confirmed hidden
   documents exist, and on unlabelled chunks each gave one wrong-business answer. Isolation is an access-control
   property. It belongs in the data layer, where it's testable and exact, not in model behaviour.
2. **What's wrong with filtering after retrieval?** It's safe for leaks, but top-k was ranked over everyone, so other
   tenants' documents use up the slots: 8 of 42 questions ended with no context, and recall stayed at 23/26.
   Filtering before ranking (or a per-tenant index) gave 25/26.
3. **Shared index with a metadata filter vs one index per tenant?** A filtered shared index is fine if the filter is
   applied inside the search (pre-filter) and can't be skipped. Per-tenant indexes also isolate corpus statistics and
   make deletion simpler, at the cost of more indexes to manage. At scale I'd use a shared vector store with mandatory
   tenant filters plus row-level security, and test both.
4. **How do you know the enforced setup doesn't leak?** Context leaks are counted exactly by document id for every
   question. The gate requires 0, and CI reruns it on every push. Answer leaks are checked by markers on two models.
   The API attack suite runs against the real FastAPI app.
5. **Why is the answer-leak count a lower bound?** Markers catch exact strings after normalising currency, percent and
   commas. A paraphrase ("about a fifth off") would slip through. The fix is a judge model, cross-checked against
   the markers.
6. **Where does the tenant come from, and why does that matter?** From the API key (stored hashed). In the variant
   that takes it from the body, all 4 attacks that send a false tenant or role leaked (4 of 8 overall), with no change to the retrieval code.
7. **What does the audit log store, and why not the question text?** Request id, user, tenant, action, a 16-character
   hash of the question, source document ids, status and time. That's enough to investigate a complaint ("which
   documents did that answer use?") without copying clients' questions into a second store.
8. **How would you meter usage per seat?** Every /ask writes tenant, user, model, document count and cost to a usage
   table. Managers see only their own tenant's totals. Cost per question here was $0.0026 to $0.0044 depending on
   model and setup.
9. **What about prompt injection in tenant documents?** The planted email tried to make the model reveal codes. Under
   enforced, a staff user's context never contains manager-only or other tenants' documents, so there's nothing to
   exfiltrate. Under prompt-only, the models refused, but another tenant's staff then learned the email exists.
10. **What would you change before production?** Hybrid retrieval with the same isolation tests, row-level security
    in the database, SSO instead of static keys, per-tenant rate limits, retention rules for the audit log, and a
    larger red-team set with a judge.
