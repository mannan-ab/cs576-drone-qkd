# QKD block -> HKDF-SHA256 -> AES-256-GCM session keys for per-hop message protection.

from __future__ import annotations

import os
import struct

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

BLOCK_BYTES = 32            # one 256-bit QKD block


def derive_session_key(qkd_block: bytes, link: str, tier: str, session: int) -> bytes:
    # HKDF-SHA256(qkd_block) -> 32-byte AES-256 key bound to (link, tier, session).
    if len(qkd_block) != BLOCK_BYTES:
        raise ValueError("a QKD block is 256 bits (32 bytes)")
    info = f"drone-qkd|{link}|{tier}|{session}".encode()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(qkd_block)


class Session:
    # One direction of one link, one tier: seals/opens messages with one session key.

    def __init__(self, qkd_block: bytes, link: str, tier: str, session: int):
        self.key = derive_session_key(qkd_block, link, tier, session)
        self.aead = AESGCM(self.key)
        self.header = f"{link}|{tier}|{session}".encode()
        self.counter = 0

    def seal(self, plaintext: bytes) -> tuple:
        nonce = struct.pack(">IQ", 0, self.counter)          # 96-bit, never repeats
        self.counter += 1
        return nonce, self.aead.encrypt(nonce, plaintext, self.header)

    def open(self, nonce: bytes, ciphertext: bytes) -> bytes:
        return self.aead.decrypt(nonce, ciphertext, self.header)  # raises if tampered


def demo():
    from cryptography.exceptions import InvalidTag
    block = os.urandom(BLOCK_BYTES)          # stands in for a block both ends drew from QKD
    tx = Session(block, "H1-BASE", "telemetry", session=7)
    rx = Session(block, "H1-BASE", "telemetry", session=7)
    msgs = [f"telemetry #{i}: pos=(150,250,60) batt=97%".encode() for i in range(1000)]
    sealed = [tx.seal(m) for m in msgs]
    assert all(rx.open(n, c) == m for (n, c), m in zip(sealed, msgs))
    print(f"1 QKD block (256 bits) -> 1 AES-256-GCM session key -> {len(msgs)} messages "
          f"({sum(len(m) for m in msgs) * 8:,} bits) protected")
    n, c = sealed[0]
    tampered = bytes([c[0] ^ 1]) + c[1:]
    try:
        rx.open(n, tampered)
    except InvalidTag:
        print("a flipped ciphertext bit is detected (GCM tag check fails)")
    other = Session(os.urandom(BLOCK_BYTES), "H1-BASE", "telemetry", session=8)
    try:
        other.open(n, c)
    except InvalidTag:
        print("after a refresh, the new session key cannot open the old session's traffic")


if __name__ == "__main__":
    demo()
