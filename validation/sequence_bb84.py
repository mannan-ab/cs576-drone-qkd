# Cross-check of channel QBER against the SeQUeNCe BB84 implementation.

from __future__ import annotations

import csv
from pathlib import Path


def run_bb84(distance_m: float, fidelity: float, attenuation_db_per_m: float = 0.0002,
             key_bits: int = 256, n_keys: int = 10, seed: int = 0) -> dict:
    from sequence.components.optical_channel import ClassicalChannel, QuantumChannel
    from sequence.kernel.timeline import Timeline
    from sequence.qkd.BB84 import pair_bb84_protocols
    from sequence.topology.node import QKDNode

    class KeyManager:
        # Minimal 'upper protocol' that asks BB84 for keys and collects them.
        def __init__(self, timeline):
            self.timeline, self.lower_protocols, self.keys = timeline, [], []

        def send_request(self):
            for p in self.lower_protocols:
                p.push(key_bits, n_keys)

        def pop(self, info):
            self.keys.append(info)

    tl = Timeline(1e13)                       # up to 10 simulated seconds (picoseconds)
    alice = QKDNode("alice", tl, stack_size=1)
    bob = QKDNode("bob", tl, stack_size=1)
    alice.set_seed(seed)
    bob.set_seed(seed + 1)
    pair_bb84_protocols(alice.protocol_stack[0], bob.protocol_stack[0])

    for name, a, b in (("qc_ab", alice, bob), ("qc_ba", bob, alice)):
        qc = QuantumChannel(name, tl, attenuation=attenuation_db_per_m, distance=distance_m,
                            polarization_fidelity=fidelity)
        qc.set_ends(a, b.name)
    for name, a, b in (("cc_ab", alice, bob), ("cc_ba", bob, alice)):
        cc = ClassicalChannel(name, tl, distance=distance_m)
        cc.set_ends(a, b.name)

    km_a, km_b = KeyManager(tl), KeyManager(tl)
    for km, node in ((km_a, alice), (km_b, bob)):
        km.lower_protocols.append(node.protocol_stack[0])
        node.protocol_stack[0].upper_protocols.append(km)

    tl.init()
    km_a.send_request()
    tl.run()
    p = alice.protocol_stack[0]
    rates = p.error_rates or []
    thr = p.throughputs or []
    return {"distance_m": distance_m, "fidelity": fidelity,
            "keys": len(km_a.keys),
            "qber": sum(rates) / len(rates) if rates else None,
            "throughput_bps": sum(thr) / len(thr) if thr else None}


def main():
    out = Path(__file__).resolve().parent.parent / "results"
    out.mkdir(exist_ok=True)
    rows = []
    print("1) Channel noise -> QBER (300 m, SeQUeNCe BB84, 10 keys x 256 bits each)")
    print(f"{'1 - fidelity':>13} {'expected QBER':>14} {'SeQUeNCe QBER':>14}")
    for err in (0.0, 0.02, 0.04, 0.064, 0.10, 0.16):
        r = run_bb84(300.0, fidelity=1.0 - err)
        r["test"], r["depolarising_prob"], r["expected_qber"] = "noise", err, err / 2
        rows.append(r)
        q = "n/a" if r["qber"] is None else f"{r['qber']:.2%}"
        print(f"{err:>13.1%} {err / 2:>14.2%} {q:>14}")
    print("\n2) Key throughput vs distance (fidelity 0.936 => QBER ~3.2%, SeQUeNCe fibre model)")
    print(f"{'distance':>9} {'throughput bps':>15}")
    for d in (100.0, 200.0, 600.0, 1200.0, 5000.0, 20000.0):
        r = run_bb84(d, fidelity=0.936, attenuation_db_per_m=0.0002)
        r["test"], r["depolarising_prob"], r["expected_qber"] = "distance", 0.064, 0.032
        rows.append(r)
        t = "n/a" if r["throughput_bps"] is None else f"{r['throughput_bps']:,.0f}"
        print(f"{d:>8.0f}m {t:>15}")
    keys = sorted({k for r in rows for k in r})
    with open(out / "sequence_validation.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    print(f"\nWritten to {out / 'sequence_validation.csv'}")


if __name__ == "__main__":
    main()
