# Key-Aware Secure Routing for Drone Networks in Contested Environments — Final Report

CS 576 · Abdul Mannan Kitab, Shuchi Kundaliya



## 1. Problem

Quantum key distribution (QKD) gives two endpoints a shared key whose secrecy rests on
physics: measuring the quantum signal disturbs it, so an eavesdropper raises the quantum bit
error rate (QBER) and is detected. Drones can now carry QKD optics, but the key they make is
scarce. Measured drone QKD delivers **8.48 kbps at 200 m** (Tian et al., PRL 2024) and
**79.5 kbps at 100 m / 2.76 kbps at 1.2 km** (Zhou et al., 2026 preprint), while a swarm
exchanges **megabits per second** of commands, telemetry and sensor data. In a contested area
an adversary may also tap the quantum links, and any round whose QBER exceeds ≈ 11 % must be
thrown away.

**Question.** With key that arrives ~1000× slower than data, and links that can be attacked,
how should each drone decide *which messages get QKD-derived keys, over which links*, with no
central controller?

**Measured by:** the share of *sensitive* messages (commands, telemetry) protected by
QKD-derived keys on **every** hop, per tier; sensitive hops sent without QKD over a tapped
link (target 0); time to reroute after an attack (target < 5 s); refused key requests; path
length (latency proxy); battery spent repositioning; and recovery after losing a drone.

## 2. Platform and system

**Emerging platform:** a swarm of UAVs programmed as a distributed system. Every drone runs
the same agent (`agent/agent.py`) and knows only:

* its own hardware — position, battery, and *its own* QKD links (pool levels, key rates,
  QBER flags) — through a five-call `Hardware` interface (`position`, `battery`, `links`,
  `consume`, `goto`, plus `trusted`);
* what other drones tell it — link-state adverts flooded over the network
  (`agent/link_state.py`). Each agent rebuilds its own network map from adverts and forgets
  drones that go silent.

There is no global view. The same agent code runs (a) in lock-step against a simulated world
for experiments, (b) as **separate OS processes talking over UDP** (`--udp-demo`; every
process rebuilt the full 7-node map from adverts alone), and (c) with a hub flown by **PX4**
through MAVSDK (`flight/`).

**The world** (`world/`) is ground truth that agents never see directly:

| component | model | file |
|---|---|---|
| key rate k(d) | log-linear interpolation through the three measured points; ×0.89 while moving | `world/kd_model.py` |
| key pool | 100,000-bit buffer per link, 256-bit blocks, 20 % command-only reserve | `world/key_pool.py` |
| QKD link | base QBER 2 % + 4·10⁻⁵/m (+1 % moving); intercept-resend on fraction f adds 0.25·f·(1−2q₀); 2,000-bit sample estimate; alarm > 11 %; trust after 5 clean rounds | `world/qkd_link.py` |
| link manager | positions → distance → k(d) → QBER → pool, every tick | `world/link_manager.py` |
| traffic | Poisson; 15 % commands, 35 % telemetry, 50 % routine | `traffic/generator.py` |

## 3. The five strategies

1. **Key refresh** (`agent/scheduler.py`, `agent/crypto.py`). A 256-bit QKD block is fed
   through HKDF-SHA256 into an AES-256-GCM session key that protects all messages of one
   tier on one hop until it is refreshed (1 s; 5 s when the pool is below half). The
   cryptography is real (`python -m agent.crypto`: one block protects 1,000 messages;
   tampering and stale keys are rejected).
2. **Priority scheduling.** Commands take a fresh block each and may use the 20 % reserve;
   telemetry shares sessions and stops drawing new key once a pool is down to the reserve;
   routine traffic never spends QKD key.
3. **Key-aware routing** (`agent/routing.py`). Dijkstra over
   `cost = 1 + α·(1 − fullness)² + β·8000/k(d)` (α = 4, β = 0.5), telemetry seeing only the
   part of each pool above the reserve; flagged links cost ∞; 20 % hysteresis to stop
   flapping; visited drones avoided (no loops). If no keyed path exists the message takes the
   fewest-hop path that avoids flagged links (stepping back through a visited drone if that
   is the only clean way, because news of a flag takes one tick to spread), and is marked
   degraded. The router is checked against NetworkX on 100 random cases.
