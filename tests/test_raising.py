import struct
import unittest

from aiplayer.player import Player
from aiplayer.raising import RAISE, WAIT_FOR_RAISER, WAIT_NEAR_PEOPLE
from aiplayer.state import Entity, State
from aiplayer.training import BLM, WAR, WHM
from tests.test_healer import healer
from tests.test_training import T, did, party


def fallen(level=30, mp=200):
    """A warrior who is down, their white mage, and a black mage. The fight is over."""
    tank, mage, third = party(WAR, WHM, BLM, level=level)
    for p in (tank, mage, third):
        p.me.status, p.target, p.foes, p.me.mp = 0, None, {}, mp
        p.me.spells = p.me.spells | {RAISE}
        if p is not tank:
            p.me.party[1].hpp = p.me.entities[1].hpp = 0
    tank.me.hpp, tank.me.dead = 0, True
    return tank, mage, third


class Raise(unittest.TestCase):
    def setUp(self):
        self.online = Player.online

    def tearDown(self):
        Player.online = self.online

    def test_the_white_mage_raises_who_is_down(self):
        _, mage, third = fallen()
        self.assertFalse(third._raise_fallen(T, 0.3))
        self.assertTrue(mage._raise_fallen(T, 0.3))
        self.assertEqual(did(mage), (0x03, 1, RAISE))
        self.assertTrue(mage._cast(T + 10))                 # stands still for the whole spell
        sent = len(mage.sent)
        self.assertFalse(mage._raise_fallen(T + 20, 0.3))   # once
        self.assertEqual(len(mage.sent), sent)

    def test_too_low_or_not_down(self):
        _, mage, _ = fallen(level=24)
        self.assertFalse(mage._raise_fallen(T, 0.3))
        _, mage, _ = fallen()
        mage.me.party[1].hpp = 40
        self.assertFalse(mage._raise_fallen(T, 0.3))

    def test_people_first(self):
        tank, mage, third = fallen()
        mage.me.party[3].hpp = mage.me.entities[3].hpp = 0
        mage.me.party[3].name = "Hilda"
        mage.me.entities[3].pos = (9.0, 0.0, 0.0)
        mage._raise_fallen(T, 0.3)
        self.assertEqual(did(mage)[1], 3)

    def test_rests_for_the_magic(self):
        _, mage, _ = fallen(mp=60)
        self.assertFalse(mage._raise_fallen(T, 0.3))
        self.assertTrue(mage.resting)
        self.assertEqual(len(mage.lines), 1)

    def test_two_healers_do_not_raise_the_same_one(self):
        _, mage, third = fallen()
        third.me.job = WHM
        self.assertTrue(mage._raise_fallen(T, 0.3))
        self.assertFalse(third._raise_fallen(T + 1, 0.3))

    def test_bound_it_does_not_walk_there(self):
        _, mage, _ = fallen()
        mage.me.entities[1].pos, mage.bound = (40.0, 0.0, 0.0), 50
        self.assertFalse(mage._raise_fallen(T, 0.3))

    def test_waits_for_a_raise_only_if_somebody_can(self):
        tank, mage, _ = fallen()
        self.assertEqual(tank._patience(), WAIT_FOR_RAISER)
        mage.me.spells = set()
        self.assertEqual(tank._patience(), 30)
        tank.me.entities[2].name = "Hilda"
        self.assertEqual(tank._patience(), WAIT_NEAR_PEOPLE)

    def test_accepts_a_raise(self):
        me = State(1, "[AI]P1")
        me.packet = lambda kind: me._x0f9(struct.pack("<4xIHH", 1, 1, kind))
        me.packet(0)
        self.assertFalse(me.happenings)
        me.packet(1)
        self.assertEqual(me.happenings[0][0], "raise")

        tank, *_ = fallen()
        tank.dead_since = T
        tank.on_raise(T + 28)
        monster = next(e for e in tank.me.entities.values() if not e.player)
        monster.status = 1
        tank._dead(T + 32)
        self.assertFalse(tank.sent)                         # not next to a monster that fights
        monster.status = 0
        tank._dead(T + 33)
        self.assertEqual(did(tank), (0x0D, 1, 0))
        tank._dead(T + 34)
        self.assertEqual(len(tank.sent), 1)
        thanks = []
        tank._react = lambda now, what, chance=1.0: thanks.append(what)
        tank._is_up(T + 36)
        tank._is_up(T + 37)
        self.assertEqual((len(thanks), tank.raise_offered), (1, None))

    def test_goes_home_without_one(self):
        tank, mage, _ = fallen()
        mage.me.spells, tank.dead_since = set(), T
        tank._dead(T + 20)
        self.assertFalse(tank.sent)
        tank._dead(T + 31)
        self.assertEqual(did(tank)[0], 0x0B)

    def test_a_beginners_healer_raises_its_patient(self):
        p, them = healer(health=0)
        p.me.spells, p.me.mp_max = {1, RAISE}, 400
        p._look_after(10, 0.3)
        self.assertEqual(did(p), (0x03, 50, RAISE))


if __name__ == "__main__":
    unittest.main()
