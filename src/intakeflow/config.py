"""Tenant configuration.

Everything a client customizes lives in one YAML file (validated by these
models): where documents come from, which document types to look for, which
fields to extract, how to cross-reference ERP master data, which business
rules to apply, and what the ERP import file must look like.

`${ENV_VAR}` and `${ENV_VAR:-default}` are expanded anywhere in the file so
secrets never have to be written into it.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_MODEL = "claude-opus-5-5"


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------
# Inbox / ingestion
# --------------------------------------------------------------------------


class ImapSource(_Base):
    type: Literal["imap"]
    host: str
    port: int = 993
    username: str
    password: str
    folder: str = "INBOX"
    processed_folder: str | None = "Processed"
    review_folder: str | None = None
    search: str = "UNSEEN"


class GraphSource(_Base):
    """Microsoft 365 / Outlook via Microsoft Graph (app-only auth)."""

    type: Literal["msgraph"]
    tenant_id: str
    client_id: str
    client_secret: str
    mailbox: str  # e.g. orders@company.com
    folder: str = "Inbox"
    processed_folder: str | None = "Processed"
    review_folder: str | None = None
    only_unread: bool = True


class FrontSource(_Base):
    type: Literal["front"]
    api_token: str
    inbox_id: str
    processed_tag: str | None = "intakeflow-processed"
    review_tag: str | None = "intakeflow-review"
    base_url: str = "https://api2.frontapp.com"


class FolderSource(_Base):
    """Drop folder (also used for SFTP/scan-to-folder, fax servers, testing).

    Accepts PDFs/images directly, or `.eml` files with attachments.
    """

    type: Literal["folder"]
    path: str
    processed_path: str | None = None


SourceConfig = Annotated[ImapSource | GraphSource | FrontSource | FolderSource, Field(discriminator="type")]


# --------------------------------------------------------------------------
# Document types and the extraction schema
# --------------------------------------------------------------------------

FieldType = Literal["string", "number", "integer", "date", "boolean", "address", "enum"]


class FieldDef(_Base):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: FieldType = "string"
    description: str = ""
    required: bool = False
    enum_values: list[str] | None = None
    # Phrases this field is often labelled with on documents. Purely a hint
    # for the extraction agent (e.g. ["Cust PO", "P.O. No.", "Order #"]).
    aliases: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_enum(self) -> "FieldDef":
        if self.type == "enum" and not self.enum_values:
            raise ValueError(f"field {self.name}: enum fields need enum_values")
        return self


class DocumentType(_Base):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    description: str
    classification_hints: list[str] = Field(default_factory=list)
    header_fields: list[FieldDef]
    line_item_fields: list[FieldDef] = Field(default_factory=list)
    extraction_instructions: str = ""


# --------------------------------------------------------------------------
# Reference (ERP master) data
# --------------------------------------------------------------------------


class TableSource(_Base):
    """A reference table. `csv`/`xlsx` are files the ERP exports on a schedule;
    `sql` reads directly from a read-only replica; `http` pulls JSON."""

    source: Literal["csv", "xlsx", "sql", "http"] = "csv"
    path: str | None = None  # csv / xlsx
    sheet: str | None = None  # xlsx
    dsn: str | None = None  # sql (SQLAlchemy URL)
    query: str | None = None  # sql
    url: str | None = None  # http (returns a JSON list of objects)
    headers: dict[str, str] = Field(default_factory=dict)
    key: str | None = None
    # Columns holding several values separated by `list_separator`
    # (e.g. alias names "ACME|Acme Corp|ACME Industries").
    list_columns: list[str] = Field(default_factory=list)
    list_separator: str = "|"


MatchMethod = Literal["exact", "normalized", "fuzzy", "address", "numeric"]


class MatchKey(_Base):
    field: str  # path into the document, e.g. "header.bill_to" or "line.customer_part_number"
    columns: list[str]  # candidate columns in the table
    method: MatchMethod = "normalized"
    weight: float = 1.0


class MatchStrategy(_Base):
    name: str
    table: str
    keys: list[MatchKey]
    # Filter the table before matching, e.g. {customer_id: "resolved.customer_id"}.
    # Values are document paths; plain strings prefixed with '=' are literals.
    scope: dict[str, str] = Field(default_factory=dict)
    # Columns copied from the matched row into the resolved namespace.
    set: dict[str, str] = Field(default_factory=dict)


class Enrichment(_Base):
    """After a match, look up more columns in another table by key."""

    table: str
    where: dict[str, str]  # table column -> document path (all must match)
    set: dict[str, str]
    required: bool = False
    # False: keep a value an earlier enrichment already set (e.g. contract price
    # first, list price as fallback).
    overwrite: bool = False
    message: str | None = None  # flag text when a required enrichment finds nothing


class Matcher(_Base):
    name: str
    level: Literal["header", "line"] = "header"
    strategies: list[MatchStrategy]  # tried in order; first confident hit wins
    accept_threshold: float = 0.90
    review_threshold: float = 0.65
    llm_tiebreak: bool = True
    candidates_for_llm: int = 5
    on_no_match: Literal["error", "warning", "ignore"] = "error"
    when_field_missing: Literal["error", "warning", "ignore"] = "warning"
    enrich: list[Enrichment] = Field(default_factory=list)


class ReferenceConfig(_Base):
    tables: dict[str, TableSource] = Field(default_factory=dict)
    matchers: list[Matcher] = Field(default_factory=list)
    refresh_minutes: int = 60


# --------------------------------------------------------------------------
# Validation rules
# --------------------------------------------------------------------------

Severity = Literal["error", "warning", "info"]


class Rule(_Base):
    """Declarative business rule. `type` selects the check:

    - required:          `fields` must be present
    - regex:             `field` must match `pattern`
    - range:             `field` within [`min`, `max`]
    - date_not_past:     `field` is today or later (`grace_days` allowed)
    - date_order:        `field` <= `other_field`
    - arithmetic:        `a` * `b` ~= `result` (within `tolerance_pct`)
    - sum:               sum of line `field` ~= header `result`
    - reference_compare: document `field` vs looked-up `reference` path, within `tolerance_pct`
    - duplicate:         `field` value has not been exported before (per `scope_field`)
    - expression:        Python expression over `header`, `lines`, `resolved` (sandboxed)
    """

    id: str
    type: Literal[
        "required",
        "regex",
        "range",
        "date_not_past",
        "date_order",
        "arithmetic",
        "sum",
        "reference_compare",
        "duplicate",
        "expression",
    ]
    severity: Severity = "warning"
    message: str | None = None
    level: Literal["header", "line"] = "header"
    fields: list[str] = Field(default_factory=list)
    field: str | None = None
    other_field: str | None = None
    pattern: str | None = None
    min: float | None = None
    max: float | None = None
    grace_days: int = 0
    a: str | None = None
    b: str | None = None
    result: str | None = None
    reference: str | None = None
    tolerance_pct: float = 0.5
    scope_field: str | None = None
    expression: str | None = None
    document_types: list[str] | None = None


class ReviewPolicy(_Base):
    # Field-level confidence under this raises a warning flag.
    min_field_confidence: float = 0.80
    # What happens when a document has error flags / warning flags.
    on_error: Literal["hold", "export_with_flags"] = "hold"
    on_warning: Literal["hold", "export_with_flags"] = "export_with_flags"


# --------------------------------------------------------------------------
# Output (the ERP import file)
# --------------------------------------------------------------------------


class OutputColumn(_Base):
    name: str
    source: str | None = None  # document path; omit for a constant
    value: Any = None  # constant (or default when source is empty)
    format: str | None = None  # strftime for dates, python format spec for numbers
    transform: list[str] = Field(default_factory=list)  # upper, lower, strip, truncate:N, digits
    map: dict[str, str] | None = None
    record_types: list[str] | None = None  # for header_detail layout: ["H"] or ["L"]


class Destination(_Base):
    type: Literal["folder", "sftp", "webhook"]
    path: str | None = None
    host: str | None = None
    port: int = 22
    username: str | None = None
    password: str | None = None
    private_key_path: str | None = None
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)


class OutputConfig(_Base):
    layout: Literal["line_per_row", "header_detail", "header_only"] = "line_per_row"
    filename: str = "{document_type}_{header.po_number}_{job_id}.csv"
    delimiter: str = ","
    include_header_row: bool = True
    encoding: str = "utf-8"
    line_terminator: Literal["crlf", "lf"] = "crlf"
    quote_all: bool = False
    header_record_type: str = "H"
    line_record_type: str = "L"
    columns: list[OutputColumn]
    destinations: list[Destination]
    write_flags_sidecar: bool = True
    # Write files to `<path>/.tmp` then rename, so ERP watchers never read a partial file.
    atomic_writes: bool = True


# --------------------------------------------------------------------------
# Models / agents
# --------------------------------------------------------------------------


class AgentModel(_Base):
    model: str = DEFAULT_MODEL
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    max_tokens: int = 64000


class AgentsConfig(_Base):
    # claude_code = local Claude Code CLI on a subscription (development only)
    provider: Literal["anthropic", "bedrock", "vertex", "claude_code", "replay"] = "anthropic"
    aws_region: str | None = None
    gcp_project_id: str | None = None
    gcp_region: str | None = "global"
    # Server-side refusal fallback (Claude API only).
    refusal_fallbacks: bool = True
    classifier: AgentModel = Field(default_factory=lambda: AgentModel(effort="low", max_tokens=4000))
    triage: AgentModel = Field(default_factory=lambda: AgentModel(effort="low", max_tokens=4000))
    extractor: AgentModel = Field(default_factory=lambda: AgentModel(effort="high"))
    matcher: AgentModel = Field(default_factory=lambda: AgentModel(effort="medium", max_tokens=8000))
    triage_mode: Literal["auto", "always", "never"] = "auto"
    max_pages: int = 60
    render_dpi: int = 150


class StorageConfig(_Base):
    data_dir: str = "./data"
    keep_documents_days: int = 90


class TenantConfig(_Base):
    tenant: str
    timezone: str = "America/Chicago"
    sources: list[SourceConfig] = Field(default_factory=list)
    poll_interval_seconds: int = 60
    document_types: list[DocumentType]
    reference: ReferenceConfig = Field(default_factory=ReferenceConfig)
    rules: list[Rule] = Field(default_factory=list)
    review: ReviewPolicy = Field(default_factory=ReviewPolicy)
    outputs: dict[str, OutputConfig]  # keyed by document type name
    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    # Dotted paths to plugin functions for anything the YAML cannot express.
    plugins: list[str] = Field(default_factory=list)
    base_dir: str = "."

    @model_validator(mode="after")
    def _cross_checks(self) -> "TenantConfig":
        names = {d.name for d in self.document_types}
        for key in self.outputs:
            if key not in names:
                raise ValueError(f"outputs.{key}: no document type named {key!r}")
        for name in names:
            if name not in self.outputs:
                raise ValueError(f"document type {name!r} has no output configuration")
        for m in self.reference.matchers:
            for s in m.strategies:
                if s.table not in self.reference.tables:
                    raise ValueError(f"matcher {m.name}/{s.name}: unknown table {s.table!r}")
            for e in m.enrich:
                if e.table not in self.reference.tables:
                    raise ValueError(f"matcher {m.name}: enrich uses unknown table {e.table!r}")
        return self

    def doc_type(self, name: str) -> DocumentType:
        for d in self.document_types:
            if d.name == name:
                return d
        raise KeyError(name)

    def resolve_path(self, p: str) -> Path:
        path = Path(p)
        return path if path.is_absolute() else Path(self.base_dir) / path


_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            name, default = m.group(1), m.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ValueError(f"environment variable {name} is not set")

        return _ENV.sub(repl, value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def load_config(path: str | Path) -> TenantConfig:
    path = Path(path).resolve()
    raw = yaml.safe_load(path.read_text())
    raw = _expand(raw)
    raw.setdefault("base_dir", str(path.parent))
    return TenantConfig.model_validate(raw)
