from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

from intakeflow import samples as make_samples  # noqa: E402
from intakeflow.demo import GREATLAKES_EXTRACT, MIDWEST_EXTRACT, Handler, line  # noqa: E402,F401
from intakeflow.config import load_config  # noqa: E402
from intakeflow.llm import FakeLLM  # noqa: E402
from intakeflow.orchestrator import Pipeline  # noqa: E402

TEMPLATE = ROOT / "src" / "intakeflow" / "templates" / "purchase_order"


@pytest.fixture
def tenant(tmp_path: Path) -> Path:
    d = tmp_path / "tenant"
    shutil.copytree(TEMPLATE, d)
    return d


@pytest.fixture
def handler() -> Handler:
    return Handler()


@pytest.fixture
def pipeline(tenant: Path, handler: Handler) -> Pipeline:
    cfg = load_config(tenant / "config.yaml")
    return Pipeline(cfg, llm=FakeLLM(handler))


@pytest.fixture
def samples(tmp_path: Path) -> Path:
    out = tmp_path / "samples"
    make_samples.main(out)
    return out


def write_config(path: Path, mutate) -> None:
    raw = yaml.safe_load(path.read_text())
    mutate(raw)
    path.write_text(yaml.safe_dump(raw))