4. **Eavesdropper response** (`world/qkd_link.py`, agents). An alarmed round's key is
   discarded; the link is flagged in the endpoints' adverts; routing avoids it; session keys
   on it are retired; it is trusted again after 5 consecutive clean rounds.
5. **Key-aware repositioning** (`agent/reposition.py`). A hub whose link has been ≤ 20 % full
   for 30 s evaluates 8 candidate spots 50 m away (leash 200 m from home, keep ≥ 20 m from
   other drones, never break a link), scores them by Σ (1 − fullness)·k(d), and moves only if
   the gain pays for the key lost while flying; cooldown 60 s; returns home once healthy.

## 4. Experiments

| experiment | layout | load | key rate | duration | seeds |
|---|---|---|---|---|---|
| ablation (7 configurations) | demo, 7 nodes | 300 msg/s | measured | 90 s | 10 |
| scarcity ablation | demo | 300 | 0.6× | 400 s | 10 |
| sensitivity | demo | 300 | 0.4–2.0× | 200 s | 10 |
| load sweep | demo | 100–500 | measured | 90 s | 10 |
| routing weight α | demo | 300 | 0.6× | 400 s | 10 |
| 100 m anchor removed | demo | 300 | 0.6× | 400 s | 10 |
| drone failure (H2 lost at 40 s) | demo + D1–D2, D3–D4 | 150, 300 | measured | 120 s | 10 |
| scaling | random, 10–50 drones | 75/field drone | measured | 60 s | 6 layouts |

Every demo-layout run includes an eavesdropper tapping 80 % of photons on BASE–H1 from 40 s
to 60 s. "Systems" in the sweeps: **shortest** (config 4: shortest path + refresh +
priorities), **random multipath** (4r), **key-aware** (5) and **full system** (6).
Experiments run in parallel worker processes (`experiments/runner.py`); results are
identical for any number of workers.

## 5. Results

All tables with every column: [RESULTS_TABLES.md](RESULTS_TABLES.md). Figures:
`results/figures/`.

### 5.1 Ablation — each strategy adds protection (normal key rate)

![ablation](../results/figures/ablation.png)

| configuration | sensitive protected | commands | telemetry | refused key requests |
|---|---|---|---|---|
| 1 naive: shortest path, QKD for every message | 9.8 % ± 0.2 | 7.9 % | 10.6 % | 36,287 |
| 2 + priority tiers only | 38.5 % ± 0.2 | 75.5 % | 22.7 % | 9,811 |
| 3 naive + key refresh | 76.2 % ± 2.1 | 79.1 % | 75.0 % | 6,579 |
| 4 + refresh + priority scheduling | 75.8 % ± 3.1 | 79.9 % | 74.0 % | 2,700 |
| 4r random multipath instead of shortest | 86.8 % ± 0.3 | 86.6 % | 86.9 % | 1,782 |
| 5 + key-aware routing | **95.7 % ± 0.8** | **99.1 %** | 94.3 % | 38 |
| 6 + repositioning (full system) | **95.7 % ± 0.8** | **99.1 %** | 94.3 % | 38 |

* Key refresh is the largest single step (+38 points over the naive baseline): one block now
  protects a session instead of one message.
* Priority scheduling barely changes the total but cuts refused key requests from 6,579 to
  2,700, because routine traffic stops competing for key; commands are protected first.
* Key-aware routing removes almost every shortfall (38 refused requests out of ~13,500
  sensitive messages) at a cost of 0.1 extra hop on average (2.10 vs 2.00).
* Repositioning never triggers at the measured key rate: pools never stay below 20 % for 30 s.
  Its effect appears under scarcity (§5.3).

### 5.2 Eavesdropper — detected in the first round, avoided at once

![attack](../results/figures/attack_timeline.png)

