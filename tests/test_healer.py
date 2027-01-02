import struct
import unittest
from types import SimpleNamespace as NS

from aiplayer.healer import CURE, CURE_II, CURE_III, ENGAGED, Ward, choose_cure, party_cure
from aiplayer.net import Refused, check_allowed
from aiplayer.player import HEALING, Player
from aiplayer.nav import distance
from aiplayer.state import Entity, Member

BOOK = {1: {"name": "cure", "kind": "heal", "mp": 8, "cast": 2, "jobs": {3: 1}}, 2: {"name": "cure_ii", "kind": "heal", "mp": 24, "cast": 2.25, "jobs": {3: 11}}, 3: {"name": "cure_iii", "kind": "heal", "mp": 46, "cast": 2.5, "jobs": {3: 21}}}


def healer(health=100, away=8, zone=100):
    p = Player.__new__(Player)
    p.name, p.c, p.sent, p.path, p.recast, p.last_hit, p.casting_until, p.busy_until, p.nav_zone = "[AI]Nara", {"heals": True, "home": "windurst_woods", "ai_names": set()}, [], [], {}, 0.0, 0.0, 0.0, "west_ronfaure"
    p.shops, p.nav = {"spells": BOOK}, None
    p.brain, p.answers = NS(request=lambda *a, **k: None), None
    them = Entity(50, 7, player=True)
    them.pos, them.hpp = (away, 0.0, 0.0), health
    p.me = NS(id=1, index=1, zone=zone, pos=(0.0, 0.0, 0.0), entities={50: them}, status=0, hpp=100, mp=400, spells={1, 2, 3}, job=3, level=50, dir=0, speed=5)
    p.send = lambda kind, body=b"": p.sent.append((kind, body))
    p._way_after = lambda spot: [p.me.pos, spot]
    p.patient = {"id": 50, "name": "Bob", "zone": 100, "out": True}
    p.crew = NS(players=[p])
    p.foes, p.target, p.pull, p.world = {}, None, None, NS(hunters=lambda z: {})
    p.memory, p.used = {}, {"divine seal": 9e9}
    p.moving, p.next_look, p.ailments = 0, 1e9, {}
    return p, them


