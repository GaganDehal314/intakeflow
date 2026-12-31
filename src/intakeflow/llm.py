"""Claude access for all agents.

Every agent asks for JSON that matches a schema (structured outputs), so the
rest of the pipeline never parses free text. Backends:

- AnthropicLLM:  Claude API, Amazon Bedrock, or Google Vertex AI (for clients
  that need inference to stay inside their own cloud account).
- ClaudeCodeLLM: development only, through a signed-in Claude Code.
- FakeLLM:       a Python callback, for unit tests.

recordings.py adds recording and replaying real answers.
"""

from __future__ import annotations

import base64
import contextvars
import json
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, Protocol

from .answer_form import MAX_UNIONS, NOTE, Unreadable, restore, unions, unlimited, without_null
from .config import AgentModel, AgentsConfig

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable  # a temporary problem: the document is tried again automatically


# ----------------------------------------------------------------- content


def text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def pdf_block(data: bytes) -> dict:
    return {
        "type": "document",
        "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(data).decode()},
    }


def image_block(data: bytes, media_type: str = "image/png") -> dict:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(data).decode()},
    }


def strict_object(properties: dict[str, Any], title: str | None = None) -> dict:
    """JSON schema object in the shape structured outputs requires."""
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    if title:
        schema["description"] = title
    return schema


def nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


# ----------------------------------------------------------------- usage


