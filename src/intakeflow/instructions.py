"""Instructions a company writes for itself, in Markdown, in the browser.

`company-context.md` says who the company is and what the documents mean to it.
`field-rules.md` says how single fields are to be read; a heading names the field.
A company can add files of its own. Every save is a new version, kept in the
database, and a document records which versions it was read with.

The files are plain words for the model. They cannot break the configuration: which
fields exist, what is checked and where a document goes stays in config.yaml.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from .config import TenantConfig

COMPANY = "company-context.md"
FIELDS = "field-rules.md"
MAX_FILES = 5
MAX_CHARS = 20_000
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\.md")
_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")

STARTERS = {
    COMPANY: """# Company context

<!-- Text between these arrows is a hint for you. It is not sent to the model. Write below each heading and save. -->

## Who we are
<!-- For example: We are Acme Foods, a wholesaler in Pune. On purchase orders we are the supplier, never the customer. -->

## Who we deal with
<!-- For example: Orders from "SRL" and "Sharma Retail" come from the same customer, Sharma Retail Ltd. -->

## How our documents work
<!-- For example: Quantities are in cartons unless the page says pieces. Dates are day/month/year. -->
""",
    FIELDS: """# Field rules

<!-- Text between these arrows is a hint for you. It is not sent to the model.
Start a rule with "## " and the name of a field, then write the rule in plain words. For example:

## po_number
Leave out the prefix "PO-". If two numbers are printed, take the one beside "Your reference".
-->
""",
}

INTRO = """
THE COMPANY'S OWN INSTRUCTIONS
{tenant} wrote the files below. Where they say how a value is found, chosen or written, they win over the general
rules above. A heading that names a field applies to that field; the rest applies to the whole document. They cannot
add fields or change the form of the answer. A value that an instruction supplies and the page does not show has no
evidence on the page: do not make one up.
{files}"""


class InstructionError(ValueError):
    """Shown to the person as is."""


def visible(text: str) -> str:
    """The text without its hints."""
    return re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.S).strip()


def _says_something(text: str) -> bool:
    return any(ln.strip() and not _HEADING.match(ln) for ln in visible(text).splitlines())


def clean_name(name: str) -> str:
    n = re.sub(r"[\s_]+", "-", name.strip().lower())
    n = n if n.endswith(".md") else f"{n}.md"
    if not _NAME.fullmatch(n):
        raise InstructionError("Use letters, digits and dashes in the file name, for example shipping-rules.md")
    return n


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\x00", "")
    if len(text) > MAX_CHARS:
        raise InstructionError(f"The file has {len(text):,} characters; the limit is {MAX_CHARS:,}. Every document is read with all of it, so shorter is also cheaper.")
    if re.search(r"<!--(?!.*?-->)", text, flags=re.S):
        raise InstructionError("A hint that starts with <!-- is not closed with -->, so everything after it would be ignored")
    return text


@dataclass(frozen=True)
class Instructions:
    """The newest version of every file, as one document is read with them."""

    files: tuple[tuple[str, int, str], ...] = ()  # name, version, text

    @cached_property
    def versions(self) -> dict[str, int]:
        return {n: v for n, v, t in self.files if _says_something(t)}

    @cached_property
    def digest(self) -> str:
        return hashlib.sha256(repr([(n, visible(t)) for n, _, t in self.files if n in self.versions]).encode()).hexdigest()[:16]

    def __bool__(self) -> bool:
        return bool(self.versions)

    def prompt(self, tenant: str, only: str | None = None) -> str:
        """The section that goes under the general rules. Empty when nothing is written, so prompts stay as they were."""
        parts = [f'<file name="{n}">\n{visible(t)}\n</file>' for n, _, t in self.files
                 if n in self.versions and only in (None, n)]
        return INTRO.format(tenant=tenant, files="\n".join(parts)) if parts else ""


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _field_names(cfg: TenantConfig) -> dict[str, str]:
    """Every way a heading can name a field -> its name. Real names win over the labels printed on documents."""
    fields = [f for d in cfg.document_types for f in (*d.header_fields, *d.line_item_fields)]
    out = {_norm(a): f.name for f in reversed(fields) for a in f.aliases if _norm(a)}
    return out | {_norm(f.name): f.name for f in fields}


def headings(text: str, cfg: TenantConfig) -> list[dict[str, Any]]:
    """What each heading of a file is about, so the editor can say how it was understood."""
    fields, types = _field_names(cfg), {_norm(d.name): d.name for d in cfg.document_types}
    out = []
    for ln in visible(text).splitlines():
        m = _HEADING.match(ln)
        if not m:
            continue
        key = _norm(m[2])
        kind = "field" if key in fields else "document_type" if key in types else "general"
        if kind == "general" and len(m[1]) == 1:
            continue  # the title of the file
        out.append({"heading": m[2], "about": kind, "name": fields.get(key) or types.get(key)})
    return out


def add_rule(text: str, field: str | None, rule: str, cfg: TenantConfig) -> str:
    """The file with one more rule: under the field's heading if it has one, else in a new section at the end."""
    rule = re.sub(r"<!--|-->|^\s*#+\s*", "", rule, flags=re.M)  # a rule must not open a hint or a section
    rule = "\n".join(ln.rstrip() for ln in rule.strip().splitlines() if ln.strip())
    if not rule:
        raise InstructionError("Write the rule first")
    entry = "- " + rule.replace("\n", "\n  ")
    names, want = _field_names(cfg), field or "All documents"
    lines = text.rstrip().splitlines()
    hidden, start = False, None
    for i, ln in enumerate(lines):
        was_hidden = hidden
        opened, closed = ln.rfind("<!--"), ln.rfind("-->")
        hidden = opened > closed or (hidden and closed < 0)
        m = None if was_hidden else _HEADING.match(ln)
        if not m:
            continue
        if start is not None:  # the next section begins here
            end = i
            while end > start + 1 and not lines[end - 1].strip():
                end -= 1
            return "\n".join([*lines[:end], entry, *lines[end:]]) + "\n"
        key = _norm(m[2])
        if (names.get(key) == field) if field else key == _norm(want):
            start = i
    if start is not None:
        return "\n".join([*lines, entry]) + "\n"
    return "\n".join([*lines, *([""] if lines else []), f"## {want}", entry]) + "\n"
