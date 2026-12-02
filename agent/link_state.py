# Link-state adverts, flooding, per-agent network map, and UDP transport.

from __future__ import annotations

import json
import math
import random
import socket
from dataclasses import dataclass, field, asdict


# messages
@dataclass
class Advert:
    origin: str
    seq: int
    pos: list
    links: list                      # [{"peer", "fullness", "key_rate", "has_min_key",
    t: float = 0.0                   #   "suspect", "down"}, ...]  -- the origin's OWN links
    kind: str = "advert"


@dataclass
class DataMsg:
    msg_id: int
    tier: int
    size_bits: int
    src: str
    dst: str
    created_t: float
    hops: int = 0
    qkd_hops: int = 0
    ttl: int = 12
    degraded: bool = False
    visited: list = field(default_factory=list)      # nodes already passed (loop prevention)
    kind: str = "data"


def encode(msg) -> bytes:
    return json.dumps(asdict(msg), separators=(",", ":")).encode()


def decode(data: bytes):
    # bytes -> Advert | DataMsg. Raises ValueError on anything malformed.
    try:
        d = json.loads(data)
        if d["kind"] == "advert":
            return Advert(**d)
        if d["kind"] == "data":
            return DataMsg(**d)
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"malformed message: {exc}") from exc
    raise ValueError(f"unknown message kind: {d.get('kind')!r}")


# the map
class NetworkMap:
    def __init__(self, me: str, max_age: int = 5):
        self.me = me
        self.max_age = max_age
        self._adverts = {}           # origin -> latest Advert
        self._seen = {}              # origin -> tick it was last refreshed

    def accept(self, adv: Advert, tick: int) -> bool:
        # Store `adv` if it is newer than what we hold. True means 'new: forward it on'.
        cur = self._adverts.get(adv.origin)
        if cur is not None and adv.seq <= cur.seq:
            return False
        self._adverts[adv.origin] = adv
        self._seen[adv.origin] = tick
        return True

    def expire(self, tick: int) -> list:
        # Forget origins we have not heard from for more than max_age ticks.
        gone = [o for o, t in self._seen.items()
                if o != self.me and tick - t > self.max_age]
        for o in gone:
            del self._adverts[o]
            del self._seen[o]
        return gone

    def alive_nodes(self) -> set:
        return set(self._adverts)

    def positions(self) -> dict:
        return {o: tuple(a.pos) for o, a in self._adverts.items()}

    def links(self) -> dict:
        # {(a, b): {fullness, key_rate, has_min_key, suspect, down}} for links whose two endpoints are both alive, merging what each endpoint reported (pessimistic).
        alive = set(self._adverts)
        reports = {}
        for origin, adv in self._adverts.items():
            for rep in adv.links:
                peer = rep["peer"]
                if peer not in alive:
                    continue
                key = (origin, peer) if origin <= peer else (peer, origin)
                reports.setdefault(key, []).append(rep)
        return {
            key: {
                "fullness": min(r["fullness"] for r in reps),
                "key_rate": min(r["key_rate"] for r in reps),
                "has_min_key": all(r["has_min_key"] for r in reps),
                "suspect": any(r["suspect"] for r in reps),
                "down": any(r["down"] for r in reps),
            }
            for key, reps in reports.items()
        }


# transport 1: simulated radio
class SimEndpoint:
    # One drone's radio. Created by SimNetwork.endpoint(node).

    def __init__(self, net: "SimNetwork", node: str):
        self._net = net
        self.node = node
        self._queue = []             # (deliver_tick, sender, data)

    def send(self, dst: str, data: bytes, delay: int = 0) -> None:
        self._net._send(self.node, dst, data, delay)

    def poll(self) -> list:
        # Everything that has arrived by the current tick, in arrival order.
        now = self._net.tick
        ready = [(frm, data) for t, frm, data in self._queue if t <= now]
        self._queue = [item for item in self._queue if item[0] > now]
        return ready


class SimNetwork:
    def __init__(self, radio_range_m: float = 1500.0, loss: float = 0.0, seed=0):
        if not 0.0 <= loss < 1.0:
            raise ValueError("loss must be in [0, 1)")
        self.radio_range_m = radio_range_m
        self.loss = loss
        self.rng = random.Random(seed)
        self.tick = 0
        self.positions = {}
        self._endpoints = {}
        self.stats = {"sent": 0, "dropped_dead": 0, "dropped_range": 0, "dropped_loss": 0}

    def endpoint(self, node: str) -> SimEndpoint:
        if node not in self._endpoints:
            self._endpoints[node] = SimEndpoint(self, node)
        return self._endpoints[node]

    def set_positions(self, positions: dict) -> None:
        # Drones missing from this dict are dead: they neither send nor receive.
        self.positions = dict(positions)

    def begin_tick(self, tick: int) -> None:
        self.tick = tick

    def _send(self, frm: str, to: str, data: bytes, delay: int) -> None:
        self.stats["sent"] += 1
        if frm not in self.positions or to not in self.positions or to not in self._endpoints:
            self.stats["dropped_dead"] += 1
            return
        if math.dist(self.positions[frm], self.positions[to]) > self.radio_range_m:
            self.stats["dropped_range"] += 1
            return
        if self.loss and self.rng.random() < self.loss:
            self.stats["dropped_loss"] += 1
            return
        self._endpoints[to]._queue.append((self.tick + delay, frm, data))


# transport 2: real UDP
class UdpTransport:
    # One drone's UDP socket. `peers` maps every drone name to its UDP port.

    def __init__(self, node: str, port: int, peers: dict, host: str = "127.0.0.1"):
        self.node = node
        self.host = host
        self.peers = dict(peers)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((host, port))
        self.sock.setblocking(False)

    @staticmethod
    def free_ports(nodes, host: str = "127.0.0.1") -> dict:
        # Ask the OS for one free port per node (so separate processes can agree on them).
        socks, ports = [], {}
        for node in nodes:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind((host, 0))
            socks.append(s)
            ports[node] = s.getsockname()[1]
        for s in socks:
            s.close()
        return ports

    @classmethod
    def group(cls, nodes, host: str = "127.0.0.1") -> dict:
        # Create connected transports for several nodes inside ONE process (handy in tests).
        ports = cls.free_ports(nodes, host)
        return {n: cls(n, ports[n], ports, host) for n in nodes}

    def send(self, dst: str, data: bytes, delay: int = 0) -> None:
        port = self.peers.get(dst)
        if port is None:
            return
        packet = json.dumps({"frm": self.node, "d": data.decode()}).encode()
        try:
            self.sock.sendto(packet, (self.host, port))
        except OSError:
            pass                      # UDP is best-effort: an unreachable peer just loses it

    def poll(self) -> list:
        out = []
        while True:
            try:
                packet, _ = self.sock.recvfrom(65535)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                break
            try:
                env = json.loads(packet)
                out.append((env["frm"], env["d"].encode()))
            except (ValueError, KeyError):
                continue              # ignore garbage datagrams
        return out

    def close(self) -> None:
        self.sock.close()
