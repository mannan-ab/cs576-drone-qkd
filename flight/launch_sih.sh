#!/usr/bin/env bash
# launch_sih.sh -- start PX4 SITL instances with the SIH quadcopter (no Gazebo), one per drone.
# Instance i streams MAVLink to UDP 14540+i (what flight/px4_flight.py listens on) and to
# QGroundControl on UDP 14550, so QGroundControl shows every drone on one map.
#
#   ./flight/launch_sih.sh                       # 1 drone (H1)   = make px4_sitl sihsim_quadx
#   ./flight/launch_sih.sh all                   # all 6 drones: H1 H2 D1 D2 D3 D4
#   ./flight/launch_sih.sh H1 H2                 # just the two hubs
#   PX4_DIR=~/src/PX4-Autopilot SPEED=4 ./flight/launch_sih.sh all
#   ./flight/launch_sih.sh stop                  # kill all instances
#
# Then, from the project folder, fly the SAME drones in the SAME order:
#   python -m flight.demo_px4 --px4 H1,H2,D1,D2,D3,D4     (or: --px4 all)
#
# Each instance boots at its drone's place in the layout (PX4_HOME_LAT/LON, which PX4's SIH
# start-up script copies into SIH_LOC_LAT0/LON0), so the drones do not overlap on the map.
# One instance is the documented PX4 path; several follow PX4's multi-instance pattern
# (px4 -i N, one working directory each) and are community-supported.
set -euo pipefail

PX4_DIR="${PX4_DIR:-$HOME/PX4-Autopilot}"
SPEED="${SPEED:-1}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-python3}"

if [[ "${1:-}" == "stop" ]]; then
  pkill -x px4 || true
  echo "stopped"; exit 0
fi
if [[ $# -eq 0 ]]; then NODES=(H1)
elif [[ "$1" == "all" ]]; then NODES=(H1 H2 D1 D2 D3 D4)
else NODES=("$@"); fi

if [[ ! -d "$PX4_DIR" ]]; then
  echo "PX4 not found at $PX4_DIR (set PX4_DIR). Setup:"
  echo "  git clone https://github.com/PX4/PX4-Autopilot.git --recursive"
  echo "  bash ./PX4-Autopilot/Tools/setup/macos.sh   # or ubuntu.sh on Linux"
  exit 1
fi

# The SIH SITL build target was renamed in newer PX4 (main / v1.16+: px4_sitl_sih).
if [[ -f "$PX4_DIR/boards/px4/sitl/sih.px4board" ]]; then
  TARGET=px4_sitl_sih;  BUILD="$PX4_DIR/build/px4_sitl_sih"
else
  TARGET=px4_sitl;      BUILD="$PX4_DIR/build/px4_sitl_default"
fi

# lat/lon for each drone (BASE = PX4's default home)
HOMES="$(cd "$HERE" && "$PY" -m flight.homes "${NODES[@]}")"

if [[ ${#NODES[@]} -eq 1 ]]; then
  read -r _ LAT LON ALT <<<"$HOMES"
  echo "Starting ${NODES[0]} on SIH: make $TARGET sihsim_quadx (speed x$SPEED)"
  cd "$PX4_DIR"
  PX4_HOME_LAT="$LAT" PX4_HOME_LON="$LON" PX4_HOME_ALT="$ALT" PX4_SIM_SPEED_FACTOR="$SPEED" \
    exec make "$TARGET" sihsim_quadx
fi

if [[ ! -x "$BUILD/bin/px4" ]]; then
  echo "Building $TARGET first (takes a while the first time) ..."
  (cd "$PX4_DIR" && DONT_RUN=1 make "$TARGET" sihsim_quadx)
fi

echo "Starting ${#NODES[@]} SIH drones from $BUILD (speed x$SPEED)"
i=0
while read -r NODE LAT LON ALT; do
  wd="$BUILD/instance_$i"
  mkdir -p "$wd"
  (
    cd "$wd"
    PX4_SIM_MODEL=sihsim_quadx PX4_SYS_AUTOSTART=10040 PX4_SIM_SPEED_FACTOR="$SPEED" \
    PX4_HOME_LAT="$LAT" PX4_HOME_LON="$LON" PX4_HOME_ALT="$ALT" \
      "$BUILD/bin/px4" -i "$i" -d "$BUILD/etc" >out.log 2>err.log &
    echo "  $NODE  instance $i  pid $!  UDP $((14540 + i))  home $LAT,$LON  log $wd/out.log"
  )
  i=$((i + 1))
done <<<"$HOMES"
echo "Wait ~20 s for GPS fix, then: python -m flight.demo_px4 --px4 $(IFS=,; echo "${NODES[*]}")"
echo "Stop them with: $0 stop"
