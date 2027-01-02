"""Somebody lies knocked out, nobody in the party can raise, and a healer comes from outside."""
import unittest
from types import SimpleNamespace as NS

from aiplayer.healer import Ward
from aiplayer.net import Refused, check_allowed
from aiplayer.rescue import HOMES, LIES, nearest_home
from tests.test_healer import healer
from tests.test_mixed_party import with_skylett
from tests.test_training import T

CHAT = 0x0B5
PARTY = 4


def said(p):
    return [body[2:-1].decode() for kind, body in p.sent if kind == CHAT]


def fallen(**k):
    players = with_skylett(**k)
    for p in players:
        p.outbox, p.sent = [], []
        p.send = lambda kind, body=b"", p=p: p.sent.append((kind, body))
        p.everyone = list(players)
        for m in p.me.party.values():
            m.zone = p.me.zone
        p.c["ai_names"] = {q.name: 1 for q in players}
    return players


class Calls(unittest.TestCase):
    def tick(self, players, now):
        for p in players:
            p.next_call = 0
            p._call_raiser(now)

    def test_one_of_them_calls_once_and_tells_the_party(self):
        players = fallen(level=22)
        self.tick(players, T)
        self.assertEqual([said(p) for p in players], [[], []])          # maybe they get up at once
        for after in (LIES, LIES + 2, LIES + 10):
            self.tick(players, T + after)
        calls = [s for p in players for s in said(p)]
        self.assertEqual(calls, ["!pl raise 3"])
        caller = next(p for p in players if said(p))
        check_allowed(*caller.sent[-1], 1)
        for answer in range(2):
            self.assertTrue(caller._told_about_call(T + 11, "[PL] 3 coming"))
        self.assertEqual([w for *_, w in caller.outbox], ["No one in our party has Raise, Skylett. We asked another player to come and raise you, hang on!"])
        self.tick(players, T + 100)
        self.assertEqual(len([s for p in players for s in said(p)]), 1)

    def test_not_if_somebody_here_can(self):
        players = fallen(level=30)
        for after in (0, 10):
            self.tick(players, T + after)
        self.assertEqual([said(p) for p in players], [[], []])

    def test_asked_for(self):
        players = fallen(level=22)
        for p in players:
            self.assertTrue(p._hears_raise(T, PARTY, "Skylett", "raise plz"))
        self.assertEqual(len([s for p in players for s in said(p)]), 1)
        words = [w for p in players for w in p.told]
        self.assertEqual(len(words), 1)
        self.assertIn("I'm asking another player to come and raise you.", words[0])

    def test_nobody_can_come(self):
        players = fallen(level=22)
        players[0]._told_about_call(T, "[PL] 3 no")
        self.assertIn("Go back to your home point", players[0].outbox[0][-1])


class World:
    """selbina - valkurm_dunes - la_theine_plateau - west_ronfaure - southern_san_doria"""
    road = ["selbina", "valkurm_dunes", "la_theine_plateau", "west_ronfaure", "southern_san_doria"]
    exits = {}
    slugs = {103: "valkurm_dunes", 248: "selbina"}

    def __init__(self):
        for i, a in enumerate(self.road):
            self.exits[a] = [(a[:2] + b[:2], (0, 0, 0), b) for b in self.road[max(i - 1, 0):i + 2] if b != a]
        self.arrivals = {(a, line[0]): (0.0, 0.0, 0.0) for a, lines in self.exits.items() for line in lines}

    def name(self, zone): return str(zone)

    def way(self, here, there, spot, goal=None):
        i, j = self.road.index(here), self.road.index(there)
        step = 1 if j > i else -1
        return tuple(next(l for l in self.exits[self.road[k]] if l[2] == self.road[k + step]) for k in range(i, j, step))


class Comes(unittest.TestCase):
    def test_the_nearest_home_point(self):
        lines, _, number = nearest_home(World(), "valkurm_dunes", (-309.0, 0.0, 174.0))
        self.assertEqual((lines, HOMES[number][0]), (1, "selbina"))
        self.assertEqual(HOMES[nearest_home(World(), "west_ronfaure", (0.0, 0.0, 0.0))[2]][0], "southern_san_doria")

    def rescuer(self):
        p, them = healer(health=0, away=100, zone=230)
        p.world, p.nav_zone, p.outbox, p.leaving_at, p.no_way_until = World(), "southern_san_doria", [], 0.0, 0.0
        p.me.spells, p.me.mp_max, p.me.mp = {1, 2, 3, 12}, 600, 600
        p.me.zone, p.patient, p.raised = 230, {"id": 50, "name": "Skylett", "zone": 103, "out": True}, {}
        p.fetch = True
        return p, them

    def test_all_the_way(self):
        p, them = self.rescuer()
        p._look_after(10, 0.3)
        self.assertEqual(said(p), ["!pl go 50 103"])
        p.on_chat(10.5, 29, "", "[PL] 50 raise 103 100.0 0.0 0.0")
        p._look_after(11, 0.3)
        self.assertEqual(said(p)[-1], "!pl home 43")
        for kind, body in p.sent:
            check_allowed(kind, body, 1, heals=True)
            self.assertRaises(Refused, check_allowed, kind, body, 1)
        # It is in Selbina, and walks on to the zone
        p.me.zone, p.nav_zone, p.leaving_at, went = 248, "selbina", 0.0, []
        p._travel = lambda slug, goal=None: went.append(slug)
        p._look_after(20, 0.3)
        self.assertEqual(went, ["valkurm_dunes"])
        # There: it runs to her, and raises her
        p.me.zone, p.nav_zone, walked = 103, "valkurm_dunes", []
        p._walk = lambda dt, stop=0: walked.append(p.path[-1])
        p._look_after(21, 0.3)
        self.assertEqual(walked, [(100.0, 0.0, 0.0)])
        p.me.pos = (90.0, 0.0, 0.0)
        p._look_after(22, 0.3)
        self.assertEqual(p.sent[-1][0], 0x01A)
        self.assertEqual(p.sent[-1][1][8], 12)
        self.assertIn("raise you", p.outbox[0][-1])
        # She stands: the server is asked once more, and takes the mark off
        them.hpp, before = 100, len(said(p))
        p._look_after(40, 0.3)
        p._look_after(41.5, 0.3)
        self.assertEqual(set(said(p)[before:]), {"!pl go 50 103"})
        p._got_patient(50, None)
        self.assertIsNone(p.rescue)

    def test_a_place_it_cant_run_to(self):
        p, _ = self.rescuer()
        p.on_chat(10, 29, "", "[PL] 50 raise 103 100.0 0.0 0.0")
        p.rescue["home"], p.me.zone, p.nav_zone, p.next_go = 43, 103, "valkurm_dunes", 99
        p.me.entities.clear()
        p._way_after = lambda spot: [p.me.pos]
        p._look_after(11, 0.3)
        p._look_after(12, 0.3)
        self.assertEqual(said(p), ["!pl near 50 103"])

    def test_people_cant_send_it(self):
        p, _ = self.rescuer()
        p.c["ai_names"] = {"Eve": 1}
        p.on_chat(10, 1, "Eve", "[PL] 50 raise 103 1.0 0.0 0.0")
        self.assertIsNone(p.rescue)

    def test_the_desk_gives_out_one_healer(self):
        w, wanting = Ward(), {3: {"name": "Skylett", "zone": 103, "online": True, "asked": 5}}
        self.assertEqual(w.patient(0, "[AI]A", wanting)["id"], 3)
        self.assertIsNone(w.patient(0, "[AI]B", wanting))


if __name__ == "__main__":
    unittest.main()
