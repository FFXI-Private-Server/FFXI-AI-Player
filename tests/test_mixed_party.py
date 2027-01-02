"""What went wrong in parties of people and AI players on January 1 and 2, 2027, with their own words."""
import time
import unittest
from types import SimpleNamespace as NS

from aiplayer.company import MOVE_ON
from aiplayer.intent import about_rest
from aiplayer.names import MACRO, spelled_out, without_square
from aiplayer.player import LEAVE, NOT_HERE, PARTY, TOO_LOW, Player
from aiplayer.raising import RAISE
from aiplayer.roles import CAMP_HERE, NO, SPARE, order_of, wanted_in
from aiplayer.training import BLM, WAR, WHM
from tests.test_raising import fallen
from tests.test_roles import AI
from tests.test_roles import party as camp_party
from tests.test_training import T, did

ASKS = ("raise plz", "raise pklz", "i need a raise", "bert where is my raise?", "raise me", "cast raise on me", "lets see who can cast raise the fastest on me",
        "get your ass over here and raise me", "anyone have the spell raise?", "in fact dont do anything until i get a raise", "P2, can you plz cast raise on me?")


def with_skylett(level=30, mp=200, spells=(RAISE,)):
    """The third one is a person, and is down."""
    players = fallen(level, mp)
    for p in players:
        p.me.party[1].hpp, p.me.party[3].hpp, p.me.party[3].name = 100, 0, "Skylett"
        p.me.spells = set(spells)
        if 1 in p.me.entities:
            p.me.entities[1].hpp = 100
        if 3 in p.me.entities:
            p.me.entities[3].hpp, p.me.entities[3].name = 0, "Skylett"
        p.told = []
        p._tell = lambda now, who, words, *a, p=p: p.told.append(words)
        p._speaks_first = lambda text, p=p: p.me.id == 1
        p.talking_to = {}
        p.everyone = players[:2]
    players[0].me.hpp, players[0].me.dead = 100, False
    return players[:2]


class AskedForARaise(unittest.TestCase):
    def setUp(self):
        self.online = Player.online

    def tearDown(self):
        Player.online = self.online

    def test_somebody_who_can_says_so_and_does_it(self):
        for text in ASKS:
            tank, mage = with_skylett()
            mage.raised = {3: T + 999}
            for p in (tank, mage):
                self.assertTrue(p._hears_raise(T, PARTY, "Skylett", text), text)
            self.assertEqual((len(tank.told), len(mage.told)), (0, 1), text)
            self.assertTrue(mage._raise_fallen(T, 0.3))
            self.assertEqual(did(mage), (0x03, 3, RAISE))

    def test_the_truth_if_nobody_can(self):
        tank, mage = with_skylett(level=22)
        for p in (tank, mage):
            self.assertTrue(p._hears_raise(T, PARTY, "Skylett", "raise plz"))
        self.assertEqual(len(mage.told), 0)
        self.assertIn("is level 22, and Raise is a level 25 spell", tank.told[0])
        tank, mage = with_skylett(spells=())
        tank._hears_raise(T, PARTY, "Skylett", "raise plz")
        self.assertIn("doesn't have the Raise spell", tank.told[0])

    def test_the_strongest_one_for_its_level(self):
        for level, best in ((30, 12), (56, 13), (69, 13), (70, 140)):
            _, mage = with_skylett(level=level, spells=(12, 13, 140))
            mage._raise_fallen(T, 0.3)
            self.assertEqual(did(mage), (0x03, 3, best), level)

    def test_first_the_magic(self):
        _, mage = with_skylett(mp=60)
        mage._hears_raise(T, PARTY, "Skylett", "raise plz")
        self.assertIn("150 mp", mage.told[0])

    def test_something_else(self):
        _, mage = with_skylett()
        for text in ("thanks for the raise", "raise your level first", "nice raise", "hello"):
            self.assertFalse(mage._hears_raise(T, PARTY, "Skylett", text), text)
        self.assertFalse(mage._hears_raise(T, PARTY, "Stranger", "raise me"))

    def test_not_yet(self):
        _, mage = with_skylett()
        mage._hears_raise(T, PARTY, "Skylett", "dont raise me yet")
        self.assertFalse(mage._raise_fallen(T + 5, 0.3))

    def test_walks_to_someone_out_of_sight(self):
        _, mage = with_skylett()
        del mage.me.entities[3]
        mage.me.party[3].pos = (120.0, 0.0, 0.0)
        went = []
        mage._go = lambda at: went.append(at) or True
        mage._walk = lambda *a, **k: None
        self.assertTrue(mage._raise_fallen(T, 0.3))
        self.assertEqual(went, [(120.0, 0.0, 0.0)])


