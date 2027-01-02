import time
import unittest
from types import SimpleNamespace as NS

from aiplayer.intent import about_rest
from aiplayer.nav import distance
from aiplayer.raising import Raising
from aiplayer.roles import BLM, ENGAGED, MNK, RDM, THF, WAR, WHM, Roles, assign, matching, order_of
from aiplayer.state import Entity, Member

AI = ["[AI]Nara", "[AI]Tomo", "[AI]Popo", "[AI]Sha", "[AI]Kuku"]
JOBS = [WAR, MNK, WHM, BLM, THF]


def names(*jobs):
    return [(n, j, True) for n, j in zip(AI, jobs)]


class Who(unittest.TestCase):
    def test_everyone_has_a_job(self):
        self.assertEqual(assign(names(*JOBS)), {"tank": AI[0], "healer": AI[2], "puller": AI[4]})
        self.assertEqual(assign(names(WAR, WAR, WHM, BLM, RDM))["puller"], AI[4])

    def test_a_person_never_has_to_pull(self):
        found = assign(names(WAR, MNK, WHM) + [("Kbtaru", THF, False)])
        self.assertEqual(found["puller"], AI[1])

    def test_a_person_is_not_put_to_work_unasked(self):
        found = assign([(AI[0], WAR, True), (AI[1], MNK, True), (AI[2], RDM, True), (AI[3], THF, True), (AI[4], BLM, True), ("Kbtaru", WHM, False)])
        self.assertEqual(found, {"tank": AI[0], "healer": AI[2], "puller": AI[3]})
        self.assertEqual(assign(names(WAR, MNK, THF) + [("Kbtaru", WHM, False)])["healer"], "Kbtaru")

    def test_the_tank_pulls_if_nobody_else_can(self):
        found = assign(names(WAR, WHM))
        self.assertEqual((found["tank"], found["puller"]), (AI[0], AI[0]))

    def test_what_a_person_said_goes_first(self):
        found = assign(names(*JOBS) + [("Kbtaru", WAR, False)], {"tank": "Kbtaru", "puller": AI[1]})
        self.assertEqual((found["tank"], found["puller"], found["healer"]), ("Kbtaru", AI[1], AI[2]))
        self.assertEqual(assign(names(*JOBS), {"tank": "Gone"})["tank"], AI[0])


class Words(unittest.TestCase):
    def test_orders(self):
        for text, meant in {
            "i'll tank": ("take", "tank"), "ill pull": ("take", "puller"), "let me heal": ("take", "healer"), "I am the puller": ("take", "puller"),
            "sha you pull": ("give", "puller", AI[3]), "Nara tank please": ("give", "tank", AI[0]),
            "stop pulling": "stop", "dont pull": "stop", "hold pulls": "stop",
            "start pulling": ("pull", None), "pull": ("pull", None), "can someone pull": ("pull", None), "lets pull": ("pull", None), "ready": ("pull", None), "ok im ready": ("pull", None),
            "pull a yag": ("pull", "yag"), "pull that dirt eater please": ("pull", "dirt eater"), "pull more": ("pull", None), "pull crabs and pugils": ("pull", "crabs and pugils"), "pull the crabs, worms or bats please": ("pull", "crabs and worms and bats"), "pull a crab and then rest": ("pull", "crab"),
            "who pulls": "who", "who is pulling?": "who", "whos the tank": "who", "ill heal": ("take", "healer"),
        }.items():
            self.assertEqual(order_of(text, AI), meant, text)

    def test_rest_is_heal_and_a_break_is_town(self):
        for text in ("lets rest", "rest", "no rest is heal", "rest here", "heal up", "need mp", "can we rest?"):
            self.assertEqual(about_rest(text), "rest", text)
        for text in ("stop resting", "get up"):
            self.assertEqual(about_rest(text), "up", text)
        for text in ("lets take a break", "rest in town", "go to town", "the rest of you wait", "are you resting?", "popo heal me", "ill heal"):
            self.assertIsNone(about_rest(text), text)

    def test_which_monster(self):
        here = {1: "Yagudo Initiate", 2: "Dirt Eater", 3: "Goblin Thug", 4: "Yagudo Acolyte"}
        self.assertEqual(set(matching(here, "yag")), {1, 4})
        self.assertEqual(set(matching(here, "yags")), {1, 4})
        self.assertEqual(set(matching(here, "dirt eater")), {2})
        self.assertEqual(matching(here, "crab"), {})
        qufim = {1: "Clipper", 2: "Greater Pugil", 3: "Land Worm", 4: "Seeker Bats", 5: "Acrophies", 6: "Giant Ranger"}
        kinds = {1: "crab", 2: "pugil", 3: "worm", 4: "bat flock", 5: "leech", 6: "gigas"}
        for said, meant in {"crabs": {1}, "crabs and pugils": {1, 2}, "clippers, greater pugils": {1, 2}, "crabs/bats": {1, 4}, "leeches": {5}, "giants": {6}, "fish": {2}, "sheep": set()}.items():
            self.assertEqual(set(matching(qufim, said, kinds)), meant, said)

    def test_other_talk(self):
        for text in ("are you ready?", "not ready", "popo heal me", "nice weather", "lets go to giddeus", "i am low on mp", "what is a tank"):
            self.assertIsNone(order_of(text, AI), text)


