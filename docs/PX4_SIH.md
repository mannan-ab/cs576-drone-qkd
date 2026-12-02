# Flying the hubs on PX4 (SIH) — setup and run

The experiments in the report run on the built-in kinematic flight model, which is fast and
deterministic. This page shows the same agents with hub **H1 flown by a real PX4 autopilot**
through MAVSDK. When H1's agent decides to reposition, the move becomes a MAVSDK
`goto_location`, PX4 flies it, and the key rates on H1's links follow PX4's reported position.



## 1. Install PX4 
macOS (Apple Silicon or Intel):

```bash
cd ~
git clone https://github.com/PX4/PX4-Autopilot.git --recursive
bash ./PX4-Autopilot/Tools/setup/macos.sh
# open a NEW terminal afterwards
```

Ubuntu: same, with `bash ./PX4-Autopilot/Tools/setup/ubuntu.sh`.

Optional: install [QGroundControl](https://qgroundcontrol.com) to watch the drone.

## 2. Install the MAVSDK Python API (in the project's venv)

```bash
source venv/bin/activate
pip install mavsdk-grpc          # if that fails:  pip install "mavsdk<4"
```

`mavsdk` version 4 and later is a different, native API; this project uses the long-standing
gRPC API (`System().connect()`, `action.goto_location`, `telemetry.position`). The code tries
`mavsdk_grpc` first and refuses a v4 `mavsdk` with a clear message.

## 3. Run (two terminals)

Terminal 1 — start PX4 with the SIH quadcopter:

```bash
cd ~/PX4-Autopilot
make px4_sitl sihsim_quadx          # PX4 v1.14 / v1.15
# newer PX4 (main, v1.16+):  make px4_sitl_sih sihsim_quadx
```

Wait for `pxh>` and the line `Ready for takeoff!` (first build takes a while).
Or simply: `./flight/launch_sih.sh` from the project folder (it picks the right target).

Terminal 2 — run the demo from the project folder:

```bash
python -m flight.demo_px4
```

What you will see (≈ 2.5 min at real time):

```
[px4] H1: connecting on udpin://0.0.0.0:14540 ...
[px4] H1: home 47.397742, 8.545594, 488.0 m AMSL; taking off to 60 m
[px4] H1: airborne at 54.3 m
t=   50s  >>> H1 decides to reposition: (50.0, (185.4, 214.6, 60.0), 'starved: BASE')
t=   55s  H1=( 161.0, 238.9,60.0) ...                       <- PX4 flying the move
t=   90s  >>> ATTACK  eavesdropper taps H1-BASE (80%)
t=   90s  ... BASE-H1   0% q=21.2% SUSPECT ...               <- QBER alarm, link quarantined
```

and at the end the protection results, the PX4 errors (should be none), and two files:
`results/px4_trajectory.csv` (what every drone flew) and `results/px4_demo.json`.
`python -m experiments.plots --only px4` draws the flown tracks.

Useful options:

| option | meaning |
|---|---|
| `--speedup 4` | run 4× faster; start PX4 with `PX4_SIM_SPEED_FACTOR=4 make px4_sitl sihsim_quadx` |
| `--compare-kinematic` | afterwards, run the same scenario on the kinematic model and print both |
| `--px4 H1,H2` | fly both hubs on PX4 (needs 2 PX4 copies: `./flight/launch_sih.sh H1 H2`) |
| `--px4 all` | fly all 6 drones on PX4 (`./flight/launch_sih.sh all`) |
| `--battery px4` | use PX4's simulated battery instead of the energy model (see below) |
| `--attack-at -1` | no eavesdropper |
| `--fake` | no PX4 at all: a built-in point-mass stand-in with the same MAVSDK API |

## All 6 drones on PX4

```bash
./flight/launch_sih.sh all                 # terminal 1: six PX4 SIH copies (H1 H2 D1 D2 D3 D4)
# wait ~20 s, open QGroundControl: six drones appear on the map in the network's layout
python -m flight.demo_px4 --px4 all        # terminal 2: all six take off together, then the scenario
./flight/launch_sih.sh stop                # afterwards
```

Each PX4 copy boots at its own drone's place in the layout (`flight/homes.py` computes the
latitude/longitude; PX4's SIH start-up script reads `PX4_HOME_LAT/LON`), so QGroundControl
shows the real network: BASE's position is PX4's default home, hubs 250 m north, field drones
500 m north. The hubs fly when their key runs low; the field drones hover. SIH has no 3-D
world, so six copies are light (no GPU), but this is the community-supported multi-instance
path: rehearse it, and keep `--px4 H1` (one drone) as the fallback.

## How it works

| piece | file |
|---|---|
| `PX4Flight`: same interface as the kinematic model (`goto`, `step`, `positions`, `battery_of`, `remove`); PX4 drones via MAVSDK on a background asyncio thread, the rest kinematic | `flight/px4_flight.py` |
| local metres (x east, y north) ↔ latitude/longitude (WGS-84 local tangent plane) | `flight/geo.py` |
| record every drone's track; replay a recording without PX4 | `flight/trajectory.py` |
| offline stand-in with the same MAVSDK calls (used by tests and `--fake`) | `flight/fake_px4.py` |
| start one SIH copy per drone, each at its own home | `flight/launch_sih.sh`, `flight/homes.py` |

* **Frames.** Each PX4 instance boots at its own home. A PX4 drone's simulation position is
  its start position in the layout plus its offset from its PX4 home; altitude is PX4's
  height above home. A move to simulation point (x, y, z) becomes
  `goto_location(home + (x − x₀, y − y₀), home_alt + z)`.
* **Ports.** PX4 SITL instance *i* sends offboard MAVLink to UDP `14540 + i`;
  QGroundControl listens on 14550. MAVSDK connects with `udpin://0.0.0.0:14540`.
* **Battery.** PX4 SITL's simulated battery drains to a floor (`SIM_BAT_MIN_PCT`) and then
  holds, which says little about a 40-minute mission, so by default the energy model of the
  kinematic simulation is applied to the motion PX4 actually flew. PX4's own reading is
  still logged (`px4_battery_pct` in the JSON).
* **Speed.** PX4's default cruise speed (MPC_XY_CRUISE = 5 m/s) equals the kinematic
  model's 5 m/s, so a PX4 run and a kinematic run of the same scenario should give nearly the
  same results; the differences come from acceleration, braking and position noise.

##  Status


* Single-instance SIH (`make px4_sitl sihsim_quadx`) is the documented PX4 path.
  Several SIH instances (`launch_sih.sh all`) follow PX4's multi-instance pattern but are
  community-supported; if they misbehave, fly H1 on PX4 and keep the rest kinematic.
* Only position, battery and goto are used. Wind, failsafes and geofences are PX4 defaults.

## Troubleshooting

| symptom | fix |
|---|---|
| hangs at `connecting on udpin://0.0.0.0:14540` | PX4 not running, or still booting; wait for `Ready for takeoff!` |
| `ImportError: ... v4 native binding` | `pip uninstall mavsdk && pip install mavsdk-grpc` |
| takeoff never completes | in the `pxh>` shell: `commander check`; restart PX4 |
| `make: *** No rule to make target 'px4_sitl_sih'` | older PX4: use `make px4_sitl sihsim_quadx` |
| port 50051 in use | another MAVSDK server is running: `pkill mavsdk_server` |
