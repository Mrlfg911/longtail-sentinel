"""Deterministic risk policy: every verdict is traceable to a rule and a number."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .coingecko import CGSnapshot
from .config import Policy
from .solana import SolanaFacts
from .reconcile import Mismatch

SEVERITY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
SEVERITY_PENALTY = {"critical": 100, "high": 40, "medium": 15, "low": 5, "info": 0}


@dataclass
class Finding:
    code: str
    severity: str
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "evidence": self.evidence,
        }


@dataclass
class Verdict:
    decision: str  # PASS | WATCH | REJECT
    score: int
    findings: list[Finding]

    @property
    def worst(self) -> str:
        if not self.findings:
            return "info"
        return max(self.findings, key=lambda f: SEVERITY_ORDER[f.severity]).severity

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "score": self.score,
            "worst": self.worst,
            "findings": [f.to_dict() for f in self.findings],
        }


def _add(findings: list[Finding], code: str, severity: str, message: str, **evidence: Any) -> None:
    findings.append(Finding(code=code, severity=severity, message=message, evidence=evidence))


def evaluate(cg: CGSnapshot, chain: SolanaFacts, policy: Policy, mismatches: list[Mismatch] | None = None) -> Verdict:
    findings: list[Finding] = []
    token = cg.token

    # --- authority checks (on-chain, no API dependency) -------------------
    if chain.mint.mint_authority and policy.reject_live_mint_authority:
        _add(
            findings,
            "MINT_AUTHORITY_LIVE",
            "critical",
            "Mint authority is still active: the deployer can inflate supply at will.",
            mint_authority=chain.mint.mint_authority,
        )
    if chain.mint.freeze_authority and policy.reject_live_freeze_authority:
        _add(
            findings,
            "FREEZE_AUTHORITY_LIVE",
            "high",
            "Freeze authority is still active: holders can be blocked from transferring.",
            freeze_authority=chain.mint.freeze_authority,
        )

    # --- grounding: without CoinGecko data there is no memo --------------
    if token is None:
        _add(
            findings,
            "NO_COINGECKO_DATA",
            "high",
            "CoinGecko returned no usable token data, so the market side of this memo is ungrounded.",
        )
        return _verdict(findings)

    # --- liquidity --------------------------------------------------------
    liquidity = token.total_reserve_usd
    if liquidity is None:
        _add(findings, "LIQUIDITY_UNKNOWN", "medium", "CoinGecko did not report pool reserves.")
    elif liquidity < policy.min_liquidity_usd:
        _add(
            findings,
            "LIQUIDITY_BELOW_MIN",
            "high",
            f"Pool reserves ${liquidity:,.0f} are below the ${policy.min_liquidity_usd:,.0f} policy floor.",
            liquidity_usd=liquidity,
            policy_min_usd=policy.min_liquidity_usd,
        )
    elif liquidity < policy.min_liquidity_usd * 2:
        _add(
            findings,
            "LIQUIDITY_THIN",
            "medium",
            f"Pool reserves ${liquidity:,.0f} are within 2x of the policy floor.",
            liquidity_usd=liquidity,
            policy_min_usd=policy.min_liquidity_usd,
        )

    # --- concentration (prefer on-chain, fall back to CoinGecko) ---------
    top10 = chain.top10_pct if chain.holders else cg.top10_pct
    source = "solana_rpc" if chain.holders else "coingecko"
    if top10 is None:
        _add(findings, "CONCENTRATION_UNKNOWN", "medium", "Holder concentration could not be measured.")
    elif top10 > policy.max_top10_pct:
        _add(
            findings,
            "TOP10_CONCENTRATION",
            "high",
            f"Top-10 accounts hold {top10:.1f}% of supply (policy max {policy.max_top10_pct:.0f}%).",
            top10_pct=top10,
            policy_max_pct=policy.max_top10_pct,
            source=source,
        )
    elif top10 > policy.max_top10_pct - 10:
        _add(
            findings,
            "TOP10_CONCENTRATION_WATCH",
            "medium",
            f"Top-10 accounts hold {top10:.1f}%, close to the {policy.max_top10_pct:.0f}% limit.",
            top10_pct=top10,
            source=source,
        )

    if chain.holders:
        biggest = max(chain.holders, key=lambda h: h.pct_of_supply)
        if biggest.pct_of_supply > policy.max_single_holder_pct:
            _add(
                findings,
                "SINGLE_HOLDER_DOMINANT",
                "medium",
                f"One token account holds {biggest.pct_of_supply:.1f}% of supply.",
                token_account=biggest.token_account,
                owner=biggest.owner,
                pct=biggest.pct_of_supply,
            )

    # --- pool shape -------------------------------------------------------
    pool_share = cg.biggest_pool_share
    if pool_share is not None and pool_share > policy.max_pool_concentration_pct:
        _add(
            findings,
            "POOL_CONCENTRATION",
            "low",
            f"{pool_share:.0f}% of liquidity sits in a single pool.",
            biggest_pool_share_pct=pool_share,
        )

    if liquidity and token.fdv_usd:
        ratio = liquidity / token.fdv_usd if token.fdv_usd else None
        if ratio is not None and ratio < policy.watch_liquidity_ratio:
            _add(
                findings,
                "LIQUIDITY_TO_FDV_LOW",
                "medium",
                f"Liquidity is only {ratio * 100:.2f}% of FDV (policy min {policy.watch_liquidity_ratio * 100:.1f}%).",
                liquidity_usd=liquidity,
                fdv_usd=token.fdv_usd,
                ratio=round(ratio, 6),
            )

    # --- holder count -----------------------------------------------------
    holders = token.holder_count or (chain.holder_accounts_sampled or None)
    if holders is not None and holders < policy.min_holder_count:
        _add(
            findings,
            "FEW_HOLDERS",
            "medium",
            f"Only {holders} holders (policy min {policy.min_holder_count}).",
            holder_count=holders,
            policy_min=policy.min_holder_count,
        )

    # --- cross-source reconciliation -------------------------------------
    for mismatch in mismatches or []:
        if mismatch.field == "total_supply" and mismatch.delta is not None:
            if mismatch.delta > policy.max_supply_mismatch_pct:
                _add(
                    findings,
                    "SUPPLY_MISMATCH",
                    "high",
                    f"CoinGecko supply differs from the SPL mint by {mismatch.delta:.2f}%.",
                    cg_value=mismatch.cg_value,
                    chain_value=mismatch.chain_value,
                )
        if mismatch.field == "top10_pct" and mismatch.delta is not None:
            if mismatch.delta > policy.max_top10_mismatch_pp:
                _add(
                    findings,
                    "HOLDER_SOURCE_DIVERGENCE",
                    "medium",
                    f"Top-10 concentration differs by {mismatch.delta:.1f} pp between sources.",
                    cg_value=mismatch.cg_value,
                    chain_value=mismatch.chain_value,
                )

    return _verdict(findings)


def _verdict(findings: list[Finding]) -> Verdict:
    score = 100
    for finding in findings:
        score -= SEVERITY_PENALTY[finding.severity]
    score = max(0, min(100, score))
    worst = max((SEVERITY_ORDER[f.severity] for f in findings), default=0)
    if worst >= SEVERITY_ORDER["critical"] or worst >= SEVERITY_ORDER["high"]:
        decision = "REJECT"
    elif worst >= SEVERITY_ORDER["medium"]:
        decision = "WATCH"
    else:
        decision = "PASS"
    return Verdict(decision=decision, score=score, findings=findings)
