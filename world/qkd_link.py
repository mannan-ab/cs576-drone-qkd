# Per-link QBER, intercept-resend model, alarm threshold and trust recovery.

from __future__ import annotations

import math
import random
from dataclasses import dataclass

# constants
QBER_THRESHOLD = 0.11            # BB84 abort threshold: secret fraction hits zero here
INTERCEPT_RESEND_ERROR = 0.25    # QBER added per unit of intercepted fraction
BASE_QBER = 0.02                 # ASSUMPTION: error rate of a very short, hovering link
QBER_PER_METRE = 0.00004         # ASSUMPTION: error rate grows with distance
MOTION_QBER_PENALTY = 0.01       # ASSUMPTION: extra errors when an endpoint is moving
MAX_BASE_QBER = 0.09             # normal noise alone never reaches the 11% threshold
DEFAULT_SAMPLE_BITS = 2000       # ASSUMPTION: bits compared per round to estimate QBER
DEFAULT_CLEAN_ROUNDS = 5         # clean rounds in a row needed to trust a flagged link


# pure functions
def binary_entropy(q: float) -> float:
    # h(q) = -q*log2(q) - (1-q)*log2(1-q), with h(0) = h(1) = 0.
    if q <= 0.0 or q >= 1.0:
        return 0.0
    return -q * math.log2(q) - (1.0 - q) * math.log2(1.0 - q)


def secret_fraction(q: float) -> float:
    # Asymptotic BB84 secret-key fraction 1 - 2h(Q), clamped at 0 (Shor-Preskill).
    return max(0.0, 1.0 - 2.0 * binary_entropy(q))


def base_qber(distance_m: float, moving: bool = False) -> float:
    # Normal-conditions QBER for a link of this length (no eavesdropper).
    q = BASE_QBER + QBER_PER_METRE * max(0.0, distance_m)
    if moving:
        q += MOTION_QBER_PENALTY
    return min(q, MAX_BASE_QBER)


def true_qber(q_base: float, eve_fraction: float) -> float:
    # QBER once an intercept-resend eavesdropper taps `eve_fraction` of the photons.
    e = INTERCEPT_RESEND_ERROR * eve_fraction
    q = q_base + e * (1.0 - 2.0 * q_base)
    return min(max(q, 0.0), 0.5)


# one round's outcome
@dataclass
class RoundResult:
    raw_bits: float      # key produced this round, before the keep/discard decision
    kept_bits: float     # key actually released to the pool (0 if discarded)
    qber_true: float     # underlying error rate (known to the simulator, not the drones)
    qber_est: float      # noisy estimate -- what the drones actually see
    scale: float         # fraction of raw key surviving privacy amplification, 0..1
    alarm: bool          # estimate crossed the threshold this round
    suspect: bool        # link flagged AFTER this round
    discarded: bool      # this round's key was thrown away / quarantined
    flagged_now: bool    # link just became suspect (agent should broadcast this)
    cleared_now: bool    # link just regained trust


