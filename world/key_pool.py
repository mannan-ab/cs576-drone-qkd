# Per-link key pool: buffer, 256-bit blocks and command-only reserve.

from __future__ import annotations

BLOCK_BITS = 256  # one AES-256 session key per block


class KeyPool:
    def __init__(self, capacity_bits: float, reserve_fraction: float = 0.20):
        # capacity_bits : maximum key the pool can hold (tank size).
        if capacity_bits <= 0:
            raise ValueError("capacity_bits must be positive")
        if not 0.0 <= reserve_fraction < 1.0:
            raise ValueError("reserve_fraction must be in [0, 1)")

        self.capacity = float(capacity_bits)
        self.reserve = reserve_fraction * self.capacity
        self.level = 0.0            # starts empty; fills over time
        # Two different counters :
        #   depletion_events : a draw left the pool at EXACTLY zero. Rare with fractional
        #                      key, so do not rely on it as the "ran dry" metric.
        #   shortfalls       : a request was REFUSED for lack of key. This is the number of
        #                      messages that lost QKD protection on this link -- use this.
        self.depletion_events = 0
        self.shortfalls = 0

    # filling
    def fill(self, bits: float) -> None:
        # Add newly generated key. Call each tick with k(d) * dt. Caps at capacity.
        if bits < 0:
            raise ValueError("cannot fill a negative amount")
        self.level = min(self.capacity, self.level + bits)

    # draining
    def available(self, is_command: bool) -> float:
        # Usable key for this request.
        if is_command:
            return self.level
        return max(0.0, self.level - self.reserve)

    def can_serve(self, bits: float, is_command: bool) -> bool:
        # True if this request could be satisfied right now (no key taken).
        return self.available(is_command) >= bits

    def consume(self, bits: float, is_command: bool) -> bool:
        # Try to take `bits` of key for a message on this link.
        if bits < 0:
            raise ValueError("cannot consume a negative amount")
        if self.available(is_command) >= bits:
            self.level -= bits
            if self.level <= 1e-9:          # treat ~0 as empty
                self.level = 0.0
                self.depletion_events += 1
            return True
        self.shortfalls += 1
        return False

    # status
    def fullness(self) -> float:
        # 0.0 (empty) .. 1.0 (full). Used by key-aware routing to rank links.
        return self.level / self.capacity if self.capacity > 0 else 0.0

    def __repr__(self) -> str:
        return (f"KeyPool(level={self.level:.0f}/{self.capacity:.0f} bits, "
                f"{self.fullness()*100:.0f}% full, "
                f"reserve={self.reserve:.0f}, depletions={self.depletion_events}, "
                f"shortfalls={self.shortfalls})")


if __name__ == "__main__":
    # Short demo: one link at 300 m, filled by the real k(d), drained by traffic.
    from world.kd_model import key_rate

    distance_m = 300.0
    rate = key_rate(distance_m)                 # bits/sec from kd_model
    dt = 1.0                                     # one-second ticks
    pool = KeyPool(capacity_bits=rate * 5)       # tank holds ~5 s of key
    print(f"Link at {distance_m:.0f} m, k(d) = {rate:,.0f} bps, "
          f"capacity = {pool.capacity:,.0f} bits\n")

    # messages per second: each command takes one 256-bit block
    commands_per_sec = 40
    telemetry_per_sec = 30
    print(f"{'t':>3} {'fill':>9} {'cmd ok':>7} {'tele ok':>8} {'level':>10} {'full%':>6}")
    for t in range(1, 11):
        pool.fill(rate * dt)
        cmd_ok = sum(pool.consume(BLOCK_BITS, is_command=True)
                     for _ in range(commands_per_sec))
        tele_ok = sum(pool.consume(BLOCK_BITS / 20, is_command=False)
                      for _ in range(telemetry_per_sec))
        print(f"{t:>3} {rate*dt:>9,.0f} {cmd_ok:>7} {tele_ok:>8} "
              f"{pool.level:>10,.0f} {pool.fullness()*100:>5.0f}%")

    print(f"\nFinal: {pool!r}")
