"""parts.yaml: what the parts workflow needs to know beside IntakeFlow's own config.yaml."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field


class Tables(BaseModel):
    """Names of the reference tables in config.yaml. Only `items` has to exist; docs/DATA.md lists the columns."""

    model_config = ConfigDict(extra="forbid")
    items: str = "items"
    customer_items: str = "customer_items"  # the customers' own part numbers
    supplier_items: str = "supplier_items"  # the suppliers' part numbers and costs
    cross_references: str = "cross_references"  # competitors' and old numbers
    stock: str = "stock"
    prices: str = "customer_prices"
    history: str = "history"  # what each customer bought before


class PartsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tables: Tables = Field(default_factory=Tables)
    # Which document types are treated how. The names are those of config.yaml.
    quotes: list[str] = ["quote_request"]  # we answer with a draft quote
    orders: list[str] = ["purchase_order"]  # prices are compared, stock is picked
    supplier_quotes: list[str] = ["supplier_quote"]  # costs are compared
    families: str = "./families"  # the company's own family files, laid over the built-in ones
    price_tolerance_pct: float = 1.0
    cost_tolerance_pct: float = 1.0
    min_margin_pct: float | None = None  # warn when a price leaves less than this
    short_stock: str = "warning"  # on an order: warning holds it for a person, info lets it pass as a back order
    read_sheets: bool = True  # Excel and CSV lists with a clear heading are read by code, without a model
    check_source: bool = True  # numbers and quantities have to be found on the page


def load_settings(folder: Path) -> PartsSettings:
    p = folder / "parts.yaml"
    return PartsSettings.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else PartsSettings()
