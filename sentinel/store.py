"""SQLite audit trail: every scan is stored so the next one can cite what changed."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mint TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    score INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_mint ON runs(mint, id DESC)")

    def save(self, mint: str, decision: str, score: int, payload: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        previous = self.previous(mint)
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO runs (mint, ts, decision, score, payload) VALUES (?, ?, ?, ?, ?)",
                (mint, ts, decision, score, json.dumps(payload, default=str)),
            )
            return int(cur.lastrowid or 0), previous

    def previous(self, mint: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT payload FROM runs WHERE mint = ? ORDER BY id DESC LIMIT 1", (mint,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def history(self, mint: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, ts, decision, score FROM runs WHERE mint = ? ORDER BY id DESC LIMIT ?",
                (mint, limit),
            ).fetchall()
        return [dict(r) for r in rows]


def diff_payload(previous: dict[str, Any] | None, current: dict[str, Any]) -> list[str]:
    """Human-readable changes between two scans of the same mint."""
    if not previous:
        return []
    changes: list[str] = []

    def get(payload: dict[str, Any], *path: str) -> Any:
        cur: Any = payload
        for key in path:
            if not isinstance(cur, dict):
                return None
            cur = cur.get(key)
        return cur

    price_old = get(previous, "coingecko", "token", "price_usd")
    price_new = get(current, "coingecko", "token", "price_usd")
    if price_old and price_new and price_old != price_new:
        delta = (price_new - price_old) / price_old * 100
        changes.append(f"price {delta:+.2f}% ({price_old:.8g} -> {price_new:.8g})")

    liq_old = get(previous, "coingecko", "token", "total_reserve_usd")
    liq_new = get(current, "coingecko", "token", "total_reserve_usd")
    if liq_old and liq_new and liq_old != liq_new:
        delta = (liq_new - liq_old) / liq_old * 100
        changes.append(f"liquidity {delta:+.2f}%")

    top_old = get(previous, "solana", "top10_pct")
    top_new = get(current, "solana", "top10_pct")
    if top_old is not None and top_new is not None and top_old != top_new:
        changes.append(f"top-10 {top_old:.2f}% -> {top_new:.2f}%")

    dec_old = get(previous, "decision")
    dec_new = get(current, "decision")
    if dec_old and dec_new and dec_old != dec_new:
        changes.append(f"decision {dec_old} -> {dec_new}")

    if get(previous, "solana", "mint", "mint_authority") != get(current, "solana", "mint", "mint_authority"):
        changes.append("mint authority changed")
    if get(previous, "solana", "mint", "freeze_authority") != get(current, "solana", "mint", "freeze_authority"):
        changes.append("freeze authority changed")
    return changes
