HOW TO RUN

> **Key-Aware Secure Routing for Drone Networks in Contested Environments**
> Drones make quantum key at *kilobits*/s, move data at *megabits*/s, and get eavesdropped on.
> This repo is the whole experiment: agents, QKD world, attacks, repositioning, PX4 flight.



| Level | What you get | Needs |
|---|---|---|
| 0 | Install + prove it works (tests) | Python |
| 1 | One scenario with an attack, live in your terminal | Level 0 |
| 2 | Baseline vs full system (the headline table) | Level 0 |
| 3 | 7 separate processes talking over UDP | Level 0 |
| 4 | AES-256-GCM from QKD blocks | Level 0 |
| 5 | A drone flown by an autopilot (**no PX4 needed**) | Level 0 |
| 6 | **All 6 drones on PX4, recordable** | PX4 + QGroundControl |
| 7 | Every experiment + every figure in the report | Level 0 |
| 8 | Validate the QKD model (photon-level BB84, SeQUeNCe) | Level 0 |
---

## Level 0 — Install and check it works

Needs **Python 3.10+** (tested on 3.12 and 3.13) and git.
macOS: `brew install python@3.12` if `python3.12 --version` fails.

```bash
git clone https://github.com/mannan-ab/cs576-drone-qkd.git
cd cs576-drone-qkd                      # (or just cd into this folder)
python3.12 -m venv venv
source venv/bin/activate                # Windows: venv\Scripts\activate
python -m pip install -r requirements.txt

python -m pytest -q                     # all tests should pass, ~40 s
```



1. Always run from the **project root** (the folder containing `agent/`, `world/`, ...).
2. Always use `python -m package.module`, **never** `python path/to/file.py`.
3. Activate the venv first (`source venv/bin/activate`).

---

## Level 1 — One scenario, 2 seconds

```bash
python -m agent.agent
```

Seven drones, an eavesdropper tapping a gateway link, and every agent making decisions from
local knowledge only. Watch for the QBER alarm, the link being quarantined, and traffic
rerouting.

## Level 2 — The headline result (15 s)

```bash
python -m agent.agent --compare
```

Prints the ablation table: naive (shortest path, QKD for every message) up to the full
system. Expected: naive protects **~10 %** of sensitive messages, the full system **~96 %**.

## Level 3 — 7 real OS processes over UDP (10 s)

```bash
python -m agent.agent --udp-demo
```

No shared memory and no central controller. Every process rebuilds the whole network map
purely from link-state adverts it receives over UDP.

## Level 4 — The cryptography is real (1 s)

```bash
python -m agent.crypto
```

One 256-bit QKD block → HKDF-SHA256 → AES-256-GCM session key protecting 1,000 messages.
A flipped bit and a stale key are both rejected.

## Level 5 — A drone on an autopilot, no install (15 s)

```bash
python -m flight.demo_px4 --fake --speedup 20
```

Hub H1 flies via the same MAVSDK calls the PX4 path uses, against a built-in stand-in.
Good for checking the code path anywhere.

---

## Level 6 —  All 6 drones on PX4

 Uses PX4's built-in **SIH** simulator.

> **Terminal Code: [DEMO.md](DEMO.md).**

### Setup 

```bash
# 1. PX4  (skip if ~/PX4-Autopilot already exists and builds)
cd ~
git clone https://github.com/PX4/PX4-Autopilot.git --recursive
bash ./PX4-Autopilot/Tools/setup/macos.sh        # Linux: ubuntu.sh   -> then open a NEW terminal

# 2. MAVSDK (gRPC API) inside the project venv
cd <project folder> && source venv/bin/activate
pip install mavsdk-grpc                          # fallback: pip install "mavsdk<4"
#   do NOT install mavsdk 4+, it is a different API and this project refuses it

# 3. Optional but needed for the real time map: QGroundControl  https://qgroundcontrol.com
```

### Run it (two terminals, both in the project folder, venv active)

**Terminal 1 — start six PX4 drones** (H1 H2 D1 D2 D3 D4, each at its own place in the layout):

```bash
./flight/launch_sih.sh all
# first time it builds PX4 (a few minutes). Then wait ~20 s for GPS fix.
```

Open **QGroundControl**: six drones appear on the map.

**Terminal 2 — fly the scenario for 3 minutes:**

```bash
python -m flight.demo_px4 --px4 all --duration 180
```

All six take off, the eavesdropper attacks, the link is quarantined, hubs reposition when
their key runs low. Console prints each decision, e.g. `>>> H1 decides to reposition`,
`>>> ATTACK`, `SUSPECT` (QBER alarm).

**Stop everything afterwards:**

```bash
./flight/launch_sih.sh stop
```



### Outputs