class QKDLink:
    # The trust state of one QKD link. One instance per link.

    def __init__(self, seed=0, threshold: float = QBER_THRESHOLD,
                 sample_bits: int = DEFAULT_SAMPLE_BITS,
                 clean_rounds_to_trust: int = DEFAULT_CLEAN_ROUNDS):
        if not 0.0 < threshold < 0.5:
            raise ValueError("threshold must be in (0, 0.5)")
        if sample_bits <= 0:
            raise ValueError("sample_bits must be positive")
        if clean_rounds_to_trust < 1:
            raise ValueError("clean_rounds_to_trust must be at least 1")

        self.rng = random.Random(seed)
        self.threshold = threshold
        self.sample_bits = int(sample_bits)
        self.clean_rounds_to_trust = int(clean_rounds_to_trust)

        self.eve_fraction = 0.0      # set by the attack injector, 0 = nobody listening
        self.suspect = False
        self._clean_streak = 0

        # counters for the evaluation metrics
        self.rounds = 0
        self.alarms = 0
        self.detections = 0          # alarms while an eavesdropper was really present
        self.false_alarms = 0        # alarms with nobody listening (noise only)
        self.missed_rounds = 0       # eavesdropper present but no alarm (below threshold)
        self.kept_bits_total = 0.0
        self.discarded_bits_total = 0.0

    # attack injection
    def set_eavesdropper(self, fraction: float) -> None:
        # Start (or change) an intercept-resend attack tapping `fraction` of the photons.
        if not 0.0 <= fraction <= 1.0:
            raise ValueError("fraction must be in [0, 1]")
        self.eve_fraction = float(fraction)

    def clear_eavesdropper(self) -> None:
        self.eve_fraction = 0.0

    # one tick
    def _estimate(self, q_true: float) -> float:
        # Noisy QBER estimate from `sample_bits` compared bits (normal approx. of binomial).
        n = self.sample_bits
        sd = math.sqrt(n * q_true * (1.0 - q_true))
        errors = self.rng.gauss(n * q_true, sd)
        return min(max(errors, 0.0), float(n)) / n

    def process_round(self, raw_bits: float, distance_m: float,
                      moving: bool = False) -> RoundResult:
        # Judge one round of freshly generated key and decide how much of it to keep.
        if raw_bits < 0:
            raise ValueError("raw_bits cannot be negative")

        q_base = base_qber(distance_m, moving)
        q_true = true_qber(q_base, self.eve_fraction)
        q_est = self._estimate(q_true)
        alarm = q_est > self.threshold

        r_base = secret_fraction(q_base)
        scale = secret_fraction(q_true) / r_base if r_base > 0 else 0.0
        scale = min(1.0, max(0.0, scale))

        flagged_now = cleared_now = False
        if alarm:
            flagged_now = not self.suspect
            self.suspect = True
            self._clean_streak = 0
            usable = False
        elif self.suspect:
            self._clean_streak += 1
            if self._clean_streak >= self.clean_rounds_to_trust:
                self.suspect = False
                self._clean_streak = 0
                cleared_now = True
                usable = True
            else:
                usable = False       # clean, but still quarantined
        else:
            usable = True

        kept = raw_bits * scale if usable else 0.0

        self.rounds += 1
        if alarm:
            self.alarms += 1
            if self.eve_fraction > 0:
                self.detections += 1
            else:
                self.false_alarms += 1
        elif self.eve_fraction > 0:
            self.missed_rounds += 1
        self.kept_bits_total += kept
        self.discarded_bits_total += raw_bits - kept

        return RoundResult(raw_bits=raw_bits, kept_bits=kept, qber_true=q_true,
                           qber_est=q_est, scale=scale, alarm=alarm,
                           suspect=self.suspect, discarded=not usable,
                           flagged_now=flagged_now, cleared_now=cleared_now)

    def stats(self) -> dict:
        return {
            "rounds": self.rounds, "alarms": self.alarms,
            "detections": self.detections, "false_alarms": self.false_alarms,
            "missed_rounds": self.missed_rounds,
            "kept_bits": self.kept_bits_total,
            "discarded_bits": self.discarded_bits_total,
        }

    def __repr__(self) -> str:
        return (f"QKDLink(suspect={self.suspect}, eve={self.eve_fraction:.2f}, "
                f"rounds={self.rounds}, alarms={self.alarms})")


# demo
if __name__ == "__main__":
    d = 300.0
    qb = base_qber(d)
    print(f"Link at {d:.0f} m hovering: base QBER = {qb:.1%}, threshold = {QBER_THRESHOLD:.0%}\n")

    print("1) How much of the eavesdropper's tapping is caught, and what it costs in key")
    print(f"{'tapped':>7} {'true QBER':>10} {'key kept':>9} {'alarm rate':>11}")
    for f in [0.0, 0.1, 0.2, 0.3, 0.4, 0.6, 0.8, 1.0]:
        link = QKDLink(seed=1)
        link.set_eavesdropper(f)
        alarms = 0
        for _ in range(200):
            alarms += link.process_round(1000, d).alarm
            link.suspect = False           # judge each round independently here
            link._clean_streak = 0
        q = true_qber(qb, f)
        scale = secret_fraction(q) / secret_fraction(qb)
        print(f"{f:>7.0%} {q:>10.1%} {scale:>9.0%} {alarms/200:>11.0%}")
    print("   -> up to ~20% tapping nobody is alarmed, yet the key supply is already cut by two\n"
          "      thirds or more; the alarm fires reliably from ~40% (QBER well past 11%).\n")

    print("2) Attack timeline: attack on rounds 5-9, then it stops")
    link = QKDLink(seed=2)
    print(f"{'round':>5} {'eve':>5} {'QBER est':>9} {'kept bits':>10} {'state':>22}")
    for r in range(0, 20):
        if r == 5:
            link.set_eavesdropper(0.8)
        if r == 10:
            link.clear_eavesdropper()
        res = link.process_round(1000, d)
        state = "TRUSTED"
        if res.flagged_now:
            state = "ALARM -> flagged"
        elif res.cleared_now:
            state = "trust restored"
        elif res.suspect:
            state = "quarantined"
        print(f"{r:>5} {link.eve_fraction:>5.0%} {res.qber_est:>9.1%} "
              f"{res.kept_bits:>10,.0f} {state:>22}")
    print(f"\nStats: {link.stats()}")
