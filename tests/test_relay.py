import unittest
from types import SimpleNamespace as NS

from aiplayer.relay import Relay, passing_on

PARTY = ["Cory", "[AI]Uggar"]


class PassingOn(unittest.TestCase):
    def test_what_helpdesk_said(self):
        for text, found in (("tell leader that your bored of resting", ("leader", "that your bored of resting")),
                            ("you have to tell him that in party chat", ("leader", "")),
                            ("no tell in party chat with cory that he is dumb", ("Cory", "he is dumb")),
                            ("can you send him that in party chat instead of a tell back to me? he cant hear you", ("all", "")),
                            ("tell cory to hurry up", ("Cory", "to hurry up")), ("say hello in party chat", ("all", "hello")),
                            ("ask the party leader if i can join", ("leader", "if i can join")), ("let everyone know dinner is ready", ("all", "dinner is ready"))):
            self.assertEqual(passing_on(text, PARTY), found, text)

    def test_something_else(self):
        for text in ("tell me about cory", "what are you doing", "can you tell me where to level?", "hey", "tell them", "are you in a party?", "can i join your party?", "ask me later", "what does cory say?",
                     "let me know when you are done", "let him go", "send me an invite"):
            self.assertIsNone(passing_on(text, PARTY), text)


class Mouth(Relay):
    def __init__(self, party=PARTY):
        self.me = NS(party_others=[NS(name=n, leader=n == "Cory") for n in party])
        self.talking_to, self.said, self.told = {}, [], []

    def _say_to_party(self, now, meaning, must=(), fallback=None, urgency=1):
        self.said.append((meaning, must))

    def _tell(self, now, person, meaning, must=(), channel=3):
        self.told.append((person, meaning))


class Saying(unittest.TestCase):
    def test_said_to_the_party_and_again_when_asked(self):
        m = Mouth()
        self.assertTrue(m._pass_on_to_party(0, 3, "Helpdesk", "tell leader that your bored of resting"))
        self.assertIn("bored of resting", m.said[0][0])
        self.assertEqual(m.said[0][1], ("Cory",))
        self.assertTrue(m._pass_on_to_party(5, 3, "Helpdesk", "you have to tell him that in party chat"))
        self.assertEqual(len(m.said), 1)            # not twice in a row
        self.assertTrue(m._pass_on_to_party(20, 3, "Helpdesk", "you have to tell him that in party chat"))
        self.assertIn("bored of resting", m.said[1][0])

    def test_says_who_it_is_from(self):
        m = Mouth()
        m._pass_on_to_party(0, 3, "Helpdesk", "tell cory he is dumb")
        self.assertEqual(m.said[0][1], ("Cory", "Helpdesk"))

    def test_alone_or_in_the_party_already(self):
        m = Mouth([])
        self.assertTrue(m._pass_on_to_party(0, 3, "Helpdesk", "tell the leader hi"))
        self.assertEqual((m.said, len(m.told)), ([], 1))
        self.assertFalse(Mouth()._pass_on_to_party(0, 4, "Cory", "tell everyone to rest"))


if __name__ == "__main__":
    unittest.main()
