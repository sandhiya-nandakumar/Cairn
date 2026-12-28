from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = os.getenv("CAIRN_ENV_FILE", str(ROOT / ".env"))  # the same file for the server, the CLI and the scripts; tests set it empty


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CAIRN_", env_file=ENV_FILE or None, extra="ignore", populate_by_name=True)

    # stores (unset = lite mode: embedded ClickHouse, SQLite, in-process Qdrant)
    clickhouse_dsn: str = ""        # must be the read-only user
    postgres_dsn: str = ""
    qdrant_url: str = ""
    data_dir: Path = ROOT / ".cairn"
    knowledge_dir: Path = ROOT / "knowledge"

    # reasoning
    llm_provider: str = "auto"      # auto | offline | anthropic | openai
    llm_api_key: str = Field(default="", validation_alias=AliasChoices("llm_api_key", "CAIRN_LLM_API_KEY"))
    anthropic_api_key: str = Field(default="", validation_alias=AliasChoices("anthropic_api_key", "ANTHROPIC_API_KEY"))
    openai_api_key: str = Field(default="", validation_alias=AliasChoices("openai_api_key", "OPENAI_API_KEY"))
    llm_base_url: str = ""          # any OpenAI-compatible server, or an Anthropic proxy
    llm_model: str = ""             # one model for both tiers; required for openai
    llm_fast_model: str = ""        # or name them separately
    llm_reasoning_model: str = ""
    llm_timeout_s: float = 25       # one call
    llm_budget_s: float = 60        # all calls in one investigation, so a slow provider cannot stall a demo
    seed: int = 7

    # investigation limits
    tool_timeout_s: float = 5
    window_min: int = 15
    top_k: int = 24
    fault_tools: str = ""           # comma list of tools forced to time out, for resilience demos
    max_parallel_investigations: int = 2

    # detection
    detect_every_s: float = 10
    auto_investigate: bool = True
    live_detect: bool = False       # let real sources open incidents by themselves
    demo_mode: bool = True          # allows an investigation to be started with a source made unreachable

    # access
    reviewer_token: str = ""
    webhook_token: str = ""
    plan_ttl_min: int = Field(default=240, ge=1)      # a plan older than this cannot be approved
    approval_ttl_min: int = Field(default=60, ge=1)   # an approval ends by itself after this

    llm_note: str = ""              # why the model is off, when it is

    @field_validator("*", mode="before")
    @classmethod
    def tidy(cls, v):
        """`KEY=   # note` reaches us as "# note" from some .env readers, and pasted keys carry spaces or quotes."""
        if not isinstance(v, str): return v
        v = v.strip().strip("\"'").strip()
        return "" if v.startswith("#") else v

    @model_validator(mode="after")
    def choose_model(self):
        """Settle on one provider at start-up. Rules are used only when there is no usable model, and the reason is kept."""
        p, key = (self.llm_provider or "auto").lower(), self.llm_api_key
        self.llm_fast_model = self.llm_fast_model or self.llm_model
        self.llm_reasoning_model = self.llm_reasoning_model or self.llm_model
        if p == "auto":
            if key: p = "anthropic" if key.startswith("sk-ant-") else "openai"
            elif self.anthropic_api_key: p = "anthropic"
            elif self.openai_api_key or self.llm_base_url: p = "openai"
            else: p, self.llm_note = "offline", "no API key is set"
        key = key or {"anthropic": self.anthropic_api_key, "openai": self.openai_api_key}.get(p, "")
        if p == "anthropic":
            self.llm_fast_model = self.llm_fast_model or "claude-haiku-5-5"
            self.llm_reasoning_model = self.llm_reasoning_model or "claude-sonnet-5-6"
            if not key and not self.llm_base_url: p, self.llm_note = "offline", "anthropic is selected but no API key is set"
        elif p == "openai":
            self.llm_reasoning_model = self.llm_reasoning_model or self.llm_fast_model
            self.llm_fast_model = self.llm_fast_model or self.llm_reasoning_model
            if not key and not self.llm_base_url: p, self.llm_note = "offline", "openai is selected but no API key is set"
            elif not self.llm_reasoning_model: p, self.llm_note = "offline", "set CAIRN_LLM_MODEL to a model this provider offers"
        elif p == "offline": self.llm_note = self.llm_note or "switched off by CAIRN_LLM_PROVIDER=offline"
        else: raise ValueError("CAIRN_LLM_PROVIDER must be auto, offline, anthropic or openai")
        self.llm_provider, self.llm_api_key = p, key
        return self

    @property
    def llm_status(self) -> str:
        return "rules_fallback" if self.llm_provider == "offline" else f"live_llm:{self.llm_provider}/{self.llm_reasoning_model}"

    @property
    def lite(self) -> bool: return not self.clickhouse_dsn


@lru_cache
def settings() -> Settings: return Settings()
