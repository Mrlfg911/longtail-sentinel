"""Configuration objects for longtail-sentinel."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _env_str(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


@dataclass
class Policy:
    """Risk policy. Every threshold is explicit so a memo can cite the rule it broke."""

    min_liquidity_usd: float = 25_000.0
    max_top10_pct: float = 60.0
    max_single_holder_pct: float = 25.0
    max_supply_mismatch_pct: float = 1.0
    max_top10_mismatch_pp: float = 15.0
    min_holder_count: int = 300
    reject_live_mint_authority: bool = True
    reject_live_freeze_authority: bool = True
    watch_liquidity_ratio: float = 0.05  # liquidity / fdv
    max_pool_concentration_pct: float = 90.0  # share of liquidity in one pool

    @classmethod
    def load(cls, path: str | Path | None) -> "Policy":
        if not path:
            return cls()
        data = json.loads(Path(path).read_text())
        allowed = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in allowed})

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class Settings:
    cg_key: str | None = None
    cg_base: str = "https://api.coingecko.com/api/v3"
    cg_plan: str = "demo"
    rpc_url: str = "https://api.mainnet-beta.solana.com"
    db_path: str = "sentinel.db"
    timeout: float = 20.0
    user_agent: str = "longtail-sentinel/0.1 (+https://github.com/)"
    policy: Policy = field(default_factory=Policy)

    @classmethod
    def from_env(cls, policy_path: str | Path | None = None) -> "Settings":
        key = _env("CG_API_KEY")
        plan = _env_str("CG_PLAN", "pro" if key and key.startswith("CG-") else "demo")
        base = _env_str(
            "CG_BASE_URL",
            "https://pro-api.coingecko.com/api/v3" if plan == "pro" else "https://api.coingecko.com/api/v3",
        )
        return cls(
            cg_key=key,
            cg_base=base.rstrip("/"),
            cg_plan=plan,
            rpc_url=_env_str("SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"),
            db_path=_env_str("SENTINEL_DB", "sentinel.db"),
            timeout=float(_env_str("SENTINEL_TIMEOUT", "20")),
            policy=Policy.load(policy_path or _env("SENTINEL_POLICY")),
        )

    def cg_headers(self) -> dict[str, str]:
        headers = {"accept": "application/json", "user-agent": self.user_agent}
        if self.cg_key:
            header = "x-cg-pro-api-key" if self.cg_plan == "pro" else "x-cg-demo-api-key"
            headers[header] = self.cg_key
        return headers
