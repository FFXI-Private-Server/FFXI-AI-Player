import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aiplayer.boss import Boss
from aiplayer.company import BRING
from aiplayer.player import JOIN_US
from aiplayer.guests import Guests, Seekers, makes_room, said_yes, sync_target, calls_for
from aiplayer.jobs import level_pick
from aiplayer.party import Crew, Partying



class FirstWins:
    """A desk where the first to bid for something is the one who does it."""

    def __init__(self):
        self.taken, self.notes = set(), []

    def bid(self, done, act, key, score, **k):
        if key not in self.taken:
            self.taken.add(key)
            act(k.get("now", time.monotonic()))

    def tell(self, op, **what):
        self.notes.append(what)


TEAM = [("AIa", 1), ("AIb", 3), ("AIc", 2), ("AId", 5), ("AIe", 6), ("AIf", 4)]


class Answers(unittest.TestCase):
    def test_yes(self):
        for text in ("yes", "Yes please!", "sure", "ok", "yeah inv me", "inv", "why not", "sounds good", "ok can you invite me?", "I'd love to"):
            self.assertIs(said_yes(text), True, text)
        self.assertIsNot(said_yes("no problem, invite me"), False)

    def test_no(self):
        for text in ("no", "no thanks", "nah", "not now", "maybe later", "yes but not now", "i'm good"):
            self.assertIs(said_yes(text), False, text)

    def test_neither(self):
        for text in ("what level are you?", "who are you", "ok what level are you?", "please leave me alone", "invite the other ai players", "where is the auction house"):
            self.assertIsNone(said_yes(text), text)


class BringTheOthers(unittest.TestCase):
    def test_asking_for_them(self):
        for text in ("can you have the other ai in this zone join us?", "bring your friends", "tell the others to come here", "invite the rest", "can your party join us", "get everyone over here", "invite the other ai players in this area", "tell the other group to disband and join us"):
            self.assertTrue(BRING.search(text), text)

    def test_told_to_leave_and_join(self):
        self.assertTrue(JOIN_US.search("leave party and join us"))
        self.assertFalse(JOIN_US.search("can i join your party?"))

    def test_something_else(self):
        for text in ("come to me", "invite me", "how is your party doing", "can you join my party?", "join us", "where are the others", "go to the other zone", "let's go to the party"):
            self.assertFalse(BRING.search(text), text)


class Room(unittest.TestCase):
    def test_the_same_job_leaves(self):
        for name, job in TEAM:
            self.assertEqual(makes_room(job, TEAM, "AIa"), name)

    def test_two_of_a_job_are_fine_if_there_is_room(self):
        self.assertIsNone(makes_room(3, TEAM[:5], "AIa"))

    def test_other_jobs(self):
        self.assertEqual(makes_room(7, TEAM, "AIa"), "AIa")         # paladin for warrior
        self.assertIsNone(makes_room(7, TEAM[:5], "AIa"))           # there is room
        self.assertEqual(makes_room(99, TEAM, "AIa"), "AIf")


class Sync(unittest.TestCase):
    def test_to_the_lowest_person(self):
        self.assertEqual(sync_target([("Bob", 12), ("Eve", 10)], [14, 15]), "Eve")
        self.assertEqual(sync_target([("Bob", 12)], [11, 13]), "Bob")

    def test_nothing_to_do(self):
        self.assertIsNone(sync_target([("Bob", 30)], [14, 15]))     # a sync can't raise anyone
        self.assertIsNone(sync_target([("Bob", 0)], [14, 15]))      # anonymous
        self.assertIsNone(sync_target([], [14]))


class LevelOfJob(unittest.TestCase):
    def test_asked_for(self):
        for text in ("can you change to a levle 1", "change to level 1 job", "switch to a lvl 1", "go lv1"):
            self.assertEqual(level_pick(text), 1, text)
        self.assertEqual(level_pick("change to your level 10 job"), 10)

    def test_not_asked_for(self):
        for text in ("i am level 1", "go to a level 10 zone", "lets level up", "don't change to level 1", "let's go kill level 5 mobs"):
            self.assertIsNone(level_pick(text), text)


