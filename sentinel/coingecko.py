"""CoinGecko API client used by the sentinel.

Two families of endpoints are used:
  * onchain API  - token info, top holders, pools (Solana network id = "solana")
  * coins API    - category/link metadata for comparables (contract endpoint)

Every call goes through `http.get_json`, so each number carries its own Source
record back to the memo.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .http import FetchError, Source, get_json


def dig(data: Any, *path: str, default: Any = None) -> Any:
    cur = data
    for key in path:
        if isinstance(cur, dict):
            cur = cur.get(key)
        elif isinstance(cur, list) and key.isdigit():
            idx = int(key)
            cur = cur[idx] if idx < len(cur) else None
        else:
            return default
        if cur is None:
            return default
    return cur


@dataclass
class CGToken:
    address: str
    name: str | None = None
    symbol: str | None = None
    decimals: int | None = None
    price_usd: float | None = None
    fdv_usd: float | None = None
    market_cap_usd: float | None = None
    total_reserve_usd: float | None = None
    volume_24h_usd: float | None = None
    total_supply: float | None = None
    holder_count: int | None = None
    coingecko_coin_id: str | None = None
    image_url: str | None = None
    pool_count: int | None = None
    gt_score: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payloads(cls, address: str, info: dict[str, Any], token: dict[str, Any]) -> "CGToken":
        a = dig(info, "data", "attributes", default={}) or {}
        b = dig(token, "data", "attributes", default={}) or {}
        merged = {**b, **{k: v for k, v in a.items() if v is not None}}
        return cls(
            address=address,
            name=merged.get("name"),
            symbol=merged.get("symbol"),
            decimals=merged.get("decimals"),
            price_usd=_f(merged.get("price_usd")),
            fdv_usd=_f(merged.get("fdv_usd")),
            market_cap_usd=_f(merged.get("market_cap_usd")),
            total_reserve_usd=_f(merged.get("total_reserve_in_usd")),
            volume_24h_usd=_f(dig(merged, "volume_usd", "h24")),
            total_supply=_f(merged.get("total_supply")),
            holder_count=_i(dig(merged, "holders", "count")),
            coingecko_coin_id=merged.get("coingecko_coin_id"),
            image_url=merged.get("image_url"),
            pool_count=_i(merged.get("pool_count")),
            gt_score=_f(dig(merged, "gt_score")),
            raw=merged,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "address": self.address,
            "name": self.name,
            "symbol": self.symbol,
            "decimals": self.decimals,
            "price_usd": self.price_usd,
            "fdv_usd": self.fdv_usd,
            "market_cap_usd": self.market_cap_usd,
            "total_reserve_usd": self.total_reserve_usd,
            "volume_24h_usd": self.volume_24h_usd,
            "total_supply": self.total_supply,
            "holder_count": self.holder_count,
            "coingecko_coin_id": self.coingecko_coin_id,
            "pool_count": self.pool_count,
            "gt_score": self.gt_score,
        }


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _i(value: Any) -> int | None:
    try:
        return int(float(value)) if value is not None else None
    except (TypeError, ValueError):
        return None


@dataclass
class CGSnapshot:
    token: CGToken | None
    holders: list[dict[str, Any]]
    pools: list[dict[str, Any]]
    coin_meta: dict[str, Any]
    sources: list[Source]
    errors: list[str]

    @property
    def top10_pct(self) -> float | None:
        shares = []
        for h in self.holders[:10]:
            share = h.get("share") or h.get("percentage") or h.get("pct")
            try:
                shares.append(float(share))
            except (TypeError, ValueError):
                continue
        if not shares:
            return None
        total = sum(shares)
        # CoinGecko may return either 0-1 fractions or 0-100 percentages.
        return round(total * 100, 4) if total <= 1.0 else round(total, 4)

    @property
    def biggest_pool_share(self) -> float | None:
        reserves = []
        for pool in self.pools:
            a = pool.get("attributes", pool)
            value = _f(a.get("reserve_in_usd"))
            if value:
                reserves.append(value)
        if not reserves:
            return None
        return round(100 * max(reserves) / sum(reserves), 2)


class CoinGecko:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _get(self, path: str, params: dict[str, Any] | None = None) -> tuple[Any, Source]:
        url = f"{self.settings.cg_base}{path}"
        if params:
            query = "&".join(f"{k}={v}" for k, v in params.items())
            url = f"{url}?{query}"
        return get_json(url, self.settings.cg_headers(), timeout=self.settings.timeout, params=params)

    def token(self, address: str) -> tuple[Any, Source]:
        return self._get(f"/onchain/networks/solana/tokens/{address}")

    def token_info(self, address: str) -> tuple[Any, Source]:
        return self._get(f"/onchain/networks/solana/tokens/{address}/info")

    def top_holders(self, address: str) -> tuple[Any, Source]:
        return self._get(f"/onchain/networks/solana/tokens/{address}/top_holders")

    def pools(self, address: str, page: int = 1) -> tuple[Any, Source]:
        return self._get(f"/onchain/networks/solana/tokens/{address}/pools", {"page": page})

    def coin_by_contract(self, address: str) -> tuple[Any, Source]:
        return self._get(f"/coins/solana/contract/{address}")

    def simple_price(self, address: str) -> tuple[Any, Source]:
        return self._get(f"/onchain/simple/networks/solana/token_price/{address}")

    def snapshot(self, address: str) -> CGSnapshot:
        """Fetch everything the risk engine needs, tolerating individual failures."""
        sources: list[Source] = []
        errors: list[str] = []

        def attempt(label: str, fn, default):
            try:
                payload, source = fn()
                sources.append(source)
                return payload
            except FetchError as exc:
                errors.append(f"{label}: HTTP {exc.status}: {exc.body[:120]}")
                return default

        info = attempt("token_info", lambda: self.token_info(address), {})
        token = attempt("token", lambda: self.token(address), {})
        holders_payload = attempt("top_holders", lambda: self.top_holders(address), {})
        pools_payload = attempt("pools", lambda: self.pools(address), {})
        coin_meta = attempt("coin_by_contract", lambda: self.coin_by_contract(address), {})

        holders_raw = dig(holders_payload, "data", default=[]) or []
        holders = [h.get("attributes", h) for h in holders_raw]
        pools_raw = dig(pools_payload, "data", default=[]) or []
        pools = [p.get("attributes", p) for p in pools_raw]
        meta = dig(coin_meta, "data", default={}) if isinstance(coin_meta, dict) else {}

        cg_token = CGToken.from_payloads(address, info, token)
        if not cg_token.name and not cg_token.price_usd and errors:
            cg_token = None  # nothing usable came back
        return CGSnapshot(
            token=cg_token,
            holders=holders,
            pools=pools,
            coin_meta=meta if isinstance(meta, dict) else {},
            sources=sources,
            errors=errors,
        )
