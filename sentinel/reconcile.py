"""Cross-source reconciliation: CoinGecko claims vs Solana RPC ground truth."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .coingecko import CGSnapshot
from .solana import SolanaFacts


@dataclass
class Mismatch:
    field: str
    cg_value: float | None
    chain_value: float | None
    delta: float | None
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "cg_value": self.cg_value,
            "chain_value": self.chain_value,
            "delta": self.delta,
            "note": self.note,
        }


def _pct_delta(cg: float, chain: float) -> float:
    if chain == 0:
        return 0.0
    return round(abs(cg - chain) / chain * 100, 4)


def reconcile(cg: CGSnapshot, chain: SolanaFacts) -> list[Mismatch]:
    out: list[Mismatch] = []
    token = cg.token
    if token is None:
        return out

    if token.total_supply and chain.mint.supply_tokens:
        delta = _pct_delta(token.total_supply, chain.mint.supply_tokens)
        out.append(
            Mismatch(
                field="total_supply",
                cg_value=token.total_supply,
                chain_value=chain.mint.supply_tokens,
                delta=delta,
                note="CoinGecko total supply vs SPL mint supply",
            )
        )

    cg_top10 = cg.top10_pct
    if cg_top10 is not None and chain.holders:
        delta = round(abs(cg_top10 - chain.top10_pct), 4)
        out.append(
            Mismatch(
                field="top10_pct",
                cg_value=cg_top10,
                chain_value=chain.top10_pct,
                delta=delta,
                note="CoinGecko holder shares vs top token accounts (percentage points)",
            )
        )

    if token.holder_count and chain.holder_accounts_sampled:
        out.append(
            Mismatch(
                field="holder_count",
                cg_value=float(token.holder_count),
                chain_value=float(chain.holder_accounts_sampled),
                delta=None,
                note="CoinGecko holder count vs sampled token accounts (not like-for-like)",
            )
        )
    return out
