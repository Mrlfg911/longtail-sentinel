import base64
import struct

from sentinel.solana import parse_mint_account


def _mint_bytes(mint_authority: bytes | None, supply: int, decimals: int, freeze: bytes | None) -> str:
    raw = bytearray(82)
    struct.pack_into("<I", raw, 0, 1 if mint_authority else 0)
    if mint_authority:
        raw[4:36] = mint_authority
    struct.pack_into("<Q", raw, 36, supply)
    raw[44] = decimals
    raw[45] = 1
    struct.pack_into("<I", raw, 46, 1 if freeze else 0)
    if freeze:
        raw[50:82] = freeze
    return base64.b64encode(bytes(raw)).decode()


def test_parse_mint_with_authorities():
    auth = bytes([0x11] * 32)
    info = parse_mint_account("Mint111", _mint_bytes(auth, 1_500_000_000, 6, auth))
    assert info.decimals == 6
    assert info.supply_raw == 1_500_000_000
    assert info.mint_authority is not None
    assert info.freeze_authority is not None
    assert info.is_initialized is True


def test_parse_mint_renounced():
    info = parse_mint_account("Mint222", _mint_bytes(None, 42, 9, None))
    assert info.mint_authority is None
    assert info.freeze_authority is None
    assert info.supply_tokens == 42 / 10**9
