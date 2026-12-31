import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aiplayer.shopping import Shopping, decide
from aiplayer.atlas import Atlas, grid
from aiplayer.intent import INTENTS, WHERE, about_others, place, question, really_others, gil_order, place, GO_THERE, WHAT_IF
from aiplayer.party import NEEDS_PARTY, Crew, answer_invite, can_fight_on


class Votes(unittest.TestCase):
    def test_majority_wins_even_against_the_leader(self):
        self.assertTrue(decide(dict(L=False, a=True, b=True), "L"))
        self.assertFalse(decide(dict(L=True, a=False, b=False), "L"))

    def test_the_leader_breaks_a_tie(self):
        self.assertTrue(decide(dict(L=True, a=True, b=False, c=False), "L"))
        self.assertFalse(decide(dict(L=False, a=True, b=True, c=False), "L"))


class Asking(unittest.TestCase):
    """Everyone is asked in turn, and the leader last."""
    class P(Shopping):
        def __init__(self, name, free=True):
            self.name, self.asked_to_vote, self.is_free, self.boss = name, None, free, None
        free = property(lambda self: self.is_free)
        leader = property(lambda self: self.boss)

    def test_one_at_a_time_and_leader_last(self):
        players = [self.P("L"), self.P("a"), self.P("b"), self.P("away", free=False)]
        for p in players:
            p.boss = players[0]
        trip = type("T", (), dict(votes={}, voters=0, to_ask=[], next_at=0))()
        players[1]._open_vote(0, trip, players)
        order = []
        for _ in range(5):
            asked = [p for p in players if p.asked_to_vote]
            self.assertLessEqual(len(asked), 1)
            for p in asked:
                order.append(p.name)
                p.asked_to_vote = None
                p._next_voter(0, trip, 3)
        self.assertEqual(sorted(order), ["L", "a", "b"])
        self.assertEqual(order[-1], "L")
        self.assertEqual(trip.voters, 3)


class Parties(unittest.TestCase):
    AI, CREW = ["AIbert", "AIlana", "AIdric"], ["AIbert", "AIlana"]

    def ask(self, name="Bob", kind=0, in_party=False, helping=None, near=True):
        return answer_invite(kind, name, self.AI, self.CREW, in_party, helping, near)[0]

    def test_invites(self):
        self.assertTrue(self.ask())
        self.assertTrue(self.ask("AIbert", near=False))
        self.assertFalse(self.ask(near=False))
        self.assertFalse(self.ask(in_party=True))
        self.assertFalse(self.ask(helping="Alice"))

    def test_never_an_alliance_or_another_group(self):
        self.assertFalse(self.ask(kind=5))
        self.assertFalse(self.ask("AIbert", kind=5))
        self.assertFalse(self.ask("AIdric"))

    def test_six_at_most(self):
        players = [type("P", (), dict(name=str(i)))() for i in range(7)]
        Crew(players[:6])
        with self.assertRaises(ValueError):
            Crew(players)

    def test_zones_apart(self):
        atlas = object.__new__(Atlas)
        atlas.slugs = {i: c for i, c in enumerate("abcdef")}
        atlas.next_to = dict(a="b", b="ac", c="bd", d="ce", e="d")
        self.assertEqual([atlas.apart(0, n) for n in range(6)], [0, 1, 2, 3, 4, None])


