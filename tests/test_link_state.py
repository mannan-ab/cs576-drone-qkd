import socket
import time
import pytest
from agent.link_state import (Advert, DataMsg, NetworkMap, SimNetwork, UdpTransport,
                              encode, decode)


def rep(peer, f=0.9, r=7500.0, mk=True, sus=False, down=False):
    return {"peer": peer, "fullness": f, "key_rate": r, "has_min_key": mk,
            "suspect": sus, "down": down}


def adv(origin, seq, links, pos=(0, 0, 0)):
    return Advert(origin, seq, list(pos), links, 0.0)


# codec
def test_advert_round_trips():
    a = adv("H1", 7, [rep("BASE"), rep("D1", f=0.2)], pos=(1.5, 2.5, 60))
    b = decode(encode(a))
    assert isinstance(b, Advert) and b == a


def test_data_message_round_trips_including_its_visited_list():
    m = DataMsg(5, 1, 800, "BASE", "D2", 3.0, hops=2, qkd_hops=1, visited=["BASE", "H1"])
    assert decode(encode(m)) == m


@pytest.mark.parametrize("junk", [b"not json", b"{}", b'{"kind":"???"}', b'{"kind":"data"}', b"[]"])
def test_decode_rejects_malformed_input(junk):
    with pytest.raises(ValueError):
        decode(junk)


def test_data_messages_do_not_share_state_between_copies():
    a = DataMsg(1, 1, 800, "A", "B", 0.0)
    b = DataMsg(2, 1, 800, "A", "B", 0.0)
    a.visited.append("X")
    assert b.visited == []


# the network map
def test_only_newer_adverts_are_accepted():
    m = NetworkMap("A")
    assert m.accept(adv("B", 1, []), 0) is True
    assert m.accept(adv("B", 1, []), 1) is False       # a repeat: do not flood again
    assert m.accept(adv("B", 0, []), 1) is False       # older
    assert m.accept(adv("B", 2, []), 1) is True


def test_silent_drones_are_forgotten_but_never_myself():
    m = NetworkMap("A", max_age=3)
    m.accept(adv("A", 1, []), 0)
    m.accept(adv("B", 1, []), 0)
    m.accept(adv("C", 1, []), 0)
    m.accept(adv("C", 2, []), 4)                        # C keeps talking
    assert m.expire(4) == ["B"]
    assert m.alive_nodes() == {"A", "C"}
    assert m.expire(100) == ["C"] and "A" in m.alive_nodes()


def test_a_link_needs_both_endpoints_alive():
    m = NetworkMap("A")
    m.accept(adv("A", 1, [rep("B")]), 0)
    assert m.links() == {}                              # B has not been heard from yet
    m.accept(adv("B", 1, [rep("A")]), 0)
    assert list(m.links()) == [("A", "B")]


def test_endpoints_that_disagree_give_the_pessimistic_view():
    m = NetworkMap("A")
    m.accept(adv("A", 1, [rep("B", f=0.9, r=8000)]), 0)
    m.accept(adv("B", 1, [rep("A", f=0.3, r=6000, sus=True)]), 0)
    link = m.links()[("A", "B")]
    assert link["fullness"] == 0.3 and link["key_rate"] == 6000
    assert link["suspect"] is True and link["down"] is False


def test_links_are_named_in_sorted_order_whoever_reports_them():
    m = NetworkMap("Z")
    m.accept(adv("H1", 1, [rep("BASE")]), 0)
    m.accept(adv("BASE", 1, []), 0)
    assert list(m.links()) == [("BASE", "H1")]


def test_positions_come_from_adverts():
    m = NetworkMap("A")
    m.accept(adv("B", 1, [], pos=(10, 20, 30)), 0)
    assert m.positions() == {"B": (10, 20, 30)}


# simulated radio
def net_with(*nodes, **kw):
    net = SimNetwork(**kw)
    net.set_positions({n: (i * 100.0, 0.0, 0.0) for i, n in enumerate(nodes)})
    return net, [net.endpoint(n) for n in nodes]


def test_delay_zero_arrives_the_same_tick_and_delay_one_the_next():
    net, (a, b) = net_with("A", "B")
    net.begin_tick(5)
    a.send("B", b"now", delay=0)
    a.send("B", b"later", delay=1)
    assert b.poll() == [("A", b"now")]
    assert b.poll() == []
    net.begin_tick(6)
    assert b.poll() == [("A", b"later")]


def test_messages_arrive_in_order_and_poll_drains_the_queue():
    net, (a, b) = net_with("A", "B")
    net.begin_tick(0)
    for i in range(5):
        a.send("B", str(i).encode())
    assert [d for _, d in b.poll()] == [b"0", b"1", b"2", b"3", b"4"]
    assert b.poll() == []


def test_out_of_range_and_dead_drones_get_nothing():
    net, (a, b, c) = net_with("A", "B", "C", radio_range_m=150)
    net.begin_tick(0)
    a.send("C", b"far")                                  # 200 m apart, range is 150
    a.send("GHOST", b"nobody")
    assert c.poll() == []
    net.set_positions({"A": (0, 0, 0), "C": (200, 0, 0)})   # B dies
    a.send("B", b"dead")
    assert b.poll() == []
    assert net.stats["dropped_range"] == 1 and net.stats["dropped_dead"] == 2


def test_random_loss_is_reproducible_and_roughly_the_right_rate():
    def run(seed):
        net, (a, b) = net_with("A", "B", loss=0.3, seed=seed)
        net.begin_tick(0)
        for _ in range(2000):
            a.send("B", b"x")
        return len(b.poll())
    assert run(1) == run(1)
    assert 0.6 < run(1) / 2000 < 0.8


def test_invalid_loss_raises():
    with pytest.raises(ValueError):
        SimNetwork(loss=1.0)


# real UDP
def poll_until(transport, want, timeout=2.0):
    got, end = [], time.time() + timeout
    while len(got) < want and time.time() < end:
        got += transport.poll()
        time.sleep(0.005)
    return got


def test_udp_delivers_between_two_sockets():
    g = UdpTransport.group(["A", "B"])
    try:
        g["A"].send("B", b'{"hello":1}')
        assert poll_until(g["B"], 1) == [("A", b'{"hello":1}')]
        assert g["A"].poll() == []
    finally:
        for t in g.values():
            t.close()


def test_udp_ignores_garbage_and_unknown_peers():
    g = UdpTransport.group(["A", "B"])
    try:
        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        raw.sendto(b"garbage", ("127.0.0.1", g["B"].sock.getsockname()[1]))
        raw.close()
        g["A"].send("NOBODY", b"x")                     # must not raise
        g["A"].send("B", b"real")
        got = poll_until(g["B"], 1)
        assert got == [("A", b"real")]
    finally:
        for t in g.values():
            t.close()


def test_free_ports_are_distinct():
    ports = UdpTransport.free_ports(list("ABCDEFG"))
    assert len(set(ports.values())) == 7
