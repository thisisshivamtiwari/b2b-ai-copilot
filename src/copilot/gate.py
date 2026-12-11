"""Check results/*.json against evals/gate.yaml."""

import json
import operator

import yaml

from .data import ROOT

OPS = {"==": operator.eq, ">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}


def _get(obj, path: str):
    for part in path.split("/"):
        obj = obj[part]
    return obj


def check() -> list[tuple[str, bool, object, object]]:
    rules = yaml.safe_load((ROOT / "evals" / "gate.yaml").read_text())["rules"]
    out = []
    for r in rules:
        res = json.loads((ROOT / "results" / r["file"]).read_text())
        got = _get(res, r["path"])
        bound = _get(res, r["value"]) if isinstance(r["value"], str) else r["value"]
        out.append((r["name"], OPS[r["op"]](got, bound), got, bound))
    return out