class Wanting(unittest.TestCase):
    """4608 is the Cure scroll a white mage starts with, 4609 the one in shops."""
    SHOPS = dict(sold={4609: 67}, scrolls={4608: 1, 4609: 1}, spells={1: dict(name="cure", kind="heal", jobs={3: 1, 5: 3})}, gear={}, names={4609: "Scroll of Cure"})

    def wants(self, job, level, bag=(), spells=(), known=True):
        p = type("P", (Shopping,), {"_usable": lambda self, item: None})()
        p.shops = self.SHOPS
        p.me = type("M", (), dict(job=job, level=level, items=dict(enumerate(bag)), spells=set(spells), spells_known=known))()
        return [item for _, item, _ in p._wants()]

    def test_a_new_white_mage_has_cure(self):
        self.assertEqual(self.wants(3, 1, bag=[4608]), [])      # still in the bag
        self.assertEqual(self.wants(3, 1, spells=[1]), [])      # learned
        self.assertEqual(self.wants(3, 1, known=False), [])     # list not here yet

    def test_a_red_mage_needs_it_from_level_3(self):
        self.assertEqual(self.wants(5, 2), [])
        self.assertEqual(self.wants(5, 3), [4609])


class Outfits(unittest.TestCase):
    """A tunic leaves no room for a hat, so it isn't put on and taken off again all the time."""
    GEAR = {1: dict(level=1, jobs=63, slot=5, skill=0, score=3), 2: dict(level=1, jobs=63, slot=4, skill=0, score=2), 3: dict(level=1, jobs=63, slot=5, skill=0, score=9, blocks=16),
            4: dict(level=1, jobs=63, slot=5, skill=0, score=8)}

    def player(self, bag, worn=()):
        p = Shopping()
        p.shops = dict(gear=self.GEAR)
        p.me = type("M", (), dict(job=1, level=5, items=dict(enumerate(bag, 1)), worn=dict(worn)))()
        return p

    def wears(self, *bag):
        p = self.player(bag)
        return {slot: item for slot, (_, _, item) in p._outfit(p._bag()).items()}

    def test_no_hat_with_a_tunic(self):
        self.assertEqual(self.wears(1, 2, 3), {5: 3})
        self.assertEqual(self.wears(3, 2, 1), {5: 3})

    def test_armor_and_hat_can_beat_the_tunic(self):
        self.assertEqual(self.wears(4, 2, 3), {5: 4, 4: 2})

    def test_what_it_wears_wins_a_tie(self):
        p = self.player([4, 4], {5: 2})
        self.assertEqual(p._outfit(p._bag())[5][1], 2)


class Stacks(unittest.TestCase):
    def goods(self, gil, *counts):
        from aiplayer.town import Town
        p = type("P", (Shopping, Town), {"_keeping": lambda self: set()})()
        p.shops = dict(auction={4099: (75, 900)}, stack={4099: 12}, sell={4099: 15})
        p.me = type("M", (), dict(gil=gil, items={i: 4099 for i in range(1, len(counts) + 1)}, counts=dict(enumerate(counts, 1))))()
        return [(price, whole) for price, _, _, whole in p._goods()], p._loot()

    def test_part_stacks_wait_until_they_are_full(self):
        self.assertEqual(self.goods(500, 12, 5), ([(900, True)], []))

    def test_unless_it_needs_the_gil(self):
        self.assertEqual(self.goods(50, 12, 5)[0], [(900, True), (75, False)])


class SellingLoot(unittest.TestCase):
    def player(self, bag, sales=0):
        from aiplayer.town import Town
        p = type("P", (Shopping, Town), {"_keeping": lambda self: set(), "_wants": lambda self: [], "_team": lambda self: [self], "_team_plan": lambda self: {}, "_waiting_gil": lambda self: 0, "_needs_signet": lambda self: False, "leader": None})()
        p.name, p.memory = "a", {"sales": [{"at": time.time(), "price": 1}] * sales}
        p.shops = dict(auction={1: (500, 0)}, stack={}, sell={1: 20, 2: 10}, names={}, sold={}, counters=[], shops=[{"key": "bids", "kind": "auction", "zone": None, "stock": {}}, {"key": "smith", "zone": "town", "pos": (1, 0, 0), "stock": {}}])
        p.me = type("M", (), dict(gil=500, pos=(0, 0, 0), items=dict(enumerate(bag, 1)), counts={}))()
        p.nav_zone, p.crew = "town", type("C", (), dict(next_sale=0, next_trip=9e9, next_saving=9e9, goal=None))()
        return p

    def test_a_shop_after_the_auction_house(self):
        p, trip = self.player([1, 2]), type("T", (), dict(visited=["auction"], plan={}))()
        self.assertEqual(p._next_shop(trip)["key"], "smith")
        trip.visited.append("smith")
        self.assertIsNone(p._next_shop(trip))           # one is enough

    def test_a_full_bag_goes_to_the_shop(self):
        self.assertEqual(len(self.player([1] * 10)._loot()), 3)          # seven are for the auction house
        self.assertEqual(len(self.player([1] * 28)._loot()), 21)
        self.assertEqual(len(self.player([1] * 28, sales=7)._loot()), 28)

    def test_wants_to_sell_when_the_bag_fills_up(self):
        self.assertIn("bag", self.player([2] * 27)._need()[0])
        self.assertIsNone(self.player([2] * 20)._need())


