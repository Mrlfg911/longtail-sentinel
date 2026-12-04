"""Render the verdict as a memo where every figure points at the call behind it."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .coingecko import CGSnapshot
from .config import Policy
from .http import Source
from .reconcile import Mismatch
from .risk import Verdict
from .solana import SolanaFacts

ATTRIBUTION = "Data: CoinGecko API (Onchain API, network `solana`) — https://www.coingecko.com/en/api"


def _fmt_usd(value: float | None) -> str:
    if value is None:
        return "n/a"
    if abs(value) >= 1_000_000:
        return f"${value / 1e6:,.2f}M"
    if abs(value) >= 1_000:
        return f"${value / 1e3:,.1f}K"
    if abs(value) >= 1:
        return f"${value:,.2f}"
    return f"${value:.6f}"


def _fmt_num(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "n/a"
    for scale, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= scale:
            return f"{value / scale:,.2f}{unit}{suffix}"
    return f"{value:,.2f}{suffix}"


class SourceIndex:
    """Stable S1..Sn labels so the tables can cite calls compactly."""

    def __init__(self, sources: list[Source]):
        self.sources = sources
        self._map = {id(s): f"S{i + 1}" for i, s in enumerate(sources)}

    def label(self, source: Source | None) -> str:
        if source is None:
            return "n/a"
        return self._map.get(id(source), "n/a")

    def table(self) -> str:
        lines = ["| ID | Endpoint | Fetched (UTC) | Latency |", "|----|----------|---------------|---------|"]
        for i, source in enumerate(self.sources):
            lines.append(
                f"| S{i + 1} | `{_short_url(source.url)}` | {source.fetched_at} | {source.latency_ms} ms |"
            )
        return "\n".join(lines)


def _short_url(url: str) -> str:
    url = url.replace("https://pro-api.coingecko.com/api/v3", "CG")
    url = url.replace("https://api.coingecko.com/api/v3", "CG")
    url = url.replace("https://api.mainnet-beta.solana.com", "SOL-RPC")
    return url if len(url) <= 92 else url[:89] + "..."


def build_memo(
    mint: str,
    cg: CGSnapshot,
    chain: SolanaFacts,
    verdict: Verdict,
    mismatches: list[Mismatch],
    policy: Policy,
    *,
    label: str | None = None,
    generated_at: str | None = None,
) -> str:
    token = cg.token
    name = label or (f"${token.symbol}" if token and token.symbol else mint[:8])
    generated_at = generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    index = SourceIndex(cg.sources + chain.sources)
    cg_sources = cg.sources
    src_info = cg_sources[0] if len(cg_sources) > 0 else None
    src_holders = cg_sources[2] if len(cg_sources) > 2 else None
    src_pools = cg_sources[3] if len(cg_sources) > 3 else None
    src_rpc = chain.sources[0] if chain.sources else None
    src_holders_rpc = chain.sources[1] if len(chain.sources) > 1 else src_rpc

    decision_icon = {"PASS": "PASS", "WATCH": "WATCH", "REJECT": "REJECT"}.get(verdict.decision, verdict.decision)

    lines: list[str] = []
    lines.append(f"# {name} — {decision_icon} (score {verdict.score}/100)")
    lines.append("")
    lines.append(f"Mint `{mint}` on Solana · generated {generated_at}")
    lines.append("")
    if token and token.name:
        lines.append(f"**{token.name}** ({token.symbol}) · CoinGecko id `{token.coingecko_coin_id or 'n/a'}`")
        lines.append("")
    lines.append("## Why")
    if verdict.findings:
        for finding in sorted(verdict.findings, key=lambda f: -{"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}[f.severity]):
            lines.append(f"- **[{finding.severity.upper()}] {finding.code}** — {finding.message}")
    else:
        lines.append("- No policy rule fired.")
    lines.append("")
    lines.append("## Key figures")
    lines.append("| Metric | Value | Source |")
    lines.append("|--------|-------|--------|")
    lines.append(f"| Price | {_fmt_usd(token.price_usd if token else None)} | {index.label(src_info)} |")
    lines.append(f"| FDV | {_fmt_usd(token.fdv_usd if token else None)} | {index.label(src_info)} |")
    lines.append(f"| Market cap | {_fmt_usd(token.market_cap_usd if token else None)} | {index.label(src_info)} |")
    lines.append(f"| Pool reserves | {_fmt_usd(token.total_reserve_usd if token else None)} | {index.label(src_pools or src_info)} |")
    lines.append(f"| 24h volume | {_fmt_usd(token.volume_24h_usd if token else None)} | {index.label(src_pools or src_info)} |")
    lines.append(f"| Pools | {_fmt_num(token.pool_count if token else None)} | {index.label(src_info)} |")
    lines.append(f"| Holders (CoinGecko) | {_fmt_num(token.holder_count if token else None)} | {index.label(src_holders or src_info)} |")
    lines.append(f"| Top-10 share (CoinGecko) | {_fmt_num(cg.top10_pct, '%')} | {index.label(src_holders or src_info)} |")
    lines.append("")
    lines.append("## On-chain ground truth (Solana RPC)")
    lines.append("| Metric | Value | Source |")
    lines.append("|--------|-------|--------|")
    lines.append(f"| SPL supply | {_fmt_num(chain.mint.supply_tokens)} {token.symbol if token else ''} | {index.label(src_rpc)} |")
    lines.append(f"| Decimals | {chain.mint.decimals} | {index.label(src_rpc)} |")
    lines.append(f"| Mint authority | `{chain.mint.mint_authority or 'disabled'}` | {index.label(src_rpc)} |")
    lines.append(f"| Freeze authority | `{chain.mint.freeze_authority or 'disabled'}` | {index.label(src_rpc)} |")
    if chain.holders:
        lines.append(f"| Top-10 token accounts | {_fmt_num(chain.top10_pct, '%')} | {index.label(src_holders_rpc)} |")
    else:
        lines.append("| Top-10 token accounts | n/a (RPC blocked the call) | n/a |")
    lines.append(f"| Largest account | {_fmt_num(chain.holders[0].pct_of_supply if chain.holders else None, '%')} | {index.label(src_holders_rpc)} |")
    lines.append("")
    if mismatches:
        lines.append("## Reconciliation (CoinGecko vs Solana RPC)")
        lines.append("| Field | CoinGecko | Solana RPC | Delta | Note |")
        lines.append("|-------|-----------|------------|-------|------|")
        for m in mismatches:
            if m.delta is None:
                delta = "n/a"
            elif m.field == "top10_pct":
                delta = f"{m.delta:.2f} pp"
            else:
                delta = f"{m.delta:.2f}%"
            cg_v = _fmt_num(m.cg_value, "%" if m.field == "top10_pct" else "")
            chain_v = _fmt_num(m.chain_value, "%" if m.field == "top10_pct" else "")
            lines.append(f"| {m.field} | {cg_v} | {chain_v} | {delta} | {m.note} |")
        lines.append("")
    if cg.errors:
        lines.append("## Data gaps")
        for err in cg.errors:
            lines.append(f"- {err}")
        lines.append("")
    lines.append("## Policy applied")
    lines.append("```json")
    import json as _json

    lines.append(_json.dumps(policy.to_dict(), indent=2))
    lines.append("```")
    lines.append("")
    lines.append("## Sources")
    lines.append(index.table())
    lines.append("")
    lines.append(ATTRIBUTION)
    lines.append("")
    return "\n".join(lines)


def build_json(
    mint: str,
    cg: CGSnapshot,
    chain: SolanaFacts,
    verdict: Verdict,
    mismatches: list[Mismatch],
    policy: Policy,
) -> dict[str, Any]:
    return {
        "mint": mint,
        "decision": verdict.decision,
        "score": verdict.score,
        "findings": [f.to_dict() for f in verdict.findings],
        "coingecko": {
            "token": cg.token.to_dict() if cg.token else None,
            "top10_pct": cg.top10_pct,
            "holder_count": cg.token.holder_count if cg.token else None,
            "pool_count": len(cg.pools),
            "errors": cg.errors,
        },
        "solana": chain.to_dict(),
        "reconciliation": [m.to_dict() for m in mismatches],
        "policy": policy.to_dict(),
        "sources": [s.to_dict() for s in (cg.sources + chain.sources)],
    }
