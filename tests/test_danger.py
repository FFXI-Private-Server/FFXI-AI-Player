import unittest
from types import SimpleNamespace as NS

from aiplayer.boss import Boss
from aiplayer.danger import ENGAGED, Danger, told, too_dangerous
from aiplayer.state import Entity, Member

SIX = [(10, 100)] * 6
LINE = ("abcd", (100.0, 0.0, 0.0), "Safe_Place")


class P(Danger, Boss):
    def __init__(self, id, name):
        self.name, self.sent, self.said, self.acted = name, [], [], []
        self.me = NS(id=id, index=id, level=10, hpp=100, dead=False, status=0, pos=(0.0, 0.0, 0.0), entities={}, party={}, party_others=[])
        self.crew, self.foes, self.foe_on, self.checked, self.hands_off, self.target, self.path, self.resting = None, {}, {}, {}, {}, None, [], False
        self.nav_zone, self.leaving_at, self.casting_until = "here", 0, 0
        self.levels = {900: 10, 901: 10, 902: 25}
        self._can = lambda what, now: False
        self.world = NS(hunters=lambda z: {}, monsters=lambda z: {900: "Bee", 901: "Yagudo", 902: "Dragon"}, notorious=lambda z: {}, spawn_levels=lambda z: self.levels, exits={"here": [LINE]}, title=lambda s: s.replace("_", " "))
        self.nav = NS(path=lambda a, b: [a, b])
        self.c = {"ai_names": ["[AI]Bert", "[AI]Lana"]}
    def _hold(self, now, mob): return False
    def _monster(self, id): return self.world.monsters("here")[id]
    def _say_to_party(self, now, words, *a, **k): self.said.append(words)
    def _tell(self, now, who, words, *a): self.said.append(words)
    def _speaks_first(self, text): return self.me.id == 1
    def _engage(self, now, mob, why): self.target = mob
    def _go(self, spot): self.path = [spot]; return True
    def _walk(self, dt): self.me.pos = tuple(a + (b - a) * 0.5 for a, b in zip(self.me.pos, self.path[0]))
    def send(self, kind, body=b""): self.sent.append(kind)
    def action(self, n, who, *a): self.acted.append(n)


def party(person_status=0):
    a, b = P(1, "[AI]Bert"), P(2, "[AI]Lana")
    crew = NS(players=[a, b], activity=None)
    members = [Member(1, name=a.name, level=10), Member(2, name=b.name, level=10), Member(50, name="Kbtaru", level=5)]
    for p in (a, b):
        p.crew = crew
        p.me.party = {m.id: m for m in members}
        p.me.party_others = [m for m in members if m.id != p.me.id]
        p.me.entities = {i: Entity(i, i, player=True) for i in (1, 2, 50) if i != p.me.id} | {i: Entity(i, i, pos=(5.0, 0.0, 0.0)) for i in (900, 901, 902)}
        p.me.entities[50].status = person_status
    return a, b


class Odds(unittest.TestCase):
    def test_fight(self):
        for who, foes in ((SIX, [(10, 100, False)]), (SIX, [(10, 100, False)] * 4), (SIX, [(15, 100, False)]), ([(10, 100)], [(10.5, 100, False)]), ([(10, 40)], [(11, 20, False)])):
            self.assertFalse(too_dangerous(who, foes), foes)

    def test_a_party_fights_what_it_can_beat(self):
        cory = [(22, 100)] * 6
        self.assertFalse(too_dangerous(cory, [(27.5, 100, False)]))                 # a Berry Grub: they beat several, and ran from others
        self.assertFalse(too_dangerous([(22, 60)] * 6, [(27.5, 100, False)]))
        self.assertFalse(too_dangerous([(22, 70)] * 5, [(27.5, 60, False), (22, 100, False)]))
        self.assertFalse(too_dangerous([(22, 100)] * 6, [(29, 100, False)]))
        self.assertTrue(too_dangerous(cory, [(27.5, 100, False)] * 3))              # three at once
        self.assertTrue(too_dangerous([(22, 15)] * 6, [(27.5, 100, False)]))        # all nearly down
        self.assertTrue(too_dangerous(cory, [(35, 100, False)]))
        self.assertTrue(too_dangerous([(22, 100)], [(27.5, 100, False)]))           # alone

    def test_run(self):
        for who, foes in ((SIX, [(18, 100, False)]), (SIX, [(10, 100, False)] * 9), ([(10, 100)], [(10, 100, False)] * 2), ([(10, 100)], [(12, 100, False)]), ([(10, 25)] * 6, [(14, 100, False)] * 2),
                          ([(10, 35)], [(9, 80, False)])):       # alone and nearly down, against something a little weaker
            self.assertTrue(too_dangerous(who, foes), foes)


class Words(unittest.TestCase):
    def test_told(self):
        for text in ("run", "RUN!!", "run away", "guys run", "lets get out of here", "zone!", "dont fight it", "everyone run"):
            self.assertEqual(told(text), "run", text)
        for text in ("fight it", "kill it", "attack!", "don't run", "help me", "stand and fight"):
            self.assertEqual(told(text), "fight", text)
        for text in ("run to giddeus", "should we run?", "what a nice day", "running low on mp"):
            self.assertIsNone(told(text), text)