class P(Roles):
    def __init__(self, id, name, job):
        self.name, self.said = name, []
        self.me = NS(id=id, job=job, level=10, hpp=100, mpp=100, mp=50, zone=145, dead=False, status=0, speed=5, pos=(0.0, 0.0, 0.0), entities={}, party={}, party_others=[], spells=set())
        self.nav_zone, self.target, self.flight, self.path, self.resting = "here", None, None, [], False
        self.foes, self.foe_on, self.checked, self.skip, self.task = {}, {}, {}, {}, None
        self.last_provoke = self.last_cast = self.casting_until = self.busy_until = 0.0
        self.c, self.shops, self.talking_to = {"ai_names": AI}, {"spells": {}}, {}
        self.nav = NS(walk=lambda a, b: [a, b])
        self.world = NS(hunters=lambda z: {}, monsters=lambda z: {900: "Bee"}, kinds=lambda z: {900: "bee"}, title=str.title)
        self.acted, self.sent, self.outbox = [], [], []
    _people_down = Raising._people_down
    def _alone(self): return False
    def _monster(self, id): return "Bee"
    def _attacked(self, now, actor, target): self.foe_on[actor] = target
    def _foes(self, now): return [self.me.entities[i] for i in self.foes]
    def _face(self, at): pass
    def _say_to_party(self, *a, **k): pass
    def _tell(self, now, who, words, *a): self.said.append(words)
    def _speaks_first(self, text): return self.name == AI[0]
    def _pick_prey(self, now, names, top=99, asked=False, **k): self.top, self.asked, self.names = top, asked, names; return self.me.entities[900]
    def _engage(self, now, mob, why): self.target = mob
    def _go(self, spot): self.path = [spot]; return True
    def send(self, kind, body=b""): self.sent.append(kind)
    def action(self, n, who, *a): self.acted.append(n)
    def _walk(self, dt, stop=0.0):
        to, far = self.path[0], distance(self.me.pos, self.path[0])
        step = min(1, self.me.speed * dt / far) if far else 1
        self.me.pos = tuple(a + (b - a) * step for a, b in zip(self.me.pos, to))
        if step == 1:
            self.path.pop(0)


def party():
    """Five AI players around Kbtaru, level 3, with a monster 30 away."""
    players = [P(i + 1, n, j) for i, (n, j) in enumerate(zip(AI, JOBS))]
    members = [Member(p.me.id, name=p.name, level=10, job=p.me.job) for p in players] + [Member(50, name="Kbtaru", level=3, job=WAR)]
    crew = NS(players=players, order=None, trip=None, guests={"Kbtaru": {"id": 50}})
    mob = Entity(900, 900, pos=(30.0, 0.0, 0.0))
    for p in players:
        p.everyone, p.crew, p.team, p.leader = players, crew, players, players[0]
        p.claims = {"tank": AI[0]}      # Kbtaru is a warrior too
        p.me.party = {m.id: m for m in members}
        p.me.party_others = [m for m in members if m.id != p.me.id]
        p.me.entities = {i: Entity(i, i, player=True) for i in (1, 2, 3, 4, 5, 50) if i != p.me.id} | {900: mob}
    return players, mob


