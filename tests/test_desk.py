import asyncio
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from aiplayer import peers, run
from aiplayer.desk import Desk, Line
from tests.test_roles import party


class Together(unittest.TestCase):
    """The real desk, with several players' programs connected to it."""

    def setUp(self):
        self.asked, self.looks, self.gate = [], [], threading.Event()
        self.gate.set()

        def query(system, messages, schema, temperature, model):
            self.asked.append((system, model))
            self.gate.wait(5)
            return {"say": system}

        def person(name):
            self.looks.append(name)
            time.sleep(0.05)
            return {"id": 5, "zone": 100}
        path, up = Path(tempfile.mkdtemp()) / "desk", threading.Event()
        self.desk = Desk(NS(query=query), NS(person=person))

        async def serve():
            await self.desk.serve(path)
            self.loop, self.over = asyncio.get_running_loop(), asyncio.Event()
            up.set()
            await self.over.wait()
        self.thread = threading.Thread(target=lambda: asyncio.run(serve()))
        self.thread.start()
        up.wait(5)
        self.lines = [Line(path, "special" if i == 0 else None) for i in range(12)]

    def tearDown(self):
        self.gate.set()
        self.loop.call_soon_threadsafe(self.over.set)
        self.thread.join(5)
        for line in self.lines:
            line.socket.close()

    def bids(self, key, scores, **k):
        done = queue.Queue()
        for i, s in enumerate(scores):
            self.lines[i].bid(done, i, key, s, wait=0.1, **k)
        return sorted(tag[1] for tag, won in (done.get(timeout=3) for _ in scores) if won)

    def test_gil_for_gear_only_within_a_nation(self):
        """A player short of gil walks to a shopkeeper of its nation, who starts the trade. Shopkeepers of other nations are never told."""
        from aiplayer.seller import Seller
        from aiplayer.shopping import Shopping

        class P(Seller, Shopping):
            def __init__(self, name, id, city, gil, line):
                self.name, self.c, self.nav_zone, self.brain, self.answers = name, {"city": city, "friends": set()}, "town", line, queue.Queue()
                self.me = NS(id=id, index=id, gil=gil, pos=(0.0, 0.0, 0.0), entities={}, party_others=[])
                self.world, self.memory, self.sent, self.crew, self.team = NS(hunters=lambda z: {}, monsters=lambda z: {}), {}, [], NS(trip=None, next_trip=9.0), []
                self.net, self.gift, self.give_order, self.path = NS(asked_by=None), None, None, []
                self.counts, self.crew.next_errand = {"gil_shared": 0}, 0.0
                self._with_people, self._remember, self._keep = (lambda: False), (lambda *a: None), self.memory.__setitem__

            def send(self, kind, body=b""):
                self.sent.append(kind)
        poor, own, other = P("poor", 1, "A", 10, self.lines[0]), P("own", 2, "A", 900, self.lines[1]), P("other", 3, "B", 9000, self.lines[2])
        poor._short_for_gear, poor.me.items = (lambda: 300), {}
        for a in (poor, own, other):
            a.me.entities = {b.me.id: NS(id=b.me.id, index=b.me.id, player=True, name=b.name, pos=b.me.pos) for b in (poor, own, other) if b is not a}
        now = time.monotonic()
        ask = lambda s: self.lines[1].request(s.answers, ("customer",), "shopkeeper", name=s.name, number=s.me.id, city=s.c["city"], zone="town", pos=s.me.pos, gil=s.me.gil)
        for s in (own, other):
            ask(s)
            self.assertIsNone(s.answers.get(timeout=3)[1])
        poor.me.items = dict.fromkeys(range(30), 4096)
        self.assertFalse(poor._see_seller(now, 0.3))
        self.assertTrue(poor.answers.empty())           # the server gives no gil to a full bag
        poor.me.items = {}
        self.assertFalse(poor._see_seller(now, 0.3))
        (_, gil), found = poor.answers.get(timeout=3)
        self.assertEqual((gil, found["name"]), (300, "own"))
        poor._got_seller(now, gil, found)
        poor.next_ask_desk = 0.0
        self.assertTrue(poor._see_seller(now, 0.3))
        time.sleep(0.1)
        ask(other)
        self.assertIsNone(other.answers.get(timeout=3)[1])
        ask(own)
        own._got_customer(now, own.answers.get(timeout=3)[1])
        self.assertEqual((own.sent, own.gift[1], own.c["friends"]), ([0x032], 300, {1}))
        # The trade itself
        poor.net.asked_by = 2
        poor._accept_gil(now)
        own.on_trade_state(now, 1, 0)
        own._pool(now + 1.1)
        poor.on_trade_offer(now, 300, 0xFFFF)
        self.assertTrue(poor._see_seller(now + 1.6, 0.3))
        own._pool(now + 2.7)
        self.assertEqual((own.sent, poor.sent), ([0x032, 0x034, 0x033], [0x033, 0x033]))
        for a, b in ((own, poor), (poor, own)):
            a.on_trade_state(now + 3, b.me.id, 9)
        self.assertEqual((poor.visit, poor.gift, own.gift, own.counts["gil_shared"]), (None, None, None, 300))
        self.assertIn("helped", poor.memory)

    def test_the_best_bid_wins_once(self):
        self.assertEqual(self.bids("a", [[1, 5], [0, 9], [0, 3]]), [2])
        self.assertEqual(self.bids("a", [[0, 0]]), [])          # taken for a while
        self.assertEqual(self.bids("b", [[3], [2], [1], [0]], count=2), [2, 3])

    def test_not_for_someone_who_has_help(self):
        self.lines[0].tell("note", key="helped Bob", seconds=60)
        time.sleep(0.05)
        self.assertEqual(self.bids("c", [[1], [2]], unless=["helped Bob"]), [])

    def test_people_first(self):
        self.gate.clear()
        done = queue.Queue()
        for i, urgency in enumerate([2, 2, 1, 0]):
            self.lines[i].ask(done, i, f"q{i}", [], {}, urgency)
            time.sleep(0.05)
        self.gate.set()
        got = [done.get(timeout=3) for _ in range(4)]
        self.assertEqual([s for s, _ in self.asked], ["q0", "q3", "q2", "q1"])
        self.assertEqual(self.asked[0][1], "special")           # a player can have a model of its own
        self.assertIn((3, {"say": "q3"}), got)

    def test_small_talk_waits_for_a_quiet_moment(self):
        self.gate.clear()
        done = queue.Queue()
        for i in range(12):
            self.lines[i].ask(done, i, "x", [], {}, 2)
            time.sleep(0.01)
        self.lines[0].ask(done, "person", "y", [], {}, 0)
        time.sleep(0.1)
        self.gate.set()
        got = dict(done.get(timeout=3) for _ in range(13))
        self.assertIsNone(got[11])
        self.assertEqual(got["person"], {"say": "y"})

    def test_one_look_for_all(self):
        found = []
        threads = [threading.Thread(target=lambda l=l: found.append(l.person("Bob"))) for l in self.lines]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(found, [{"id": 5, "zone": 100}] * 12)
        self.assertEqual(self.looks, ["Bob"])

    def test_loners_in_one_party_know_each_other(self):
        """Five players from five programs around one person: they agree on who pulls, and wait for it."""
        players, mob = party()
        for i, p in enumerate(players):
            p.c["ai_names"] = dict.fromkeys(q.name for q in players)
            p.crew, p.team, p.leader, p.everyone = NS(players=[p], order=None, trip=None, guests={}), [], p, [p]
            p.me.dead, p.me.party[p.me.id].leader = False, False
            p.brain, p.answers, p.flight, p.sync_told = self.lines[i], queue.Queue(), None, None
        meet = peers.Peers
        for _ in range(2):
            for p in players:
                p.next_share, p.sharing, p.last_flight = 0, False, 0
                meet._share(p, time.monotonic())
                meet._meet_peers(p, time.monotonic(), p.answers.get(timeout=3)[1])
        thief = players[4]
        self.assertEqual({len(p.everyone) for p in players}, {5})
        self.assertEqual({p._puller().name for p in players}, {thief.name})
        thief._fetch(time.monotonic(), mob)
        for p in (thief, players[1]):
            p.next_share = 0
            meet._share(p, time.monotonic())
            meet._meet_peers(p, time.monotonic(), p.answers.get(timeout=3)[1])
        self.assertTrue(players[1]._hold(time.monotonic(), mob))


