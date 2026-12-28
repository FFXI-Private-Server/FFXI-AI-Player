import math
import os
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from aiplayer import drops
from aiplayer.nav import DROPS, Nav, apart, distance

MESHES = Path(os.environ.get("SERVER_DIR", Path.home() / "ffxi/baserepo")) / "navmeshes"
MESH = next((p for p in MESHES.glob("*") if p.stem.lower() == "giddeus"), None)
UP, BELOW = (-138.1, -1.4, 36.4), (-62.4, 16.9, 98.0)     # the room with the hole, and under it


class Apart(unittest.TestCase):
    def test_another_floor_is_not_near(self):
        self.assertEqual(apart((0, 0, 0), (1, 18, 0)), 18)
        self.assertEqual(apart((0, 0, 0), (3, 2, 4)), 5)


@unittest.skipUnless(MESH, "needs the server's navmeshes")
class Hole(unittest.TestCase):
    def setUp(self):
        self.nav, self.save = Nav(MESH), drops.FILE
        drops.FILE = Path(os.environ.get("TMPDIR", "/tmp")) / f"drops-test-{os.getpid()}.json"
        DROPS.clear()

    def tearDown(self):
        drops.FILE.unlink(missing_ok=True)
        drops.FILE = self.save
        DROPS.clear()
        self.nav.close()

    def test_the_edge_above(self):
        start = time.time()
        top, bottom = self.nav.edge_above(UP, BELOW)
        self.assertLess(time.time() - start, 0.3)
        self.assertLess(distance(top, BELOW), 6)
        self.assertGreater(bottom[1] - top[1], 15)
        self.assertEqual(self.nav.walk(UP, BELOW), [])
        self.assertIsNone(self.nav.edge_above(BELOW, UP))       # nobody falls up

    def test_a_player_goes_down_after_someone(self):
        class P(drops.Dropping):
            pass
        p = P()
        p.nav, p.nav_zone, p.hands_off, p.me = self.nav, "giddeus", {5: 1}, NS(pos=UP)
        route = p._way_after(BELOW)
        self.assertLess(apart(route[-1], BELOW), 3)
        self.assertEqual(p.hands_off, {})
        falls = [(a, b) for a, b in zip(route, route[1:]) if b[1] - a[1] > 4]
        self.assertEqual(len(falls), 1)
        self.assertLess(distance(*falls[0]), 4)
        self.assertLess(sum(map(math.dist, route, route[1:])), 200)

    def test_seeing_it(self):
        watch, seen = drops.Watcher(), []
        for t, at in enumerate([(-66, -1.2, 99), (-63, -1.2, 99), (-61, 4, 99), (-61, 11, 99), (-61, 16.8, 99), (-61, 16.8, 104)]):
            seen += watch.see(100 + t, "giddeus", self.nav, [(50, at)])
        self.assertEqual(len(seen), 1)
        self.assertTrue(drops.add("giddeus", *seen[0]))
        self.assertFalse(drops.add("giddeus", *seen[0]))
        self.assertTrue(self.nav.down(UP, BELOW))
        DROPS.clear()
        drops.load()
        self.assertTrue(self.nav.down(UP, BELOW))

    def test_a_warp_is_not_a_fall(self):
        watch = drops.Watcher()
        watch.see(100, "giddeus", self.nav, [(50, UP)])
        self.assertEqual(watch.see(101, "giddeus", self.nav, [(50, BELOW)]), [])


if __name__ == "__main__":
    unittest.main()
