"""Claude access for all agents.

Every agent asks for JSON that matches a schema (structured outputs), so the
rest of the pipeline never parses free text. Three backends:

- AnthropicLLM: Claude API, Amazon Bedrock, or Google Vertex AI (for clients
  that need inference to stay inside their own cloud account).
- ReplayLLM:    answers from responses recorded earlier (regression tests for a
  tenant's config without spending tokens).
- FakeLLM:      a Python callback, for unit tests.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from .config import AgentModel, AgentsConfig

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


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


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    by_task: dict[str, int] = field(default_factory=dict)

    def add(self, task: str, u: Any) -> None:
        self.calls += 1
        if u is None:
            return
        g = (lambda k: u.get(k, 0) or 0) if isinstance(u, dict) else (lambda k: getattr(u, k, 0) or 0)
        self.input_tokens += g("input_tokens") + g("cache_creation_input_tokens")
        self.output_tokens += g("output_tokens")
        self.cache_read_tokens += g("cache_read_input_tokens")
        self.by_task[task] = self.by_task.get(task, 0) + g("output_tokens")

    def as_dict(self) -> dict:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
        }


class LLM(Protocol):
    usage: Usage

    def structured(
        self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict
    ) -> dict: ...


def _cache_key(task: str, system: str, content: list[dict], schema: dict) -> str:
    h = hashlib.sha256()
    h.update(task.encode())
    h.update(system.encode())
    h.update(json.dumps(content, sort_keys=True).encode())
    h.update(json.dumps(schema, sort_keys=True).encode())
    return h.hexdigest()[:24]


# ----------------------------------------------------------------- Anthropic


class AnthropicLLM:
    def __init__(self, cfg: AgentsConfig, record_dir: Path | None = None):
        import anthropic

        self.cfg = cfg
        self.usage = Usage()
        self.record_dir = record_dir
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

        params: dict[str, Any] = dict(
            model=self._model_id(agent.model),
            max_tokens=agent.max_tokens,
            # Stable per-tenant instructions first so they are cached across documents.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}],
            output_config={"effort": agent.effort, "format": {"type": "json_schema", "schema": schema}},
        )
        try:
            if self.use_fallbacks:
                with self.client.beta.messages.stream(
                    **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                ) as stream:
                    msg = stream.get_final_message()
            else:
                with self.client.messages.stream(**params) as stream:
                    msg = stream.get_final_message()
        except anthropic.RateLimitError as e:
            raise LLMError(f"{task}: rate limited after retries ({e.message})") from e
        except anthropic.BadRequestError as e:
            raise LLMError(f"{task}: request rejected ({e.message})") from e
        except anthropic.APIStatusError as e:
            raise LLMError(f"{task}: API error {e.status_code} ({e.message})") from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"{task}: cannot reach the model API ({e})") from e
        except TypeError as e:
            if "authentication" in str(e):
                raise LLMError(
                    f"{task}: no model credentials. Set ANTHROPIC_API_KEY (or configure agents.provider "
                    "bedrock/vertex with cloud credentials)"
                ) from e
            raise

        self.usage.add(task, getattr(msg, "usage", None))
        if msg.stop_reason == "refusal":
            raise LLMError(f"{task}: model declined the request")
        if msg.stop_reason == "max_tokens":
            raise LLMError(f"{task}: output hit max_tokens ({agent.max_tokens}); raise it in agents config")
        text = next((b.text for b in msg.content if b.type == "text"), None)
        if text is None:
            raise LLMError(f"{task}: no text block in response")
        data = json.loads(text)
        if self.record_dir:
            self.record_dir.mkdir(parents=True, exist_ok=True)
            key = _cache_key(task, system, content, schema)
            (self.record_dir / f"{task}-{key}.json").write_text(json.dumps(data, indent=2))
        return data


# ----------------------------------------------------------------- Claude Code (development)


class ClaudeCodeLLM:
    """Development backend: runs each agent request through the local `claude`
    CLI (Claude Code, signed in with a subscription) in headless mode.

    The request is identical to the API path - same system prompt, same content
    blocks (PDFs and images as base64), same JSON schema - so results carry over
    when switching `agents.provider` to `anthropic`. Not for production: a
    product serving clients must use an API key (or Bedrock/Vertex).
    """

    def __init__(self, cfg: AgentsConfig, record_dir: Path | None = None, binary: str = "claude", timeout: int = 900):
        import shutil

        self.cfg = cfg
        self.usage = Usage()
        self.record_dir = record_dir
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
        try:
            proc = subprocess.run(cmd, input=line, capture_output=True, text=True, timeout=self.timeout, env=env)
        except subprocess.TimeoutExpired as e:
            raise LLMError(f"{task}: claude CLI timed out after {self.timeout}s") from e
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
        self.usage.add(task, result.get("usage"))
        if result.get("is_error") or result.get("structured_output") is None:
            raise LLMError(f"{task}: claude CLI error: {str(result.get('result') or result.get('subtype'))[:400]}")
        data = result["structured_output"]
        if self.record_dir:
            self.record_dir.mkdir(parents=True, exist_ok=True)
            (self.record_dir / f"{task}-{_cache_key(task, system, content, schema)}.json").write_text(json.dumps(data, indent=2))
        return data


# ----------------------------------------------------------------- test doubles


class ReplayLLM:
    def __init__(self, record_dir: Path):
        self.record_dir = record_dir
        self.usage = Usage()

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        key = _cache_key(task, system, content, schema)
        path = self.record_dir / f"{task}-{key}.json"
        if not path.exists():
            raise LLMError(f"{task}: no recorded response {path.name}")
        self.usage.add(task, None)
        return json.loads(path.read_text())


class FakeLLM:
    def __init__(self, handler: Callable[[str, str, list[dict], dict], dict]):
        self.handler = handler
        self.usage = Usage()
        self.calls: list[str] = []

    def structured(self, *, task: str, agent: AgentModel, system: str, content: list[dict], schema: dict) -> dict:
        self.calls.append(task)
        self.usage.add(task, None)
        return self.handler(task, system, content, schema)


def build_llm(cfg: AgentsConfig, data_dir: Path, record: bool = False) -> LLM:
    if cfg.provider == "replay":
        return ReplayLLM(data_dir / "recordings")
    if cfg.provider == "claude_code":
        return ClaudeCodeLLM(cfg, record_dir=(data_dir / "recordings") if record else None)
    return AnthropicLLM(cfg, record_dir=(data_dir / "recordings") if record else None)