| 80 % intercept-resend on BASE–H1, 40–60 s | detection | reroute | sensitive hops sent without QKD over the tapped link | hops that used key from a flagged link |
|---|---|---|---|---|
| shortest path (configs 1–4) | 0 s | never | 2,236 | 0 |
| random multipath (4r) | 0 s | never | 1,479 | 0 |
| key-aware (5, 6) | 0 s | **0 s** | **0** | 0 |

Targets from the proposal — reroute in under 5 s and 0 messages exposed over the tapped
link — are met in all 10 seeds, and also under scarce key (§5.3, after the fix described in
§6). An 80 % tap raises QBER to ≈ 22 %, so the first 2,000-bit sample raises the alarm
(the photon-level check in §5.8 gives a 98 % alarm rate already at a 40 % tap). The cost is
visible in the lower panel: with BASE–H1 quarantined, all traffic flows through H2, whose pool
drains; just after the attack key-aware protection dips for ≈ 5 s until BASE–H1 is trusted
again (5 clean rounds).

### 5.3 Scarce key — repositioning makes more key

![reposition](../results/figures/reposition_timeline.png)

At 0.6× the measured key rate (400 s, 10 seeds):

| configuration | sensitive | commands | telemetry | hub moves | hub battery spent flying |
|---|---|---|---|---|---|
| 4 shortest + refresh + priorities | 38.8 % ± 0.2 | 63.8 % | 28.1 % | 0 | 0 |
| 4r random multipath | 31.6 % ± 0.5 | 80.0 % | 10.9 % | 0 | 0 |
| 5 key-aware routing | 32.9 % ± 0.8 | 80.0 % | 12.8 % | 0 | 0 |
| 6 full system | **48.5 % ± 13.2** | **86.6 %** | 32.2 % | 7.0 | 2.8 % |

* When every pool is nearly empty, routing can only move the shortage around: key-aware
  routing protects more commands (80 % vs 64 %) but fewer messages overall than shortest
  path (see §5.4 for why).
* Repositioning is the only strategy that *creates* key: the full system adds 15.6 points
  overall and 6.6 points of commands, for ≈ 7 moves of 50 m and 2.8 % of hub battery.
  In seed 1 (figure) protection returns to 100 % for ~150 s once both hubs are closer to the
  ground station. The variance across seeds is large (± 13), because whether and when the
  trigger fires depends on the traffic.
* The hubs return home once healthy, and in seed 1 the pools drain again afterwards
  (t > 370 s): the return rule is too eager under sustained scarcity.

**Is the gain an artefact of the 100 m data point?** The steep part of k(d) comes from the
preprint's 100 m measurement. Re-running with only the two other points: the full system
still beats key-aware routing, but by 4.4 instead of 15.6 points (37.3 % ± 3.8 vs 32.9 %).
Repositioning helps either way; how much depends on how steeply k(d) rises at short range.

### 5.4 One knob — the routing weight trades commands for telemetry

![alpha](../results/figures/alpha.png)

| ALPHA | key-aware: sensitive / commands / telemetry | full system: sensitive / commands / telemetry |
|---|---|---|
| 0 – 0.5 | 85.9 % / 67.2 % / 93.9 % | **90.6 %** / 83.0 % / 93.9 % |
| 1 | 39.5 % / 79.9 % / 22.2 % | 63.4 % / 86.6 % / 53.5 % |
| 4 (default) | 32.9 % / 80.0 % / 12.8 % | 48.5 % / 86.6 % / 32.2 % |
| 8 | 31.8 % / 80.0 % / 11.2 % | 33.0 % / 84.0 % / 11.2 % |

The weight ALPHA = 4 was chosen before any experiment, to favour commands. Under scarcity it
is too aggressive: balancing the pools pushes *both* gateway pools down to the 20 % reserve
that only commands may use, so telemetry is refused everywhere. With ALPHA ≤ 0.5 the full
system protects **90.6 %** of sensitive traffic (vs 48.5 %) and loses only 3.6 points of
commands. At the measured key rate a 3-seed check gave 94.8 % vs 95.4 % overall and 96.6 %
vs 98.6 % commands, so the low weight costs ~2 points of commands there. All other results
in this report use the pre-chosen ALPHA = 4; we recommend ALPHA ≈ 0.5 unless commands must
be maximised at any cost. The same mechanism explains §5.5's result at 0.4×.

