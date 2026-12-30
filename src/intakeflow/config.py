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
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


class NetSuiteConnection(_Base):
    """NetSuite REST web services, OAuth 2.0 client credentials (certificate) flow."""

    type: Literal["netsuite"]
    account_id: str  # e.g. 1234567 or 1234567_SB1 for a sandbox
    client_id: str
    certificate_id: str
    private_key_path: str | None = None
    private_key: str | None = None  # PEM text, e.g. ${NETSUITE_PRIVATE_KEY}
    algorithm: Literal["PS256", "PS384", "PS512", "ES256", "ES384", "ES512"] = "PS256"
    base_url: str | None = None  # override for tests or a proxy

    @model_validator(mode="after")
    def _key(self) -> NetSuiteConnection:
        if not self.private_key and not self.private_key_path:
            raise ValueError("netsuite connection needs private_key or private_key_path")
        return self


class QuickBooksConnection(_Base):
    """QuickBooks Online accounting API, OAuth 2.0 with a rotating refresh token."""

    type: Literal["quickbooks"]
    realm_id: str
    client_id: str
    client_secret: str
    refresh_token: str  # the first one; newer tokens are kept in the data directory
    sandbox: bool = False
    minor_version: int = 75
    base_url: str | None = None
    token_url: str = "https://oauth.platform.intuit.com/oauth2/v1/tokens/bearer"


class RestConnection(_Base):
    """Any JSON API: middleware (Celigo, Boomi, Workato, n8n) or an ERP with a plain REST interface."""

    type: Literal["rest"]
    base_url: str
    headers: dict[str, str] = Field(default_factory=dict)
    username: str | None = None
    password: str | None = None
    # OAuth client credentials, when token_url is set
    token_url: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    scope: str | None = None
    # SAP Gateway: a write needs a token that a read of the service hands out first.
    csrf: bool = False