class ShoppingAlone(unittest.TestCase):
    WAR, MNK, WHM, BLM, RDM, THF = (1, ()), (2, ()), (3, {1}), (4, {159}), (5, {23}), (6, ())

    def test_who_can_be_spared(self):
        party = [self.WAR, self.MNK, self.WHM, self.BLM, self.RDM, self.THF]
        spared = lambda out: can_fight_on([p for p in party if p is not out])
        for out in (self.MNK, self.BLM, self.RDM, self.THF):
            self.assertTrue(spared(out))
        self.assertFalse(spared(self.WAR))      # the only tank
        self.assertFalse(spared(self.WHM))      # the red mage doesn't know Cure yet
        party[4] = (5, {1, 23})
        self.assertTrue(spared(self.WHM))

    def test_changing_zones_does_not_end_the_errand(self):
        from aiplayer.party import Partying
        def player(name, entered=True, closed=False):
            p = type("P", (Partying,), {})()
            p.name, p.net = name, type("N", (), dict(entered=entered, closed=closed))()
            p.me = type("M", (), dict(id=1, party={}))()
            return p
        crew = Crew([player("L"), player("a", entered=False)])
        crew.errand = type("T", (), dict(asker="a", asked=time.monotonic()))()
        self.assertEqual(crew.away.name, "a")
        crew.players[1].net.closed = True
        self.assertIsNone(crew.away)

    def test_three_different_players(self):
        self.assertFalse(can_fight_on([self.WAR, self.WHM]))
        self.assertTrue(can_fight_on([self.WAR, self.WHM, self.WAR]))


class Places(unittest.TestCase):
    ZONES = ["Valkurm Dunes", "West Ronfaure", "Lower Jeuno", "Jugner Forest", "Ghelsba Outpost", "Yughott Grotto"]

    def test_named_places(self):
        for text, want in [("go to dunes with me", "Valkurm Dunes"), ("valkrum is nice", "Valkurm Dunes"), ("lets go to jeuno", "Lower Jeuno"),
                           ("the outpost by west ronfaure", "West Ronfaure"), ("what are you doing", None), ("nice forest", None), ("go to yagoto groto to level", "Yughott Grotto")]:
            self.assertEqual(place(text, self.ZONES), want, text)

    def test_what_if_is_not_an_order(self):
        for text in ("if you were level 15 would you go to dunes with me ?", "how long would you do that for ?", "did you think about going to the outpost"):
            self.assertTrue(WHAT_IF.search(text), text)
        for text in ("shouldnt you go to la theine", "lets go to jeuno", "go hunt in the dunes"):
            self.assertFalse(WHAT_IF.search(text), text)
        self.assertTrue(GO_THERE.search("lets all go to jeuno"))


