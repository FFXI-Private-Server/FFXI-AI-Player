"""Resting: a character that sits without meaning to gets up again."""

import unittest
from types import SimpleNamespace as NS

from aiplayer.player import HEALING, Player


class Sitter(Player):
    team, grouped = (), False


def sitting(hpp=100, mpp=100, resting=False):
    p = Sitter.__new__(Sitter)
    p.me = NS(status=HEALING, hpp=hpp, mpp=mpp, party_others=[], entities={})
    p.sent = []
    p.send = lambda kind, body=b"": p.sent.append((kind, body[0]))
    p.resting, p.path = resting, []
    p.rest_until = p.ready_until = p.busy_until = p.last_attack = p.last_hit = 0.0
    p.stood_up = 0
    return p


class Resting(unittest.TestCase):
    def test_stands_up_when_it_forgot_it_was_sitting(self):
        p = sitting()
        self.assertTrue(p._rest(100.0))
        self.assertEqual(p.sent, [(0x0E8, 2)])
        p._rest(101.0)
        self.assertEqual(len(p.sent), 1)        # not again at once
        p.me.status = 0
        self.assertFalse(p._rest(103.0))
        self.assertEqual(p.stood_up, 0)

    def test_carries_on_when_the_server_never_answers(self):
        p = sitting()
        answers = [p._rest(100.0 + 3 * n) for n in range(4)]
        self.assertEqual(answers, [True, True, True, False])
        self.assertEqual(len(p.sent), 3)
        self.assertFalse(p._rest(120.0))

    def test_a_real_rest_goes_on(self):
        p = sitting(hpp=50, resting=True)
        for n in range(6):
            self.assertTrue(p._rest(100.0 + 3 * n))
        self.assertEqual(p.sent, [])

    def test_tired_and_sitting_rests(self):
        p = sitting(mpp=2)
        self.assertTrue(p._rest(100.0))
        self.assertTrue(p.resting)
        self.assertEqual(p.sent, [])


if __name__ == "__main__":
    unittest.main()
