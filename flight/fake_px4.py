# Offline stand-in implementing the MAVSDK calls used by px4_flight.

from __future__ import annotations

import asyncio
import math
import random
from types import SimpleNamespace

from flight.geo import enu_to_geodetic, geodetic_to_enu

PX4_DEFAULT_HOME = (47.397742, 8.545594, 488.0)   # PX4 SITL's default home (Zurich)


class FakePX4Drone:
    # Point-mass multicopter in a local frame around `home`.

    def __init__(self, home=PX4_DEFAULT_HOME, cruise_mps=5.0, accel_mps2=2.0, climb_mps=3.0,
                 time_scale=1.0, noise_m=0.05, seed=0):
        self.home = home
        self.cruise, self.accel, self.climb = cruise_mps, accel_mps2, climb_mps
        self.time_scale = time_scale
        self.noise = noise_m
        self.rng = random.Random(seed)
        self.e = self.n = self.u = 0.0           # metres from home, u = above home
        self.v = 0.0                             # horizontal speed
        self.target = None                       # (e, n, u)
        self.armed = False
        self.takeoff_alt = 2.5
        self.battery = 100.0
        self._task = None

    def start(self):
        if self._task is None:
            self._task = asyncio.ensure_future(self._physics())

    async def _physics(self, hz=20.0):
        dt_wall = 1.0 / hz
        dt = dt_wall * self.time_scale
        while True:
            await asyncio.sleep(dt_wall)
            if self.armed:
                self.battery = max(50.0, self.battery - 0.05 * dt)   # SITL-like floor
            if self.target is None:
                continue
            te, tn, tu = self.target
            de, dn = te - self.e, tn - self.n
            d = math.hypot(de, dn)
            # accelerate toward cruise, brake to stop at the target
            v_max = min(self.cruise, math.sqrt(2 * self.accel * d))
            self.v = min(v_max, self.v + self.accel * dt) if self.v < v_max else v_max
            step = min(d, self.v * dt)
            if d > 1e-9:
                self.e += de / d * step
                self.n += dn / d * step
            du = tu - self.u
            self.u += max(-self.climb * dt, min(self.climb * dt, du))

    def geodetic(self):
        ne = self.e + self.rng.gauss(0, self.noise)
        nn = self.n + self.rng.gauss(0, self.noise)
        lat, lon = enu_to_geodetic(ne, nn, self.home[0], self.home[1])
        return lat, lon, self.home[2] + self.u, self.u


class _Core:
    def __init__(self, sys):
        self.sys = sys

    async def connection_state(self):
        while True:
            yield SimpleNamespace(is_connected=self.sys.connected)
            await asyncio.sleep(0.05)


class _Telemetry:
    def __init__(self, drone: FakePX4Drone, rate_hz=10.0):
        self.d, self.period = drone, 1.0 / rate_hz

    async def health(self):
        while True:
            yield SimpleNamespace(is_global_position_ok=True, is_home_position_ok=True,
                                  is_local_position_ok=True, is_armable=True)
            await asyncio.sleep(self.period)

    async def home(self):
        h = self.d.home
        while True:
            yield SimpleNamespace(latitude_deg=h[0], longitude_deg=h[1],
                                  absolute_altitude_m=h[2], relative_altitude_m=0.0)
            await asyncio.sleep(self.period)

    async def position(self):
        while True:
            lat, lon, amsl, rel = self.d.geodetic()
            yield SimpleNamespace(latitude_deg=lat, longitude_deg=lon,
                                  absolute_altitude_m=amsl, relative_altitude_m=rel)
            await asyncio.sleep(self.period)

    async def battery(self):
        while True:
            yield SimpleNamespace(remaining_percent=self.d.battery)
            await asyncio.sleep(self.period)


class _Action:
    def __init__(self, drone: FakePX4Drone):
        self.d = drone

    async def set_takeoff_altitude(self, altitude):
        self.d.takeoff_alt = float(altitude)

    async def arm(self):
        self.d.armed = True

    async def takeoff(self):
        if not self.d.armed:
            raise RuntimeError("COMMAND_DENIED: not armed")
        self.d.target = (self.d.e, self.d.n, self.d.takeoff_alt)

    async def goto_location(self, latitude_deg, longitude_deg, absolute_altitude_m, yaw_deg):
        if not self.d.armed:
            raise RuntimeError("COMMAND_DENIED: not armed")
        e, n = geodetic_to_enu(latitude_deg, longitude_deg, self.d.home[0], self.d.home[1])
        self.d.target = (e, n, absolute_altitude_m - self.d.home[2])

    async def land(self):
        self.d.target = (self.d.e, self.d.n, 0.0)


class FakeSystem:
    # Duck-typed replacement for mavsdk.System (gRPC API).

    def __init__(self, home=PX4_DEFAULT_HOME, time_scale=1.0, seed=0, **drone_kw):
        self.drone = FakePX4Drone(home=home, time_scale=time_scale, seed=seed, **drone_kw)
        self.connected = False
        self.core = _Core(self)
        self.telemetry = _Telemetry(self.drone)
        self.action = _Action(self.drone)
        self.address = None

    async def connect(self, system_address=None):
        self.address = system_address
        self.drone.start()
        self.connected = True


def fake_factory(time_scale: float = 1.0, home=PX4_DEFAULT_HOME):
    # system_factory for PX4Flight: every instance boots at the same home, like SIH.
    return lambda index: FakeSystem(home=home, time_scale=time_scale, seed=index)