### 5.5 Sensitivity to the key rate and to load

![sensitivity](../results/figures/sensitivity.png) ![load](../results/figures/load.png)

* From 0.8× to 2× the measured rate, key-aware routing protects 95–100 %; shortest path 47–91 %
  and random multipath 94 %. With plenty of key, the only thing shortest path and random
  multipath lose is traffic over the tapped link (their ceiling of 91 % / 94 %).
* At 0.4× every system collapses (23–35 %). Shortest path is best overall there (35.2 % vs
  23.4 %) because it leaves H2's pool above the reserve for telemetry, while key-aware routing
  protects more commands (55.1 % vs 51.0 %) — the trade-off of §5.4.
* Load: key-aware routing holds 100 % up to 200 msg/s and 95.7 % at 300; shortest path is
  stuck at 80 % even at 100 msg/s (the attack). At 400 msg/s random multipath (86.7 %) edges
  out key-aware (84.1 %); at 500 msg/s all fall to 41–57 %.

### 5.6 Drone failure — no strategy replaces lost key supply

![failure](../results/figures/failure_timeline.png)

Mesh layout (demo + D1–D2 and D3–D4), hub H2 lost at 40 s, 120 s, 10 seeds:

| load | system | sensitive protected | stayed above 90 % after the loss | delivered |
|---|---|---|---|---|
| 150 msg/s | all three | 100 % | (never dropped) | 100 % |
| 300 msg/s | shortest | 51.4 % ± 1.1 | 3.1 s | 100 % |
| 300 msg/s | random multipath | 60.0 % ± 0.8 | 15.9 s | 100 % |
| 300 msg/s | key-aware | 60.0 % ± 0.8 | 15.9 s | 100 % |

Every message is still delivered (the agents notice the silent drone within 3 ticks and route
around it), but losing a hub halves the gateway's key supply. Spreading load over the
remaining links delays the collapse (≈ 16 s vs 3 s) and none recovers within the run. In the
mesh layout after the loss, key-aware and random multipath end up using the same paths, hence
identical numbers.

### 5.7 Scaling — bigger networks, bigger gain, longer paths

![scaling](../results/figures/scaling.png)

Random layouts (25 % hubs), 75 msg/s per field drone, 6 layouts per size:

| drones | shortest | random multipath | key-aware | hops (shortest → key-aware) |
|---|---|---|---|---|
| 10 | 37.2 % ± 15.9 | 38.6 % ± 10.9 | 42.2 % ± 10.2 | 3.1 → 3.4 |
| 20 | 44.9 % ± 17.1 | 51.6 % ± 7.3 | **94.8 % ± 6.2** | 3.0 → 4.1 |
| 30 | 36.3 % ± 16.8 | 44.6 % ± 20.9 | **73.9 % ± 33.3** | 3.8 → 5.4 |
| 50 | 19.1 % ± 5.3 | 19.6 % ± 5.7 | **57.5 % ± 29.6** | 4.4 → 7.9 |

Key-aware routing's advantage grows with the number of alternative paths, but it pays in path
length (the latency proxy): at 50 drones sensitive messages take 7.9 hops instead of 4.4.
Results vary strongly between layouts (wide intervals). Delivery stays ≥ 99.7 %.

### 5.8 Is the QKD model right? — validation

![validation](../results/figures/validation.png)

* **Photon-level BB84** (`validation/bb84_montecarlo.py`, 2 million photons per point):
  the simulated QBER under intercept-resend matches the model's formula within 0.04 points
  for every tap fraction 0–100 %; sifting keeps 50 % of photons; 1 − 2h(Q) reaches zero at
  11.0 %, the alarm threshold; the model's alarm rate matches exact binomial sampling of the
  2,000-bit estimate (e.g. 12.6 % vs 11.6 % at a 30 % tap, 98.2 % vs 97.9 % at 40 %).