class Teams(unittest.TestCase):
    def test_each_loner_is_its_own_program(self):
        config = {"party": True, "owner": "X", "db_password": "secret", "groups": [
            {"city": "A", "leader": "b", "zones": []}, {"name": "A r", "city": "A", "roam": True}],
            "players": [{"name": "a", "city": "A"}, {"name": "b", "city": "A"}, {"name": "c", "city": "A", "group": "A r", "pair": ""},
                        {"name": "d", "city": "A", "group": "A r", "pair": "p"}, {"name": "e", "city": "A", "group": "A r", "pair": "p"}]}
        found = run.teams(config)
        self.assertEqual({k: [m["name"] for m in v] for k, v in found.items()}, {"a": ["a", "b"], "c": ["c"], "d": ["d", "e"]})
        self.assertEqual(found["a"][0]["leader"], "b")
        self.assertTrue(found["c"][0]["alone"])
        self.assertFalse(found["d"][0]["alone"])
        self.assertNotIn("db_password", found["c"][0])


class Stopping(unittest.TestCase):
    def test_asked_twice_at_the_same_time(self):
        from aiplayer.run import finisher
        times = []

        class Stop:
            def set(self):
                times.append(1)
                self.finish()           # the second signal comes while the first one is handled
        stop, player = Stop(), type("P", (), {"stopping": False})()
        stop.finish = finisher(stop, [player])
        stop.finish()
        self.assertEqual((times, player.stopping), ([1], True))
