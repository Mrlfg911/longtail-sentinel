"""Command line entry point: python -m sentinel.cli scan <mint>"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .coingecko import CoinGecko
from .config import Settings
from .http import FetchError
from .memo import build_json, build_memo
from .reconcile import reconcile
from .risk import evaluate
from .solana import SolanaRPC
from .store import Store, diff_payload


def scan_mint(mint: str, settings: Settings, *, label: str | None = None) -> dict[str, Any]:
    rpc = SolanaRPC(settings.rpc_url, timeout=settings.timeout, user_agent=settings.user_agent)
    chain = rpc.facts(mint)
    cg = CoinGecko(settings).snapshot(mint)
    mismatches = reconcile(cg, chain)
    verdict = evaluate(cg, chain, settings.policy, mismatches)
    payload = build_json(mint, cg, chain, verdict, mismatches, settings.policy)
    memo = build_memo(mint, cg, chain, verdict, mismatches, settings.policy, label=label)
    return {"mint": mint, "memo": memo, "payload": payload, "verdict": verdict, "chain": chain, "cg": cg}


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--policy", help="path to a policy JSON file")
    parser.add_argument("--db", help="path to the sqlite audit trail")
    parser.add_argument("--rpc", help="Solana RPC URL")
    parser.add_argument("--cg-base", help="CoinGecko base URL")
    parser.add_argument("--timeout", type=float, help="HTTP timeout in seconds")


def _settings(args: argparse.Namespace) -> Settings:
    settings = Settings.from_env(args.policy)
    if args.db:
        settings.db_path = args.db
    if args.rpc:
        settings.rpc_url = args.rpc
    if args.cg_base:
        settings.cg_base = args.cg_base.rstrip("/")
    if args.timeout:
        settings.timeout = args.timeout
    return settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sentinel", description="Long-tail Solana token risk desk")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="scan one Solana mint")
    scan.add_argument("mint")
    scan.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    scan.add_argument("--out", help="write the memo to this path")
    scan.add_argument("--label", help="display name override")
    scan.add_argument("--quiet", action="store_true", help="no stdout memo, just exit code")
    _common(scan)

    watch = sub.add_parser("watch", help="scan every mint in a watchlist file")
    watch.add_argument("--file", required=True, help="JSON file: [\"mint\", ...] or {\"mints\": [...]}")
    watch.add_argument("--json", action="store_true")
    watch.add_argument("--out-dir", help="write one memo per mint into this directory")
    _common(watch)

    hist = sub.add_parser("history", help="show stored scans for a mint")
    hist.add_argument("mint")
    hist.add_argument("--limit", type=int, default=20)
    _common(hist)

    pol = sub.add_parser("policy", help="print the active policy")
    pol.add_argument("--policy", help="path to a policy JSON file")

    args = parser.parse_args(argv)

    if args.command == "policy":
        print(json.dumps(Settings.from_env(args.policy).policy.to_dict(), indent=2))
        return 0

    settings = _settings(args)
    store = Store(settings.db_path)

    if args.command == "history":
        rows = store.history(args.mint, args.limit)
        print(json.dumps(rows, indent=2))
        return 0

    if args.command == "scan":
        try:
            result = scan_mint(args.mint, settings, label=args.label)
        except FetchError as exc:
            print(f"fetch error: {exc}", file=sys.stderr)
            return 2
        run_id, previous = store.save(
            args.mint,
            result["verdict"].decision,
            result["verdict"].score,
            result["payload"],
        )
        changes = diff_payload(previous, result["payload"])
        if args.out:
            Path(args.out).write_text(result["memo"])
        if args.json:
            print(json.dumps({**result["payload"], "changes_since_previous": changes, "run_id": run_id}, indent=2, default=str))
        elif not args.quiet:
            print(result["memo"])
            if changes:
                print("## Changes since previous scan")
                for change in changes:
                    print(f"- {change}")
                print()
        return 0

    if args.command == "watch":
        path = Path(args.file)
        raw = json.loads(path.read_text())
        mints = raw.get("mints") if isinstance(raw, dict) else raw
        if not isinstance(mints, list) or not mints:
            print("watchlist must contain a non-empty list of mints", file=sys.stderr)
            return 2
        results = []
        for mint in mints:
            try:
                result = scan_mint(str(mint), settings)
            except Exception as exc:  # keep the watch loop alive
                results.append({"mint": mint, "error": str(exc)})
                continue
            store.save(str(mint), result["verdict"].decision, result["verdict"].score, result["payload"])
            if args.out_dir:
                out_dir = Path(args.out_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / f"{mint}.md").write_text(result["memo"])
            results.append(
                {
                    "mint": mint,
                    "decision": result["verdict"].decision,
                    "score": result["verdict"].score,
                    "findings": [f.code for f in result["verdict"].findings],
                }
            )
        print(json.dumps(results, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