ConnectionConfig = Annotated[
    NetSuiteConnection | QuickBooksConnection | RestConnection, Field(discriminator="type")
]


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
    def _check_enum(self) -> FieldDef:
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
    `sql` reads directly from a read-only replica; `http` pulls JSON;
    `netsuite` runs a SuiteQL query and `quickbooks` a query over a named connection."""

    source: Literal["csv", "xlsx", "sql", "http", "netsuite", "quickbooks"] = "csv"
    connection: str | None = None  # name under `connections:` (netsuite / quickbooks)
    path: str | None = None  # csv / xlsx
    sheet: str | None = None  # xlsx
    dsn: str | None = None  # sql (SQLAlchemy URL)
    query: str | None = None  # sql, netsuite (SuiteQL), quickbooks
    url: str | None = None  # http (returns a JSON list of objects)
    headers: dict[str, str] = Field(default_factory=dict)
    key: str | None = None
    # Columns holding several values separated by `list_separator`
    # (e.g. alias names "ACME|Acme Corp|ACME Industries").
    list_columns: list[str] = Field(default_factory=list)
    list_separator: str = "|"
    rename: dict[str, str] = Field(default_factory=dict)  # their column name -> the name matchers use
    domain_columns: list[str] = Field(default_factory=list)  # turn "ap@acme.com" into "acme.com"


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
    # Use this strategy only when the expression is true, e.g. the party that pays
    # depends on the terms: "header.get('payment_terms') == 'collect'".
    when: str | None = None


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
    # Learning from reviewers. When a reviewer picks a record and ticks "remember",
    # the first of these fields that has a value is remembered as an alias for it.
    # Default: the strategies' own keys, exact/normalized ones first.
    learn: bool = True
    learn_from: list[str] = Field(default_factory=list)

    def pick_strategy(self) -> MatchStrategy:
        """The strategy whose table a reviewer searches when choosing a record by hand."""
        return self.strategies[-1]

    def alias_fields(self) -> list[str]:
        if self.learn_from:
            return self.learn_from
        keys = [k for s in self.strategies for k in s.keys if not k.field.startswith("meta.")]
        ordered = [k for k in keys if k.method in ("exact", "normalized")] + [
            k for k in keys if k.method not in ("exact", "normalized")]
        out: list[str] = []
        for k in ordered:
            if k.field not in out:
                out.append(k.field)
        return out

    def alias_scope(self) -> dict[str, str]:
        scope: dict[str, str] = {}
        for s in self.strategies:
            scope.update({c: p for c, p in s.scope.items() if not p.startswith("=")})
        return scope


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
    - expression:        expression over `header`, `lines`, `resolved` (safe subset of Python)
    - packet_compare:    `field` equals `other_field` on the `other_document` that arrived in the
                         same email or file (within `tolerance_pct`); `aggregate` sums line values
    - coverage:          every row of reference `table` matching `where` appears on some line
                         (`column` equals the line's `field`), e.g. all lines of the PO are confirmed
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
        "packet_compare",
        "coverage",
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
    # Values worked out first, in order, with the same language as `expression`. Later
    # values, `expression` and `message` ({density}) can use them by name.
    values: dict[str, str] = Field(default_factory=dict)
    document_types: list[str] | None = None
    other_document: str | None = None
    table: str | None = None
    where: dict[str, str] = Field(default_factory=dict)
    column: str | None = None
    aggregate: Literal["first", "sum"] = "first"
    # packet_compare: what to do when the other document did not arrive
    if_absent: Severity | Literal["ignore"] = "ignore"


class ReviewPolicy(_Base):
    # Field-level confidence under this raises a warning flag.
    min_field_confidence: float = 0.80
    # What happens when a document has error flags / warning flags.
    on_error: Literal["hold", "export_with_flags"] = "hold"
    on_warning: Literal["hold", "export_with_flags"] = "export_with_flags"
    # True: a person approves every document, also those without a flag.
    approve_every_document: bool = False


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
    """Where a finished document goes.

    folder / sftp / webhook receive the rendered file. rest / netsuite / quickbooks
    create a record from `body`, a template whose strings starting with `$` are
    document paths (see docs/CONNECTIONS.md), and report the new record back.
    """

    type: Literal["folder", "sftp", "webhook", "rest", "netsuite", "quickbooks"]
    name: str | None = None  # label shown to reviewers
    connection: str | None = None
    record_type: str | None = None  # netsuite: salesOrder, vendorBill ...; quickbooks: Bill ...
    method: Literal["POST", "PUT", "PATCH"] = "POST"  # rest
    body: dict[str, Any] | None = None
    # Makes retries safe: the same document never creates two records.
    idempotency_key: str = "intakeflow-{job_id}"
    # rest: where the new record's id / number / link sit in the JSON response
    result_id: str | None = None
    result_number: str | None = None
    result_url: str | None = None
    # rest: a query that finds an order already entered, for systems that do not know the
    # idempotency key. `{...}` holds document paths; `result_id` and `result_number` are read
    # from the first record of the answer. Found on the first try: nothing is sent and a person
    # decides. Found on a retry: our own earlier attempt had worked, so it is taken as delivered.
    find: str | None = None
    include_file: bool = False  # webhook: send the original PDF (base64) too
    path: str | None = None
    host: str | None = None
    port: int = 22
    username: str | None = None
    password: str | None = None
    private_key_path: str | None = None
    host_key: str | None = None  # sftp: "ssh-ed25519 AAAA..." to accept only this server
    url: str | None = None  # webhook address, or the path on a rest connection
    headers: dict[str, str] = Field(default_factory=dict)


class OutputConfig(_Base):
    format: Literal["csv", "xlsx", "json"] = "csv"
    # Prefix text that a spreadsheet would run as a formula. Off by default because
    # an ERP import would see the extra quote; turn on when people open the CSV in Excel.
    escape_formulas: bool = False
    layout: Literal["line_per_row", "header_detail", "header_only"] = "line_per_row"
    filename: str = "{document_type}_{header.po_number}_{job_id}.csv"
    delimiter: str = ","
    include_header_row: bool = True
    encoding: str = "utf-8"
    line_terminator: Literal["crlf", "lf"] = "crlf"
    quote_all: bool = False
    header_record_type: str = "H"
    line_record_type: str = "L"
    columns: list[OutputColumn] = Field(default_factory=list)  # json: leave empty for the whole document
    destinations: list[Destination]
    write_flags_sidecar: bool = True
    # Write files to `<path>/.tmp` then rename, so ERP watchers never read a partial file.
    atomic_writes: bool = True

    @model_validator(mode="after")
    def _columns(self) -> OutputConfig:
        if self.format != "json" and not self.columns:
            raise ValueError(f"{self.format} output needs columns")
        return self


# --------------------------------------------------------------------------
# Models / agents
# --------------------------------------------------------------------------


class AgentModel(_Base):
    model: str = DEFAULT_MODEL
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    max_tokens: int = 128000  # the most the current models can write; a 250-line order took 111,000


class AgentsConfig(_Base):
    # claude_code = local Claude Code CLI on a subscription (development only)
    provider: Literal["anthropic", "bedrock", "vertex", "claude_code"] = "anthropic"
    aws_region: str | None = None
    gcp_project_id: str | None = None
    gcp_region: str | None = "global"
    # Server-side refusal fallback (Claude API only).
    refusal_fallbacks: bool = True
    classifier: AgentModel = Field(default_factory=lambda: AgentModel(effort="low", max_tokens=4000))
    triage: AgentModel = Field(default_factory=lambda: AgentModel(effort="low", max_tokens=4000))
    extractor: AgentModel = Field(default_factory=lambda: AgentModel(effort="high"))
    matcher: AgentModel = Field(default_factory=lambda: AgentModel(effort="medium", max_tokens=8000))
    # Second, independent reading of the values that reach the ERP; disagreements are flagged.
    verifier: AgentModel = Field(default_factory=lambda: AgentModel(effort="medium", max_tokens=16000))
    verify: Literal["never", "scans", "always"] = "never"
    # full = the extractor reads every document. economy = embedded invoice data, learned forms and the small `reader`
    # model come first, and the extractor reads what code could not confirm (docs/COST.md).
    reading: Literal["full", "economy"] = "full"
    reader: AgentModel = Field(default_factory=lambda: AgentModel(model="claude-haiku-5-5", effort="low"))
    confirmer: AgentModel | None = Field(default_factory=lambda: AgentModel(model="claude-sonnet-5-6", effort="low"))  # null: every doubt goes to the extractor
    triage_mode: Literal["auto", "always", "never"] = "auto"
    # Look for several documents inside one multi-page file (invoice batches, import packets).
    split_documents: bool = True
    max_pages: int = 100
    # USD per million tokens [input, output, cache read, cache write], to estimate cost per document.
    pricing: dict[str, list[float]] = Field(default_factory=lambda: {
        "claude-opus-5-5": [4.0, 20.0, 0.20, 5.0],
        "claude-opus-5-6": [4.0, 20.0, 0.20, 5.0],
        "claude-sonnet-5-6": [2.0, 10.0, 0.10, 2.5],
        "claude-haiku-5-5": [0.10, 0.50, 0.01, 0.125],
    })
    render_dpi: int = 150
    # No new document is started once the day's estimated model cost reaches this. It waits until midnight in the company's
    # time zone. Documents being read at that moment are finished, so the day can end slightly above it.
    daily_limit_usd: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _limit_needs_prices(self) -> AgentsConfig:
        used = [self.classifier, self.triage, self.extractor, self.matcher, self.verifier]
        used += [a for a in (self.reader, self.confirmer) if a] if self.reading == "economy" else []
        unknown = sorted({a.model for a in used} - set(self.pricing))
        if self.daily_limit_usd and unknown:
            raise ValueError(f"daily_limit_usd needs a price under agents.pricing for {', '.join(unknown)}")
        return self


class StorageConfig(_Base):
    data_dir: str = "./data"
    # Originals, covering emails and uploads are deleted after this many days. null keeps them.
    # Documents still waiting for a person are never deleted.
    keep_documents_days: int | None = 90
    # Extracted values and audit history. null keeps them.
    keep_data_days: int | None = None
    # Default: SQLite in data_dir. For Postgres: postgresql+psycopg://user:pass@host/db
    database_url: str | None = None


class OIDCConfig(_Base):
    """Single sign-on with any OpenID Connect provider (Entra ID, Okta, Google Workspace ...)."""

    issuer: str
    client_id: str
    client_secret: str
    button_label: str = "Sign in with SSO"
    # Only these people, or everybody with an address in these domains. Both empty: anyone the provider lets in.
    allowed_emails: list[str] = Field(default_factory=list)
    allowed_domains: list[str] = Field(default_factory=list)
    admin_emails: list[str] = Field(default_factory=list)
    default_role: Literal["viewer", "reviewer", "admin"] = "reviewer"

    @field_validator("allowed_emails", "allowed_domains", "admin_emails", mode="before")
    @classmethod
    def _from_text(cls, v: Any) -> Any:
        return [x.strip() for x in v.split(",") if x.strip()] if isinstance(v, str) else v  # from an environment variable

    @model_validator(mode="after")
    def _not_everybody(self) -> OIDCConfig:
        if "accounts.google.com" in self.issuer and not (self.allowed_emails or self.allowed_domains):
            raise ValueError("auth.oidc: name allowed_emails or allowed_domains, or anyone with a Google account could sign in")
        return self


class AuthConfig(_Base):
    oidc: OIDCConfig | None = None
    password_login: bool = True
    session_hours: int = 12
    # Address people use to reach the app, e.g. https://intake.example.com. Needed for SSO.
    public_url: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _oidc_is_optional(cls, v: Any) -> Any:
        """A template can carry the block for everyone: without a client id there is no single sign-on."""
        if isinstance(v, dict) and isinstance(v.get("oidc"), dict) and v["oidc"].get("client_id") == "":
            return {k: x for k, x in v.items() if k != "oidc"}
        return v

    @model_validator(mode="after")
    def _some_way_in(self) -> AuthConfig:
        if not self.password_login and self.oidc is None:
            raise ValueError("auth: with password_login off, auth.oidc is needed, or nobody could sign in")
        return self


class DashboardConfig(_Base):
    # Used for the "time saved" estimate; measure it with the client.
    minutes_per_document: float = 6.0


class TenantConfig(_Base):
    tenant: str
    timezone: str = "America/Chicago"
    sources: list[SourceConfig] = Field(default_factory=list)
    poll_interval_seconds: int = 60
    workers: int = Field(default=4, ge=1, le=32)  # documents processed at the same time
    # Treat an email with no usable attachment as a document itself (orders typed into the email).
    email_body_documents: bool = False
    connections: dict[str, ConnectionConfig] = Field(default_factory=dict)
    document_types: list[DocumentType]
    reference: ReferenceConfig = Field(default_factory=ReferenceConfig)
    rules: list[Rule] = Field(default_factory=list)
    review: ReviewPolicy = Field(default_factory=ReviewPolicy)
    outputs: dict[str, OutputConfig]  # keyed by document type name
    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    dashboard: DashboardConfig = Field(default_factory=DashboardConfig)
    # Dotted paths to plugin functions for anything the YAML cannot express.
    plugins: list[str] = Field(default_factory=list)
    base_dir: str = "."

    @model_validator(mode="after")
    def _cross_checks(self) -> TenantConfig:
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
                if s.when:
                    from .safe_eval import check_expression

                    try:
                        check_expression(s.when)
                    except ValueError as e:
                        raise ValueError(f"matcher {m.name}/{s.name}: {e}") from e
            for e in m.enrich:
                if e.table not in self.reference.tables:
                    raise ValueError(f"matcher {m.name}: enrich uses unknown table {e.table!r}")
        for name, t in self.reference.tables.items():
            if t.source in ("netsuite", "quickbooks"):
                self._need_connection(f"reference table {name}", t.connection, t.source)
        for name, out in self.outputs.items():
            for d in out.destinations:
                if d.type in ("rest", "netsuite", "quickbooks"):
                    self._need_connection(f"outputs.{name}", d.connection, d.type)
                    if d.body is None:
                        raise ValueError(f"outputs.{name}: a {d.type} destination needs a body")
                    if d.type != "rest" and not d.record_type:
                        raise ValueError(f"outputs.{name}: a {d.type} destination needs record_type")
        for r in self.rules:
            if r.type == "packet_compare" and r.other_document not in names:
                raise ValueError(f"rule {r.id}: unknown other_document {r.other_document!r}")
            if r.type == "coverage" and (r.table not in self.reference.tables or not r.column or not r.field):
                raise ValueError(f"rule {r.id}: coverage needs field, column and a known table")
            if r.type == "expression":
                from .safe_eval import check_expression

                try:
                    for source in [*r.values.values(), r.expression or "True"]:
                        check_expression(source)
                except ValueError as e:
                    raise ValueError(f"rule {r.id}: {e}") from e
        return self

    def _need_connection(self, what: str, name: str | None, kind: str) -> None:
        conn = self.connections.get(name or "")
        if conn is None:
            raise ValueError(f"{what}: no connection named {name!r}")
        if conn.type != kind:
            raise ValueError(f"{what}: connection {name!r} is {conn.type}, expected {kind}")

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


def _merge(base: Any, top: Any) -> Any:
    """Mappings merge key by key; anything else in `top` replaces what was there."""
    if isinstance(base, dict) and isinstance(top, dict):
        return {**base, **{k: _merge(base.get(k), v) for k, v in top.items()}}
    return top


def load_config(path: str | Path) -> TenantConfig:
    """Read a tenant config. `apply_presets: [netsuite_sales_order]` lays ready-made ERP settings over it; a name that
    ends in .yaml is a file of your own beside the config."""
    path = Path(path).resolve()
    raw = yaml.safe_load(path.read_text())
    for name in raw.pop("apply_presets", None) or []:
        preset = path.parent / name if str(name).endswith(".yaml") else Path(__file__).parent / "presets" / f"{Path(name).name}.yaml"
        if not preset.exists():
            raise ValueError(f"apply_presets: no preset named {name!r} (see `intakeflow preset`)")
        raw = _merge(raw, yaml.safe_load(preset.read_text()))
    raw = _expand(raw)
    raw.setdefault("base_dir", str(path.parent))
    return TenantConfig.model_validate(raw)
