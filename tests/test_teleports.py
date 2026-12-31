"""Teleports from a town towards the party."""

import unittest
from types import SimpleNamespace as NS

from aiplayer import teleports
from aiplayer.net import Refused, check_allowed as check
from aiplayer.player import Player


class World:
    """A straight road: town - ronfaure - plateau - dunes - selbina."""
    road = ["southern_san_doria", "west_ronfaure", "la_theine_plateau", "valkurm_dunes", "selbina"]
    exits = dict.fromkeys(road)
    ids = {name: 100 + n for n, name in enumerate(road)}

    def way(self, here, there, spot, goal=None):
        return ((),) * abs(self.road.index(here) - self.road.index(there))

    def onward(self, here, there, spot):
        return len(self.way(here, there, spot))


class Traveller(Player):
    team = ()

    def _alone(self):
        return False


def traveller(level=13, others=(), jobs=None):
    p = Traveller.__new__(Traveller)
    p.me = NS(level=level, job=4, jobs=jobs or {}, zone=230, pos=(0, 0, 0), in_mog_house=False, party_others=list(others))
    p.c, p.world, p.nav_zone, p.path, p.leaving_at = {"ai_names": {"[AI]Bert": 1}}, World(), "southern_san_doria", [1], 0.0
    p.sent = []
    p.send = lambda kind, body=b"": p.sent.append((kind, body))
    return p


class Teleporting(unittest.TestCase):
    def test_goes_to_the_party(self):
        p = traveller(others=[NS(name="Natedog", zone=103), NS(name="[AI]Bert", zone=230)])
        self.assertTrue(p._teleport("valkurm_dunes"))
        self.assertEqual(p.sent, [(0x0B5, b"\0\0!ai go 103\0")])
        self.assertFalse(p._teleport("valkurm_dunes"))      # not again at once

    def test_selbina_and_near_places(self):
        p = traveller()
        self.assertFalse(p._teleport("west_ronfaure"))      # next door
        self.assertTrue(p._teleport("selbina"))
        self.assertIn(b"104", p.sent[0][1])

    def test_level_ten_without_the_sync(self):
        self.assertFalse(traveller(level=9)._teleport("valkurm_dunes"))
        self.assertTrue(traveller(level=9, jobs={4: 23})._teleport("valkurm_dunes"))

    def test_never_leaves_a_person_behind(self):
        self.assertFalse(traveller(others=[NS(name="Natedog", zone=230)])._teleport("valkurm_dunes"))
        self.assertFalse(traveller(others=[NS(name="Natedog", zone=0)])._teleport("valkurm_dunes"))

    def test_only_from_a_town(self):
        p = traveller()
        p.nav_zone = "la_theine_plateau"
        self.assertFalse(p._teleport("selbina"))

    def test_the_only_new_command(self):
        check(0x0B5, b"\0\0!ai go 103\0", 7)
        for text in (b"!ai bring", b"!ai go 103; x", b"!ai go", b"!ai go 1234", b"!goto Bob"):
            with self.assertRaises(Refused):
                check(0x0B5, b"\0\0" + text + b"\0", 7)


if __name__ == "__main__":
    unittest.main()