class Calls(unittest.TestCase):
    def test_how_many(self):
        for text, n in (("can i have 5 join me in east sabarta?", 5), ("need 3 more for east saruta", 3), ("can two of you come help me", 2), ("anyone want to join me in la theine", 5), ("lf 2 people", 2)):
            self.assertEqual(calls_for(text), n, text)

    def test_no_call(self):
        for text in ("selling 5 crystals", "level 5 whm lfg", "3 people died here", "hello everyone", "how do i join a linkshell"):
            self.assertIsNone(calls_for(text), text)


class Flags(unittest.TestCase):
    def setUp(self):
        self.up = {"Bob": {"id": 50, "job": 3, "zone": 100}, "AIx": {"id": 2, "job": 1, "zone": 100}}
        self.seekers = Seekers(NS(seekers=lambda: self.up))

    def test_ai_players_are_left_out(self):
        self.assertEqual(list(self.seekers.look(0, ["AIx"])), ["Bob"])

    def test_asked_once(self):
        self.seekers.look(0, [])
        self.assertTrue(self.seekers.may_ask("Bob", 0))
        for now in (10, 5000, 50000):
            self.seekers.look(now, [])
            self.assertFalse(self.seekers.may_ask("Bob", now))

    def test_asked_again_after_the_flag_was_down(self):
        self.seekers.may_ask("Bob", 0)
        self.up = {}
        self.seekers.look(100, [])
        self.up = {"Bob": {"id": 50, "job": 3, "zone": 100}}
        self.seekers.look(200, [])
        self.assertTrue(self.seekers.may_ask("Bob", 200))

    def test_not_again_within_seconds(self):
        self.seekers.may_ask("Bob", 0)
        self.up = {}
        self.seekers.look(3, [])
        self.up = {"Bob": {"id": 50, "job": 3, "zone": 100}}
        self.seekers.look(6, [])
        self.assertFalse(self.seekers.may_ask("Bob", 6))
        self.assertTrue(self.seekers.may_ask("Bob", 20))

    def test_a_failed_look_changes_nothing(self):
        self.seekers.look(0, [])
        self.seekers.whereabouts = NS(seekers=lambda: None)
        self.assertIn("Bob", self.seekers.look(100, []))


class P(Partying, Guests, Boss):
    def __init__(self, id, name, job, seekers, whereabouts):
        self.name, self.sent, self.said, self.told_by = name, [], [], None
        self.brain = self.answers = None
        self.me = NS(id=id, job=job, level=10, zone=100, party={}, party_others=[], event=None, entities={}, pos=(0, 0, 0), in_party=True, seeking=False, dead=False)
        self.net = NS(closed=False, entered=True)
        self.world = NS(slugs={100: "here"})
        self.c = {"ai_names": [n for n, _ in TEAM], "seekers": seekers, "whereabouts": whereabouts, "atlas": NS(apart=lambda a, b: 0), "goal_level": 25}
    def send(self, kind, body=b""):
        self.sent.append(kind)
        self.bodies = [*getattr(self, "bodies", []), (kind, body)]
    def _tell(self, now, who, words, must=(), channel=3): self.said.append((who, words))
    def _say_to_party(self, now, words, *a, **k): self.said.append((None, words))
    def _team(self): return [p for p in self.team if p.free]
    def _where(self): return "(J-9) Here"
    def _remember(self, what): pass
    def _roles(self): return {"tank": "Bert", "puller": "Dric", "healer": "Lana"}
    def _roles_said(self): return "Bert tanks, Dric pulls, Lana heals"


