import unittest
from types import SimpleNamespace as NS

from aiplayer.party import Crew
from aiplayer.player import Player
from aiplayer.shopping import Trip


def player(name, alone=False):
    p = Player.__new__(Player)
    p.name, p.c, p.helping = name, {"alone": alone, "goal_level": 25, "ai_names": [name]}, None
    p.me = NS(id=1, party={}, party_others=[], zone=1)
    p.net = NS(closed=False, entered=True)
    return p


class Roamers(unittest.TestCase):
    def test_a_loner_decides_alone(self):
        p = player("[AI]Roland", alone=True)
        Crew([p])
        self.assertEqual(p.team, [p])
        self.assertIs(p.leader, p)
        self.assertFalse(p.grouped)
        self.assertEqual(p._team(), [p])
        p.crew.trip = Trip(p.name, "sell things", 100)
        p._open_vote(100, p.crew.trip, [])
        self.assertEqual((p.crew.trip.voters, p.crew.trip.votes), (1, {p.name: True}))

    def test_a_loner_who_helps_someone_is_theirs(self):
        p = player("[AI]Roland", alone=True)
        Crew([p])
        p.helping = {"name": "Kbtaru", "joined": True}
        self.assertEqual(p.team, [])

    def test_nobody_to_talk_to(self):
        p = player("[AI]Roland", alone=True)
        self.assertIsNone(p._say_to_party(0, "hello"))       # doesn't even ask the model

    def test_a_pair(self):
        a, b = player("[AI]Hilda"), player("[AI]Otto")
        Crew([a, b], a)
        self.assertTrue(a.grouped and b.grouped)
        self.assertIs(b.leader, a)
