import time
import unittest
from types import SimpleNamespace as NS

from aiplayer.player import LONGEST_WAIT, Player
from aiplayer.state import Entity, Member


def leader(missing_zone=2, trip=None, order=None):
    p = Player.__new__(Player)
    p.name, p.path, p.nav_zone, p.last_invite, p.said = "[AI]Nara", [], "giddeus", 1e12, []
    p.c = {"ai_names": ["[AI]Nara", "[AI]Kuku"], "home": "windurst_woods"}
    p.me = NS(id=1, zone=1, pos=(0, 0, 0), party={1: 0, 2: 0}, party_others=[], in_mog_house=False, entities={})
    p._back_from_errand = lambda now: None
    p._guests_missing = lambda: []
    p._job_due = lambda: False
    p._say_to_party = lambda now, words, *a, **k: p.said.append(words)
    other = NS(name="[AI]Kuku", free=True, busy=False, resting=False, _waits_for_escort=lambda: False, _job_due=lambda: False,
               me=NS(id=2, zone=missing_zone, pos=(90, 0, 0), in_mog_house=False, dead=False, hpp=100, party_others=[1], event=None))
    p.helping = None
    p.crew = NS(players=[p, other], away=None, moogle=None, waiting_since=None, trip=trip, order=order, slips=[], guests={"Kbtaru": {"out": None}})
    return p


class Waiting(unittest.TestCase):
    def test_waits_says_so_and_gives_up(self):
        p = leader()
        self.assertTrue(p._gather(100))
        self.assertTrue(p._gather(120))
        self.assertTrue(p._gather(130))
        self.assertEqual(len(p.said), 1)
        self.assertIn("[AI]Kuku", p.said[0])
        self.assertFalse(p._gather(101 + LONGEST_WAIT))

    def test_goes_when_a_person_says_so(self):
        for kind in ({"trip": NS(going=True, person="Kbtaru")}, {"order": {"kind": "rest", "zone": None, "until": time.monotonic() + 99}}):
            self.assertFalse(leader(**kind)._gather(100))
            self.assertTrue(leader(missing_zone=1, **kind)._gather(100))     # only a moment for someone right here

    def test_their_own_trips_wait(self):
        self.assertTrue(leader(trip=NS(going=True, person=None))._gather(100))


class NewOrders(unittest.TestCase):
    def test_an_order_ends_following(self):
        """"follow me" and then "take a break in town": the leader once stayed with the person forever."""
        p = leader(order={"kind": "rest", "zone": None, "who": 50, "until": time.monotonic() + 99})
        p.me.entities, p.me.event, p.me.dead, p.me.status = {50: Entity(50, 50, player=True)}, None, False, 0
        p.following, p.falls, p.target, p.pull, p.flight = 50, 0, None, None, None
        p.leaving_since = p.breath_until = p.busy_until = p.plan_until = p.next_map = 0.0
        p.plan, p.dead_since, p.nav, went = "hunt", None, None, []
        yes, no = (lambda *a, **k: True), (lambda *a, **k: False)
        for name in ("_watch_people", "_in_danger", "_tidy", "_cast", "_alone", "_party_target", "_rest", "_raise_need", "_pool", "_forget_roles", "_pull_for_person",
                     "_see_seller", "_raise_fallen", "_change_jobs", "_shop", "_do_step", "_gather", "_look_at_map", "_waits_for_escort", "_lead_trip", "_escort", "_wait_for_person", "_wander"):
            setattr(p, name, no)
        p.asked_to_vote, p._equip, p.crew.leader = None, yes, p
        p._travel = lambda slug, goal=None: went.append(slug)
        type(p)._act(p, 100.0, 0.4)
        self.assertEqual(went, ["windurst_woods"])


class Mages(unittest.TestCase):
    def test_only_stands_back_behind_someone(self):
        p, mob = leader(), Entity(900, 900, pos=(3.0, 0, 0))
        p.me.party_others = [Member(2)]
        self.assertFalse(p._someone_in_front(mob))
        p.me.entities = {2: Entity(2, 2, pos=(4.0, 0, 0), player=True)}
        self.assertFalse(p._someone_in_front(mob))
        p.me.entities[2].status = 1
        self.assertTrue(p._someone_in_front(mob))


class LoggingOut(unittest.TestCase):
    def out(self, people=1, lead=True, all_go=True):
        p = leader()
        p.stopping, p.sent, p.net = True, [], NS(closed=False)
        p.crew.players[1].stopping, p.crew.players[1].online = all_go, True
        p.me.party = {1: Member(1, name=p.name, leader=lead), 2: Member(2, name="[AI]Kuku")}
        p.me.party_others = [p.me.party[2]] + [Member(50 + i, name=f"Person{i}") for i in range(people)]
        p.send = lambda kind, body=b"": p.sent.append(kind)
        p._out_of_party()
        return p.sent

    def test_leader_breaks_it_up(self):
        self.assertEqual(self.out(), [0x070])
        self.assertEqual(self.out(people=0), [0x070])

    def test_others_leave(self):
        self.assertEqual(self.out(lead=False), [0x06F])
        self.assertEqual(self.out(people=2), [0x06F])      # they keep their party
        self.assertEqual(self.out(all_go=False), [0x06F])