class Healing(unittest.TestCase):
    def spell(self, p):
        kind, body = p.sent[-1]
        self.assertEqual((kind, struct.unpack_from("<IHH", body)), (0x01A, (50, 7, 3)))
        return struct.unpack_from("<I", body, 8)[0]

    def test_which_cure(self):
        self.assertEqual([choose_cure(h, [1, 2, 3]) for h in (100, 85, 84, 69, 49, 0)], [None, None, CURE, CURE_II, CURE_III, None])
        self.assertEqual((choose_cure(20, [1]), choose_cure(70, [3]), choose_cure(20, [])), (CURE, CURE_III, None))

    def test_cures_and_rests_in_between(self):
        p, them = healer(health=30)
        p._look_after(10, 0.3)
        self.assertEqual(self.spell(p), CURE_III)
        them.hpp = 100
        p._look_after(11, 0.3)
        self.assertEqual(len([1 for kind, _ in p.sent if kind == 0x01A]), 1)                # still casting
        p._look_after(15, 0.3)
        self.assertEqual(p.sent[-1], (0x0E8, struct.pack("<I", 1)))
        # Hurt again: it gets up first
        p.me.status, them.hpp = HEALING, 70
        p._look_after(18, 0.3)
        self.assertEqual(p.sent[-1], (0x0E8, struct.pack("<I", 2)))
        p.me.status = 0
        p._look_after(18.4, 0.3)
        self.assertEqual(self.spell(p), CURE)

    def test_wakes_and_cures_poison(self):
        p, them = healer()
        p.me.spells.add(14)
        p.next_look, p.c["ai_names"] = 0, {"Eve"}
        p._look_after(10, 0.3)
        self.assertEqual(p.sent[0], (0x0B5, b"\0\0!pl look 50\0"))
        check_allowed(*p.sent[0], 1, heals=True)
        p.on_chat(10.5, 29, "", "[PL] 51 sleep")        # someone else
        p.on_chat(10.5, 1, "Eve", "[PL] 50 poison")     # not the server
        self.assertEqual(p.ailments, {})
        p.on_chat(10.5, 29, "", "[PL] 50 sleep")
        p.on_chat(10.5, 29, "", "[PL] 50 poison")
        p._look_after(11, 0.3)
        self.assertEqual(self.spell(p), CURE)
        p.on_chat(15, 29, "", "[PL] 50 poison")
        p._look_after(15.1, 0.3)
        self.assertEqual(self.spell(p), 14)
        them.hpp = 40                                   # health comes first
        p.on_chat(25, 29, "", "[PL] 50 poison")
        p._look_after(25.1, 0.3)
        self.assertEqual(self.spell(p), CURE_III)

    def test_keeps_out_of_reach_of_the_fight(self):
        p, them = healer(away=4)
        p.nav, them.status = NS(walk=lambda a, b: [a, b], height=lambda spot: spot[1]), ENGAGED
        for i in range(40):
            p._look_after(10 + i * 0.3, 0.3)
        self.assertAlmostEqual(distance(p.me.pos, them.pos), 16, delta=1)

    def in_party(self, job=3, level=25, spells=(1, 2, 3), mob=None, **others):
        """Someone in a party of three with a warrior and a thief who have that health."""
        p, _ = healer()
        p.me.job, p.me.level, p.me.spells, p.me.hp, p.me.mpp = job, level, set(spells), 200, 100
        p.me.party_others = []
        for id, (name, health) in enumerate(others.items(), 60):
            p.me.entities[id] = Entity(id, id, player=True)
            p.me.entities[id].pos = (12.0, 0.0, 0.0)
            p.me.party_others.append(Member(id, id, name, hpp=health, hp=3 * health))
        p.target, p.last_cast, p.next_resort, p.next_sit, p.next_back, p.backing, p.weakened = mob, 0.0, 0.0, 0.0, 0.0, (), set()
        p.saving, p.bound, p.moving, p.path, p.backing = (0.0, 0.0), None, 0, [], ()
        return p

    def did(self, p):
        """(who, 3 for a spell or 9 for an ability, which)"""
        kind, body = p.sent[-1]
        who, _, what = struct.unpack_from("<IHH", body)
        return who, what, struct.unpack_from("<I", body, 8)[0]

    def test_cures_the_party(self):
        self.assertEqual([party_cure(h, m, [1, 2, 3]) for h, m in ((80, 60), (74, 20), (70, 90), (50, 200), (39, 60), (0, 300))], [None, CURE, CURE_II, CURE_III, CURE_III, None])
        p = self.in_party(war=70, thf=35)
        self.assertTrue(p._cast(10))
        self.assertEqual(self.did(p), (61, 3, CURE_III))
        self.assertTrue(p._cast(11))                    # still casting
        self.assertEqual(len([1 for kind, _ in p.sent if kind == 0x01A]), 1)
        self.assertTrue(p._cast(14.5))                  # and straight on with the next one, though Cure III isn't back
        self.assertEqual(self.did(p), (61, 3, CURE_II))

    def test_gets_up_for_someone_in_danger(self):
        p = self.in_party(war=45)
        p.me.status = HEALING
        self.assertTrue(p._cast(10))
        self.assertEqual(p.sent, [(0x0E8, struct.pack("<I", 2))])
        p = self.in_party(war=70)
        p.me.status = HEALING
        self.assertFalse(p._cast(10))

    def test_benediction_when_someone_is_almost_dead(self):
        p = self.in_party(war=20, thf=90)
        self.assertTrue(p._cast(10))
        self.assertEqual(self.did(p), (1, 9, 18))
        self.assertTrue(p._cast(12))                    # once an hour: a cure next
        self.assertEqual(self.did(p), (60, 3, CURE_III))
        p = self.in_party(war=0, thf=90)                # nobody left to save
        self.assertFalse(p._cast(10))

    def test_runs_in_before_benediction(self):
        p = self.in_party(war=20, thf=90)
        p.nav, p.me.speed, p.me.mpp, p.me.mp = NS(walk=lambda a, b: [a, b], height=lambda at: at[1]), 5, 1, 0
        p.me.entities[60].pos, p.me.entities[61].pos, p.me.status = (17.0, 0.0, 0.0), (18.0, 0.0, 0.0), HEALING
        self.assertTrue(p._cast(10))
        self.assertEqual(p.sent, [(0x0E8, struct.pack("<I", 2))])       # up, even without any magic
        p.me.status, now = 0, 10
        while p.next_resort == 0 and now < 15:
            now += 0.1
            self.assertTrue(p._cast(now))
        self.assertEqual(self.did(p), (1, 9, 18))
        self.assertLess(max(distance(p.me.entities[i].pos, p.me.pos) for i in (60, 61)), 13)
        self.assertLess(now, 12)

    def test_no_benediction_where_it_reaches_nobody(self):
        p = self.in_party(war=20, thf=90)
        p.nav = NS(walk=lambda a, b: [])                   # no way there
        p.me.entities[60].pos = (17.0, 0.0, 0.0)
        self.assertTrue(p._cast(10))
        self.assertEqual(self.did(p)[1], 3)                             # a cure reaches

    def test_the_others_use_theirs_in_a_fight(self):
        mob = Entity(900, 90)
        mob.hpp = 80
        p = self.in_party(job=1, spells=(), mob=mob, thf=20)
        self.assertTrue(p._cast(10))
        self.assertEqual(self.did(p), (1, 9, 16))
        self.assertFalse(self.in_party(job=1, spells=(), thf=20)._cast(10))

    def test_follows(self):
        p, them = healer(away=30)
        for i in range(40):
            p._look_after(10 + i * 0.3, 0.3)
        self.assertAlmostEqual(p.me.pos[0], 16, delta=1.5)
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

    def test_comes_down_to_the_ground_while_it_waits(self):
        """The zone lets it in 2.5 yalms up in the air. It takes a few steps, and stands around instead of kneeling."""
        p, _ = healer()
        p.patient, p.nav_zone, p.me.status = None, "windurst_woods", HEALING
        p.me.pos, p.me.mpp = (124.0, -7.7, -38.1), 100
        p.nav = NS(height=lambda spot: -5.2, random=lambda around, reach: (118.0, -5.2, -38.0), there_and_back=lambda a, b: True, path=lambda a, b: [a, b])
        p._look_after(10, 0.3)
        self.assertEqual(p.sent[-1], (0x0E8, struct.pack("<I", 2)))     # gets up first
        p.me.status = 0
        for i in range(20):
            p._look_after(12 + i * 0.3, 0.3)
        self.assertEqual((round(p.me.pos[0]), p.me.pos[1]), (118, -5.2))
        self.assertEqual(len(p.sent), 1)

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