class Joining(unittest.TestCase):
    def setUp(self):
        bob = {"id": 50, "job": 3, "zone": 100, "partied": False}
        seekers = Seekers(NS(seekers=lambda: {"Bob": bob}))
        self.players = [P(i + 1, n, j, seekers, NS(person=lambda name: bob)) for i, (n, j) in enumerate(TEAM)]
        self.crew = Crew(self.players, self.players[0])
        desk = FirstWins()
        for p in self.players:
            p.everyone, p.brain = self.players, desk
        self.party([1, 2, 3, 4, 5, 6])
        self.boss, self.now = self.players[0], time.monotonic()

    def party(self, ids, leads=1, zone=0):
        for p in self.players:
            p.me.party = {i: NS(id=i, name="Bob" if i == 50 else "", leader=i == leads, zone=zone if i == 50 else 0) for i in ids} if p.me.id in ids else {}
            p.me.party_others = [m for i, m in p.me.party.items() if i != p.me.id]

    def test_back_in_a_persons_party_after_a_restart(self):
        boss, cory = self.players[0], NS(id=90, name="Cory", leader=True, zone=100, job=1)
        boss.me.party = {3: NS(id=3, name=TEAM[2][0], leader=False, zone=100, job=1), 90: cory}
        boss.me.party_others = [cory]
        boss = self.players[2]                      # not the group's own leader, who is somewhere else
        boss.me.party, boss.me.party_others = self.players[0].me.party, [cory]
        self.players[0].me.party, self.players[0].me.party_others = {}, []
        boss._keep_company(self.now)
        self.assertIs(self.crew.leader, boss)
        self.assertTrue(self.crew.company)
        self.assertEqual((self.crew.order["kind"], self.crew.order["who"]), ("follow", 90))
        self.assertIn("Cory", boss.said[-1][1])
        self.assertNotIn(0x06E, boss.sent)
        said = len(boss.said)
        boss._host(self.now + 1)
        boss.me.party |= {i: NS(id=i, name=TEAM[i - 1][0], leader=False, zone=100, job=1) for i in (2, 4, 5, 6)}
        boss._host(self.now + 2)
        self.assertEqual(self.crew.guests["Cory"]["out"], TEAM[0][0])       # no room for the sixth: it waits outside
        boss._keep_company(self.now + 60)
        self.assertNotIn(0x06F, boss.sent)                                  # and nobody leaves to join it
        self.assertEqual(len(boss.said), said)

    def test_the_whole_way(self):
        self.players[3].me.entities = {50: NS(pos=(3, 0, 0))}
        for p in self.players:
            p._host(self.now)
        for p in self.players:
            p._ask_to_join(self.now)
        self.assertEqual(self.players[3].said[0][0], "Bob")             # whoever is nearest
        self.assertEqual(sorted(str(who) for p in self.players for who, _ in p.said), ["Bob", "None"])     # one tells them, one makes room
        healer = self.players[1]
        self.assertTrue(healer.benched and healer.leave_at and not healer.free)
        self.boss._host(self.now + 8)
        self.assertNotIn(0x06E, self.boss.sent)                         # the healer is still there
        self.party([1, 3, 4, 5, 6])
        self.boss._host(self.now + 9)
        self.assertIn(0x06E, self.boss.sent)
        self.party([1, 3, 4, 5, 6, 50])
        self.boss._host(self.now + 20)
        self.assertTrue(self.crew.company and healer.benched)
        self.party([1, 3, 4, 5, 6])
        self.boss._host(self.now + 100)
        self.assertTrue(healer.benched)                                 # perhaps just a hiccup
        self.boss._host(self.now + 120)
        self.assertTrue(healer.free and not self.crew.company)

    def with_bob(self):
        self.flag_seen()
        self.party([1, 3, 4, 5, 6, 50], zone=101)
        self.boss._host(self.now + 9)
        self.boss.said.clear()

    def test_the_person_is_made_leader(self):
        self.with_bob()
        boss = self.boss
        boss._host(self.now + 40)
        self.assertNotIn(0x077, boss.sent)                              # still in another zone
        self.party([1, 3, 4, 5, 6, 50])
        boss._host(self.now + 41)
        self.assertNotIn(0x077, boss.sent)
        boss._host(self.now + 47)
        self.assertEqual(boss.bodies[-1], (0x077, b"Bob".ljust(16, b"\0") + bytes(4)))
        self.party([1, 3, 4, 5, 6, 50], leads=50)
        for later in range(48, 100):
            boss._host(self.now + later)
        self.assertEqual((boss.sent.count(0x077), len(boss.said)), (1, 1))
        self.assertIs(self.crew.leader, boss)                           # leads the AI players
        self.assertTrue(all(p.leader.me.id in p.me.party for p in self.players if p.free))
        # Bob gives it back: then that is what Bob wants
        self.party([1, 3, 4, 5, 6, 50])
        boss._host(self.now + 120)
        self.assertEqual(boss.sent.count(0x077), 1)
        # Bob leaves: all as before
        self.party([1, 3, 4, 5, 6])
        boss._host(self.now + 130)
        boss._host(self.now + 150)
        self.assertTrue(self.players[1].free and self.crew.leader is boss)

    def test_nobody_is_invited_while_a_person_leads(self):
        self.with_bob()
        self.party([1, 3, 4, 5, 50], leads=50)
        self.boss.sent.clear()
        self.boss._welcome(self.now + 50, "Eve")
        self.assertNotIn("Eve", self.crew.guests)
        self.assertEqual(self.boss.said[-1][0], "Eve")
        gone = self.players[5]
        for later in (50, 60, 75, 80, 120):
            self.boss._ask_for_invites(self.now + later, [gone])
        self.assertEqual(sum("invite AIf again" in words for _, words in self.boss.said), 1)
        self.assertNotIn(0x06E, self.boss.sent)

    def kicked(self, *who):
        """Bob leads and takes these players out."""
        self.with_bob()
        self.party([1, 3, 4, 5, 6, 50], leads=50)
        for p in self.players:
            p.net, p.led_by = self.boss.net, None
            p._notice_kick(self.now + 50)
        self.party([n for n in (1, 3, 4, 5, 6, 50) if n not in who], leads=50)
        out = [p for p in self.players if p.me.id in who]
        for p in out:
            p.me.party, p.me.party_others = {}, []
        return out

    def test_asks_the_boss_before_leaving_for_somebody_else(self):
        self.with_bob()
        self.party([1, 3, 4, 5, 6, 50], leads=50)
        one = self.players[2]
        one._is_owner, one._is_near = lambda name: False, lambda name: True
        one._help(self.now + 50, "Eve")
        self.assertFalse(one.helping or one.leave_at)
        self.assertIn("Eve", one.said[-1][1])
        self.assertTrue(one._boss_answers(self.now + 55, "Bob", "no"))
        self.assertFalse(one.helping)
        self.assertEqual(one.said[-1][0], "Eve")
        one._help(self.now + 400, "Eve")
        one.brain = NS(tell=lambda *a, **k: None)
        self.assertTrue(one._boss_answers(self.now + 405, "Bob", "sure"))
        self.assertEqual(one.helping["name"], "Eve")

    def test_a_person_may_kick_and_invite_whom_they_like(self):
        gone, = self.kicked(5)
        gone._notice_kick(self.now + 51)
        self.assertTrue(gone.free)
        gone._notice_kick(self.now + 56)
        self.assertTrue(gone.benched and not gone.team)
        self.assertNotIn(gone, [p for p in self.boss.team if p.free])       # nobody waits for it or asks for it back
        self.assertEqual(gone.said[-1][0], "Bob")
        for later in range(57, 120):
            gone._notice_kick(self.now + later)
        self.assertEqual(len(gone.said), 1)
        self.assertTrue(gone.benched)
        self.assertTrue(gone._back_in("Bob"))                               # Bob changes their mind
        self.assertTrue(gone.free and gone.team)

    def test_kicked_players_come_back_when_the_person_has_left(self):
        gone, = self.kicked(5)
        gone._notice_kick(self.now + 51)
        gone._notice_kick(self.now + 56)
        self.boss._guest_left(self.now + 90, "Bob")
        self.assertTrue(gone.free)

    def test_the_person_kicks_everybody(self):
        gone = self.kicked(1, 3, 4, 5, 6)
        for later in range(51, 80):
            for p in gone:
                p._notice_kick(self.now + later)
        self.assertFalse(self.crew.guests)
        self.assertTrue(all(p.free for p in self.players))

    def test_who_leaves_by_itself_was_not_kicked(self):
        gone, = self.kicked(5)
        gone.led_by = None                                                  # as `send` does
        gone._notice_kick(self.now + 51)
        gone._notice_kick(self.now + 60)
        self.assertFalse(gone.benched)

    def test_the_leader_looks_up_where_the_person_is(self):
        looked, boss = [], self.boss
        boss._gather = boss._follow = lambda now: None
        boss._look_at_map = lambda now: looked.append(boss.following)
        boss.path = []
        self.crew.order = {"kind": "follow", "zone": None, "who": 50, "until": self.now + 100}
        self.assertTrue(boss._attend(0.4))
        self.assertEqual(looked, [50])

    def test_no(self):
        self.flag_seen()
        self.assertTrue(self.boss._answered(self.now, "Bob", "no thanks", 3))
        self.boss._host(self.now + 60)
        self.assertEqual(len(self.boss.said), 2)
        self.assertNotIn(0x06E, self.boss.sent)
        self.assertTrue(all(p.free for p in self.players))

    def flag_seen(self):
        self.boss._host(self.now)
        self.boss._ask_to_join(self.now)

    def test_one_invite_is_enough(self):
        self.flag_seen()
        self.party([1, 3, 4, 5, 6])
        for later in range(8, 100, 2):
            self.boss._host(self.now + later)
        self.assertEqual(self.boss.sent.count(0x06E), 1)
        self.assertTrue(self.players[1].free and not self.crew.guests)
        self.assertEqual(len(self.boss.said), 1)

    def test_keeps_inviting_who_said_yes(self):
        self.flag_seen()
        self.party([1, 3, 4, 5, 6])
        self.assertTrue(self.boss._answered(self.now + 1, "Bob", "yes", 3))
        for later in range(8, 200, 2):
            self.boss._host(self.now + later)
        self.assertGreater(self.boss.sent.count(0x06E), 3)
        self.boss._host(self.now + 302)
        self.assertTrue(self.players[1].free)

    def test_a_call_for_the_whole_group(self):
        for p in self.players:
            p._called(self.now, "Bob", 5)
        self.boss._answer_call(self.now)
        self.assertEqual(self.crew.guests["Bob"]["out"], "AIb")
        self.assertEqual(sum(len(p.said) for p in self.players), 2)     # one makes room, one answers

    def test_yes_while_the_invite_is_coming(self):
        self.boss._called(self.now, "Bob", 5)
        self.boss._answer_call(self.now)
        self.assertTrue(self.boss._on_the_way(self.now, "Bob", 3))
        self.assertFalse(self.boss.helping)
        self.assertFalse(self.boss._on_the_way(self.now, "Eve", 3))

    def test_calling_again_right_after_leaving(self):
        self.boss._called(self.now, "Bob", 5)
        self.boss._answer_call(self.now)
        self.crew.guests["Bob"]["joined"] = True
        self.boss.brain.taken.clear()
        self.boss._called(self.now + 30, "Bob", 5)
        self.boss._answer_call(self.now + 30)
        self.assertFalse(self.crew.guests["Bob"]["joined"])     # invited anew

    def test_a_call_for_two(self):
        for p in self.players:
            p._join_too = lambda now, name, p=p: setattr(p, "helping", {"name": name})
            p._called(self.now, "Bob", 2)
        self.boss._answer_call(self.now)
        self.assertEqual(sum(bool(p.helping) for p in self.players), 2)
        self.assertFalse(self.boss.helping or self.crew.guests)

    def test_never_alone_in_a_party(self):
        loner = self.players[2]
        loner.helping = None
        loner.me.in_party, loner.me.party_others = True, []
        loner._keep_company(self.now)
        self.assertNotIn(0x06F, loner.sent)
        loner._keep_company(self.now + 9)
        self.assertIn(0x06F, loner.sent)
        self.assertFalse(loner.seeking)

    def test_seeking_only_without_a_party(self):
        p = self.players[2]
        p.me.in_party, p.me.party_others = False, []
        p._keep_company(self.now)
        p._keep_company(self.now + 21)
        self.assertTrue(p.seeking)
        self.party([1, 3])
        p.me.in_party = True
        p._keep_company(self.now + 22)
        self.assertFalse(p.seeking)
        self.assertEqual(p.sent.count(0x0DC), 3)                # off, on, off

    def test_only_those_who_were_asked(self):
        self.assertFalse(self.boss._answered(self.now, "Eve", "yes", 3))


if __name__ == "__main__":
    unittest.main()
