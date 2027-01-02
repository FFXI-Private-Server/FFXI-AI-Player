import unittest
from types import SimpleNamespace as NS

from aiplayer.fireworks import FIREWORK, KNEELING, Fireworks


class P(Fireworks):
    def __init__(self, items):
        self.me, self.sent, self.next_sit, self.casting_until = NS(id=7, index=9, items=items, status=0), [], 0, 0

    def _stand_still(self):
        pass

    def send(self, kind, body):
        self.sent.append((kind, body))


class Celebrating(unittest.TestCase):
    def test_one_for_each_level(self):
        p = P({3: 640, 5: FIREWORK})
        self.assertFalse(p._celebrate(0))
        p._plan_firework(1)
        p._plan_firework(2)
        self.assertTrue(p._celebrate(10))
        self.assertTrue(p._celebrate(20))
        self.assertFalse(p._celebrate(30))
        self.assertEqual([k for k, _ in p.sent], [0x037, 0x037])
        self.assertEqual(p.sent[0][1][10], 5)       # the slot

    def test_gets_up_first(self):
        p = P({5: FIREWORK})
        p.me.status = KNEELING
        p._plan_firework(1)
        self.assertTrue(p._celebrate(2))
        self.assertEqual(p.sent[0][0], 0x0E8)
        p.me.status = 0
        self.assertTrue(p._celebrate(4))
        self.assertEqual(p.sent[1][0], 0x037)

    def test_without_any_or_much_later(self):
        p = P({})
        p._plan_firework(1)
        self.assertFalse(p._celebrate(2))
        p.me.items = {5: FIREWORK}
        self.assertFalse(p._celebrate(700))
        self.assertEqual(p.sent, [])


if __name__ == "__main__":
    unittest.main()
