"""Agent configuration, validated at load (configs/agent.yaml)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = REPO_ROOT / "configs/agent.yaml"
WORLD_PATH = REPO_ROOT / "configs/world.yaml"
RULEBOOK_PATH = REPO_ROOT / "src/mrc/agent/rulebook.md"


class Budget(BaseModel):
    max_tool_calls: int
    max_worker_rounds: int
    max_replans: int


class Tolerance(BaseModel):
    quantity: float


class AgentConfig(BaseModel):
    prompt_versions: dict[str, str]
    budget: Budget
    required_sources: dict[str, list[str]]
    stale_record_after_days: int
    stale_count_after_days: int
    tolerance: Tolerance


def load_config(path: Path = CONFIG_PATH) -> AgentConfig:
    return AgentConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_rulebook() -> str:
    """The company rulebook: policy and definitions the agent applies (not data description, not procedure)."""
    return RULEBOOK_PATH.read_text(encoding="utf-8")


def world_as_of() -> str:
    """The world clock (DR-G6). Never the real date."""
    return str(yaml.safe_load(WORLD_PATH.read_text(encoding="utf-8"))["as_of"])
