# The AES-256-GCM session-key refresh that the key accounting stands for.

import os

import pytest

pytest.importorskip("cryptography")
from cryptography.exceptions import InvalidTag  # noqa: E402

from agent.crypto import Session, derive_session_key  # noqa: E402


def test_both_ends_derive_the_same_key_and_round_trip():
    block = os.urandom(32)
    tx, rx = Session(block, "H1-BASE", "command", 1), Session(block, "H1-BASE", "command", 1)
    n, c = tx.seal(b"RTB now")
    assert rx.open(n, c) == b"RTB now"


def test_keys_differ_per_link_tier_and_session():
    b = os.urandom(32)
    keys = {derive_session_key(b, link, tier, s) for link in ("H1-BASE", "H2-BASE")
            for tier in ("command", "telemetry") for s in (1, 2)}
    assert len(keys) == 8


def test_nonces_never_repeat_and_tampering_is_detected():
    s = Session(os.urandom(32), "D1-H1", "telemetry", 3)
    sealed = [s.seal(b"x") for _ in range(500)]
    assert len({n for n, _ in sealed}) == 500
    n, c = sealed[0]
    with pytest.raises(InvalidTag):
        Session(os.urandom(32), "D1-H1", "telemetry", 3).open(n, c)   # wrong key
    with pytest.raises(InvalidTag):
        s.open(n, bytes([c[0] ^ 1]) + c[1:])                          # flipped bit


def test_block_must_be_256_bits():
    with pytest.raises(ValueError):
        derive_session_key(b"short", "a-b", "command", 0)
