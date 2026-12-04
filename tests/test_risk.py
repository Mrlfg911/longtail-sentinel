from sentinel.coingecko import CGSnapshot, CGToken
from sentinel.config import Policy
from sentinel.reconcile import Mismatch, reconcile
from sentinel.risk import evaluate
from sentinel.solana import HolderAccount, MintInfo, SolanaFacts


def _chain(top_shares=(20.0, 8.0, 2.0), authority=None, supply=1_000_000.0):
    mint = MintInfo(
        address="Mint111",
        decimals=6,
        supply_raw=int(supply * 10**6),
        mint_authority=authority,
        freeze_authority=None,
        is_initialized=True,
    )
    holders = [
        HolderAccount(token_account=f"acc{i}", owner=f"owner{i}", amount_raw=0, pct_of_supply=share)
        for i, share in enumerate(top_shares)
    ]
    return SolanaFacts(mint=mint, holders=holders)


def _cg(price=0.01, liquidity=250_000.0, fdv=5_000_000.0, holders=1_500, top10=30.0, supply=1_000_000.0):
    token = CGToken(
        address="Mint111",
        name="Test Token",
        symbol="TEST",
        decimals=6,
        price_usd=price,
        fdv_usd=fdv,
        market_cap_usd=fdv,
        total_reserve_usd=liquidity,
        volume_24h_usd=50_000.0,
        total_supply=supply,
        holder_count=holders,
        coingecko_coin_id="test-token",
        pool_count=2,
    )
    return CGSnapshot(
        token=token,
        holders=[{"share": top10 / 100}],
        pools=[
            {"reserve_in_usd": str(liquidity * 0.7)},
            {"reserve_in_usd": str(liquidity * 0.3)},
        ],
        coin_meta={},
        sources=[],
        errors=[],
    )


def test_clean_token_passes():
    verdict = evaluate(_cg(), _chain(), Policy())
    assert verdict.decision == "PASS", verdict.to_dict()
    assert verdict.score == 100


def test_live_mint_authority_rejects():
    verdict = evaluate(_cg(), _chain(authority="Dep1oyer111"), Policy())
    assert verdict.decision == "REJECT"
    assert any(f.code == "MINT_AUTHORITY_LIVE" for f in verdict.findings)


def test_thin_liquidity_rejects():
    verdict = evaluate(_cg(liquidity=5_000.0), _chain(), Policy())
    assert verdict.decision == "REJECT"
    assert any(f.code == "LIQUIDITY_BELOW_MIN" for f in verdict.findings)


def test_concentration_rejects():
    verdict = evaluate(_cg(), _chain(top_shares=(60.0, 15.0)), Policy())
    assert verdict.decision == "REJECT"
    assert any(f.code == "TOP10_CONCENTRATION" for f in verdict.findings)


def test_mid_concentration_watches():
    verdict = evaluate(_cg(), _chain(top_shares=(45.0, 8.0)), Policy())
    assert verdict.decision == "WATCH"


def test_supply_mismatch_is_flagged():
    cg, chain = _cg(supply=1_000_000.0), _chain(supply=900_000.0)
    mismatches = reconcile(cg, chain)
    supply = [m for m in mismatches if m.field == "total_supply"][0]
    assert supply.delta and supply.delta > 5
    verdict = evaluate(cg, chain, Policy(), mismatches)
    assert any(f.code == "SUPPLY_MISMATCH" for f in verdict.findings)


def test_no_cg_data_is_rejected():
    empty = CGSnapshot(token=None, holders=[], pools=[], coin_meta={}, sources=[], errors=["token_info: HTTP 401"])
    verdict = evaluate(empty, _chain(), Policy())
    assert verdict.decision == "REJECT"
    assert any(f.code == "NO_COINGECKO_DATA" for f in verdict.findings)
