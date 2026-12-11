"""A small BM25 index. Deterministic and dependency-free, so the isolation results don't depend on an embedding model.

`search(..., allow=...)` filters before ranking: documents the caller may not see are never scored. That is the
difference between pre-filtering and the common post-filter (rank everything, then drop what the caller can't see).
"""

import math
import re
from collections import Counter
from collections.abc import Callable, Iterable

from .data import Doc

STOP = set(
    "a an and are as at be but by can do does for from give has have how i if in is it its me my of on or our per "
    "should so that the their them there they this to up us was we what when where which who why will with you your "
    "any much many".split()
)


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP]


class BM25:
    def __init__(self, docs: Iterable[Doc], k1: float = 1.4, b: float = 0.75):
        self.docs = list(docs)
        self.k1, self.b = k1, b
        self.tf = [Counter(tokens(f"{d.title} {d.text}")) for d in self.docs]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = sum(self.len) / max(len(self.len), 1)
        df = Counter(t for c in self.tf for t in c)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def score(self, i: int, query: list[str]) -> float:
        tf, norm = self.tf[i], self.k1 * (1 - self.b + self.b * self.len[i] / self.avg)
        return sum(self.idf.get(t, 0.0) * tf[t] * (self.k1 + 1) / (tf[t] + norm) for t in query if tf[t])

    def search(self, query: str, k: int, allow: Callable[[Doc], bool] | None = None) -> list[Doc]:
        q = tokens(query)
        scored = [(self.score(i, q), i) for i, d in enumerate(self.docs) if allow is None or allow(d)]
        scored = [(s, i) for s, i in scored if s > 0]
        scored.sort(key=lambda x: (-x[0], self.docs[x[1]].id))
        return [self.docs[i] for _, i in scored[:k]]
