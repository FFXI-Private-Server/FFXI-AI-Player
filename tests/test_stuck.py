"""Five minutes without a way: back to an entrance of the zone."""

import struct
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from aiplayer.net import Refused, check_allowed as check
from aiplayer.player import Player


def lost(**me):
    p = Player.__new__(Player)
    p.me = NS(**(dict(pos=(0, 0, 0), dead=False, event=None, in_mog_house=False) | me))
    p.nav_zone, p.path, p.stuck, p.sent = "giddeus", [], {}, []
    p.world = NS(entrance=lambda slug, spot, there, goal=None, but=(): next((e for e in ((1.0, 2.0, 3.0), (-4.0, 5.5, 6.0)) if e not in but), None))
    p.send = lambda kind, body=b"": p.sent.append(body[2:])
    return p


def tries(p, seconds, pause=10, start=1000.0):
    for t in range(0, seconds + 1, pause):
        with patch("aiplayer.player.time.monotonic", return_value=start + t):
            p._stuck("way", "windurst_woods")


class Stuck(unittest.TestCase):
    def test_after_five_minutes(self):
        p = lost()
        tries(p, 290)
        self.assertEqual(p.sent, [])
        tries(p, 20, start=1300.0)
        self.assertEqual(p.sent, [b"!ai back 1.0 2.0 3.0\0"])
        check(0x0B5, b"\0\0" + p.sent[0], 1)

    def test_then_another_entrance(self):
        p = lost()
        tries(p, 610)
        self.assertEqual(p.sent, [b"!ai back 1.0 2.0 3.0\0", b"!ai back -4.0 5.5 6.0\0"])

    def test_not_now_and_then(self):
        p = lost()
        tries(p, 3000, pause=120)
        self.assertEqual(p.sent, [])

    def test_nothing_like_it(self):
        for words in (b"!ai back 1 2 3\0", b"!ai back 1.0 2.0 3.0 x\0", b"!hardcore\0"):
            with self.assertRaises(Refused):
                check(0x0B5, b"\0\0" + words, 1)


class Bids(unittest.TestCase):
    def test_only_the_list(self):
        bid = lambda price, item, single=1: struct.pack("<Bbbb", 0x0E, 0, 0, 0) + struct.pack("<IHHI", price, item, 0, single) + bytes(40)
        check(0x04E, bid(3000, 12000), 1, bids={12000: 3000})
        for bad in (bid(3001, 12000), bid(3000, 12001), bid(3000, 12000, 0)):
            with self.assertRaises(Refused):
                check(0x04E, bad, 1, bids={12000: 3000})


if __name__ == "__main__":
    unittest.main()
