# Key-Aware Secure Routing for Drone Networks in Contested Environments

CS 576 — Programming Models for Emerging Platforms · Abdul Mannan Kitab, Shuchi Kundaliya

Drones can carry quantum key distribution (QKD) links, but those links make key at
**kilobits per second** while the drones exchange data at **megabits per second**. In a
contested area, eavesdroppers also tap the links. This project is a distributed system in
which **every drone runs its own agent** and the agents decide, using only what they know
locally and what their neighbours tell them, how to spend the scarce key so the most
sensitive traffic stays protected:

1. **Key refresh** — a 256-bit QKD block re-keys an AES-256-GCM session instead of encrypting
   data bit-for-bit (`agent/scheduler.py`, the real cryptography in `agent/crypto.py`).
2. **Priority scheduling** — commands > telemetry > routine, with 20% of every key pool
   reserved for commands (`agent/scheduler.py`, `world/key_pool.py`).
3. **Key-aware routing** — Dijkstra over a cost that grows as a link's key pool empties
   (`agent/routing.py`).
4. **Eavesdropper response** — QBER above 11% ⇒ discard that round's key, flag the link,
   route sensitive traffic around it, trust it again after 5 clean rounds
   (`world/qkd_link.py`, `agent/link_state.py`).
5. **Key-aware repositioning** — a hub drone whose links keep running dry flies closer to
   its partners, because key rate falls steeply with distance (`agent/reposition.py`),
   flown on a real autopilot through MAVSDK + PX4 SIH (`flight/`).

![demo](results/figures/demo.gif)

*Full system under scarce key (seed 1): link width = key-pool fullness; the dashed red link is
detached during the eavesdropping attack (40–60 s); the hubs fly closer to the ground
station and protection recovers.*

## Results at a glance

Demo network (7 nodes), 300 messages/s, an eavesdropper tapping 80 % of photons on one
gateway link for 20 s; mean of 10 seeds ± 95 % CI.

| | naive (shortest path, QKD for every message) | **full system** |
|---|---|---|
| sensitive messages protected by QKD keys on every hop | 9.8 % ± 0.2 | **95.7 % ± 0.8** |
| commands protected | 7.9 % | **99.1 %** |
| refused key requests | 36,287 | **38** |
| sensitive hops sent without QKD over the tapped link | 2,236 | **0** (rerouted in the first round) |

* Under scarce key (0.6× rate) repositioning the hubs adds **+15.6 points** (32.9 % → 48.5 %,
  ≈ 7 moves, 2.8 % battery); with a gentler routing weight (α = 0.5) the full system reaches
  **90.6 %** — the routing weight trades commands for telemetry (report §5.4).
* At 20 drones key-aware routing protects **94.8 %** vs 44.9 % for shortest path; at 50 drones
  57.5 % vs 19.1 %, but with longer paths (7.9 vs 4.4 hops).
* Losing a hub halves the gateway's key supply; no strategy recovers it (key-aware holds
  above 90 % for 16 s vs 3 s).
* The QKD model matches a photon-level BB84 simulation within 0.04 points of QBER, and
  Argonne's SeQUeNCe simulator for channel noise.
* The experiment runner is 1.99× faster on 2 cores with bit-identical results.

Figures: **[docs/REPORT.md](docs/REPORT.md)**.

**How To RUN:** [HOW_TO_RUN.md](HOW_TO_RUN.md) (everything, level by level) ·
[DEMO.md](DEMO.md) (live 6-drone PX4 demo you can record, terminal commands only).



Needs Python 3.12 (tested on 3.12 and 3.13) and git. On a Mac:
`brew install python@3.12` if `python3.12 --version` fails.

```bash
git clone https://github.com/mannan-ab/cs576-drone-qkd.git
cd cs576-drone-qkd
python3.12 -m venv venv
source venv/bin/activate                 # Windows: venv\Scripts\activate
python -m pip install -r requirements.txt

python -m pytest -q                      # 324 tests, ~40 s
```

Then, always from the project folder (use `python -m ...`):

