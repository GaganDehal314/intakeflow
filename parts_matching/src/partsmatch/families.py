"""Part families: one file of instructions each (families/*.yaml).

A family file holds what somebody who knows the product knows: which characteristics decide the item, how the trade
abbreviates them, what silence means, and what to ask when something is missing. People read it, the code follows it,
and the model gets its text when it has to choose. A company can replace a file, or add a family, by putting a file
of the same shape into its own `families` folder. Reviewers' instructions (feedback.py) are laid on top.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent / "families"


@dataclass
class Phrase:
    """A word or phrase and what it means. Longer ones are read first."""

    say: str
    means: dict[str, Any]
    source: str = ""  # id of the reviewer's instruction it came from
    customer: str = ""  # only for this customer
    pattern: re.Pattern[str] = field(init=False, repr=False)
    first: str = field(init=False, repr=False)
    needs: set[str] = field(default_factory=set, repr=False)  # its words written out, to find them in any order

    def __post_init__(self) -> None:
        words = [re.escape(w) for w in re.split(r"[\s-]+", self.say.strip().upper()) if w]
        words = [re.sub(r"(?<=[A-Z]{2}[A-RT-Z])S$", "S?", w) for w in words]  # CLIPS is also written CLIP
        body = r"[\s-]*".join(words) if len(words) > 1 and all(len(w) > 1 for w in words) else r"[\s-]+".join(words)
        plural = "S?" if re.search(r"[A-Z]{2,}[A-RT-Z]$", self.say.upper()) else ""  # NIPPLES, NYLOCKS
        self.pattern = re.compile(rf"(?<![A-Z0-9])(?<!\d\.){body}{plural}(?![A-Z0-9])(?!\.\d)")
        self.first = re.split(r"[\s-]+", self.say.strip().upper().lstrip("-"))[0]
        self.first = re.sub(r"(?<=[A-Z]{2}[A-RT-Z])S$", "", self.first)

    def find(self, text: str) -> re.Match[str] | None:
        return self.pattern.search(text) if self.first in text else None  # most phrases are not there: look before searching


@dataclass
class Family:
    name: str
    title: str
    reads: str  # which size reader applies (sizes.py)
    looks_like: str
    instructions: str
    facts: dict[str, dict[str, Any]]
    assume: list[dict[str, Any]]
    names: list[Phrase]
    weak_names: list[Phrase]
    words: list[Phrase]
    ignore: list[Phrase]
    must_have: list[str] = field(default_factory=list)  # without these no description settles an item; 'number|bore' means either
    never_together: list[dict[str, list[str]]] = field(default_factory=list)  # values no real product combines: black and stainless

    def lacks(self, facts: dict[str, Any]) -> list[str]:
        return [m.split("|")[0] for m in self.must_have if not any(facts.get(x) for x in m.split("|"))]

    def impossible(self, one: dict[str, Any], other: dict[str, Any]) -> list[str]:
        """Facts of `one` that cannot be true of a part with the facts of `other`."""
        return sorted({f for rule in self.never_together for f, values in rule.items() for g, clash in rule.items()
                       if f != g and one.get(f) in values and other.get(g) in clash})

    def rivals(self, fact: str, facts: dict[str, Any]) -> list[str]:
        return [g for rule in self.never_together if fact in rule for g, clash in rule.items() if g != fact and facts.get(g) in clash]

    def label(self, fact: str) -> str:
        return self.facts.get(fact, {}).get("label", fact.replace("_", " "))

    def describe(self, facts: dict[str, Any]) -> str:
        """The item in this family's standard wording, from the facts that are known."""
        out = []
        for part in self.looks_like.split(", "):
            keys = re.findall(r"\{(\w+)\}", part)
            if keys and not any(facts.get(k) for k in keys):
                continue
            text = re.sub(r"\{(\w+)\}", lambda m: str(facts.get(m[1]) or ""), part)
            if any(facts.get(k) in (None, "") for k in keys):
                text = re.sub(r"\s+x\s+(?=\s|$)|-(?=\s|$)|^\s*[-x]\s", " ", text)
            out.append(" ".join(text.split()))
        return ", ".join(x for x in out if x)


@dataclass
class Rulebook:
    families: dict[str, Family]
    noise: set[str]
    brands: dict[str, str]
    shared: list[Phrase]
    general_names: list[tuple[Phrase, list[str]]]
    short: dict[str, str] = field(default_factory=dict)
    ask_always: list[dict[str, Any]] = field(default_factory=list)  # reviewers' "always ask" instructions
    notes: list[dict[str, Any]] = field(default_factory=list)  # reviewers' instructions in their own words

    def names(self) -> Iterable[tuple[Family, Phrase, bool]]:
        for f in self.families.values():
            for p in f.names:
                yield f, p, False
            for p in f.weak_names:
                yield f, p, True


def _phrases(rows: list[dict[str, Any]], key: str = "say") -> list[Phrase]:
    out = [Phrase(str(s), dict(r.get("means") or {})) for r in rows for s in r.get(key, [])]
    return sorted(out, key=lambda p: -len(p.say))


def _family(raw: dict[str, Any], shared: list[Phrase]) -> Family:
    names = [{"means": {**({"kind": n["kind"]} if n.get("kind") else {}), **n.get("also", {})}, "say": n.get("say", []),
              "weak": n.get("say_if_nothing_else", [])} for n in raw["names"]]
    words = _phrases(raw.get("words", []))
    own = {p.say for p in words}
    words = sorted(words + [p for p in shared if p.say not in own and set(p.means) <= set(raw["facts"])], key=lambda p: -len(p.say))
    unknown = {k for r in raw.get("words", []) for k in r["means"]} - set(raw["facts"])
    if unknown:
        raise ValueError(f"family {raw['family']}: words use facts that are not listed under facts: {sorted(unknown)}")
    unknown = {k for r in raw.get("never_together", []) for k in r} - set(raw["facts"])
    if unknown:
        raise ValueError(f"family {raw['family']}: never_together uses facts that are not listed under facts: {sorted(unknown)}")
    return Family(raw["family"], raw["name"], raw["reads"], raw["looks_like"], raw["instructions"], raw["facts"], raw.get("assume", []),
                  _phrases(names), _phrases(names, "weak"), words, sorted((Phrase(str(s), {}) for s in raw.get("ignore", [])), key=lambda p: -len(p.say)), raw["must_have"], raw.get("never_together", []))


def load_rulebook(folder: Path | None = None) -> Rulebook:
    """The built-in families, with files of the same name in `folder` taking their place."""
    files = {p.name: p for p in sorted(HERE.glob("*.yaml"))}
    if folder and folder.exists():
        files |= {p.name: p for p in sorted(folder.glob("*.yaml"))}
    raw = {n: yaml.safe_load(p.read_text(encoding="utf-8")) for n, p in files.items()}
    s = raw.pop("_shared.yaml")
    shared = _phrases(s["words"])
    fams = [_family(r, shared) for r in raw.values()]
    return Rulebook({f.name: f for f in fams}, {str(x) for x in s["ignore"]}, {str(k): str(v) for k, v in s["brands"].items()}, shared,
                    [(Phrase(str(w), {}), list(g["families"])) for g in s["general_names"] for w in g["say"]],
                    {str(k): str(v) for k, v in s.get("short", {}).items()})
