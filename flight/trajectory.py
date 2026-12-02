# Record flown trajectories to CSV and replay them without PX4.

from __future__ import annotations

import bisect
import csv
import math
from collections import defaultdict


class TrajectoryLogger:
    # Pass-through wrapper that records positions/battery every step.

    def __init__(self, flight, t0: float = 0.0):
        self.inner = flight
        self.t = t0
        self.rows = []
        self._record()

    def _record(self):
        pos = self.inner.positions()
        for node in sorted(pos):
            x, y, z = pos[node]
            self.rows.append({"t": round(self.t, 3), "node": node, "x": round(x, 3),
                              "y": round(y, 3), "z": round(z, 3),
                              "battery_pct": round(self.inner.battery_of(node), 3)})

    def step(self, dt: float) -> None:
        self.inner.step(dt)
        self.t += dt
        self._record()

    def save(self, path) -> str:
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["t", "node", "x", "y", "z", "battery_pct"])
            w.writeheader()
            w.writerows(self.rows)
        return str(path)

    def __getattr__(self, name):            # goto, positions, battery_of, remove, ...
        return getattr(self.inner, name)


def load_trajectory(path) -> dict:
    # {node: [(t, (x, y, z), battery), ...]} sorted by t.
    tracks = defaultdict(list)
    with open(path) as fh:
        for r in csv.DictReader(fh):
            tracks[r["node"]].append((float(r["t"]), (float(r["x"]), float(r["y"]),
                                                      float(r["z"])), float(r["battery_pct"])))
    for v in tracks.values():
        v.sort(key=lambda s: s[0])
    return dict(tracks)


class ReplayFlight:
    # KinematicFlight-compatible playback of a recorded trajectory.

    MOVE_DRAIN_PCT_PER_S = 0.04
    MOVING_MPS = 0.5

    def __init__(self, tracks, t0: float = None):
        if isinstance(tracks, str) or hasattr(tracks, "__fspath__"):
            tracks = load_trajectory(tracks)
        if not tracks:
            raise ValueError("empty trajectory")
        self.tracks = tracks
        self._times = {n: [s[0] for s in v] for n, v in tracks.items()}
        self.t = min(v[0][0] for v in tracks.values()) if t0 is None else t0
        self._removed = set()
        self.distance_flown = {n: 0.0 for n in tracks}
        self.move_seconds = {n: 0.0 for n in tracks}
        self._prev = {n: self.position(n) for n in tracks}

    def _sample(self, node):
        tr, ts = self.tracks[node], self._times[node]
        i = bisect.bisect_right(ts, self.t)
        if i == 0:
            return tr[0][1], tr[0][2]
        if i >= len(tr):
            return tr[-1][1], tr[-1][2]
        (t0, p0, b0), (t1, p1, b1) = tr[i - 1], tr[i]
        f = (self.t - t0) / (t1 - t0) if t1 > t0 else 1.0
        pos = tuple(a + f * (b - a) for a, b in zip(p0, p1))
        return pos, b0 + f * (b1 - b0)

    def goto(self, node, target) -> None:          # recorded paths are not re-planned
        pass

    def step(self, dt: float) -> None:
        self.t += dt
        for n in self.tracks:
            if n in self._removed:
                continue
            now = self.position(n)
            moved = math.dist(now, self._prev[n])
            self._prev[n] = now
            if moved / dt > self.MOVING_MPS:
                self.distance_flown[n] += moved
                self.move_seconds[n] += dt

    def remove(self, node) -> None:
        self._removed.add(node)

    def positions(self) -> dict:
        return {n: self._sample(n)[0] for n in self.tracks if n not in self._removed}

    def position(self, node):
        return self._sample(node)[0]

    def battery_of(self, node) -> float:
        if node not in self.tracks:
            return 0.0
        return self._sample(node)[1]
