"""Record real model answers once, replay them any number of times.

`eval --record` keeps every answer the model gave for a labeled set in one JSON
file. Replaying that file runs the whole pipeline (matching, rules, exports)
on real readings without a model: that is the offline demo, and the regression
test that a change to the code did not change any outcome.

An answer is looked up by the text of the request (instructions, schema, text
of the document), not by its images, because page images differ slightly
between machines. The documents of one file are read at the same time, so each
answer also carries which of them it belongs to. After a prompt was reworded the lookup falls back to the
order of the calls.
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from .config import AgentModel
from .llm import LLM, LLMError, Usage, _last, reading_part


def _key(task: str, system: str, content: list[dict], schema: dict) -> str:
    text = [b.get("text", "") for b in content if b["type"] == "text"]
    return hashlib.sha256(json.dumps([task, system, text, schema], sort_keys=True).encode()).hexdigest()[:20]


class Recorder:
    """Passes requests on and keeps the answers. Set `case` before each document."""

    def __init__(self, llm: LLM):
        self.llm = llm
        self.usage = llm.usage
        self.case = ""
        self.cases: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        answer = self.llm.structured(task=task, agent=agent, system=system, content=content, schema=schema)
        with self._lock:
            self.cases.setdefault(self.case, []).append({
                "task": task, "key": _key(task, system, content, schema), "part": reading_part.get(), "model": agent.model,
                "tokens": getattr(_last, "counts", [0, 0, 0, 0]), "answer": answer})
        return answer

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.cases, indent=1, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


class TopUp(Recorder):
    """Replays the cases a recording already holds and asks the model only for the others, so that a set can grow
    without paying for its old documents again. `save` writes both."""

    def __init__(self, llm: LLM, kept: Path):
        super().__init__(llm)
        self.cases = json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else {}
        self.old = set(self.cases)
        self._replay = Replayer(self.cases)
        self._replay.usage = self.usage

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        if self.case not in self.old:
            return super().structured(task=task, agent=agent, system=system, content=content, schema=schema)
        self._replay.case = self.case
        return self._replay.structured(task=task, agent=agent, system=system, content=content, schema=schema)


class Replayer:
    """Answers from a recording. `exact` refuses the fallback on call order."""

    def __init__(self, cases: dict[str, list[dict[str, Any]]], exact: bool = False):
        self.cases = cases
        self.exact = exact
        self.usage = Usage()
        self.case = ""
        self._used: set[tuple[str, int]] = set()
        self._lock = threading.Lock()

    @classmethod
    def load(cls, *paths: Path, exact: bool = False) -> Replayer:
        cases: dict[str, list[dict[str, Any]]] = {}
        for p in paths:
            cases |= json.loads(p.read_text(encoding="utf-8"))
        return cls(cases, exact)

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        key = _key(task, system, content, schema)
        calls = [c for c in enumerate(self.cases.get(self.case, [])) if c[1]["task"] == task and c[1]["part"] == reading_part.get()]
        with self._lock:
            same = [c for c in calls if c[1]["key"] == key]
            fresh = [c for c in same or ([] if self.exact else calls) if (self.case, c[0]) not in self._used]
            found = (fresh or same or [None])[0]
            if found is None:
                raise LLMError("There is no recorded answer for this document. The demo replays readings made earlier; "
                               "connect a model to read your own files.")
            self._used.add((self.case, found[0]))
        call = found[1]
        names = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        self.usage.add(task, dict(zip(names, call["tokens"])), call["model"])
        return json.loads(json.dumps(call["answer"]))
