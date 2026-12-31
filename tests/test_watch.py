import unittest
from types import SimpleNamespace as NS

from aiplayer.nav import distance
from aiplayer.orders import order_word
from aiplayer.roles import CAMP_HERE, COME
from aiplayer.state import Entity
from aiplayer.watch import MAGIC, SIGHT, Watch, goes_for, reach, samples


class W(Watch):
    def __init__(self, level=20, health=100):
        self.me = NS(id=1, level=level, hpp=health, status=0, pos=(0.0, 0.0, 0.0), entities={}, party_others=[])
        self.name, self.nav_zone, self.foes, self.target, self.pull, self.flight, self.helping, self.team, self.bound = "[AI]Bert", "here", {}, None, None, None, None, None, None
        self.path, self.passed, self.warned_of, self.next_clear, self.said, self.resting = [], {}, {}, 0.0, [], False
        self.levels = {900: 30, 901: 30, 902: 12}
        self.world = NS(hunters=lambda z: {900: ("sight",), 901: ("magic",), 902: ("sight",)})
        self.nav = NS(walk=lambda a, b: [a, b], floor=lambda at, reach: 0.0)
    def _foe_level(self, e): return self.levels[e.id]
    def _monster(self, i): return {900: "Goblin", 901: "Elemental", 902: "Weak Goblin"}[i]
    def _speaks_first(self, text): return True
    def _say_to_party(self, now, words, *a, **k): self.said.append(words)
    def _way_back(self, at, far): return [(at[0] - far, 0.0, at[2])]
    def send(self, *a): pass
    def put(self, i, x, z=0.0): self.me.entities[i] = Entity(i, i, pos=(x, 0.0, z)); return self.me.entities[i]


class Rules(unittest.TestCase):
    def test_who_is_attacked(self):
        self.assertTrue(goes_for(20, 26, False))
        self.assertFalse(goes_for(20, 40, False))
        self.assertTrue(goes_for(20, 75, True))             # sitting down

    def test_how_far(self):
        self.assertEqual(reach(("sight",), 100), SIGHT)
        self.assertEqual(reach(("magic",), 100), 0)
        self.assertEqual(reach(("magic",), 100, casting=True), MAGIC)
        self.assertGreater(reach(("hearing", "lowhp"), 50), reach(("hearing", "lowhp"), 100))


class Walking(unittest.TestCase):
    def test_goes_around_a_strong_one(self):
        w = W()
        goblin = w.put(900, 25)
        w.path = [(60.0, 0.0, 0.0)]
        self.assertFalse(w._looks_ahead())
        self.assertGreater(len(w.path), 1)
        self.assertEqual(w.path[-1], (60.0, 0.0, 0.0))
        for _, _, at in samples([w.me.pos, *w.path], 1000):
            self.assertGreaterEqual(distance(at, goblin.pos), SIGHT)

    def test_a_weak_one_is_no_reason(self):
        w = W()
        w.put(902, 25)
        w.path = [(60.0, 0.0, 0.0)]
        self.assertFalse(w._looks_ahead())
        self.assertEqual(w.path, [(60.0, 0.0, 0.0)])

    def test_an_elemental_doesnt_mind_walkers(self):
        w = W()
        w.put(901, 25)
        w.path = [(60.0, 0.0, 0.0)]
        self.assertFalse(w._looks_ahead())
        self.assertEqual(len(w.path), 1)

    def test_waits_if_it_stands_where_it_goes_but_not_forever(self):
        w = W()
        w.put(900, 25)
        w.path = [(25.0, 0.0, 0.0)]
        self.assertTrue(w._looks_ahead())
        w.held_since -= 100
        w.next_watch = 0.0
        self.assertFalse(w._looks_ahead())
        w.next_watch = 0.0
        self.assertFalse(w._looks_ahead())


class Standing(unittest.TestCase):
    def test_no_magic_near_an_elemental(self):
        w = W()
        w.put(901, 15)
        self.assertTrue(w._hush())
        w.foes, w.me.hpp = {902: 0}, 30                     # a life is worth it
        self.assertFalse(w._hush())
        w = W()
        w.put(901, 30)
        self.assertFalse(w._hush())

    def test_moves_away_alone_and_warns_a_person(self):
        w = W()
        w.put(900, 15)
        self.assertTrue(w._keep_clear(100))
        self.assertTrue(w.path)
        w = W()
        w.put(901, 15)
        w.helping = {"name": "Cory"}
        self.assertFalse(w._keep_clear(100))
        self.assertIn("casts magic", w.said[0])
        self.assertFalse(w._keep_clear(110))
        self.assertEqual(len(w.said), 1)

    def test_leaves_prey_alone_next_to_a_strong_one(self):
        w = W()
        prey = w.put(902, 30)
        self.assertIsNone(w._guarded(prey))
        w.put(900, 38)
        self.assertEqual(w._guarded(prey).id, 900)


class Words(unittest.TestCase):
    AI = ["[AI]Rodvik", "[AI]Uggar"]

    def test_orders(self):
        for what, lines in {"stay": ("stay", "wait", "hold", "hold on", "stay here", "ok wait here", "hold position", "dont move", "stop moving", "wait a sec", "Stop!", "everyone stay"),
                            "follow": ("follow", "follow me", "come", "come here", "come back", "come to cory", "ok come on", "on me", "lets go", "come with me", "Gather together.", "Please follow.", "Pull back."),
                            "run": ("run", "run away", "RUN!!", "flee", "guys run", "lets get out of here", "Run away!"),
                            "zone": ("zone", "zone it", "zone out", "run to the zone", "zone now", "Jumping to new area.", "go zone")}.items():
            for text in lines:
                self.assertEqual(order_word(text, self.AI), (what, []), text)

    def test_one_of_them(self):
        self.assertEqual(order_word("rodvik stay here", self.AI), ("stay", ["[AI]Rodvik"]))
        self.assertEqual(order_word("Uggar, follow me", self.AI), ("follow", ["[AI]Uggar"]))

    def test_more_than_an_order(self):
        for text in ("what zone is this?", "stay away from the goblins", "hold pulls", "which zone is next", "come heal me", "run to jeuno and buy a sword", "follow the road to jugner forest", "wait for the tank", "nice zone here", "zone is dangerous", "i will be back"):
            self.assertIsNone(order_word(text, self.AI), text)

    def test_camp(self):
        for text in ("camp here", "camp", "Camp", "ok camp here", "lets camp here", "set up camp here", "this is our camp", "this is where we are staying", "stay around here", "do not leave from this area", "stay in this area", "camp at this spot", "new camp here", "can we camp here?"):
            self.assertTrue(CAMP_HERE.search(text), text)
        for text in ("lets camp leaping lizzy", "good camp for level 20", "camp the nm in la theine", "where do we camp next", "stay here", "i camped yesterday"):
            self.assertFalse(CAMP_HERE.search(text), text)
        self.assertTrue(COME.search("come back") and COME.search("come to cory"))
        self.assertFalse(COME.search("i will come later"))


if __name__ == "__main__":
    unittest.main()
