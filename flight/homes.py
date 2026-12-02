# PX4 SIH home position (lat, lon, alt) for each drone in the layout.

from __future__ import annotations

import sys

from agent.agent import demo_topology
from flight.geo import enu_to_geodetic

REF_LAT, REF_LON, REF_ALT = 47.397742, 8.545594, 488.0      # PX4's default home (BASE)


def homes(nodes, topology=None):
    topo = topology or demo_topology()
    bx, by, _ = topo["positions"][topo["gateway"]]
    out = []
    for n in nodes:
        if n not in topo["positions"]:
            raise SystemExit(f"unknown drone {n!r}; choose from {sorted(topo['positions'])}")
        x, y, _ = topo["positions"][n]
        lat, lon = enu_to_geodetic(x - bx, y - by, REF_LAT, REF_LON)
        out.append((n, lat, lon, REF_ALT))
    return out


if __name__ == "__main__":
    for n, lat, lon, alt in homes(sys.argv[1:] or ["H1"]):
        print(f"{n} {lat:.7f} {lon:.7f} {alt:.1f}")