class Words(unittest.TestCase):
    def test_no_is_not_leave(self):
        for text in ("no", "NO", "no bogy", "nope"):
            self.assertFalse(LEAVE.search(text), text)
        for text in ("you can leave my party now", "go home", "bye", "get lost"):
            self.assertTrue(LEAVE.search(text), text)
        self.assertTrue(NO.match("NO") and NO.match("nope") and NO.match("no no stop"))
        self.assertFalse(NO.match("no problem"))

    def test_not_here_is_not_wait_here(self):
        self.assertTrue(NOT_HERE.search("koko and ron not here"))
        self.assertTrue(NOT_HERE.search("waiting for ron"))
        self.assertFalse(NOT_HERE.search("wait here"))

    def test_too_low_is_no_order(self):
        self.assertTrue(TOO_LOW.search("im too low"))
        self.assertFalse(TOO_LOW.search("go back to leveling"))

    def test_rest_later(self):
        self.assertIsNone(about_rest("get fukk mp and hp rest when we get to camp"))
        self.assertEqual(about_rest("rest here"), "rest")

    def test_den_is_a_name_in_his_party(self):
        self.assertEqual(spelled_out("den is puller", ["[AI]Den", "[AI]Bert"]), "[AI]Den is puller")
        self.assertEqual(spelled_out("[AI]Den is puller", ["[AI]Den"]), "[AI]Den is puller")
        self.assertEqual(spelled_out("the lions den", ["[AI]Bert"]), "the lions den")

    def test_where_the_speaker_stands(self):
        for text in ("Camp (E-7)", "Camp is (E-7)", "move camp to (E-7)", "camp is at (E-7)"):
            self.assertTrue(CAMP_HERE.search(without_square(text)), text)
        self.assertEqual(without_square("(C-6)"), "(C-6)")
        self.assertEqual(without_square("pull one"), "pull one")

    def test_a_macro_the_client_could_not_fill_in(self):
        self.assertTrue(MACRO.fullmatch('<rc=Provoke">'))
        self.assertFalse(MACRO.fullmatch("<pos>"))

    def test_an_announcement_is_not_an_order(self):
        for text in ("Pulling Hill Lizard!", "Pulling Bogy!", "pulling", "got one coming"):
            self.assertEqual(order_of(text, AI), "brings", text)
        self.assertIsNone(order_of("why would you pull with a dead party member?", AI))
        self.assertEqual(order_of("can you pull a crab?", AI), ("pull", "crab"))

    def test_what_to_leave_alone(self):
        for text, kinds in {"Avoid the goblins": ["goblins"], "stat away from gobs": ["gobs"], "do not pull a bogy": ["bogy"], "no gobs": ["gobs"]}.items():
            self.assertEqual(wanted_in(text, SPARE), kinds, text)


class Pulls(unittest.TestCase):
    def setUp(self):
        self.players, self.mob = camp_party()
        self.now = time.monotonic()
        for p in self.players:
            p._new_task = lambda *a: None
            p.camp = None

    def hear(self, text):
        for p in self.players:
            self.assertTrue(p._hears_roles(self.now, 4, "Kbtaru", text), text)

    def puller(self):
        return next(p for p in self.players if p._puller() is p)

    def test_nobody_pulls_while_a_person_is_down(self):
        p = self.puller()
        for q in self.players:
            q.me.party[50].hpp = q.me.entities[50].hpp = 0
        self.hear("pull a bee")
        self.assertIn("knocked out", self.players[0].said[-1])
        self.assertFalse(p._pull_for_person(self.now + 20))
        self.assertIsNone(p.pull)

    def test_no_takes_the_order_back(self):
        self.hear("pull a bee")
        self.hear("NO")
        self.assertTrue(all(p.no_pull and not p.asked_to_pull for p in self.players))

    def test_they_bring_one_themselves(self):
        said = len(self.players[0].said)
        self.hear("Pulling Bee!")
        self.assertEqual(len(self.players[0].said), said)
        self.assertTrue(all(p.next_pull > self.now and p.wanted is None for p in self.players))

    def test_leaves_them_alone_until_asked_for(self):
        self.hear("avoid the bees")
        p = self.puller()
        self.assertEqual(p._not_spared({900: "Bee"}), {})
        self.assertFalse(p.no_pull)
        self.hear("pull a bee")
        self.assertEqual(p._not_spared({900: "Bee"}), {900: "Bee"})


class ChasedOut(unittest.TestCase):
    def setUp(self):
        self.online = Player.online

    def tearDown(self):
        Player.online = self.online

    def test_the_second_time_they_heal_and_go_back_together(self):
        tank, mage = with_skylett()
        for p in (tank, mage):
            p.outbox, p.driven = [], []
        tank._driven_out(T)
        self.assertEqual((tank.outbox, mage.breath_until), ([], 0.0))
        tank._driven_out(T + 100)
        mage.driven = [T]
        mage._driven_out(T + 103)
        self.assertEqual(tank.breath_until, mage.breath_until)
        self.assertGreater(mage.rest_until, T + 103)
        self.assertEqual(len(tank.outbox) + len(mage.outbox), 1)
        self.assertIn("!ai bring", tank.outbox[0][3])

    def test_someone_still_loading_the_zone_is_not_down(self):
        tank, _ = with_skylett()
        self.assertEqual(len(tank._people_down()), 1)
        del tank.me.entities[3]
        self.assertEqual(tank._people_down(), [])


class Follow(unittest.TestCase):
    def setUp(self):
        self.online = Player.online

    def tearDown(self):
        Player.online = self.online

    def test_gets_up_and_goes_after_who_was_named(self):
        _, mage = with_skylett()
        mage.me.party[3].hpp = 100
        mage.helping = {"name": "Kwickfox", "joined": True}
        mage.rest_until = time.monotonic() + 240
        mage._break_camp = lambda why: None
        mage._do_as_told(T, "follow", None, "Skylett")
        self.assertEqual((mage.following, mage.rest_until), (3, 0.0))
        self.assertTrue(0 < mage.moving_on - time.monotonic() <= MOVE_ON)


if __name__ == "__main__":
    unittest.main()