class Camp(unittest.TestCase):
    def setUp(self):
        self.players, self.mob = party()
        self.now = time.monotonic()
        for p in self.players:
            p.new_tasks, p.following, p.no_way_until, p.bound, p.helping = [], 50, 0.0, None, {"name": "Kbtaru"}
            p._new_task = p.new_tasks.append
            p.me.entities[50].pos = (2.0, 0.0, 0.0)

    def hear(self, text):
        for p in self.players:
            self.assertTrue(p._hears_roles(self.now, 4, "Kbtaru", text), text)

    def test_nobody_runs_out_until_someone_is_told_to(self):
        self.hear("camp here")
        for p in self.players:
            self.assertEqual(p.camp["pos"], (2.0, 0.0, 0.0))
            self.assertIsNone(p.following)
            for i in range(60):
                self.assertFalse(p._pull_for_person(self.now + i))
        self.assertIn("Nobody pulls", self.players[0].said[-1])
        self.hear("kuku pull")
        thief = self.players[4]
        self.assertFalse(thief.no_pull)
        self.assertTrue(thief._pull_for_person(self.now + 61))
        self.assertTrue(thief.camp)
        self.assertEqual(thief._camp_spot(), (2.0, 0.0, 0.0))

    def test_in_one_line(self):
        self.hear("camp here, ill pull")
        self.assertEqual(self.players[4].claims["puller"], "Kbtaru")
        self.assertIn("You pull", self.players[0].said[-1])
        self.hear("camp here and kuku pulls")
        self.assertEqual(self.players[4].claims["puller"], AI[4])
        self.assertFalse(self.players[4].no_pull)

    def test_they_wait_for_the_person_who_pulls(self):
        self.hear("camp here ill pull")
        monk = self.players[1]
        person = next(m for m in monk.me.party_others if m.id == 50)
        monk.foes, monk.foe_on = {900: self.now}, {900: 50}
        self.assertTrue(monk._hold(self.now, self.mob))
        person.hpp = 30                                     # in trouble
        self.assertFalse(monk._hold(self.now, self.mob))
        person.hpp, self.mob.pos = 100, (8.0, 0.0, 0.0)     # it is here
        self.assertFalse(monk._hold(self.now, self.mob))

    def test_they_go_back_to_it_and_it_ends(self):
        self.hear("camp here")
        monk = self.players[1]
        monk.me.pos = (40.0, 0.0, 0.0)
        for i in range(60):
            self.assertTrue(monk._at_camp(self.now + i, 0.5))
        self.assertLess(distance(monk.me.pos, (2.0, 0.0, 0.0)), 6)
        monk.nav_zone = "elsewhere"
        self.assertFalse(monk._at_camp(self.now, 0.5))
        self.assertIsNone(monk.camp)
        self.assertTrue(self.players[0]._hears_roles(self.now, 4, "Kbtaru", "break camp"))
        self.assertFalse(self.players[0].no_pull)
        self.assertIsNone(self.players[0].camp)


class Kinds(unittest.TestCase):
    """What Cory said in Qufim on December 31."""

    def setUp(self):
        self.players, self.mob = party()
        self.now = time.monotonic()
        names, kinds = {900: "Clipper", 901: "Greater Pugil", 902: "Land Worm"}, {900: "crab", 901: "pugil", 902: "worm"}
        for p in self.players:
            p.world = NS(hunters=lambda z: {}, monsters=lambda z: names, kinds=lambda z: kinds, title=str.title)
            p.helping, p.bound, p.following = {"name": "Kbtaru"}, None, 50
            p._new_task = lambda kind: None

    def hear(self, text, done=True):
        for p in self.players:
            self.assertEqual(p._hears_roles(self.now, 4, "Kbtaru", text), done, text)

    def test_only_what_was_asked_for_until_told_otherwise(self):
        thief = self.players[4]
        thief.skip = {900: self.now + 600}
        self.hear("pull crabs and pugils")
        self.assertIn("pulls crabs and pugils", self.players[0].said[-1])
        self.assertTrue(thief._pull_for_person(self.now + 1))
        self.assertEqual((set(thief.names), thief.top, thief.asked, thief.skip), ({900, 901}, 11, True, {}))
        thief.pull = None
        self.hear("ready")
        self.assertEqual(thief.wanted, "crabs and pugils")
        self.hear("pull anything")
        self.assertIsNone(thief.wanted)

    def test_a_list_is_enough(self):
        for text in ("clippers and greater pugils", f"{AI[4]} clippers and greater pugils", "sorry clippers", "only crabs please"):
            self.players[4].wanted = None
            self.hear(text)
            self.assertTrue(self.players[4].wanted, text)
        for text in ("clipper", "clippers are crabs?", "thanks", "nice crabs lol", "never mind"):
            self.hear(text, False)

    def test_the_next_puller_knows_too(self):
        self.hear("pull crabs")
        self.hear("sha you pull")
        self.assertEqual(self.players[3].wanted, "crabs")

    def test_waits_when_there_is_none(self):
        thief = self.players[4]
        thief._pick_prey = lambda *a, **k: None
        self.hear("pull pugils")
        for i in range(1, 60):
            self.assertFalse(thief._pull_for_person(self.now + i))
        self.assertEqual([line[3][:36] for line in thief.outbox], ["no pugils close enough right now. i'"])
        self.assertEqual(thief.wanted, "pugils")

    def test_a_person_pulls_and_tanks(self):
        self.hear("never mind ill pull")
        self.hear("and ill tank")
        self.assertEqual((self.players[0]._roles()["puller"], self.players[0]._roles()["tank"]), ("Kbtaru", "Kbtaru"))
        self.hear("clippers and greater pugils", False)


