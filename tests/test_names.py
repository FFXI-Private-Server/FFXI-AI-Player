import collections
import unittest

from aiplayer.player import Player


class Names(unittest.TestCase):
    def test_no_two_parts_of_a_player_share_a_name(self):
        """The first part would quietly win, and the other one's work never be done."""
        where = collections.defaultdict(list)
        for part in Player.__mro__[:-1]:
            for name, thing in vars(part).items():
                if callable(thing) and not name.startswith("__"):
                    where[name].append(part.__name__)
        self.assertEqual({n: w for n, w in where.items() if len(w) > 1}, {})


if __name__ == "__main__":
    unittest.main()
