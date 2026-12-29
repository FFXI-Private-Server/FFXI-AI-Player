import unittest
from types import SimpleNamespace as NS

from aiplayer.guests import Seekers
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
    """Someone calls for a party and a whole zone hears it: one of them answers."""

    def everyone(self):
        six = [player(f"[AI]Six{i}") for i in range(6)]
        Crew(six, six[0])
        loners = [player(f"[AI]Lone{i}", alone=True) for i in range(8)]
        for p in loners:
            Crew([p])
        far = player("[AI]Far", alone=True)
        Crew([far])
        far.me.zone = 2
        team, seekers = six + loners + [far], Seekers(None)
        for p in team:
            p.everyone, p.me.job, p.c["seekers"] = team, 1, seekers
        return six, loners, team

    def test_one_loner_offers(self):
        six, loners, team = self.everyone()
        for p in team[:-1]:
            p._offer_help(100, "Someone", "anyone want to party?")
        self.assertEqual([p in loners for p in team if p.offer], [True])
        for p in team[:-1]:
            p._offer_help(150, "Someone", "anyone want to party?")
        self.assertEqual(len([p for p in team if p.offer]), 1)

    def test_the_job_they_ask_for(self):
        six, loners, team = self.everyone()
        loners[3].me.job = 3
        six[0]._offer_help(100, "Someone", "lfm need a whm")
        self.assertEqual([p.name for p in team if p.offer], ["[AI]Lone3"])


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