* **SeQUeNCe** (Argonne's quantum-network simulator, its own BB84): channel depolarisation
  appears as QBER ≈ (1 − fidelity)/2, as assumed (e.g. 3.0 % measured vs 3.2 % expected), and
  key throughput falls with distance. SeQUeNCe models fibre, not free space, so only the trend
  is comparable.

### 5.9 Platform results

* **Separate processes over UDP** (`python -m agent.agent --udp-demo`): 7 OS processes, one
  per drone; every one learned all 7 drones and all 9 links from adverts within 25 ticks,
  and each computed its own route to BASE.
* **PX4 in the loop** (`flight/`): `PX4Flight` replaces the kinematic model behind the same
  interface. With the MAVSDK-API stand-in (`--fake`), the demo scenario gives the same
  outcome as the kinematic model (34.7 % vs 34.6 % protected, same 3 moves, 0 exposed hops);
  differences come from acceleration and braking. The live PX4 SIH run is documented in
  [PX4_SIH.md](PX4_SIH.md).
* **Parallel runner:** 70 simulations take 54.9 s on 1 worker and 27.6 s on 2
  (**1.99×**), with bit-identical results for any worker count (same checksum).
* **Real cryptography** (`python -m agent.crypto`): one 256-bit block → HKDF → AES-256-GCM
  protects 1,000 messages; a flipped bit and a stale session key are both rejected.

## 6. Engineering notes (what went wrong and how we fixed it)

* **Late news of a flag.** In the scarce-key runs, 36 sensitive hops per run still crossed
  the tapped link. Cause: H2 forwarded telemetry to H1 in the same tick the link was flagged,
  before H1's advert reached it; H1 could not send it back (loop avoidance) and fell back to
  "any path", over the tapped link. Fix: the fallback may step back through a visited drone
  if that is the only clean way. Result: 0 exposed hops in every run; regression test
  `test_sensitive_traffic_never_crosses_a_flagged_link_even_when_news_is_late`.
* **Session keys on a flagged link** were initially still used (298 hops); the scheduler now
  retires them when the hardware reports the link untrusted.
* **Random layouts** placed drones 11 m apart (absurd key rates); minimum separation 120 m.
* **TTL** ignored the configured hop limit in large networks; fixed and tested.
* **Recovery metric** reported "recovered" before a delayed collapse; replaced by stable
  recovery plus "time held above 90 %".



## 7. Conclusion

Scarce quantum key can be spent well by the drones themselves, with no central controller.
Key refresh and key-aware routing take sensitive-message protection from 9.8 % to 95.7 %
(99.1 % of commands) at the measured drone-QKD rates, and the eavesdropper response keeps
sensitive traffic off a tapped link entirely (0 hops, rerouted in the first round). When key
is truly scarce, sharing is not enough and moving hub drones closer adds 15.6 points
(more with a gentler routing weight: 90.6 % at ALPHA = 0.5). The gains grow with network
size, at the price of longer paths, and nothing compensates for losing a hub's key supply.

## References

* Tian, X.-H. et al., "Experimental Demonstration of Drone-Based Quantum Key Distribution,"
  *Physical Review Letters* 133, 200801 (2024), doi:10.1103/PhysRevLett.133.200801. Moving-platform BB84, 8.48 kbps secure key at ≈ 200 m; octocopter with the
  QKD payload flew > 40 min.
* Zhou et al., 2026 preprint on drone QKD (79.48 kbps at 100 m, 2.76 kbps at 1.2 km) — use the
  exact citation from the proposal's reference list; treated as provisional (not yet peer
  reviewed), see §5.3.
* Bennett, C. H. & Brassard, G., "Quantum cryptography: public key distribution and coin
  tossing," Proc. IEEE ICCSSP (1984) — BB84.
* Shor, P. & Preskill, J., "Simple proof of security of the BB84 quantum key distribution
  protocol," *PRL* 85, 441 (2000) — the 1 − 2h(Q) rate, zero at ≈ 11 %.
* Wu, X. et al., "SeQUeNCe: a customizable discrete-event simulator of quantum networks,"
  *Quantum Science and Technology* 6, 045027 (2021).
* PX4 Autopilot — Simulation-In-Hardware (SIH), docs.px4.io; MAVSDK-Python, mavsdk.mavlink.io.
