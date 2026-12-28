import os
import unittest
from pathlib import Path

from aiplayer.nav import Nav, distance

MESH = Path(os.environ.get("SERVER_DIR", Path.home() / "ffxi/baserepo")) / "navmeshes/Konschtat_Highlands.nav"
ENTRANCE, PIT, HILL = (104, -26, -608), (125.7, -26.1, -358.5), (163.2, -25.1, -397.4)


@unittest.skipUnless(MESH.exists(), "needs the server's navmeshes")
class Ledges(unittest.TestCase):
    """AI players once climbed out of a pit that the person following them couldn't leave."""

    def setUp(self):
        self.nav = Nav(MESH)
        self.addCleanup(self.nav.close)

    def test_open_ground(self):
        self.assertTrue(self.nav.there_and_back(ENTRANCE, HILL))

    def test_does_not_choose_the_pit(self):
        self.assertFalse(self.nav.there_and_back(HILL, PIT))
        self.assertFalse(self.nav.there_and_back(ENTRANCE, PIT))

    def test_can_still_get_out(self):
        self.assertFalse(self.nav.walk(PIT, ENTRANCE))
        self.assertLess(distance(self.nav.path(PIT, ENTRANCE)[-1], ENTRANCE), 6)
