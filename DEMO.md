# Generating Demo: 6 Drones on PX4 
Six drones fly on the real PX4 autopilot (SIH simulator, no Gazebo/GPU), watched in
QGroundControl. You will see:

- all six take off to 60 m,
- the hubs **H1** and **H2** fly ~50 m closer to the ground station when their quantum key runs low (~48–70 s),
- an eavesdropper attack at **90 s**: QBER jumps to ~21 %, the link is flagged `SUSPECT`
  and traffic is rerouted at once (0 sensitive hops over the tapped link),
- the results printed at the end, then the drones land.

The field drones D1–D4 only hover; only hubs move, and only when it makes more key.

---

## 0. Setup 

```bash
# Python environment (from the project folder)
cd cs576-drone-qkd                     # or wherever this project lives
python3.12 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
pip install mavsdk-grpc                

# PX4 (~20–40 min, once)
cd ~
git clone https://github.com/PX4/PX4-Autopilot.git --recursive
bash ./PX4-Autopilot/Tools/setup/macos.sh      # Linux: ubuntu.sh
# then open a NEW terminal

# QGroundControl (to watch): download from https://qgroundcontrol.com
```

Check it all works without PX4 (15 s):

```bash
python -m flight.demo_px4 --fake --px4 all --speedup 20 --duration 60 --out results/scratch/fake
```

---

## 1. Terminal 1: clean start + launch the 6 drones

```bash
cd cs576-drone-qkd
source venv/bin/activate
./flight/launch_sih.sh stop            # clears any old drones
./flight/launch_sih.sh all             # starts H1 H2 D1 D2 D3 D4
```

You should see six lines (one per drone, each with a pid and UDP port).
First time only, PX4 builds first (a few minutes). **Then wait 20 s** for GPS fix.

## 2. Open QGroundControl

Six drones appear on the map showing **Ready / Hold**. That is normal: they wait on the
ground until step 4. **Zoom in** on H1 and H2 so their 50 m moves are visible.

## 3. Terminal 2: get ready

```bash
cd cs576-drone-qkd
source venv/bin/activate
```

Put Terminal 2 next to QGroundControl. **Start recording now**
(macOS: `Cmd + Shift + 5` → Record; Linux: OBS).

## 4. Terminal 2: fly the scenario (3 min)

```bash
python -m flight.demo_px4 --px4 all --duration 180 --out results/scratch/take1
```

| time | what you see |
|---|---|
| first ~30 s | each drone `connecting ...` then `airborne at 60 m` (ignore `fork_posix` lines) |
| ~48–70 s | `>>> H1 decides to reposition`, then H2: hubs fly toward BASE |
| 90 s | `>>> ATTACK`, then `SUSPECT` with `q=21%`: link quarantined, traffic rerouted |
| 180 s | `Result:` table, then the drones land |

 `Result:` appears.

## 5. Terminal 1: shut down

```bash
./flight/launch_sih.sh stop
```

---

## Results

`--out results/scratch/take1` writes:

- `results/scratch/take1/px4_demo.json`: protection results, moves, PX4 errors (should be `{}`)
- `results/scratch/take1/px4_trajectory.csv`: every drone's flown track

`results/scratch/` is git-ignored, so practice runs never touch the committed `results/`.
Use a new name for each run (`take2`, `take3`, ...). Leaving out `--out` overwrites
`results/px4_demo.json` and `results/px4_trajectory.csv` (nothing else).


Numbers differ slightly run to run (PX4 physics noise); the story is the same.

Draw the flown tracks of a run:

```bash
python -m experiments.plots --only px4     # uses results/px4_trajectory.csv
```

---

## Useful variations

```bash
# only hub H1 on PX4, the rest simulated (most robust fallback)
./flight/launch_sih.sh                     # terminal 1: one drone
python -m flight.demo_px4 --px4 H1 --duration 180 --out results/scratch/h1

# both hubs on PX4
./flight/launch_sih.sh H1 H2
python -m flight.demo_px4 --px4 H1,H2 --duration 180 --out results/scratch/hubs

# 4x faster (start PX4 at the same speed)
SPEED=4 ./flight/launch_sih.sh all
python -m flight.demo_px4 --px4 all --speedup 4 --duration 180 --out results/scratch/fast

# no eavesdropper
python -m flight.demo_px4 --px4 all --duration 180 --attack-at -1 --out results/scratch/noattack

# afterwards, compare with the built-in kinematic flight model
python -m flight.demo_px4 --px4 all --duration 180 --compare-kinematic --out results/scratch/cmp
```

---

## Troubleshooting

| symptom | fix |
|---|---|
| `zsh: permission denied: ./flight/launch_sih.sh` | `chmod +x flight/launch_sih.sh` (or `bash ./flight/launch_sih.sh all`) |
| `PX4 not found at ...` | `PX4_DIR=/path/to/PX4-Autopilot ./flight/launch_sih.sh all` |
| drones show Ready / Hold and do nothing | normal until you run step 4 |
| `fork_posix.cc ... skipping fork() handlers` | harmless gRPC notice |
| stuck at `connecting ...` > 2 min | `Ctrl + C`, `./flight/launch_sih.sh stop`, restart from step 1. Check PX4 says `Ready for takeoff!`: `tail ~/PX4-Autopilot/build/px4_sitl_sih/instance_0/out.log`; MAVSDK logs: `results/scratch/mavsdk/` |
| `ImportError ... v4 native binding` | `pip uninstall mavsdk && pip install mavsdk-grpc` |
| port 50051 in use | `pkill mavsdk_server` |
| no drones in QGroundControl | wait 20 s more; else `./flight/launch_sih.sh stop` and relaunch |

Verified live on macOS (Apple Silicon), PX4 SIH, `mavsdk-grpc` 4.0.5: six drones connected and
flew, both hubs repositioned, attack detected and rerouted in the first round, no PX4 errors.
More background: [docs/PX4_SIH.md](docs/PX4_SIH.md) · all other experiments: [HOW_TO_RUN.md](HOW_TO_RUN.md).
