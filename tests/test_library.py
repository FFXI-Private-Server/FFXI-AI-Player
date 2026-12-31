import unittest

from aiplayer.library import Library, about_item, about_monster, subject

NAMES = {n: ("item", i) for i, n in enumerate(("beetle harness", "beetle harness +1", "bronze sword", "scroll of protect", "sleep", "hare meat", "food", "silk thread"))} | {"berry grub": ("monster", "berry-grub")}
GRUB = {"name": "Berry Grub", "family": "Crawler", "notorious": False, "min_level": 27, "max_level": 28, "magic_lands_best": ["ice"],
        "spawns": [{"zone": {"name": "Rolanberry Fields"}, "aggressive": False, "links": True, "drops": [{"item": {"name": "Silk Thread"}, "chance_percent": 10}]}]}
HARNESS = {"id": 0, "name": "Beetle Harness", "category": {"name": "Body"}, "level": 21, "jobs": ["WAR", "MNK"], "stats": ["DEF 17"], "auctionable": True, "npc_buys_for": 471, "dropped_by": [], "recipes": [],
           "sold_by": [{"npc": {"name": "Shih Tayuun"}, "zone": {"name": "Windurst Woods"}, "price": 8831, "note": "Guild shop. Only stocks what players sell to it"},
                       {"npc": {"name": "Tahn Posbei"}, "zone": {"name": "Kazham"}, "price": 11775, "note": None}]}


class Subject(unittest.TestCase):
    def test_finds_what_a_question_is_about(self):
        for text, name in (("how much is a beetle harness on ah?", "beetle harness"), ("where do i get silk threads", "silk thread"), ("what drops from berry grubs?", "berry grub"),
                           ("price of beetle harnes?", "beetle harness"), ("where can i buy Scroll of Protect", "scroll of protect"), ("is a Beetle Harness +1 good", "beetle harness +1")):
            self.assertEqual(subject(text, NAMES), name, text)

    def test_not_in_small_talk(self):
        for text in ("hello there", "how are you?", "where are we going?", "got food?", "berry grub incoming", "what do you do for fun?"):
            self.assertIsNone(subject(text, NAMES), text)


class Facts(unittest.TestCase):
    def test_item(self):
        line = about_item(HARNESS, {"bot_sells_for": 3000, "bot_pays": 2700})
        for part in ("level 21 body", "WAR, MNK", "costs 3000 gil on the auction house", "up to 2700 gil", "Tahn Posbei in Kazham for 11775 gil", "471"):
            self.assertIn(part, line)
        self.assertNotIn("Shih", line)          # a guild shop may have none

    def test_monster(self):
        line = about_monster(GRUB)
        for part in ("level 27-28 crawler", "Rolanberry Fields", "doesn't attack first", "Silk Thread (10%)", "weak to ice"):
            self.assertIn(part, line)

    def test_looks_up_once_and_survives_a_missing_site(self):
        library, asked = Library("http://127.0.0.1:1"), []
        library.names, library.last = NAMES, -99
        library._get = lambda path, whole=False: asked.append(path) or (GRUB if "monsters" in path else {"bot_sells_for": 5} if "auction" in path else HARNESS)
        self.assertIn("Berry Grub", library.answer("what level is a berry grub?"))
        library.answer("where are berry grubs?")
        self.assertEqual(asked, ["monsters/berry-grub"])
        self.assertIn("5 gil", library.answer("beetle harness price"))
        self.assertIsNone(library.answer("how are you?"))
        del library._get
        self.assertIsNone(library.answer("bronze sword price"))


if __name__ == "__main__":
    unittest.main()