class Usage:
    """Token counts, per model. Thread-safe: documents are processed in parallel."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls = 0
        self.by_model: dict[str, list[int]] = {}  # [input, output, cache read, cache write]

    def add(self, task: str, u: Any, model: str = "") -> None:
        g = (lambda k: (u.get(k, 0) if isinstance(u, dict) else getattr(u, k, 0)) or 0) if u is not None else (lambda k: 0)
        counts = [g("input_tokens"), g("output_tokens"), g("cache_read_input_tokens"), g("cache_creation_input_tokens")]
        _last.counts = counts
        for target in {id(x): x for x in (self, _current.get()) if x is not None}.values():
            with target._lock:
                target.calls += 1
                row = target.by_model.setdefault(model, [0, 0, 0, 0])
                for i, n in enumerate(counts):
                    row[i] += n

    def _sum(self, i: int) -> int:
        return sum(r[i] for r in self.by_model.values())

    @property
    def input_tokens(self) -> int:
        return self._sum(0) + self._sum(3)

    @property
    def output_tokens(self) -> int:
        return self._sum(1)

    @property
    def cache_read_tokens(self) -> int:
        return self._sum(2)

    def cost(self, pricing: dict[str, list[float]]) -> float | None:
        """USD at the configured prices; None when a model has no price."""
        total = 0.0
        for model, counts in self.by_model.items():
            if not any(counts):
                continue
            price = pricing.get(model.removeprefix("anthropic."))
            if price is None:
                return None
            total += sum(n * p for n, p in zip(counts, price)) / 1e6
        return round(total, 6)

    def as_dict(self, pricing: dict[str, list[float]] | None = None) -> dict:
        d = {"calls": self.calls, "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
             "cache_read_tokens": self.cache_read_tokens}
        if pricing is not None:
            d["cost_usd"] = self.cost(pricing)
        return d


_last = threading.local()  # .counts: tokens of this thread's latest model call, for recordings
# Which document inside a split file is being read (1, 2 ...; 0 when the file is one document).
reading_part: contextvars.ContextVar[int] = contextvars.ContextVar("intakeflow_part", default=0)
_current: contextvars.ContextVar[Usage | None] = contextvars.ContextVar("intakeflow_usage", default=None)


@contextmanager
def track_usage() -> Iterator[Usage]:
    """Collect the usage of every model call made inside the block (in this thread)."""
    u = Usage()
    token = _current.set(u)
    try:
        yield u
    finally:
        _current.reset(token)


class LLM(Protocol):
    usage: Usage

    def structured(
        self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict
    ) -> dict: ...


# ----------------------------------------------------------------- Anthropic


class AnthropicLLM:
    def __init__(self, cfg: AgentsConfig):
        import anthropic

        self.cfg = cfg
        self.usage = Usage()
        if cfg.provider == "bedrock":
            self.client = anthropic.AnthropicBedrockMantle(aws_region=cfg.aws_region)
        elif cfg.provider == "vertex":
            self.client = anthropic.AnthropicVertex(project_id=cfg.gcp_project_id, region=cfg.gcp_region)
        else:
            self.client = anthropic.Anthropic(max_retries=4)
        # Server-side refusal fallback is a Claude API feature.
        self.use_fallbacks = cfg.provider == "anthropic" and cfg.refusal_fallbacks

    def _model_id(self, model: str) -> str:
        if self.cfg.provider == "bedrock" and not model.startswith("anthropic."):
            return f"anthropic.{model}"
        return model

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        import anthropic

        plain = not unlimited(agent.model) and unions(schema) > MAX_UNIONS
        params: dict[str, Any] = dict(
            model=self._model_id(agent.model),
            max_tokens=agent.max_tokens,
            # Stable per-tenant instructions first so they are cached across documents.
            system=[{"type": "text", "text": system + (NOTE if plain else ""), "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}],
            output_config={"effort": agent.effort, "format": {"type": "json_schema", "schema": without_null(schema) if plain else schema}},
        )
        try:
            if self.use_fallbacks and "haiku" not in agent.model:  # there is no fallback for the small models
                with self.client.beta.messages.stream(
                    **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                ) as stream:
                    msg = stream.get_final_message()
            else:
                with self.client.messages.stream(**params) as stream:
                    msg = stream.get_final_message()
        except anthropic.RateLimitError as e:
            raise LLMError(f"{task}: rate limited after retries ({e.message})", retryable=True) from e
        except anthropic.BadRequestError as e:
            raise LLMError(f"{task}: request rejected ({e.message})") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"{task}: API error {e.status_code} ({e.message})", retryable=e.status_code >= 500) from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"{task}: cannot reach the model API ({e})", retryable=True) from e
        except TypeError as e:
            if "authentication" in str(e):
                raise LLMError(
                    f"{task}: no model credentials. Set ANTHROPIC_API_KEY (or configure agents.provider "
                    "bedrock/vertex with cloud credentials)"
                ) from e
            raise

        self.usage.add(task, getattr(msg, "usage", None), agent.model)
        if msg.stop_reason == "refusal":
            raise LLMError(f"{task}: model declined the request")
        if msg.stop_reason == "schema_enforcement_failed":
            raise LLMError(f"{task}: the answer did not match the expected structure", retryable=True)
        if msg.stop_reason == "max_tokens":
            raise LLMError(f"{task}: output hit max_tokens ({agent.max_tokens}); raise it in agents config")
        text = next((b.text for b in msg.content if b.type == "text"), None)
        if text is None:
            raise LLMError(f"{task}: no text block in response")
        answer = json.loads(text)
        if not plain:
            return answer
        try:
            return restore(schema, answer)
        except Unreadable as e:
            raise LLMError(f"{task}: the answer did not match the expected structure ({e})", retryable=True) from e


# ----------------------------------------------------------------- Claude Code (development)


class ClaudeCodeLLM:
    """Development backend: runs each agent request through the local `claude`
    CLI (Claude Code, signed in with a subscription) in headless mode.

    The request is identical to the API path - same system prompt, same content
    blocks (PDFs and images as base64), same JSON schema - so results carry over
    when switching `agents.provider` to `anthropic`. Not for production: a
    product serving clients must use an API key (or Bedrock/Vertex).
    """

    def __init__(self, cfg: AgentsConfig, binary: str = "claude", timeout: int = 1800):
        import shutil

        self.cfg = cfg
        self.usage = Usage()
        self.binary = shutil.which(binary) or binary
        self.timeout = timeout

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        import os
        import subprocess

        line = json.dumps({"type": "user", "message": {"role": "user", "content": content}})
        cmd = [
            self.binary, "-p",
            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--model", agent.model, "--effort", agent.effort,
            "--tools", "",  # pure model call: no file, shell or web tools
            "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "",
            "--system-prompt", system,
            "--json-schema", json.dumps(schema),
        ]
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # use the signed-in subscription
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(agent.max_tokens)
        try:
            proc = subprocess.run(cmd, input=line, capture_output=True, text=True, timeout=self.timeout, env=env, check=False)
        except subprocess.TimeoutExpired as e:
            raise LLMError(f"{task}: claude CLI timed out after {self.timeout}s", retryable=True) from e
        except FileNotFoundError as e:
            raise LLMError(f"{task}: claude CLI not found; install Claude Code or use provider: anthropic") from e
        result = None
        for raw in proc.stdout.splitlines():
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "result":
                result = ev
        if result is None:
            raise LLMError(f"{task}: claude CLI returned no result (exit {proc.returncode}): {proc.stderr.strip()[-400:]}")
        self.usage.add(task, result.get("usage"), agent.model)
        if result.get("is_error") or result.get("structured_output") is None:
            raise LLMError(f"{task}: claude CLI error: {str(result.get('result') or result.get('subtype'))[:400]}")
        return result["structured_output"]


# ----------------------------------------------------------------- test doubles


class FakeLLM:
    def __init__(self, handler: Callable[[str, str, list[dict], dict], dict]):
        self.handler = handler
        self.usage = Usage()
        self.calls: list[str] = []

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        self.calls.append(task)
        self.usage.add(task, None, agent.model)
        return self.handler(task, system, content, schema)


def build_llm(cfg: AgentsConfig) -> LLM:
    return ClaudeCodeLLM(cfg) if cfg.provider == "claude_code" else AnthropicLLM(cfg)
