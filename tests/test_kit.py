"""What an AI player has and lacks, what it answers about it, and what it may not claim."""
import unittest
from types import SimpleNamespace as NS

from aiplayer.kit import Kit
from aiplayer.names import spelled_out
from aiplayer.raising import Raising
from aiplayer.player import Player
from aiplayer.state import Member

PARTY, TELL = 4, 3


class K(Kit, Raising):
    _speaks_first = Player._speaks_first
    heals = sells = None

    def __init__(self, id, name, job, level, spells=(), support=0, jobs=None):
        self.name, self.said, self.talking_to = name, [], {}
        self.me = NS(id=id, job=job, level=level, spells=set(spells), spells_known=True, support=support, jobs_unlocked=1, jobs=jobs or {}, zone=103, dead=False,
                     mp=300, mp_max=300, items={1: 500, 2: 501, 3: 501}, counts={1: 1, 2: 12, 3: 3}, worn={0: 1}, entities={}, party={}, party_others=[])
        self.shops = {"all_names": {500: "onion staff", 501: "bat wing"}, "names": {500: "Onion Staff", 7: "Ash Staff"}}
        self.raise_until, self.raised = (None, 0.0), {}

    def _wants(self): return [(5, 7, "gear")]
    def _is_owner(self, n): return n == "Kbtaru"
    def _tell(self, now, who, words, *a): self.said.append(words)


def party(down=False):
    """The party of January 2, 2027."""
    all = [K(1, "[AI]Bert", 2, 22), K(2, "[AI]Koko", 5, 22, {1, 2, 23, 43, 159}), K(3, "[AI]Lana", 4, 22, {159, 169, 253, 1}), K(4, "[AI]Ron", 3, 22, {1, 2, 3, 43, 56})]
    members = [Member(p.me.id, name=p.name, level=p.me.level, job=p.me.job, hpp=100) for p in all] + [Member(50, name="Skylett", level=17, hpp=0 if down else 100, zone=103)]
    for p in all:
        p.c, p.everyone = {"ai_names": {q.name for q in all}}, all
        p.me.party = {m.id: m for m in members}
        p.me.party_others = [m for m in members if m.id != p.me.id]
    return all


def ask(text, channel=PARTY, who=None):
    """(did they take it, [(who, what they said)])"""
    all = party()
    text = spelled_out(text, [p.name for p in all])
    took = [p._hears_kit(1, channel, "Skylett", text) for p in all if who in (None, p.name)]
    return all_same(took), [(p.name, w) for p in all for w in p.said]


def all_same(took):
    assert len(set(took)) == 1, took
    return took[0]


class Has(unittest.TestCase):
    def test_what_it_can_cast(self):
        ron = party()[3]
        can, later, missing, coming, abilities = ron._kit()
        self.assertEqual(set(can), {"Cure", "Cure II", "Cure III", "Protect", "Slow"})
        self.assertIn("Regen", missing)
        self.assertNotIn("Raise", missing)
        self.assertTrue(coming and all(level > 22 for level, _ in coming))
        self.assertEqual(abilities, ["Benediction", "Divine Seal"])

    def test_learned_for_another_job(self):
        lana = party()[2]
        self.assertIn("Cure", lana._kit()[1])
        self.assertFalse(lana._has("Cure"))
        lana.me.support, lana.me.jobs = 3, {3: 25}
        self.assertTrue(lana._has("Cure"))
        self.assertNotIn("Benediction", lana._kit()[4])

    def test_the_model_is_told(self):
        facts = ". ".join(party()[1]._kit_facts())
        self.assertIn("ONLY spells you can cast: ", facts)
        self.assertIn("bat wing x15", facts)
        self.assertNotIn("onion staff", facts)
        self.assertLess(len(facts), 1500)


class Asked(unittest.TestCase):
    def test_koko_does_not_have_it(self):
        for text in ("koko do you have haste?", "koko can you cast haste on me?", "do you have haste koko"):
            self.assertEqual(ask(text)[0], True, text)
            (who, words), = ask(text)[1]
            self.assertEqual(who, "[AI]Koko")
            self.assertIn("red mage of level 22, and I get Haste at 48", words)

    def test_somebody_else_has(self):
        self.assertEqual(ask("anyone have sleep?")[1], [("[AI]Lana", "yes, I have Sleep")])

    def test_nobody_has(self):
        (who, words), = ask("does anyone have erase?")[1]
        self.assertEqual(words, "none of us can use Erase right now: [AI]Ron is a white mage of level 22, and gets Erase at 32")

    def test_not_learned(self):
        (who, words), = ask("ron do you have regen?")[1]
        self.assertEqual(words, "I have the level for Regen, but have not learned it yet")

    def test_a_request_is_passed_on_if_it_can(self):
        self.assertEqual(ask("ron can you cast protect on me?"), (False, []))

    def test_lists(self):
        self.assertIn("I can cast Cure", ask("ron what spells do you have?")[1][0][1])
        self.assertIn("still have to learn", ask("ron what spells do you need?")[1][0][1])
        self.assertIn("Hundred Fists", ask("bert what abilities do you have?")[1][0][1])
        self.assertIn("bat wing x15", ask("bert what items do you have?")[1][0][1])
        self.assertEqual(ask("bert what gear do you need?")[1][0][1], "what I'd like next: Ash Staff")

    def test_something_else(self):
        for text in ("do you have water crystals?", "can you pull a stone crab?", "lets go to sleepy forest", "do you have a linkshell?", "can we use this camp?", "can you hide behind me?",
                     "does skylett have haste?", "what job do you have?", "can you focus on the goblin?", "do you know where to get fire crystals?"):
            self.assertEqual(ask(text), (False, []), text)

    def test_a_tell_from_a_stranger_is_about_itself(self):
        all = party()
        self.assertTrue(all[0]._hears_kit(1, TELL, "Cory", "do you have provoke?"))
        self.assertIn("warrior", all[0].said[0])


class Claims(unittest.TestCase):
    def says(self, n, words, down=True, answering=True):
        return party(down)[n]._honest(words, answering)

    def test_what_they_said_that_night(self):
        self.assertIn("I get Raise at 38", self.says(1, "yeah, I've got Raise, but it's not like we need it for this goblin anyway!"))
        self.assertIn("None of us can raise yet", self.says(0, "done. reraised."))
        for words in ("[AI]Ron is raising!", "[AI]Koko has raise"):
            self.assertNotEqual(self.says(0, words), words)
            self.assertEqual(self.says(0, words, answering=False), "")

    def test_true_or_about_something_else(self):
        for n, words in ((3, "I've got cure, don't worry"), (3, "casting protect on everyone"), (1, "i don't have raise yet"), (0, "I have no idea lol"), (0, "raising my level is all i want"),
                         (0, "i have fire crystals in my bag"), (0, "i know stone crabs are easy"), (0, "if i had haste i would cast it"), (0, "I've got boost ready"), (2, "i can cast sleep on it"),
                         (0, "[AI]Ron has cure 3 now, nice"), (0, "i'll use the time to rest"), (0, "nobody can raise you, sorry")):
            self.assertEqual(self.says(n, words), words)

    def test_other_spells(self):
        for n, words in ((0, "i'll cast protect on you"), (3, "casting haste!"), (1, "i have dispel"), (2, "yeah i know cure 2")):
            self.assertNotEqual(self.says(n, words), words, words)


if __name__ == "__main__":
    unittest.main()