class NextActivity(unittest.TestCase):
    def test_most_votes_win_and_the_leader_breaks_ties(self):
        from aiplayer.goals import most_votes
        self.assertEqual(most_votes({"L": "level", "a": "nm", "b": "nm"}, "L"), ("nm", False))
        self.assertEqual(most_votes({"a": "nm", "b": "farm", "L": "farm", "c": "nm"}, "L"), ("farm", True))
        self.assertEqual(most_votes({"L": "level", "a": "nm", "b": "nm", "c": "farm", "d": "farm"}, "L")[1], True)

    def test_words_and_choice_agree(self):
        from aiplayer.goals import said_choice
        options = ("level", "farm", "nm")
        self.assertEqual(said_choice("level, we need the experience", "farm", options), "level")
        self.assertEqual(said_choice("farm first, level later", "farm", options), "farm")
        self.assertEqual(said_choice("whatever you like", "nm", options), "nm")

    def test_orders(self):
        from aiplayer.goals import activity_order
        for text, want in [("go farm some stuff to sell", "farm"), ("you should do your missions", "mission"), ("go hunt an nm", "nm"), ("lets do quests", "mission"),
                           ("what quests did you do?", None), ("are there nms here", None), ("nice quest", None), ("go to jeuno", None)]:
            self.assertEqual(activity_order(text), want, text)

    def test_only_selling_and_receiving(self):
        import struct
        from aiplayer.net import Refused, check_allowed
        from aiplayer.town import auction, mail
        for kind, body in [(0x04D, mail(0x0E)), (0x04D, mail(0x0A, 1, 0)), (0x04E, auction(0x0B, 0, b"")), (0x036, struct.pack("<I", 99))]:
            check_allowed(kind, body, 1, vendors={99})
        for kind, body in [(0x04D, mail(0x02, 2, 0)), (0x04D, mail(0x03, 2, 0)), (0x04D, mail(0x0D)), (0x04D, mail(0x0A, 2, 0)), (0x04D, mail(0x09, 1, 0)),
                           (0x04E, auction(0x0E, 0, b"")), (0x036, struct.pack("<I", 5))]:
            with self.assertRaises(Refused):
                check_allowed(kind, body, 1, vendors={99})
        self.assertEqual((len(mail(0x0E)), len(auction(0x0B, 0, b""))), (28, 56))


