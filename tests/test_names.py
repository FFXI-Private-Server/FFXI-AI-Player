import unittest

from aiplayer.brain import clean
from aiplayer.intent import about_others, gil_order
from aiplayer.names import mentions

AI = ["[AI]Bert", "[AI]Popo", "[AI]Den", "[AI]Da"]


class Names(unittest.TestCase):
    def test_ways_to_write_one(self):
        for text in ("hi bert", "Bert?", "[AI]Bert come here", "aibert hello", "ai bert", "[ai] bert", "bert's turn", "AI-Bert"):
            self.assertTrue(mentions(text, "[AI]Bert"), text)

    def test_not_that_one(self):
        for text in ("alberta", "bertha", "is any ai here?", "robert"):
            self.assertFalse(mentions(text, "[AI]Bert"), text)

    def test_everyday_words_need_the_prefix(self):
        self.assertFalse(mentions("go to the den", "[AI]Den") or mentions("whats da plan", "[AI]Da"))
        self.assertTrue(mentions("aiden come", "[AI]Den") and mentions("[AI]Da hi", "[AI]Da"))

    def test_people(self):
        self.assertTrue(mentions("where is kbtaru", "Kbtaru"))
        self.assertFalse(mentions("where is kbtaru", "Taru"))

    def test_gil_and_privacy(self):
        self.assertEqual(gil_order("give 50 gil to popo", AI), ("[AI]Popo", 50))
        self.assertEqual(gil_order("bert give [AI]Popo all your gil", AI), ("[AI]Popo", None))
        self.assertIsNone(gil_order("give me your gil", AI))
        self.assertTrue(about_others("how much gil does popo have", "[AI]Bert", AI))
        self.assertFalse(about_others("bert how much gil do you have", "[AI]Bert", AI))

    def test_its_own_name_is_cut_off_what_it_says(self):
        for line in ("[AI]Bert: hello there", "[[AI]Bert]: hello there", "[AI]Bert says: hello there", "Bert says: hello there", "{AIbert says: hello there",
                     "[AI]Bert: [AI]Bert says: hello there", "{party member says: hello there", '"[AI]Bert says: hello there"', "[[AI]Bert] hello there"):
            self.assertEqual(clean(line, "[AI]Bert"), "hello there")

    def test_its_instructions_are_not_said(self):
        self.assertEqual(clean("[AI]Kuku says, '[AI]Sha pulls now. Keep these exactly: [AI]Sha, pull.'", "[AI]Kuku"), "")
        self.assertEqual(clean("(Say this to your party: hi)", "[AI]Kuku"), "")
        self.assertEqual(clean("[AI]Kuku says, 'ok [AI]sha pulls now!'", "[AI]Kuku"), "ok [AI]Sha pulls now!")
        self.assertEqual(clean("don't stop, it's fine", "[AI]Kuku"), "don't stop, it's fine")

    def test_other_names_stay(self):
        for line in ("Kbtaru says we should go", "Kbtaru: over here", "bert is my name", "[AI]Popo, come here", "bert says hi to all"):
            self.assertEqual(clean(line, "[AI]Bert"), line)
