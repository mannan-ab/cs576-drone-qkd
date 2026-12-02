# Per-hop key spending: session refresh, priority tiers and the command-only reserve.

from __future__ import annotations

from traffic.generator import COMMAND, TELEMETRY, ROUTINE
from world.key_pool import BLOCK_BITS

QKD = "qkd"
STANDARD = "standard"


class Scheduler:
    def __init__(self, use_refresh: bool = True, use_priority: bool = True,
                 refresh_s: float = 1.0, stretched_refresh_s: float = 5.0,
                 stretch_below: float = 0.50, skip_below: float = 0.20):
        # refresh_s : how long a session key lasts while the pool is healthy.
        self.use_refresh = use_refresh
        self.use_priority = use_priority
        self.refresh_s = refresh_s
        self.stretched_refresh_s = stretched_refresh_s
        self.stretch_below = stretch_below
        self.skip_below = skip_below
        self._session_until = {}          # (peer, tier) -> time the paid-for key expires
        self.stats = {t: {"qkd": 0, "standard": 0, "refused": 0, "skipped": 0,
                          "key_bits": 0} for t in (COMMAND, TELEMETRY, ROUTINE)}

    # bookkeeping
    def _result(self, tier: int, ok: bool, bits: int = 0, skipped: bool = False,
                refused: bool = False) -> str:
        s = self.stats[tier]
        s["key_bits"] += bits
        if skipped:
            s["skipped"] += 1
        if refused:
            s["refused"] += 1
        s[QKD if ok else STANDARD] += 1
        return QKD if ok else STANDARD

    # the decision
    def protect(self, tier: int, peer: str, hw, now: float) -> str:
        # Decide protection for one message on the hop to `peer`; spends key if it uses any.
        if self.use_priority and tier == ROUTINE:
            return self._result(tier, False)                      # never uses QKD key

        is_command = self.use_priority and tier == COMMAND        # only then may use the reserve

        if tier == COMMAND or not self.use_refresh:
            # fresh block per message (commands always; everyone when refresh is off)
            ok = hw.consume(peer, BLOCK_BITS, is_command)
            return self._result(tier, ok, BLOCK_BITS if ok else 0, refused=not ok)

        # session key (key refresh)
        key = (peer, tier)
        trusted = getattr(hw, "trusted", None)
        if trusted is not None and not trusted(peer):
            self._session_until.pop(key, None)    # link just flagged: retire its session key
        elif self._session_until.get(key, -1.0) > now:
            return self._result(tier, True)                       # already paid for

        interval = self.refresh_s
        if self.use_priority:
            fullness = hw.fullness(peer)
            if fullness <= self.skip_below:
                return self._result(tier, False, skipped=True)    # degrade: no new QKD key
            if fullness <= self.stretch_below:
                interval = self.stretched_refresh_s               # degrade: refresh less often

        ok = hw.consume(peer, BLOCK_BITS, False)
        if ok:
            self._session_until[key] = now + interval
        return self._result(tier, ok, BLOCK_BITS if ok else 0, refused=not ok)
