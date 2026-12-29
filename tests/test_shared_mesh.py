import tomllib
import unittest
from pathlib import Path

from aiplayer import nav

CONFIG = Path(__file__).resolve().parent.parent / "config.toml"
MESH = Path(tomllib.loads(CONFIG.read_text())["server_dir"]) / "navmeshes/West_Ronfaure.nav" if CONFIG.exists() else None


@unittest.skipUnless(MESH and MESH.exists(), "needs the game server's navmeshes")
class SharedMesh(unittest.TestCase):
    def test_players_in_one_zone_share_it(self):
        a, b = nav.Nav(MESH), nav.Nav(MESH)
        self.assertEqual(a.handle, b.handle)
        spot = b.random((-129, 0, 277), 400)
        a.close()
        a.close()                       # twice does no harm
        self.assertIn((b.file, 0), nav.meshes)
        self.assertIsNotNone(spot)
        self.assertTrue(b.walk(spot, spot) is not None)
        b.path(spot, (9999, 0, 9999))   # loads the one with ledges too
        self.assertIn((b.file, 1), nav.meshes)
        b.close()
        self.assertEqual(nav.meshes, {})