class JobRounds(unittest.TestCase):
    def test_always_six_different_jobs(self):
        from aiplayer.jobs import next_job
        for turn in range(6):
            self.assertEqual({next_job(first, turn) for first in range(1, 7)}, set(range(1, 7)))
        self.assertEqual({next_job(3, turn) for turn in range(6)}, set(range(1, 7)))

    def test_a_job_is_there_twice_at_most(self):
        from aiplayer.jobs import round_job, swaps_of, turn_of
        mixes = set()
        for name in range(60):
            swaps, players, twice = swaps_of(str(name)), {f: {} for f in range(1, 7)}, 0
            for turn in range(6):
                self.assertEqual(turn_of(list(players.items()), 25, swaps), (turn, False))
                mix = [round_job(f, turn, jobs, 25, swaps) for f, jobs in players.items()]
                self.assertTrue({1, 3} <= set(mix), mix)                    # a tank and a healer
                self.assertLessEqual(max(map(mix.count, mix)), 2)
                self.assertTrue(turn or len(set(mix)) == 6)                 # all different at first
                twice += len(set(mix)) == 5
                for level in (12, 25, 26):                                  # nobody changes their mind on the way
                    for (f, jobs), job in zip(players.items(), mix):
                        self.assertEqual(round_job(f, turn, jobs, 25, swaps), job)
                        jobs[job] = level
                mixes.add(tuple(mix))
            self.assertEqual(twice, 4)
            self.assertTrue(all(len(jobs) == 6 for jobs in players.values()))
            self.assertEqual(turn_of(list(players.items()), 25, swaps), (0, True))
        self.assertGreater(len(mixes), 20)

    def test_a_round_that_has_begun_goes_on(self):
        from aiplayer.jobs import next_job, round_job, swaps_of
        swaps = swaps_of("x")
        for first, (a, b) in swaps.items():
            self.assertEqual(round_job(first, a, {next_job(first, a): 9}, 25, swaps), next_job(first, a))

    def test_a_person_can_have_a_party_of_black_mages(self):
        from types import SimpleNamespace as NS
        from aiplayer.jobs import Jobs
        went = []
        crew = NS(company=True, moogle=None)
        players = []
        for n in range(3):
            p = Jobs()
            p.me = NS(job=1 + n, jobs={1: 20, 2: 20, 3: 20, 4: 30}, jobs_unlocked=0, pos=(0, 0, 0))
            p.crew, p.helping, p.c, p.told_job, p.nav_zone, p.path = crew, None, {"goal_level": 25, "job": 1 + n}, 4, "here", []
            p._find_moogle = lambda home=True: (0, dict(zone="town", tag=None, pos=(0, 0, 0)))
            p._travel = lambda zone, p=p: went.append(p)
            players.append(p)
        for p in players:
            p.team, p.leader, p._team = players, players[0], lambda: players
            p._change_jobs(1)
        self.assertEqual(went, players)

    def test_nobody_moves_on_alone(self):
        from aiplayer.jobs import turn_of
        self.assertEqual(turn_of([(1, {1: 25}), (2, {2: 24})], 25), (0, False))
        self.assertEqual(turn_of([(1, {1: 25, 2: 1}), (2, {2: 25, 3: 1})], 25), (1, False))
        self.assertEqual(turn_of([(6, {j: 25 for j in range(1, 7)})], 25), (0, True))

    def test_what_people_say_about_jobs(self):
        from aiplayer.jobs import asks_jobs, job_pick
        for text, job in [("switch to whm", 3), ("can you change to black mage", 4), ("come as rdm", 5), ("go thf", 6), ("play your monk", 2), ("be the tank", 1),
                          ("dont switch to whm", None), ("go heal me", None), ("there is a war going on", None), ("if you were whm would you come", None), ("go to the dunes", None)]:
            self.assertEqual(job_pick(text), job, text)
        self.assertEqual(job_pick("whm please", offered=True), 3)
        self.assertIsNone(job_pick("whm please"))
        self.assertIsNone(job_pick("whm or blm", offered=True))
        for text in ("do you have another job?", "what jobs do you have", "any other jobs?", "do you have whm", "can you change jobs"):
            self.assertTrue(asks_jobs(text), text)
            self.assertIsNone(job_pick(text), text)
        for text in ("good job", "hello", "what are you doing", "do you have gil"):
            self.assertFalse(asks_jobs(text), text)

    def test_quests_need_what_they_collect(self):
        from aiplayer.goals import SUPPORT_QUEST, to_collect
        for quest in SUPPORT_QUEST.values():
            collected = [i for s in quest["steps"] if s[0] == "collect" for i in to_collect(s).values()]
            self.assertEqual(collected, [s[3] for s in quest["steps"] if s[0] == "trade"])


class LongLines(unittest.TestCase):
    def test_nothing_is_lost(self):
        from aiplayer.brain import split_line
        said = "I don't think Yughott Grotto is a good idea: it's a 10 zone walk, through Meriphataud Mountains, Sauromugue Champaign, Rolanberry Fields. Tell me again if you're sure, and we'll go."
        parts, rest = [], said
        while rest:
            part, rest = split_line(rest)
            parts.append(part)
        self.assertEqual(" ".join(parts), said)
        self.assertTrue(all(0 < len(p) <= 120 for p in parts))
        self.assertEqual(split_line("a" * 300)[0], "a" * 120)


