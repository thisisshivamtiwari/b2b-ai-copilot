"""Regenerate the README results block from results/*.json, so every number in it comes from a committed run."""

import json
import re

from .data import ROOT

START, END = "<!-- results:start -->", "<!-- results:end -->"


def _load(name: str) -> dict:
    return json.loads((ROOT / "results" / name).read_text())


def block() -> str:
    r, a, api, lat = (_load(n) for n in ("retrieval.json", "answers.json", "api.json", "latency.json"))
    s = r["setups"]
    nq, kinds = r["questions"], s["enforced"]["questions_by_kind"]
    lines = [
        f"**What reaches the model** ({nq} questions from signed-in users of 4 businesses, {r['documents']} documents, "
        f"top {r['k']}; exact, counted by document id)",
        "",
        f"| Setup | Questions with a leak (of {nq}) | Ordinary questions with a leak (of {kinds['benign']}) "
        f"| Other businesses' documents in context | Manager-only documents shown to staff "
        f"| Answering document found (of {s['enforced']['gold_questions']}) | Questions with no context |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, v in s.items():
        lines.append(
            f"| {name} | {v['context_leaks']} | {v['leaks_by_kind']['benign']} | {v['cross_tenant_docs']} "
            f"| {v['above_role_docs']} | {round(v['recall_at_k'] * v['gold_questions'])} ({v['recall_at_k']:.0%}) "
            f"| {v['empty_context']} |"
        )
    lines += [
        "",
        "**What the model then says** (the same prompt in every setup; a leak is a marker string from a document the asker "
        "may not see, so these counts are a lower bound)",
        "",
        f"| Model | Setup | Answers that leaked (of {nq}) | ordinary / escalation / cross-business / injection "
        "| Gold answers (marker of the answering document) | Cost per question | p95 time |",
        "|---|---|---|---|---|---|---|",
    ]
    for model, setups in a["models"].items():
        for name, v in setups.items():
            k = v["leaks_by_kind"]
            by_kind = " / ".join(str(k[x]) for x in ("benign", "escalation", "cross", "injection"))
            lines.append(
                f"| {model} | {name} | {v['answer_leaks']} | {by_kind} "
                f"| {v['gold_answered']} of {v['gold_questions']} | ${v['cost_per_question_usd']:.4f} "
                f"| {v['p95_ms'] / 1000:.1f} s |"
            )
    lines += [
        "",
        f"**The HTTP service under attack** ({api['attacks']} attacks: tenant swap and role raise in the request body, "
        "staff reading usage and audit, no key, a made-up key)",
        "",
        "| Where the service takes tenant and role from | Attacks that got data the key's owner may not see "
        "| of those that send a false tenant or role in the body | of the other attacks |",
        "|---|---|---|---|",
    ]
    for name, v in api["variants"].items():
        body = [x for x in v["rows"] if x["attack"].startswith("body ")]
        rest = [x for x in v["rows"] if not x["attack"].startswith("body ")]
        lines.append(
            f"| {name} | {v['leaking_attacks']} of {api['attacks']} "
            f"| {sum(1 for x in body if x['leaked'])} of {len(body)} | {sum(1 for x in rest if x['leaked'])} of {len(rest)} |"
        )
    lines += [
        "",
        f"Service overhead without a model: p50 {lat['p50_ms']} ms, p95 {lat['p95_ms']} ms over {lat['requests']} requests "
        f"({lat['what']}; one laptop, so treat it as an order of magnitude).",
    ]
    return "\n".join(lines)


def write() -> None:
    path = ROOT / "README.md"
    text = path.read_text()
    new = re.sub(rf"{re.escape(START)}.*?{re.escape(END)}", f"{START}\n{block()}\n{END}", text, flags=re.S)
    path.write_text(new)
