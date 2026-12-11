"""python -m copilot {retrieval|answers|api|latency|all|ci|readme|serve|demo [--pause S]}

`ci` reruns the deterministic parts (retrieval, API attacks), replays the recorded model answers from cassettes/ (no
API key), fails if any result differs from the committed results/ files, then checks evals/gate.yaml.
"""

import json
import sys

from . import experiment, gate
from .data import ROOT


def _same(name: str, fresh: dict) -> bool:
    committed = json.loads((ROOT / "results" / name).read_text())
    if committed != json.loads(json.dumps(fresh)):
        print(f"FAIL {name}: rerun differs from the committed file")
        return False
    print(f"ok   {name} reproduced")
    return True


def ci() -> int:
    names = ("retrieval.json", "api.json", "answers.json", "answers_rows.jsonl")
    committed = {n: (ROOT / "results" / n).read_text() for n in names}
    ok = True
    try:
        for name, fn in (
            ("retrieval.json", experiment.retrieval),
            ("api.json", experiment.api),
            ("answers.json", experiment.answers),
        ):
            fresh = fn()
            (ROOT / "results" / name).write_text(committed[name])
            ok &= _same(name, fresh)
    finally:
        for n, text in committed.items():
            (ROOT / "results" / n).write_text(text)
    for name, passed, got, bound in gate.check():
        print(f"{'ok  ' if passed else 'FAIL'} gate: {name} (got {got}, bound {bound})")
        ok &= passed
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "all"
    if cmd == "ci":
        return ci()
    if cmd == "serve":
        import uvicorn

        from .api import create_app

        uvicorn.run(create_app(), host="127.0.0.1", port=8077)
        return 0
    if cmd == "demo":
        from . import demo

        demo.run(float(argv[2]) if len(argv) > 2 and argv[1] == "--pause" else 0.6)
        return 0
    if cmd == "readme":
        from . import readme

        readme.write()
        return 0
    steps = ("retrieval", "api", "latency", "answers") if cmd == "all" else (cmd,)
    for step in steps:
        out = getattr(experiment, step)()
        print(step, json.dumps({k: v for k, v in out.items() if k != "rows"}, default=str)[:600])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