- `results/px4_trajectory.csv` — what every drone flew
- `results/px4_demo.json` — protection results and PX4 errors (should be none)
- `python -m experiments.plots --only px4` — draws the flown tracks

> ⚠ These overwrite the files above. Copy `results/` somewhere first if you want to keep
> the committed versions.

### Useful options

| option | meaning |
|---|---|
| `--duration 180` | scenario length in seconds |
| `--speedup 4` | 4× faster; start PX4 with `SPEED=4 ./flight/launch_sih.sh all` |
| `--attack-at -1` | no eavesdropper |
| `--px4 H1` | only hub H1 on PX4 (safest fallback) |
| `--px4 H1,H2` | both hubs (`./flight/launch_sih.sh H1 H2`) |
| `--compare-kinematic` | afterwards, run the same scenario on the fast built-in flight model and compare |
| `--battery px4` | use PX4's battery instead of the energy model |
| `--fake` | no PX4 at all |

### Honest status

**Verified live** on macOS (Apple Silicon, PX4 SIH, `mavsdk-grpc` 4.0.5): all six drones
connected and took off, both hubs repositioned on PX4, the attack was detected and rerouted
in the first round, 0 sensitive hops over the tapped link, no PX4 errors.
Six at once uses PX4's community-supported multi-instance pattern; if your machine
struggles, fall back to `--px4 H1`. Each drone's MAVSDK server log is written to
`results/scratch/mavsdk/` (git-ignored). Full details: [docs/PX4_SIH.md](docs/PX4_SIH.md).

### Troubleshooting

| symptom | fix |
|---|---|
| `zsh: permission denied: ./flight/launch_sih.sh` | `chmod +x flight/launch_sih.sh` (or run it as `bash ./flight/launch_sih.sh all`) |
| hangs at `connecting on udpin://0.0.0.0:14540` | PX4 still booting. Wait for `Ready for takeoff!` in `~/PX4-Autopilot/build/px4_sitl_sih/instance_0/out.log`; then look at `results/scratch/mavsdk/mavsdk_server_50051.log` |
| `fork_posix.cc ... skipping fork() handlers` lines | harmless gRPC notice, ignore |
| drones show "Ready / Hold" in QGroundControl and do nothing | normal: they wait on the ground until you run the Terminal 2 command |
| `ImportError ... v4 native binding` | `pip uninstall mavsdk && pip install mavsdk-grpc` |
| `PX4 not found at ...` | `PX4_DIR=/path/to/PX4-Autopilot ./flight/launch_sih.sh all` |
| `No rule to make target 'px4_sitl_sih'` | older PX4: the script picks the right target, use it rather than `make` |
| port 50051 in use | `pkill mavsdk_server` |
| stale drones after a crash | `./flight/launch_sih.sh stop` |

---

## Level 7 — Reproducing results

```bash
python -m experiments.runner --list                 # see all experiments
python -m experiments.runner --all --quick          # 3 seeds, ~5 min on 2 cores
python -m experiments.runner --all                  # 10 seeds, as in the report (~25 min)
python -m experiments.runner --exp ablation         # just one experiment
python -m experiments.runner --scenario scenarios/eavesdropper.yaml
python -m experiments.tables                        # all tables -> docs/RESULTS_TABLES.md
python -m experiments.plots --gif                   # all figures + demo.gif -> results/figures/
```

Experiments: `ablation`, `scarcity`, `sensitivity`, `load`, `alpha`, `anchor`, `failure`,
`scaling`, `speedup`. Results are identical for any `--workers N`.

> **`runner` and `plots` overwrite `results/`** (CSVs and figures). The committed copy
> is what the report and slides use. **Back it up first**: `cp -r results results_backup`.
> You'll get slightly different numbers only if you change seeds or code.

## Level 8 — Validation

```bash
python -m validation.bb84_montecarlo                # photon-level BB84 (10 s)
pip install sequence                                # optional, Python 3.12+
python -m validation.sequence_bb84                  # Argonne's SeQUeNCe (1 min)
```

---

## Where things are

```
world/        k(d) model, key pools, QKD link (QBER / eavesdropper), link manager
agent/        what runs on each drone: agent, adverts + UDP, routing, scheduling, repositioning, AES-GCM
traffic/      command / telemetry / routine message generator
flight/       PX4 SIH + MAVSDK adapter, launcher, offline stand-in
experiments/  parallel runner, tables, figures
validation/   BB84 Monte Carlo, SeQUeNCe cross-check
scenarios/    YAML scenarios (eavesdropper, drone failure, scarce key)
tests/        unit + integration tests
results/      CSVs (+ summaries with 95 % CIs), figures/
docs/         REPORT.md (full write-up), PX4_SIH.md, RESULTS_TABLES.md
slides/       presentation + speaker script
```

