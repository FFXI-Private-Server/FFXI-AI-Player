import unittest

from aiplayer.grounds import MOST, TURN, Grounds


def camp(low, high, x=0, **ways):
    return dict(pos=[x, 0, 0], low=low, high=high, count=6, ways=ways)


ZONES = {
    "city": {"typical": 0, "next": ["field"], "camps": []},
    "field": {"typical": 5, "next": ["city", "tomb", "plateau"], "camps": [camp(1, 3, city=0, tomb=0), camp(4, 6, 90, city=0, tomb=0)]},
    "tomb": {"typical": 9, "next": ["field"], "camps": [camp(3, 5, field=4), camp(4, 6, 50, field=30)]},
    "plateau": {"typical": 12, "next": ["field", "dunes"], "camps": [camp(8, 12, field=12, dunes=12)]},
    "dunes": {"typical": 22, "next": ["plateau"], "camps": [camp(5, 7, plateau=7)]},
}
CITY = 1


class Places(unittest.TestCase):
    def setUp(self):
        self.g = Grounds(ZONES, {"city": 1, "field": 2, "tomb": 3, "plateau": 4, "dunes": 5})
        self.g.people_are({n: 1 for n in range(1, 6)})      # there is a limit only where people are

    def ask(self, name, level, now=0, **k):
        return self.g.spot(now, name, level, CITY, **k)

    def test_ten_in_a_zone(self):
        got = [self.ask(f"p{i}", 1) for i in range(14)]
        self.assertEqual([g and g["zone"] for g in got], ["field"] * MOST + [None] * 4)
        self.assertEqual(self.ask("p3", 1, 60), got[3])         # it stays where it is
        self.g.leave("p3")
        self.assertEqual(self.ask("p12", 1, 60)["zone"], "field")

    def test_a_person_comes_and_goes(self):
        self.g.people_are({})
        self.assertEqual({self.ask(f"p{i}", 1, i)["zone"] for i in range(25)}, {"field"})
        self.assertTrue(all(self.ask(f"p{i}", 1, 30) for i in range(25)))
        self.g.people_are({2: 1})
        self.assertEqual([bool(self.ask(f"p{i}", 1, 60)) for i in range(25)], [True] * MOST + [False] * 15)       # who came last moves on
        self.g.people_are({})
        self.assertTrue(all(self.ask(f"p{i}", 1, 90) for i in range(25)))

    def test_they_move_to_another_zone(self):
        self.g.people_are({})
        for i in range(15):
            self.g.held[f"p{i}"] = dict(zone="tomb", pos=[0, 0, 0], since=i, at=0, size=1, level=5)
        self.g.people_are({3: 2})
        after = [self.ask(f"p{i}", 5, 20)["zone"] for i in range(15)]
        self.assertEqual((after[:MOST], set(after[MOST:])), (["tomb"] * MOST, {"field"}))

    def test_other_places_from_level_five(self):
        self.assertEqual({self.ask(f"p{i}", 5)["zone"] for i in range(8)}, {"tomb"})
        self.assertEqual({tuple(h["pos"]) for h in self.g.held.values()}, {(0, 0, 0)})      # not past the level 30 monsters
        self.assertEqual(self.ask("low", 1)["zone"], "field")

    def test_beginners_stay_near_the_cities(self):
        self.assertEqual({(g or {}).get("zone") for g in (self.ask(f"p{i}", 4) for i in range(14))}, {"field", None})
        self.g.held.clear()
        self.assertEqual(self.ask("vote", 4, wanted="tomb")["zone"], "field")
        self.assertEqual(self.ask("told", 4, wanted="tomb", must=True)["zone"], "tomb")

    def test_safe_places_first(self):
        about = {"typical": 5, "next": ["city"], "camps": [camp(4, 6, 0, city=5), camp(4, 6, 90, city=3)]}
        g = Grounds({"city": {"typical": 0, "next": ["field"], "camps": []}, "field": about}, {"city": 1, "field": 2})
        self.assertEqual({g.spot(0, f"p{i}", 5, 1)["pos"][0] for i in range(5)}, {90})
        about["camps"][0]["ways"]["city"], about["camps"][1]["ways"]["city"] = 9, 6
        self.assertEqual(g.spot(0, "late", 5, 1)["pos"][0], 90)     # nothing is safe: the least dangerous one
        about["camps"][1]["ways"]["city"] = 9
        self.assertIsNone(g.spot(0, "later", 5, 1))

    def test_tells_which_door(self):
        about = {"typical": 5, "next": ["city"], "camps": [camp(4, 6, 0, city=3) | {"doors": {"city": "west"}}]}
        g = Grounds({"city": {"typical": 0, "next": ["field"], "camps": []}, "field": about}, {"city": 1, "field": 2})
        for now in (0, 30):
            got = g.spot(now, "p", 5, 1)
            self.assertEqual((got["via"], got["doors"]), ("city", {"city": "west"}))

    def test_not_back_to_where_it_died(self):
        first = self.ask("p", 5)
        self.g.fell(10, "p", 5)
        self.assertNotEqual(self.ask("p", 5, 20)["pos"] + [self.ask("p", 5, 20)["zone"]], first["pos"] + [first["zone"]])
        self.assertTrue(self.g.too_dangerous(20, "p", 6, first["zone"], first))
        self.assertFalse(self.g.too_dangerous(20, "p", 7, first["zone"], first))        # stronger now
        self.assertFalse(self.g.too_dangerous(20, "other", 5, first["zone"], first))

    def test_many_deaths_warn_the_others(self):
        place = {"pos": [0, 0, 0]}
        for i in range(3):
            self.assertFalse(self.g.too_dangerous(10, "other", 5, "tomb", place))
            self.g.held[f"p{i}"] = dict(zone="tomb", pos=[0, 0, 0], since=0, at=0, size=1, level=5)
            self.g.fell(i, f"p{i}", 5)
        self.assertTrue(self.g.too_dangerous(10, "other", 5, "tomb", place))
        self.assertFalse(self.g.too_dangerous(10, "strong", 9, "tomb", place))
        self.assertFalse(self.g.too_dangerous(4000, "other", 5, "tomb", place))

    def test_no_road_through_where_it_would_die(self):
        self.assertNotIn("dunes", self.g._roads("city", 6))     # the plateau is too much for level 6
        self.assertIn("dunes", self.g._roads("city", 8))

    def test_turns(self):
        for i in range(10):
            self.ask(f"p{i}", 1)
        for t in range(60, TURN + 60, 60):
            for i in range(10):
                self.ask(f"p{i}", 1, t)
        self.assertTrue(self.ask("p0", 1, TURN + 60))           # nobody waits, so it can stay
        self.assertIsNone(self.ask("new", 1, TURN + 61))
        self.assertIsNone(self.ask("p0", 1, TURN + 62))
        self.assertTrue(self.ask("new", 1, TURN + 63))

    def test_a_party_counts_for_all_its_members(self):
        self.ask("six", 5, size=6, wanted="field")
        self.assertIsNone(self.ask("more", 5, size=6, wanted="field"))
        self.assertTrue(self.ask("sent", 5, size=6, wanted="field", must=True))
        self.g.leave("sent")
        self.assertEqual(self.g.crowd("field"), 6)
        self.assertEqual(sum(bool(self.ask(f"p{i}", 1)) for i in range(9)), 4)

    def test_a_party_gets_room_between_those_who_play_alone(self):
        for i in range(10):
            self.assertTrue(self.ask(f"p{i}", 1, i))
        self.assertIsNone(self.ask("six", 1, 20, size=6))
        self.assertEqual([bool(self.ask(f"p{i}", 1, 30)) for i in range(10)], [True] * 4 + [False] * 6)
        self.assertIsNone(self.ask("new", 1, 31))
        self.assertEqual(self.ask("six", 1, 50, size=6)["zone"], "field")
        self.assertEqual((self.g.crowd("field"), self.g.promised), (10, {}))
        self.assertIsNone(self.ask("other six", 1, 51, size=6))           # it doesn't push out another party
        self.assertTrue(self.ask("six", 1, 60, size=6) and self.ask("p0", 1, 61))

    def test_beginners_first_in_the_first_fields(self):
        for i in range(10):
            self.g.held[f"p{i}"] = dict(zone="field", pos=[90, 0, 0], since=0, at=0, size=1, level=5)
        self.assertIsNone(self.ask("new", 1, 10))
        self.assertEqual(self.ask("p0", 5, 20)["zone"], "tomb")
        self.assertEqual(self.ask("new", 1, 30)["zone"], "field")

    def test_moves_on_when_it_has_outgrown_the_place(self):
        self.assertEqual(self.ask("a", 1)["pos"], [0, 0, 0])
        self.assertNotEqual(self.ask("a", 9, 60)["zone"], "field")

    def test_beginners_vote_for_places_near_their_city(self):
        from types import SimpleNamespace as NS
        from aiplayer.goals import Goals
        p = Goals()
        p.c = {"zones": ["field"], "atlas": NS(apart=lambda a, b: 1)}
        p.world, p.me, p.nav_zone = NS(ids={"field": 1, "tomb": 2}, calm=lambda slug, top: True), NS(zone=9), "city"
        p.crew = NS(tried={})
        p._hunting_zones = lambda: ["field", "tomb"]
        for level, zones in ((4, ["field"]), (5, ["field", "tomb"])):
            p._team_level = lambda: level
            self.assertEqual([z for _, z in p._zones_near()], zones)


class MakesRoom(unittest.TestCase):
    """Who made room for a person hunts alone at a place of its own, instead of standing where it was."""

    def player(self, benched):
        from types import SimpleNamespace as NS
        from aiplayer.hunting import Hunting

        class One(Hunting):
            pass
        p, asked = One(), []
        p.name, p.benched, p.helping, p.stopping, p.nav_zone, p.team, p.answers = "Kuku", benched, None, False, "tahrongi_canyon", [], None
        p.me = NS(dead=False, zone=117, level=17)
        p.crew = NS(guests={"Alice": {"joined": True, "out": "Kuku"}}, leader=p, players=[p], order=None, activity=None)
        p._doing = lambda: None
        p.brain = NS(tell=lambda *a, **k: None, request=lambda *a, **k: asked.append(k["name"]))
        return p, asked

    def test_asks_for_a_place_while_the_person_plays_with_its_group(self):
        p, asked = self.player(True)
        p._keep_spot(100.0)
        self.assertEqual(asked, ["Kuku alone"])
        p._got_spot(100.0, None)
        self.assertTrue(p.heard)

    def test_the_group_itself_asks_for_none(self):
        p, asked = self.player(False)
        p._keep_spot(100.0)
        self.assertEqual(asked, [])
