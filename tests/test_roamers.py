import unittest
from types import SimpleNamespace as NS

from aiplayer.party import Crew
from aiplayer.player import Player
from aiplayer.shopping import Trip
from setup import PLAYERS, ROAMERS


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


class Offers(unittest.TestCase):
    """Someone calls for a party and a whole zone hears it."""

    def setUp(self):
        self.six = [player(f"[AI]Six{i}") for i in range(6)]
        Crew(self.six, self.six[0])
        self.loners = [player(f"[AI]Lone{i}", alone=True) for i in range(8)]
        for p in self.loners:
            Crew([p])
        self.team = self.six + self.loners
        for p in self.team:
            p.me.job, p.brain, p.answers = 1, self, None
        self.bids = []

    def bid(self, done, act, key, score, **k):
        self.bids.append((score, act))

    def winner(self, words):
        for p in self.team:
            p._offer_help(1000, "Someone", words)
        min(self.bids, key=lambda b: b[0])[1](1000)
        return [p for p in self.team if p.offer]

    def test_one_loner_offers(self):
        found = self.winner("anyone want to party?")
        self.assertEqual(len(found), 1)
        self.assertIn(found[0], self.loners)
        self.assertEqual(len(self.bids), 9)         # the party of six bids once
        self.winner("anyone want to party??")
        self.assertEqual(len(self.bids), 9)         # asking again right away changes nothing

    def test_the_job_they_ask_for(self):
        self.loners[3].me.job = 3
        self.assertEqual([p.name for p in self.winner("lfm need a whm")], ["[AI]Lone3"])


class Roster(unittest.TestCase):
    def test_a_hundred_with_their_own_names(self):
        everyone = PLAYERS + ROAMERS
        self.assertEqual((len(everyone), len({p[1] for p in everyone})), (100, 100))
        self.assertTrue(all(len(p[1]) <= 15 for p in everyone))

    def test_pairs_stand_together(self):
        groups = [(p[0], p[8:], p[7]) for p in ROAMERS]
        for pair in {p[7] for p in ROAMERS} - {None}:
            at = [i for i, g in enumerate(groups) if g[2] == pair]
            self.assertEqual((len(at), at[-1] - at[0]), (2, 1), pair)
            self.assertEqual(groups[at[0]], groups[at[1]])
