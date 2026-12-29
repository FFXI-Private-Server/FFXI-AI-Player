import struct
import unittest
from types import SimpleNamespace as NS

from aiplayer.healer import CURE, CURE_II, CURE_III, Ward, choose_cure
from aiplayer.net import Refused, check_allowed
from aiplayer.player import HEALING, Player
from aiplayer.state import Entity

BOOK = {1: {"name": "cure", "mp": 8, "cast": 2, "jobs": {3: 1}}, 2: {"name": "cure_ii", "mp": 24, "cast": 2.25, "jobs": {3: 11}}, 3: {"name": "cure_iii", "mp": 46, "cast": 2.5, "jobs": {3: 21}}}


def healer(health=100, away=8, zone=100):
    p = Player.__new__(Player)
    p.name, p.c, p.sent, p.path, p.recast, p.last_hit, p.casting_until, p.busy_until, p.nav_zone = "[AI]Nara", {"heals": True, "home": "windurst_woods"}, [], [], {}, 0.0, 0.0, 0.0, "west_ronfaure"
    p.shops, p.nav = {"spells": BOOK}, None
    p.brain, p.answers = NS(request=lambda *a, **k: None), None
    them = Entity(50, 7, player=True)
    them.pos, them.hpp = (away, 0.0, 0.0), health
    p.me = NS(id=1, index=1, zone=zone, pos=(0.0, 0.0, 0.0), entities={50: them}, status=0, hpp=100, mp=400, spells={1, 2, 3}, job=3, level=50, dir=0, speed=5)
    p.send = lambda kind, body=b"": p.sent.append((kind, body))
    p._way_after = lambda spot: [p.me.pos, spot]
    p.patient = {"id": 50, "name": "Bob", "zone": 100, "out": True}
    p.moving = 0
    return p, them


class Healing(unittest.TestCase):
    def spell(self, p):
        kind, body = p.sent[-1]
        self.assertEqual((kind, struct.unpack_from("<IHH", body)), (0x01A, (50, 7, 3)))
        return struct.unpack_from("<I", body, 8)[0]

    def test_which_cure(self):
        self.assertEqual([choose_cure(h, [1, 2, 3]) for h in (100, 80, 79, 59, 39, 0)], [None, None, CURE, CURE_II, CURE_III, None])
        self.assertEqual((choose_cure(20, [1]), choose_cure(70, [3]), choose_cure(20, [])), (CURE, CURE_III, None))

    def test_cures_and_rests_in_between(self):
        p, them = healer(health=30)
        p._look_after(10, 0.3)
        self.assertEqual(self.spell(p), CURE_III)
        them.hpp = 100
        p._look_after(11, 0.3)
        self.assertEqual(len(p.sent), 1)                # still casting
        p._look_after(15, 0.3)
        self.assertEqual(p.sent[-1], (0x0E8, struct.pack("<I", 1)))
        # Hurt again: it gets up first
        p.me.status, them.hpp = HEALING, 70
        p._look_after(18, 0.3)
        self.assertEqual(p.sent[-1], (0x0E8, struct.pack("<I", 2)))
        p.me.status = 0
        p._look_after(18.4, 0.3)
        self.assertEqual(self.spell(p), CURE)

    def test_follows(self):
        p, them = healer(away=30)
        for i in range(40):
            p._look_after(10 + i * 0.3, 0.3)
        self.assertAlmostEqual(p.me.pos[0], 25, delta=1.5)
        self.assertEqual(p.sent[-1][0], 0x0E8)

    def test_has_itself_moved_when_far_away(self):
        for p in (healer(away=300)[0], healer(zone=101)[0]):
            p._look_after(10, 0.3)
            p._look_after(11, 0.3)
            self.assertEqual(p.sent, [(0x0B5, b"\0\0!pl go 50 100\0")])
            check_allowed(*p.sent[0], 1, heals=True)
            with self.assertRaises(Refused):
                check_allowed(*p.sent[0], 1)

    def test_no_other_command(self):
        for text in (b"!pl", b"!pl go 5 1; x", b"!pl go 5 1 1", b"!goto Bob", b" !pl go 5 1"):
            with self.assertRaises(Refused):
                check_allowed(0x0B5, b"\0\0" + text + b"\0", 1, heals=True)

    def test_waits_while_they_are_in_town(self):
        p, _ = healer(health=10)
        p.patient["out"] = False
        p._look_after(10, 0.3)
        self.assertEqual(p.sent, [(0x0E8, struct.pack("<I", 1))])


class Sharing(unittest.TestCase):
    def test_first_come_first_served(self):
        w, all = Ward(cities={230}), {i: {"name": f"P{i}", "zone": 100, "online": True} for i in (9, 5)}
        self.assertEqual(w.patient(0, "a", {9: all[9]})["id"], 9)
        self.assertEqual(w.patient(1, "a", all)["id"], 9)
        self.assertEqual(w.patient(1, "b", all)["id"], 5)
        self.assertIsNone(w.patient(1, "c", all))
        self.assertEqual(w.patient(2, "a", None), {"id": 9, "name": "P9", "zone": 100, "out": True})     # the database didn't answer
        self.assertEqual(w.patient(3, "c", all | {7: dict(all[9])})["id"], 7)
        self.assertIsNone(w.patient(4, "a", {5: all[5]}))           # !pl off

    def test_asking_again(self):
        w, bob = Ward(), {"name": "Bob", "zone": 100, "online": True, "asked": 500}
        w.patient(0, "a", {1: bob})
        self.assertIsNone(w.patient(1, "b", {1: bob}))
        again = {1: bob | {"asked": 520}}
        self.assertIsNone(w.patient(3, "a", again))
        self.assertEqual(w.patient(4, "b", again)["id"], 1)         # another healer
        self.assertIsNone(w.patient(20, "a", again))
        # With nobody else free the same one comes back
        w.healers = {}
        third = {1: bob | {"asked": 540}}
        w.patient(21, "b", again)
        self.assertIsNone(w.patient(22, "b", third))
        self.assertEqual(w.patient(29, "b", third)["id"], 1)

    def test_a_new_patient_is_always_gone_to(self):
        p, _ = healer(away=8)
        p.patient = None
        p._got_patient(9, {"id": 50, "name": "Bob", "zone": 100, "out": True})
        p._look_after(10, 0.3)
        self.assertEqual(p.sent, [(0x0B5, b"\0\0!pl go 50 100\0")])
        p._look_after(10.3, 0.3)
        self.assertEqual(p.sent[-1][0], 0x0E8)

    def test_city_and_logout_for_a_while(self):
        w, bob = Ward(cities={230}), {"name": "Bob", "zone": 230, "online": True}
        self.assertIsNone(w.patient(0, "a", {1: bob}))
        self.assertTrue(w.patient(1, "a", {1: bob | {"zone": 100}})["out"])
        self.assertFalse(w.patient(30, "a", {1: bob})["out"])
        self.assertTrue(w.patient(50, "a", {1: bob | {"zone": 101}})["out"])
        self.assertFalse(w.patient(80, "a", {1: bob | {"zone": 101, "online": False}})["out"])
        self.assertIsNone(w.patient(200, "a", {1: bob}))

    def test_a_healer_that_is_gone_is_replaced(self):
        w, bob = Ward(), {1: {"name": "Bob", "zone": 100, "online": True}}
        w.patient(0, "a", bob)
        self.assertIsNone(w.patient(20, "b", bob))
        self.assertEqual(w.patient(40, "b", bob)["id"], 1)


if __name__ == "__main__":
    unittest.main()