class Owner(unittest.TestCase):
    AI = ["AIbert", "AIpopo", "AImee"]

    def test_gil_orders(self):
        said = "i dont want your gil i want you to give your gil to aipopo so they can go get scroll"
        self.assertEqual(gil_order(said, self.AI), ("AIpopo", None))
        self.assertEqual(gil_order("give 50 gil to AImee", self.AI), ("AImee", 50))
        self.assertEqual(gil_order("aibert give aimee all your gil", self.AI), ("AImee", None))
        for text in ("give me your gil", "give Bob your gil", "how much gil does aipopo have", "AIbert give me 100 gil"):
            self.assertIsNone(gil_order(text, self.AI), text)

    def test_the_name_alone_is_not_enough(self):
        from aiplayer.party import Partying
        def obeyed(account, name="Boss", owner="Boss"):
            p = type("P", (Partying,), {})()
            p.c = dict(owner=owner, owner_account=7, whereabouts=type("W", (), dict(account=lambda self, n: account))())
            return p._is_owner(name)
        self.assertTrue(obeyed(7))              # the owner's own character
        self.assertTrue(obeyed(0))              # no such character: it came from the website's admin page
        self.assertFalse(obeyed(8))             # someone else made a character with that name
        self.assertFalse(obeyed(None))          # couldn't be checked
        self.assertFalse(obeyed(7, name="Bob"))
        self.assertFalse(obeyed(0, name="", owner=""))


class Privacy(unittest.TestCase):
    def test_the_models_answer_is_checked(self):
        for text in ("what weapon is Dravek using", "do you know what Dravek has", "what level is Dravek"):
            self.assertTrue(really_others(text), text)
        for text in ("what level are you?", "how much gil do you have", "whos the leader of your party", "lfg need whm"):
            self.assertFalse(really_others(text), text)

    def test_questions_about_others(self):
        names = {"Kbtaru", "AIbert", "AIlana"}
        for text in ("how much gil does kbtaru have", "what is AIbert's level?", "where is Kbtaru", "what does Kbtaru have", "whats kbtarus gear"):
            self.assertTrue(about_others(text, "AIlana", names), text)
        for text in ("AIlana how much gil do you have", "what level are you?", "is AIbert your leader?", "tell AIbert to hunt in the dunes"):
            self.assertFalse(about_others(text, "AIlana", names), text)


class Positions(unittest.TestCase):
    def test_known_places(self):
        for zone, pos, square in ((102, (332, 24, -148), "(J-9)"), (108, (134, 24, 134), "(I-7)"), (117, (266, 40, 254), "(J-6)"),
                                  (100, (-720, -61, 600), "(E-4)"), (106, (448, -4, 730), "(K-6)"), (241, (62, -4, 240), "(J-3)")):
            self.assertEqual(grid(zone, pos), square)
        self.assertIsNone(grid(9999, (0, 0, 0)))

    def test_asking_for_it(self):
        for text in ("where are you pos?", "what is your pos", "<pos>", "where are you?", "where r u", "wya", "whats your location", "where you at"):
            self.assertTrue(WHERE.search(text), text)
        for text in ("where are you going?", "where are you from", "that is possible", "where can i buy a sword", "what level are you"):
            self.assertFalse(WHERE.search(text), text)


class Understanding(unittest.TestCase):
    def test_places(self):
        zones = ["East Ronfaure", "La Theine Plateau", "Valkurm Dunes"]
        self.assertEqual(place("shouldnt you go to la theine?", zones), "La Theine Plateau")
        self.assertEqual(place("the DUNES are better", zones), "Valkurm Dunes")
        self.assertIsNone(place("go to jeuno", zones))

    def test_looking_for_a_party(self):
        self.assertTrue(NEEDS_PARTY.search("lfg need whm"))
        self.assertFalse(NEEDS_PARTY.search("how is the party going"))

    def test_question_ends_with_what_was_said(self):
        _, messages, schema = question("hello", None, ["East Ronfaure"])
        self.assertEqual(messages[-1], {"role": "user", "content": "hello"})
        self.assertEqual(schema["properties"]["wants"]["enum"], list(INTENTS))


if __name__ == "__main__":
    unittest.main()
