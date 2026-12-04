"""Tiny HTTP layer that keeps the provenance of every number we print.

Every fetch returns the parsed body plus a Source record (URL, HTTP status, fetch
timestamp, latency). The memo renderer prints those records next to the figures
so a reader can replay each call themselves.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


class FetchError(RuntimeError):
    def __init__(self, url: str, status: int | None, body: str, attempts: int):
        self.url, self.status, self.body, self.attempts = url, status, body, attempts
        super().__init__(f"GET {url} failed status={status} body={body[:200]!r}")


@dataclass
class Source:
    url: str
    status: int
    fetched_at: str
    latency_ms: int
    params: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "status": self.status,
            "fetched_at": self.fetched_at,
            "latency_ms": self.latency_ms,
            "params": self.params or {},
        }


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_json(
    url: str,
    headers: dict[str, str] | None = None,
    *,
    timeout: float = 20.0,
    retries: int = 3,
    backoff: float = 1.5,
    retry_statuses: tuple[int, ...] = (429, 500, 502, 503, 504),
    params: dict[str, Any] | None = None,
) -> tuple[Any, Source]:
    """GET a JSON document with bounded retries. Returns (body, Source)."""
    last: FetchError | None = None
    for attempt in range(1, retries + 1):
        started = time.monotonic()
        req = urllib.request.Request(url, headers=headers or {"user-agent": "longtail-sentinel/0.1"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
                status = response.status
            elapsed = int((time.monotonic() - started) * 1000)
            body = json.loads(raw or b"{}")
            return body, Source(url=url, status=status, fetched_at=_now(), latency_ms=elapsed, params=params)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            elapsed = int((time.monotonic() - started) * 1000)
            last = FetchError(url, exc.code, body, attempt)
            if exc.code not in retry_statuses or attempt == retries:
                raise last from None
            time.sleep(backoff * attempt)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            last = FetchError(url, None, f"{type(exc).__name__}: {exc}", attempt)
            if attempt == retries:
                raise last from None
            time.sleep(backoff * attempt)
    raise last or FetchError(url, None, "unknown", retries)


def post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
    *,
    timeout: float = 20.0,
    retries: int = 2,
) -> tuple[Any, Source]:
    """POST a JSON document (used for Solana JSON-RPC)."""
    last: FetchError | None = None
    data = json.dumps(payload).encode()
    merged = {"content-type": "application/json", **(headers or {"user-agent": "longtail-sentinel/0.1"})}
    for attempt in range(1, retries + 1):
        started = time.monotonic()
        req = urllib.request.Request(url, data=data, headers=merged, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
                status = response.status
            elapsed = int((time.monotonic() - started) * 1000)
            return json.loads(raw or b"{}"), Source(
                url=url, status=status, fetched_at=_now(), latency_ms=elapsed
            )
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            last = FetchError(url, exc.code, body, attempt)
            if attempt == retries:
                raise last from None
            time.sleep(1.0 * attempt)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = FetchError(url, None, f"{type(exc).__name__}: {exc}", attempt)
            if attempt == retries:
                raise last from None
            time.sleep(1.0 * attempt)
    raise last or FetchError(url, None, "unknown", retries)
