# Flight model with selected drones on PX4 via MAVSDK and the rest kinematic.

from __future__ import annotations

import asyncio
import math
import threading
import time

from agent.agent import KinematicFlight
from flight.geo import enu_to_geodetic, geodetic_to_enu

MOVING_MPS = 0.5          # same "moving" threshold as world/link_manager.py


def import_mavsdk_system():
    # Return the gRPC-API mavsdk.System class, or raise ImportError with install advice.
    try:
        from mavsdk_grpc import System          # new name of the gRPC API (2025+)
        return System
    except ImportError:
        pass
    try:
        from mavsdk import System
    except ImportError as e:
        raise ImportError("MAVSDK not installed: pip install mavsdk-grpc  "
                          "(or pip install 'mavsdk<4')") from e
    if not hasattr(System, "connect"):
        raise ImportError("this 'mavsdk' is the v4 native binding, which has a different API. "
                          "Install the gRPC API: pip install mavsdk-grpc  (or 'mavsdk<4')")
    return System


def default_system_factory(index: int):
    # One System (and one mavsdk_server on its own gRPC port) per PX4 instance.
    System = import_mavsdk_system()
    return System(port=50051 + index)


def mavsdk_server_binary() -> str:
    # Path of the mavsdk_server executable shipped inside the installed MAVSDK package.
    import importlib.util
    import os
    import sys
    for name in ("mavsdk_grpc", "mavsdk"):
        spec = importlib.util.find_spec(name)
        if spec and spec.submodule_search_locations:
            exe = "mavsdk_server.exe" if sys.platform.startswith("win") else "mavsdk_server"
            path = os.path.join(list(spec.submodule_search_locations)[0], "bin", exe)
            if os.path.exists(path):
                return path
    raise FileNotFoundError("mavsdk_server not found: pip install mavsdk-grpc")


def spawn_mavsdk_server(system_address: str, port: int, log_dir: str):
    # Start one mavsdk_server ourselves, with its output going to a log file.
    import os
    import subprocess
    os.makedirs(log_dir, exist_ok=True)
    log = open(os.path.join(log_dir, f"mavsdk_server_{port}.log"), "w")
    proc = subprocess.Popen([mavsdk_server_binary(), "-p", str(port), "--sysid", "245",
                             "--compid", "190", system_address],
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    return proc, log


MAVSDK_LOG_DIR = "results/scratch/mavsdk"


def default_address(index: int) -> str:
    # PX4 SITL instance i sends its offboard MAVLink stream to UDP 14540 + i.
    return f"udpin://0.0.0.0:{14540 + index}"


class _LoopThread:
    # An asyncio event loop running forever in a daemon thread.

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True,
                                       name="mavsdk-loop")
        self.thread.start()

    def run(self, coro, timeout: float):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self):
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=5)


class PX4Vehicle:
    # State of one PX4-flown drone (updated from the MAVSDK telemetry streams).

    def __init__(self, node: str, system, address: str, start_pos):
        self.node, self.system, self.address = node, system, address
        self.start = tuple(float(v) for v in start_pos)
        self.home = None                  # (lat, lon, abs_alt)
        self.lat = self.lon = None
        self.rel_alt = 0.0
        self.px4_battery_pct = None
        self.tasks = []
        self.errors = []
        self.last_goto = None

    def enu(self):
        # Current position in the simulation frame (or the start position if not known).
        if self.home is None or self.lat is None:
            return self.start
        e, n = geodetic_to_enu(self.lat, self.lon, self.home[0], self.home[1])
        return (self.start[0] + e, self.start[1] + n, self.rel_alt)

    def target_to_geodetic(self, target):
        # A simulation-frame target -> (lat, lon, abs_alt) for goto_location.
        de, dn = target[0] - self.start[0], target[1] - self.start[1]
        lat, lon = enu_to_geodetic(de, dn, self.home[0], self.home[1])
        return lat, lon, self.home[2] + target[2]


