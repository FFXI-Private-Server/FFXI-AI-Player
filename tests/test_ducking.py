"""Lines from the chat log that were answered with "I don't share what other players have", though nobody had asked that."""
import unittest

from aiplayer.intent import DUCKS, about_others, really_others

NAMES = {"[AI]Bert", "[AI]Nachichi", "[AI]Lana", "[AI]Zuri", "[AI]Rodvik", "[AI]Uggar", "Skylett", "Natedog", "Kbtaru", "Helpdesk"}
NOT_ABOUT_ANYONE = (
    "[AI]Valdieu, can you join my party?", "[AI]Nachichi join ?", "where is g 7", "where to", "where too?", "uggar where are we going", "anyone have a level 10?",
    "rodvik are you changing you job?", "where is that?", "wherebis lvl 13 camp here?", "everyone to valcrum dunes to Helpdesk and kbtaru location now",
    "what lvl is raise?", "congrats on the level lana", "natedog, you need new gear to join us", "i am telling you to use raise spell and use it on skylett",
    "anyone have the spell raise?", "[AI]Nachichi come raise skylett")
ABOUT_SOMEONE = ("how much gil does Skylett have?", "what level is natedog", "what gear does lana have", "where is skylett", "tell me what natedog has in his bags", "get me the gil natedog has?")


class Ducking(unittest.TestCase):
    def test_nobody_was_asked_about(self):
        for text in NOT_ABOUT_ANYONE:
            self.assertFalse(about_others(text, "[AI]Bert", NAMES), text)
            self.assertFalse(really_others(text, NAMES), text)

    def test_belongings_stay_private(self):
        for text in ABOUT_SOMEONE:
            self.assertTrue(about_others(text, "[AI]Bert", NAMES), text)

    def test_knows_a_ducking_answer(self):
        for words in ("can't confirm others' info, you'll have to ask them", "skylett just a reminder, i don't know what the others are up to, you'll have to ask them",
                      "hey skylett, i don't know about anyone else's gear or plans, you'll have to ask them lol"):
            self.assertTrue(DUCKS.search(words), words)
        for words in ("sure, on my way", "raise is a level 25 spell for white mages", "we're going to the dunes, ask me if you get lost", "can't share gil with you, sorry"):
            self.assertFalse(DUCKS.search(words), words)


if __name__ == "__main__":
    unittest.main()