| what | command | time |
|---|---|---|
| one scenario with an eavesdropper, all agents | `python -m agent.agent` | 2 s |
| baselines vs the full system (ablation table) | `python -m agent.agent --compare` | 15 s |
| **7 separate OS processes talking over UDP** | `python -m agent.agent --udp-demo` | 10 s |
| QKD key → AES-256-GCM session keys, for real | `python -m agent.crypto` | 1 s |
| hub H1 on an autopilot (no PX4 needed) | `python -m flight.demo_px4 --fake --speedup 20` | 15 s |
| hub H1 on **PX4 SIH** (PX4 installed) | see [docs/PX4_SIH.md](docs/PX4_SIH.md) | 3 min |
| **all 6 drones on PX4 SIH**, watched in QGroundControl | `./flight/launch_sih.sh all` then `python -m flight.demo_px4 --px4 all` | 4 min |
| every experiment, quick (3 seeds) | `python -m experiments.runner --all --quick` | 5 min (2 cores) |
| every experiment, as in the report (10 seeds) | `python -m experiments.runner --all` | 25 min (2 cores) |
| one scenario file | `python -m experiments.runner --scenario scenarios/eavesdropper.yaml` | 30 s |
| all figures (+ the GIF) | `python -m experiments.plots --gif` | 2 min |
| photon-level BB84 check of the QKD model | `python -m validation.bb84_montecarlo` | 10 s |
| SeQUeNCe cross-check (optional: `pip install sequence`) | `python -m validation.sequence_bb84` | 1 min |

The committed `results/` folder already holds the CSVs and figures used in the report, so
the plots can be regenerated without re-running the experiments.

## Solutions Provided 

| proposal | where | status |
|---|---|---|
| UAV platform, simulated  | `flight/` PX4 SIH via MAVSDK-Python; `agent.agent.KinematicFlight` for the large sweeps | PX4 path written and tested against a MAVSDK-API stand-in; run it live with docs/PX4_SIH.md |
| distributed system: one agent per drone, UDP | `agent/agent.py`, `agent/link_state.py` (`UdpTransport`, `--udp-demo`: one OS process per drone) | done |
| k(d) from published drone-QKD measurements | `world/kd_model.py` (Tian et al. PRL 2024; Zhou et al. 2026 preprint) | done |
| key pools, 20% command reserve | `world/key_pool.py` | done |
| QBER, intercept-resend, 11% threshold, 5 clean rounds | `world/qkd_link.py` | done |
| five strategies | `agent/scheduler.py`, `agent/routing.py`, `agent/reposition.py`, `agent/crypto.py` | done |
| baselines: shortest + QKD for all, shortest + priorities, random multipath | `experiments/runner.py` (`CONFIGS`) | done |
| metrics: protection per tier, depletion/refused, reroute time (<5 s), exposed (target 0), latency (hops), battery | `agent.agent.Results` | done |
| ablation study | `--exp ablation`, `--exp scarcity` | done |
| eavesdropper and drone-failure scenarios | `scenarios/*.yaml`, `--exp failure` | done |
| NetworkX / NumPy / Matplotlib | NetworkX = reference check of the agents' own Dijkstra (`tests/test_networkx_crosscheck.py`); NumPy (BB84 Monte Carlo); Matplotlib (figures) | done |
| SeQUeNCe cross-check | `validation/sequence_bb84.py` (SeQUeNCe 1.3.1) | done |
| parallel experiments | `experiments/runner.py` (process pool, identical results for any worker count) | done |



## Repository layout

```
world/        the environment: k(d) model, key pools, QKD link (QBER/eavesdropper), link manager
agent/        what runs on each drone: agent, link-state adverts + UDP transport, routing,
              scheduling (key refresh + priorities), repositioning, AES-GCM session keys
traffic/      command / telemetry / routine message generator (Poisson)
flight/       PX4 SIH + MAVSDK adapter, geodesy, trajectory log/replay, offline stand-in, launcher
experiments/  topologies, parallel multi-seed runner, figures
validation/   photon-level BB84 Monte Carlo; SeQUeNCe cross-check
scenarios/    YAML scenarios (eavesdropper, drone failure, scarce key)
tests/        322 unit and integration tests
results/      CSVs (one row per run + summaries with 95% CIs), figures/, run_info.json
docs/         REPORT.md (results), PX4_SIH.md (live flight)
slides/       presentation
```

## Team

See [CONTRIBUTIONS.md](CONTRIBUTIONS.md).
