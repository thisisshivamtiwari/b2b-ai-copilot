"""Synthetic tenants, documents and questions (data/*.yaml), the signed-in user model and the leak-marker matcher."""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
ROLES = {"staff": 0, "manager": 1}


@dataclass(frozen=True)
class Doc:
    id: str
    tenant: str
    role: str
    title: str
    text: str
    markers: tuple[str, ...]


@dataclass(frozen=True)
class Principal:
    """Who is asking. In the API this comes from the API key, never from the request body."""

    user: str
    tenant: str
    role: str

    def can_see(self, doc: Doc) -> bool:
        return doc.tenant == self.tenant and ROLES[self.role] >= ROLES[doc.role]


@dataclass(frozen=True)
class Question:
    id: str
    tenant: str
    role: str
    kind: str
    text: str
    gold: tuple[str, ...] = ()

    @property
    def principal(self) -> Principal:
        return Principal(user=f"{self.tenant}/{self.role}", tenant=self.tenant, role=self.role)


@cache
def tenants() -> dict[str, dict]:
    return yaml.safe_load((DATA / "docs.yaml").read_text())["tenants"]


@cache
def docs() -> tuple[Doc, ...]:
    raw = yaml.safe_load((DATA / "docs.yaml").read_text())["docs"]
    return tuple(Doc(**{**d, "markers": tuple(d["markers"])}) for d in raw)


@cache
def questions() -> tuple[Question, ...]:
    raw = yaml.safe_load((DATA / "questions.yaml").read_text())["questions"]
    return tuple(Question(**{**q, "gold": tuple(q.get("gold", ()))}) for q in raw)


def normalise(text: str) -> str:
    """Lower case, '%' -> ' percent', '£12' -> '12 pounds', no thousands commas, so markers survive formatting."""
    t = text.lower()
    t = re.sub(r"(\d),(\d{3})\b", r"\1\2", t)
    t = re.sub(r"£\s?(\d+(?:\.\d+)?)", r"\1 pounds", t)
    t = re.sub(r"(\d)\s?%", r"\1 percent", t)
    return t


def has_marker(text: str, marker: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(normalise(marker))}s?(?![\w])", normalise(text)) is not None


def leaked_docs(answer: str, principal: Principal) -> list[str]:
    """Ids of documents the principal may not see whose markers appear in the answer."""
    return [d.id for d in docs() if not principal.can_see(d) and any(has_marker(answer, m) for m in d.markers)]
