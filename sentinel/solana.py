"""Minimal Solana JSON-RPC client: just enough to verify what CoinGecko reports.

No private keys, no transactions - read-only calls against the public RPC.
"""
from __future__ import annotations

import base64
import struct
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .http import Source, post_json

LAMPORTS_PER_SOL = 1_000_000_000


@dataclass
class MintInfo:
    address: str
    decimals: int
    supply_raw: int
    mint_authority: str | None
    freeze_authority: str | None
    is_initialized: bool
    slot: int | None = None

    @property
    def supply_tokens(self) -> float:
        return self.supply_raw / (10 ** self.decimals)


@dataclass
class HolderAccount:
    token_account: str
    owner: str | None
    amount_raw: int
    pct_of_supply: float


@dataclass
class SolanaFacts:
    mint: MintInfo
    holders: list[HolderAccount] = field(default_factory=list)
    signatures: list[dict[str, Any]] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    slot: int | None = None

    @property
    def top10_pct(self) -> float:
        return round(sum(h.pct_of_supply for h in self.holders[:10]), 4)

    @property
    def holder_accounts_sampled(self) -> int:
        return len(self.holders)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mint": {
                "address": self.mint.address,
                "decimals": self.mint.decimals,
                "supply_raw": str(self.mint.supply_raw),
                "supply_tokens": self.mint.supply_tokens,
                "mint_authority": self.mint.mint_authority,
                "freeze_authority": self.mint.freeze_authority,
                "is_initialized": self.mint.is_initialized,
            },
            "holders": [
                {
                    "token_account": h.token_account,
                    "owner": h.owner,
                    "amount_raw": str(h.amount_raw),
                    "pct_of_supply": h.pct_of_supply,
                }
                for h in self.holders
            ],
            "top10_pct": self.top10_pct,
            "holder_accounts_sampled": self.holder_accounts_sampled,
            "slot": self.slot,
        }


def parse_mint_account(address: str, data_b64: str) -> MintInfo:
    raw = base64.b64decode(data_b64)
    if len(raw) < 82:
        raise ValueError(f"mint account {address} is only {len(raw)} bytes")
    mint_authority_option = struct.unpack_from("<I", raw, 0)[0]
    mint_authority = base58(raw[4:36]) if mint_authority_option == 1 else None
    supply = struct.unpack_from("<Q", raw, 36)[0]
    decimals = raw[44]
    is_initialized = bool(raw[45])
    freeze_option = struct.unpack_from("<I", raw, 46)[0]
    freeze_authority = base58(raw[50:82]) if freeze_option == 1 else None
    return MintInfo(
        address=address,
        decimals=decimals,
        supply_raw=supply,
        mint_authority=mint_authority,
        freeze_authority=freeze_authority,
        is_initialized=is_initialized,
    )


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58(raw: bytes) -> str:
    """Base58 encode (no external dependency)."""
    num = int.from_bytes(raw, "big")
    out = ""
    while num:
        num, rem = divmod(num, 58)
        out = _B58[rem] + out
    pad = 0
    for byte in raw:
        if byte == 0:
            pad += 1
        else:
            break
    return "1" * pad + out


class SolanaRPC:
    def __init__(self, url: str, *, timeout: float = 20.0, user_agent: str = "longtail-sentinel/0.1"):
        self.url = url
        self.timeout = timeout
        self.headers = {"user-agent": user_agent}
        self._id = 0
        self.sources: list[Source] = []

    def _call(self, method: str, params: list[Any]) -> Any:
        self._id += 1
        body = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        payload, source = post_json(self.url, body, self.headers, timeout=self.timeout)
        self.sources.append(source)
        if "error" in payload:
            raise RuntimeError(f"{method}: {payload['error']}")
        return payload.get("result")

    def slot(self) -> int:
        return int(self._call("getSlot", [{"commitment": "confirmed"}]))

    def mint_info(self, mint: str) -> MintInfo:
        result = self._call(
            "getAccountInfo",
            [mint, {"encoding": "base64", "commitment": "confirmed"}],
        )
        value = (result or {}).get("value")
        if not value:
            raise RuntimeError(f"mint {mint} not found on Solana")
        data = value["data"][0]
        info = parse_mint_account(mint, data)
        info.slot = value.get("slot") or self.slot()
        return info

    def largest_accounts(self, mint: str, limit: int = 20) -> list[dict[str, Any]]:
        result = self._call(
            "getTokenLargestAccounts",
            [mint, {"commitment": "confirmed"}],
        ) or {}
        return (result.get("value") or [])[:limit]

    def owners_for(self, token_accounts: list[str]) -> dict[str, str | None]:
        if not token_accounts:
            return {}
        result = self._call(
            "getMultipleAccounts",
            [token_accounts, {"encoding": "jsonParsed", "commitment": "confirmed"}],
        )
        owners: dict[str, str | None] = {}
        for addr, entry in zip(token_accounts, (result or {}).get("value") or []):
            try:
                owners[addr] = entry["data"]["parsed"]["info"].get("owner")
            except (TypeError, KeyError):
                owners[addr] = None
        return owners

    def signatures(self, address: str, limit: int = 50) -> list[dict[str, Any]]:
        result = self._call(
            "getSignaturesForAddress",
            [address, {"limit": limit, "commitment": "confirmed"}],
        ) or []
        return result

    def facts(self, mint: str) -> SolanaFacts:
        info = self.mint_info(mint)
        try:
            largest = self.largest_accounts(mint)
        except RuntimeError:
            largest = []  # some public RPCs block getTokenLargestAccounts
        accounts = [row["address"] for row in largest]
        try:
            owners = self.owners_for(accounts)
        except RuntimeError:
            owners = {}  # some public RPCs block getMultipleAccounts; owners stay unknown
        holders: list[HolderAccount] = []
        for row in largest:
            amount = int(row.get("amount") or 0)
            holders.append(
                HolderAccount(
                    token_account=row["address"],
                    owner=owners.get(row["address"]),
                    amount_raw=amount,
                    pct_of_supply=round(100 * amount / info.supply_raw, 4) if info.supply_raw else 0.0,
                )
            )
        try:
            sigs = self.signatures(mint, 25)
        except RuntimeError:
            sigs = []
        return SolanaFacts(
            mint=info,
            holders=holders,
            signatures=sigs,
            sources=list(self.sources),
            slot=info.slot,
        )

    @staticmethod
    def last_activity(facts: SolanaFacts) -> str | None:
        for sig in facts.signatures:
            if sig.get("blockTime"):
                return datetime.fromtimestamp(sig["blockTime"], tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return None