class Pulling(unittest.TestCase):
    def setUp(self):
        self.players, self.mob = party()
        self.tank, self.monk, self.healer, _, self.thief = self.players
        self.now = time.monotonic()

    def waits(self, p, seconds):
        for _ in range(int(seconds * 2)):
            self.now += 0.5
            if p._pull_for_person(self.now):
                return True
        return False

    def test_only_the_puller_once_the_person_stands_still(self):
        self.assertFalse(self.waits(self.tank, 20))
        self.assertFalse(self.waits(self.thief, 6))
        self.assertTrue(self.waits(self.thief, 3))
        self.assertEqual(self.thief.pull["id"], 900)
        self.assertEqual(self.thief.top, 8)         # not too strong for a level 3

    def test_not_while_someone_rests_or_is_hurt(self):
        self.healer.resting = True
        self.assertFalse(self.waits(self.thief, 30))
        self.healer.resting = False
        self.thief.me.party_others[-1].hpp = 40
        self.assertFalse(self.waits(self.thief, 30))

    def test_the_whole_pull(self):
        self.assertTrue(self.waits(self.thief, 9))
        for p in self.players[:4]:
            self.assertTrue(p._hold(self.now, self.mob))    # nobody runs after it
        for _ in range(100):
            self.now += 0.4
            busy = self.thief._pull_step(self.now, 0.4)
            if 0x02 in self.thief.acted and 900 not in self.thief.foes:
                self.thief.foes[900], self.mob.claim = self.now, 5     # it is angry now
            if self.thief.foes:
                self.mob.pos = self.thief.me.pos
            for p in self.players:
                if p is not self.thief:
                    p.foes, p.foe_on = dict(self.thief.foes), {900: 5} if self.thief.foes else {}
            if not busy:
                break
        self.assertLess(distance(self.mob.pos, (0, 0, 0)), 6)
        self.assertIs(self.thief.target, self.mob)
        self.assertFalse(self.tank._hold(self.now, self.mob))       # the tank takes it
        self.assertTrue(self.monk._hold(self.now, self.mob))        # the rest a moment later
        self.monk.me.entities[1].status = ENGAGED
        self.assertFalse(self.monk._hold(self.now, self.mob))

    def test_only_the_tank_goes_to_meet_it(self):
        self.assertTrue(self.waits(self.thief, 9))
        self.thief.pull.update(stage="back", since=self.now)
        self.mob.pos = (8.0, 0.0, 0.0)
        self.assertFalse(self.tank._hold(self.now, self.mob))
        self.assertTrue(self.monk._hold(self.now, self.mob))
        self.monk.me.entities[1].status = ENGAGED
        self.assertFalse(self.monk._hold(self.now, self.mob))

    def test_help_the_puller_when_it_goes_wrong(self):
        self.assertTrue(self.waits(self.thief, 9))
        self.thief.me.hpp = 20
        self.assertFalse(self.monk._hold(self.now, self.mob))

    def test_a_monster_on_someone_else_is_fought(self):
        self.assertTrue(self.waits(self.thief, 9))
        self.monk.foes, self.monk.foe_on = {900: self.now}, {900: 3}
        self.assertFalse(self.monk._hold(self.now, self.mob))

    def test_someone_elses_monster_is_left_alone(self):
        self.assertTrue(self.waits(self.thief, 9))
        self.mob.claim = 77
        self.thief._pull_step(self.now + 1, 0.4)
        self.assertIsNone(self.thief.pull)

    def test_ready_means_now(self):
        self.assertFalse(self.waits(self.thief, 1))
        for p in self.players:
            self.assertTrue(p._hears_roles(self.now, 4, "Kbtaru", "ready"))
        self.assertTrue(self.waits(self.thief, 1))

    def test_what_is_not_there(self):
        self.waits(self.thief, 1)
        self.thief._pick_prey = lambda now, names, **k: self.mob if names else None
        self.thief._hears_roles(self.now, 4, "Kbtaru", "pull a crab")
        self.assertTrue(self.waits(self.thief, 1))      # none live in this area: something else then
        self.assertIsNone(self.thief.wanted)

    def test_resting(self):
        self.players[0].crew.order = {"kind": "rest", "who": 50, "until": self.now + 99, "zone": None}
        self.players[0].crew.trip = 1
        for p in self.players:
            self.assertTrue(p._hears_roles(self.now, 4, "Kbtaru", "lets rest"))
        self.assertEqual(self.tank.crew.order["kind"], "follow")
        self.assertIsNone(self.tank.crew.trip)
        self.assertFalse(self.waits(self.thief, 30))
        for p in self.players:
            p._hears_roles(self.now, 4, "Kbtaru", "ready")
        self.assertTrue(self.waits(self.thief, 1))

    def test_ready_calls_off_town(self):
        self.tank.crew.order = {"kind": "rest", "who": 50, "until": self.now + 99, "zone": None}
        for p in self.players:
            p._hears_roles(self.now, 4, "Kbtaru", "ready")
        self.assertEqual(self.tank.crew.order["kind"], "follow")
        self.assertTrue(self.waits(self.thief, 1))

    def test_pull_means_here_not_a_hunt_elsewhere(self):
        self.tank.crew.order = {"kind": "hunt", "until": self.now + 99, "zone": "giddeus"}
        for p in self.players:
            p._hears_roles(self.now, 4, "Kbtaru", "pull")
        self.assertEqual((self.tank.crew.order["kind"], self.tank.crew.order["who"]), ("follow", 50))
        self.assertTrue(self.waits(self.thief, 1))

    def test_a_hunt_in_this_zone_does_not_stop_the_pulls(self):
        self.tank.crew.order = {"kind": "hunt", "until": self.now + 99, "zone": "here"}
        self.assertTrue(self.waits(self.thief, 9))

    def test_told_to_wait_then_pull(self):
        self.tank.crew.order = {"kind": "stay", "who": 50, "until": self.now + 99, "zone": None}
        self.assertFalse(self.waits(self.thief, 9))
        for p in self.players:
            p._hears_roles(self.now, 4, "Kbtaru", "ready keep pulling")
        self.assertTrue(self.waits(self.thief, 1))

    def test_says_why_not_once(self):
        self.healer.me.mpp = 5
        for p in self.players:
            p._hears_roles(self.now, 4, "Kbtaru", "pull")
        self.assertFalse(self.waits(self.thief, 20))
        self.assertEqual([o[3] for o in self.thief.outbox], ["can't pull yet, [AI]Popo has only 5% magic"])
        self.assertFalse(any(p.outbox for p in self.players if p is not self.thief))
        self.healer.me.mpp = 100
        self.assertTrue(self.waits(self.thief, 1))

    def test_ready_takes_more_risk(self):
        self.healer.me.mpp = 30
        self.assertFalse(self.waits(self.thief, 9))
        for p in self.players:
            p._hears_roles(self.now, 4, "Kbtaru", "ready")
        self.assertTrue(self.waits(self.thief, 1))

    def test_level_sync(self):
        self.assertTrue(self.tank._hears_roles(self.now, 4, "Kbtaru", "im level 10 letslevelsync"))
        self.assertIn("only works from level 10", self.tank.said[0])        # Kbtaru is level 3 here
        self.tank.me.party_others[-1].level = 10
        self.tank._hears_roles(self.now, 4, "Kbtaru", "sync please")
        self.assertIn("OK", self.tank.said[1])
        self.thief.checked, self.thief.skip = {900: 1}, {900: 1}
        self.thief._new_level()
        self.assertEqual((self.thief.checked, self.thief.skip), ({}, {}))

    def test_chased(self):
        self.monk._hears_roles(self.now, 0, "Kbtaru", "Help! I'm being chased by Bee at: (G-7)!")
        self.assertEqual(self.monk.foe_on, {900: 50})

    def test_a_person_hands_out_the_roles(self):
        for p in self.players:
            self.assertTrue(p._hears_roles(self.now, 4, "Kbtaru", "stop pulling"))
        self.assertFalse(self.waits(self.thief, 30))
        for p in self.players:
            p._hears_roles(self.now, 4, "Kbtaru", "tomo you pull")
        self.assertTrue(self.waits(self.monk, 9))
        self.assertFalse(self.waits(self.thief, 9))
        self.assertEqual(len(self.tank.said), 2)
        self.assertFalse(self.tank._hears_roles(self.now, 4, "Stranger", "stop pulling"))


if __name__ == "__main__":
    unittest.main()