class Attacked(unittest.TestCase):
    def test_everyone_helps_whoever_is_attacked(self):
        for victim in (1, 2, 50):
            for p in party():
                p._attacked(100, 900, victim)
                self.assertFalse(p._in_danger(100, 0.4))
                self.assertEqual(p.target.id, 900)

    def test_not_for_strangers_or_players(self):
        a, _ = party()
        a._attacked(100, 900, 77)
        a._attacked(100, 50, 1)
        self.assertFalse(a._in_danger(100, 0.4))
        self.assertIsNone(a.target)

    def test_all_run_together_and_leave_the_zone(self):
        a, b = party()
        a._attacked(100, 902, 50)
        self.assertTrue(a._in_danger(100, 0.4))
        self.assertTrue(b.flight and b._in_danger(100, 0.4))
        self.assertIn("Safe Place", a.said[0])
        self.assertEqual(b.said, [])
        for i in range(10):
            a.foes[902] = 100 + i
            a._in_danger(100 + i, 0.4)
        self.assertIn(0x05E, a.sent)

    def test_a_person_who_fights_is_not_left_behind(self):
        a, _ = party(person_status=ENGAGED)
        a._attacked(100, 902, 50)
        self.assertFalse(a._in_danger(100, 0.4))
        self.assertEqual(a.target.id, 902)

    def test_a_person_has_the_last_word(self):
        a, b = party()
        a._walk = lambda dt: None
        a._attacked(100, 902, 50)
        a._in_danger(100, 0.4)
        self.assertFalse(a._hears_danger(101, 4, "Kbtaru", "fight it"))
        self.assertIsNone(a.flight)
        self.assertFalse(a._in_danger(101.5, 0.4))
        self.assertEqual(a.target.id, 902)
        self.assertTrue(a._hears_danger(102, 4, "Kbtaru", "run!"))
        self.assertTrue(a._in_danger(102.5, 0.4) and b.flight)
        self.assertIsNone(a.target)

    def test_the_boss_is_asked_before_running(self):
        a, b = party()
        for p in (a, b):
            p.me.party[50].leader, p.me.entities[50].pos = True, (3.0, 0.0, 0.0)
            p._attacked(100, 902, 1)
        for i in range(8):
            for p in (a, b):
                p.foes[902] = 100 + i * 2
                self.assertFalse(p._in_danger(100 + i * 2, 0.4))    # fights on
        self.assertEqual((len(a.said), b.said, a.flight), (1, [], None))
        self.assertIn("Kbtaru", a.said[0])
        self.assertFalse(a._boss_answers(116, "Hilda", "yes"))
        self.assertFalse(a._boss_answers(116, "Kbtaru", "nice grub"))
        self.assertTrue(a._boss_answers(116, "Kbtaru", "no"))
        self.assertGreater(b.stand_until, 116)
        self.assertEqual((len(a.said), a.flight), (2, None))        # it grumbles, and stays
        a.asked_boss = {}
        for p in (a, b):
            p.stand_until = p.next_look = 0
            p.foes[902] = 130
        a._in_danger(130, 0.4)
        self.assertFalse(a._hears_danger(131, 4, "Hilda", "run!"))
        self.assertTrue(a._boss_answers(131, "Kbtaru", "yeah"))
        self.assertTrue(a.flight and b.flight)

    def test_a_boss_who_is_down_is_not_asked(self):
        a, _ = party()
        a.me.party[50].leader, a.me.party[50].hpp = True, 0
        a._attacked(100, 902, 1)
        a._in_danger(100, 0.4)
        self.assertTrue(a.flight)

    def test_bind_without_the_exclamation_mark(self):
        a, b = party()
        a.me.job, b.me.job, a.pull = 3, 1, None
        for p in (a, b):
            self.assertTrue(p._hears_bind(1, "Kbtaru", "ai bind"))
            self.assertFalse(p._hears_bind(1, "Kbtaru", "don't bind the ai"))
            self.assertFalse(p._hears_bind(1, "Hilda", "ai bind"))
        self.assertEqual((a.bound, b.bound, len(a.said), len(b.said)), (50, None, 1, 0))
        a._hears_bind(2, "Kbtaru", "!ai unbind")
        self.assertIsNone(a.bound)

    def test_words_mean_nothing_special_in_peace(self):
        a, _ = party()
        self.assertFalse(a._hears_danger(100, 4, "Kbtaru", "run!"))
        self.assertIsNone(a.flight)

    def test_stops_when_nothing_follows(self):
        a, _ = party()
        a._attacked(100, 902, 1)
        a._in_danger(100, 0.4)
        a._go = lambda spot: setattr(a, "path", [spot]) or True
        a._walk = lambda dt: None
        self.assertTrue(a._in_danger(105, 0.4))
        self.assertFalse(a._in_danger(121, 0.4))
        self.assertIsNone(a.flight)