class PX4Flight:
    # KinematicFlight-compatible flight model: PX4 drones via MAVSDK, the rest kinematic.

    MOVE_DRAIN_PCT_PER_S = KinematicFlight.MOVE_DRAIN_PCT_PER_S
    HOVER_DRAIN_PCT_PER_S = KinematicFlight.HOVER_DRAIN_PCT_PER_S

    def __init__(self, positions: dict, px4_nodes, fixed=(), speed_mps: float = 5.0,
                 hover_drain: dict = None, system_factory=None, address_of=None,
                 battery_source: str = "model", connect_timeout_s: float = 120.0,
                 takeoff_timeout_s: float = 60.0):
        # positions : {node: (x, y, z)} start positions (metres, ENU).
        if battery_source not in ("model", "px4"):
            raise ValueError("battery_source must be 'model' or 'px4'")
        self.px4_nodes = list(px4_nodes)
        unknown = [n for n in self.px4_nodes if n not in positions]
        if unknown:
            raise ValueError(f"PX4 nodes not in the topology: {unknown}")
        if set(self.px4_nodes) & set(fixed):
            raise ValueError("a fixed node (ground station) cannot be flown by PX4")
        # The kinematic model keeps everything; PX4 nodes are 'fixed' in it and overridden.
        self.kin = KinematicFlight(positions, fixed=list(fixed) + self.px4_nodes,
                                   speed_mps=speed_mps, hover_drain=hover_drain)
        self._hover = dict(hover_drain or {})
        self.battery_source = battery_source
        self.distance_flown = self.kin.distance_flown
        self.move_seconds = self.kin.move_seconds
        self._battery = {n: 100.0 for n in self.px4_nodes}
        self._prev = {n: tuple(float(v) for v in positions[n]) for n in self.px4_nodes}
        self._removed = set()
        self.connect_timeout_s = connect_timeout_s
        self.takeoff_timeout_s = takeoff_timeout_s
        addr = address_of or default_address
        self._servers = []                # (process, log file) of servers we started
        if system_factory is None:
            # Real PX4: start one mavsdk_server per drone now, then connect to it by address.
            import atexit
            System = import_mavsdk_system()
            factory = None
            systems = {}
            for i, n in enumerate(self.px4_nodes):
                port = 50051 + i
                self._servers.append(spawn_mavsdk_server(addr(i), port, MAVSDK_LOG_DIR))
                systems[n] = System(mavsdk_server_address="127.0.0.1", port=port)
            atexit.register(self._kill_servers)
        else:
            factory = system_factory
        self.vehicles = {n: PX4Vehicle(n, systems[n] if factory is None else factory(i),
                                       addr(i), positions[n])
                         for i, n in enumerate(self.px4_nodes)}
        self._loop = _LoopThread()
        self.started = False

    # start-up: connect, wait for GPS/home, arm, take off to the start altitude
    def start(self, log=print) -> None:
        # Connect to every PX4 instance and take them all off at the same time.
        async def one(v):
            log(f"[px4] {v.node}: connecting on {v.address} ...")
            await asyncio.wait_for(self._connect(v), self.connect_timeout_s)
            log(f"[px4] {v.node}: home {v.home[0]:.6f}, {v.home[1]:.6f}, "
                f"{v.home[2]:.1f} m AMSL; taking off to {v.start[2]:.0f} m")
            await asyncio.wait_for(self._takeoff(v), self.takeoff_timeout_s)
            log(f"[px4] {v.node}: airborne at {v.rel_alt:.1f} m")

        async def all_():
            await asyncio.gather(*(one(v) for v in self.vehicles.values()))
        self._loop.run(all_(), self.connect_timeout_s + self.takeoff_timeout_s + 10)
        self.started = True

    async def _connect(self, v: PX4Vehicle):
        await v.system.connect(system_address=v.address)
        async for state in v.system.core.connection_state():
            if state.is_connected:
                break
        async for health in v.system.telemetry.health():
            if health.is_global_position_ok and health.is_home_position_ok:
                break
        async for home in v.system.telemetry.home():
            v.home = (home.latitude_deg, home.longitude_deg, home.absolute_altitude_m)
            break
        v.tasks.append(asyncio.ensure_future(self._position_stream(v)))
        v.tasks.append(asyncio.ensure_future(self._battery_stream(v)))

    async def _position_stream(self, v: PX4Vehicle):
        try:
            async for p in v.system.telemetry.position():
                v.lat, v.lon, v.rel_alt = p.latitude_deg, p.longitude_deg, p.relative_altitude_m
        except asyncio.CancelledError:
            pass
        except Exception as e:                 # keep the last good position, record the error
            v.errors.append(f"position stream: {e!r}")

    async def _battery_stream(self, v: PX4Vehicle):
        try:
            async for b in v.system.telemetry.battery():
                v.px4_battery_pct = float(b.remaining_percent)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            v.errors.append(f"battery stream: {e!r}")

    async def _takeoff(self, v: PX4Vehicle):
        alt = max(2.5, v.start[2])
        await v.system.action.set_takeoff_altitude(alt)
        await v.system.action.arm()
        await v.system.action.takeoff()
        while v.rel_alt < 0.9 * alt:
            await asyncio.sleep(0.2)
        # hold exactly over the start point
        lat, lon, abs_alt = v.target_to_geodetic(v.start)
        await v.system.action.goto_location(lat, lon, abs_alt, 0.0)

    # the KinematicFlight interface
    def goto(self, node: str, target) -> None:
        v = self.vehicles.get(node)
        if v is None:
            self.kin.goto(node, target)
            return
        if node in self._removed or v.home is None:
            return
        target = tuple(float(c) for c in target)
        if v.last_goto is not None and math.dist(v.last_goto, target) < 0.5:
            return
        v.last_goto = target
        lat, lon, abs_alt = v.target_to_geodetic(target)
        fut = self._loop.submit(v.system.action.goto_location(lat, lon, abs_alt, 0.0))
        fut.add_done_callback(lambda f, v=v: _record_failure(f, v, "goto"))

    def step(self, dt: float) -> None:
        self.kin.step(dt)
        for n, v in self.vehicles.items():
            if n in self._removed:
                continue
            now = v.enu()
            moved = math.dist(now, self._prev[n])
            self._prev[n] = now
            drain = self._hover.get(n, self.HOVER_DRAIN_PCT_PER_S)
            if moved / dt > MOVING_MPS:
                self.distance_flown[n] += moved
                self.move_seconds[n] += dt
                drain += self.MOVE_DRAIN_PCT_PER_S
            self._battery[n] = max(0.0, self._battery[n] - drain * dt)

    def remove(self, node: str) -> None:
        self.kin.remove(node)
        v = self.vehicles.get(node)
        if v is not None and node not in self._removed:
            self._removed.add(node)
            if v.home is not None:
                self._loop.submit(v.system.action.land())

    def positions(self) -> dict:
        pos = self.kin.positions()
        for n, v in self.vehicles.items():
            if n not in self._removed:
                pos[n] = v.enu()
        return pos

    def position(self, node: str):
        v = self.vehicles.get(node)
        if v is not None and node not in self._removed:
            return v.enu()
        return self.kin.position(node)

    def battery_of(self, node: str) -> float:
        v = self.vehicles.get(node)
        if v is None:
            return self.kin.battery_of(node)
        if self.battery_source == "px4" and v.px4_battery_pct is not None:
            return v.px4_battery_pct
        return self._battery[node]

    # shutdown
    def close(self, land: bool = True, timeout_s: float = 30.0) -> None:
        async def _finish(v):
            if land and v.home is not None and v.node not in self._removed:
                try:
                    await v.system.action.land()
                except Exception as e:
                    v.errors.append(f"land: {e!r}")
            for t in v.tasks:
                t.cancel()
        async def _cancel_rest():
            rest = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for t in rest:
                t.cancel()
            await asyncio.gather(*rest, return_exceptions=True)

        for v in self.vehicles.values():
            try:
                self._loop.run(_finish(v), timeout_s)
            except Exception as e:
                v.errors.append(f"close: {e!r}")
        try:
            self._loop.run(_cancel_rest(), timeout_s)
        except Exception:
            pass
        self._loop.stop()
        self._kill_servers()

    def _kill_servers(self) -> None:
        for proc, log in self._servers:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
            log.close()
        self._servers = []

    def errors(self) -> dict:
        return {n: list(v.errors) for n, v in self.vehicles.items() if v.errors}


def _record_failure(fut, v: PX4Vehicle, what: str) -> None:
    if not fut.cancelled() and fut.exception() is not None:
        v.errors.append(f"{what}: {fut.exception()!r}")


def wait_until(predicate, timeout_s: float, poll_s: float = 0.1) -> bool:
    # Small helper for scripts/tests: poll predicate() until true or timeout.
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(poll_s)
    return predicate()
