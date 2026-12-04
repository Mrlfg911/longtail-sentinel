# longtail-sentinel

**Source-linked risk memos for long-tail Solana tokens.** Give it a mint, get a
PASS / WATCH / REJECT verdict where every number points at the HTTP call that
produced it.

Built for the **Long Tail: AI Agents with Coingecko Data** hackathon (1–15 Dec 2026).

## The problem

Long-tail tokens are the part of the market where due diligence is hardest and
most expensive: 51M+ onchain tokens, most of them a few hours old, with liquidity
spread over a dozen pools. A trader or a small fund cannot read every pool, holder
list and mint account by hand, and an LLM that "just knows" a token will invent
numbers.

Sentinel is a small autonomous agent that does the boring part: pull the market
side from CoinGecko, pull the ground truth from Solana, and write a memo where
every figure is a citation. If the two sources disagree, the memo says so instead
of picking one.

## What it does

1. **Reads the mint account** over Solana JSON-RPC: decimals, supply, and whether
   mint / freeze authority are still live.
2. **Pulls CoinGecko Onchain data** for the same mint: price, FDV, pool reserves,
   24h volume, pool count, holder count and top-holder shares.
3. **Reconciles the two**: SPL supply vs CoinGecko supply, top-10 concentration
   from both sides, holder-count sanity.
4. **Applies an explicit policy** (JSON, versionable) and emits PASS / WATCH /
   REJECT with a score and one finding per broken rule.
5. **Stores every run in SQLite** so the next memo can say what changed since
   the previous one (price, liquidity, concentration, authorities, verdict).
6. **Renders a Markdown memo** with a `S1..Sn` source table — endpoint, HTTP
   status, fetch time and latency for each call.

No transactions, no private keys, no signing: this agent only reads.

## Quickstart

```bash
git clone https://github.com/<you>/longtail-sentinel
cd longtail-sentinel
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# put your CoinGecko key in .env (CG_API_KEY=...) or export it
set -a && . ./.env && set +a

python -m sentinel.cli scan DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
```

The command prints the memo to stdout. Add `--json` for the machine-readable
payload (same data the memo is rendered from), `--out memo.md` to write it to a
file, or `--db audit.db` to choose the audit trail.

Watchlist mode:

```bash
python -m sentinel.cli watch --file examples/watchlist.json --out-dir memos/
```

Policy: edit `examples/policy.json` or pass `--policy`. `python -m sentinel.cli policy`
prints the active thresholds.

Tests: `python -m pytest -q` (9 tests, no network needed).

## How CoinGecko API is used

CoinGecko is the market-data layer; without it the memo refuses to guess (it
returns REJECT with `NO_COINGECKO_DATA` instead of inventing a price).

| Call | Endpoint | Used for |
|------|----------|----------|
| Token info | `GET /onchain/networks/solana/tokens/{address}/info` | name, symbol, price, FDV, supply, holder count |
| Token market | `GET /onchain/networks/solana/tokens/{address}` | pool count, reserves, 24h volume |
| Top holders | `GET /onchain/networks/solana/tokens/{address}/top_holders` | concentration (top-10 share) |
| Pools | `GET /onchain/networks/solana/tokens/{address}/pools` | liquidity distribution across pools |
| Coin metadata | `GET /coins/solana/contract/{address}` | CoinGecko id / category context |

Every response is stored with its URL, status and fetch timestamp, and the memo's
source table (`S1..Sn`) is generated from those records. If an endpoint fails, the
gap is printed under **Data gaps** instead of being silently dropped.

Data: CoinGecko API (Onchain API, network `solana`) — https://www.coingecko.com/en/api

## How Solana is used

Read-only JSON-RPC against mainnet:

* `getAccountInfo` (base64) on the mint, parsed locally for the SPL mint layout:
  mint authority option/address, supply, decimals, freeze authority.
* `getTokenLargestAccounts` + `getMultipleAccounts` (jsonParsed) to measure top-10
  token-account concentration and, when the RPC allows it, the owner wallets.
* `getSignaturesForAddress` to timestamp the last activity on the mint.
* `getSlot` for the slot the snapshot was taken at.

Public RPCs throttle or block `getTokenLargestAccounts`; Sentinel degrades to
CoinGecko's holder shares and marks the missing side as `n/a` in the memo.

## Why this is not a wrapper

* The verdict is produced by a deterministic rule engine (`sentinel/risk.py`), not
  by a language model, so two runs over the same data always agree.
* The reconciliation step (`sentinel/reconcile.py`) compares CoinGecko against
  Solana and can reject a token whose reported supply or concentration does not
  match the chain — something a single-source wrapper cannot do.
* The audit trail (`sentinel/store.py`) turns each run into a diff: "liquidity
  −38%, top-10 +12 pp, verdict WATCH → REJECT".
* Policy is data, not code: thresholds live in JSON and are printed in every memo.

## Built during the hackathon

The repository was created on 4 Dec 2026 for this hackathon; there is no prior
version of this project.

## Layout

```
sentinel/
  cli.py         # scan / watch / history / policy
  coingecko.py   # Onchain + coins API client, provenance-aware
  solana.py      # JSON-RPC client + SPL mint parser
  reconcile.py   # CoinGecko vs Solana differences
  risk.py        # deterministic policy engine
  memo.py        # Markdown + JSON renderers with S1..Sn citations
  store.py       # SQLite audit trail and run-to-run diff
tests/           # 9 offline tests (policy engine, mint parser, reconciliation)
examples/        # watchlist and policy examples
```

## License

MIT.
