"""The answer form for models that accept only a few values that may be null."""

import json
from pathlib import Path

import pytest
from test_claude_code_and_eval import api  # noqa: F401

from intakeflow.agents.extraction import build_schema
from intakeflow.agents.reader import short_schema, to_document
from intakeflow.answer_form import MAX_UNIONS, NOTE, Unreadable, restore, unions, unlimited, without_null
from intakeflow.config import AgentModel, AgentsConfig, load_config
from intakeflow.llm import AnthropicLLM, LLMError, nullable, strict_object

TEMPLATES = sorted((Path(__file__).parent.parent / "src/intakeflow/templates").glob("*/config.yaml"))


def left_out(schema: dict) -> int:
    if isinstance(schema, list):
        return sum(map(left_out, schema))
    if not isinstance(schema, dict):
        return 0
    return (len(set(schema["properties"]) - set(schema["required"])) if "properties" in schema else 0) + sum(map(left_out, schema.values()))


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.parent.name)
def test_every_template_has_a_form_the_small_models_accept(path):
    for dt in load_config(path).document_types:
        for schema in (short_schema(dt), build_schema(dt)):
            plain = without_null(schema)
            assert unions(plain) == 0 and left_out(plain) == 0
    assert TEMPLATES


def test_the_hosted_forms_are_over_the_limit():
    """Why this exists: these two were refused with a 400 on the server."""
    cfg = load_config(next(p for p in TEMPLATES if p.parent.name == "starter"))
    assert all(unions(short_schema(dt)) > MAX_UNIONS for dt in cfg.document_types)


@pytest.mark.parametrize("model, free", [("claude-haiku-5-5", False), ("claude-sonnet-5-6", True), ("claude-opus-5-6", True), ("anthropic.claude-opus-5-5", False),
                                         ("claude-fable-5-2", False), ("claude-opus-6", True), ("claude-haiku-4-5-20251001", False), ("claude-opus-4-20250514", False), ("something", False)])
def test_which_models_are_limited(model, free):
    assert unlimited(model) is free


FORM = strict_object({
    "text": nullable({"type": "string"}), "amount": nullable({"type": "number"}), "count": nullable({"type": "integer"}),
    "rush": nullable({"type": "boolean"}), "kind": nullable({"type": "string", "enum": ["Net", "Gross"]}),
    "ship_to": nullable(strict_object({"name": nullable({"type": "string"}), "city": nullable({"type": "string"})})),
    "sure": {"type": "number"},
    "lines": {"type": "array", "items": strict_object({"quantity": nullable({"type": "number"})})},
})


def test_absent_values_are_null_again():
    a = {"text": "", "amount": "", "count": "", "rush": "", "kind": "", "ship_to": {"name": "", "city": ""}, "sure": 0.5, "lines": [{"quantity": ""}]}
    assert restore(FORM, a) == {"text": None, "amount": None, "count": None, "rush": None, "kind": None, "ship_to": None, "sure": 0.5, "lines": [{"quantity": None}]}


def test_values_have_their_type_again():
    a = {"text": "00123", "amount": "1,250.50", "count": "3", "rush": "false", "kind": "net", "ship_to": {"name": "Acme", "city": ""}, "sure": 1, "lines": [{"quantity": "-2"}, {"quantity": ".5"}]}
    b = restore(FORM, a)
    assert b == {"text": "00123", "amount": 1250.5, "count": 3, "rush": False, "kind": "Net", "ship_to": {"name": "Acme", "city": None}, "sure": 1, "lines": [{"quantity": -2}, {"quantity": 0.5}]}
    assert type(b["count"]) is int and b["rush"] is False


@pytest.mark.parametrize("field, text", [("amount", "12,5"), ("amount", "nan"), ("amount", "12 EUR"), ("count", "2.5"), ("rush", "maybe")])
def test_text_that_is_no_number_is_not_guessed(field, text):
    with pytest.raises(Unreadable):
        restore(strict_object({field: FORM["properties"][field]}), {field: text})


def ask(model, schema):
    return AnthropicLLM(AgentsConfig()).structured(task="read", agent=AgentModel(model=model), system="Use null when absent.", content=[{"type": "text", "text": "x"}], schema=schema)


def test_what_is_sent_and_what_comes_back(api):  # noqa: F811
    dt = load_config(next(p for p in TEMPLATES if p.parent.name == "starter")).document_types[0]
    schema = short_schema(dt)

    def blank(s):
        return {k: blank(v) for k, v in s["properties"].items()} if s["type"] == "object" else [] if s["type"] == "array" else ""

    reply = blank(without_null(schema))
    api.answers += [reply, {"header": {}}, {"a": "x"}]
    answer = ask("claude-haiku-5-5", schema)
    _, body = api.seen[0]
    sent = body["output_config"]["format"]["schema"]
    assert unions(sent) == 0 and body["system"][0]["text"].endswith(NOTE)
    assert "fallbacks" not in body  # not offered for the small models
    assert set(answer["header"].values()) == {None} and answer["unsure"] == []
    assert all(v.value is None for v in to_document(dt, answer).header.values())

    ask("claude-sonnet-5-6", schema)  # no limit: the form as it was written
    assert api.seen[1][1]["output_config"]["format"]["schema"] == json.loads(json.dumps(schema)) and api.seen[1][1]["system"][0]["text"] == "Use null when absent."
    assert api.seen[1][1]["fallbacks"] == "default"
    small = strict_object({"a": nullable({"type": "string"})})
    ask("claude-haiku-5-5", small)
    assert api.seen[2][1]["output_config"]["format"]["schema"] == small


def test_a_reply_that_breaks_the_form_is_tried_again(api):  # noqa: F811
    schema = strict_object({f"n{i}": nullable({"type": "number"}) for i in range(17)})
    api.answers.append({f"n{i}": "about ten" for i in range(17)})
    with pytest.raises(LLMError, match="not a number") as e:
        ask("claude-haiku-5-5", schema)
    assert e.value.retryable
