"""Nobody moves while casting: a step spoils the spell."""
import struct
import time
import unittest

from aiplayer.state import State
from tests.test_danger import party as attacked
from tests.test_healer import healer


class Casting(unittest.TestCase):
    def test_the_server_hears_twice_where_it_stands_first(self):
        p, them = healer(health=30)
        p.path = [(50.0, 0.0, 0.0)]
        p._look_after(10, 0.3)
        self.assertEqual([kind for kind, _ in p.sent], [0x015, 0x015, 0x01A])
        self.assertEqual(p.sent[0][1][:12], p.sent[1][1][:12])
        self.assertEqual(p.sent[0][1][:12], struct.pack("<3f", *p.me.pos))

    def test_no_step_until_it_is_done(self):
        p, _ = healer()
        p._looks_ahead = lambda: False
        p.casting_until, p.path = time.monotonic() + 3, [(50.0, 0.0, 0.0)]
        p._walk(0.3)
        self.assertEqual(p.me.pos, (0.0, 0.0, 0.0))
        p.casting_until = 0.0
        p._walk(0.3)
        self.assertGreater(p.me.pos[0], 0)

    def test_finishes_the_spell_before_it_runs(self):
        a, _ = attacked()
        a.me.zone = 100
        a.flight = {"zone": "here", "since": 10, "quiet": 10, "line": ("abcd", (100.0, 0.0, 0.0), "Safe_Place")}
        a._foes = lambda now: [a.me.entities[902]]
        a.casting_until = 13
        self.assertTrue(a._run(11, 0.3))
        self.assertEqual((a.me.pos, a.path), ((0.0, 0.0, 0.0), []))
        self.assertTrue(a._run(14, 0.3))
        self.assertGreater(a.me.pos[0], 0)

    def test_an_interrupted_spell_is_over(self):
        def packet(actor, command, word):
            return (actor << 40 | 1 << 72 | command << 82 | word << 86 | actor << 150).to_bytes(40, "little")
        s = State(7, "[AI]Bert")
        s._x028(packet(7, 8, 0x68776163))           # starts casting
        s._x028(packet(8, 8, 0x68777073))           # somebody else
        self.assertNotIn("interrupted", [kind for kind, _ in s.happenings])
        s._x028(packet(7, 8, 0x68777073))
        self.assertIn("interrupted", [kind for kind, _ in s.happenings])
        p, _ = healer()
        p.casting_until = 20
        p.on_interrupted(12)
        self.assertEqual(p.casting_until, 12.5)


if __name__ == "__main__":
    unittest.main()
