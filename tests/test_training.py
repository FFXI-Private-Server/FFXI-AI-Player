import struct
import time
import unittest
from types import SimpleNamespace as NS

from aiplayer.party import Crew
from aiplayer.player import ENGAGED, HEALING, Player
from aiplayer.state import Entity, Member
from aiplayer.training import BLM, MNK, RDM, THF, WAR, WHM, facing, is_behind, worst

BOOK = {1: dict(name="cure", kind="heal", mp=8, cast=2, jobs={3: 1, 5: 3}), 2: dict(name="cure_ii", kind="heal", mp=24, cast=2.25, jobs={3: 11, 5: 14}),
        159: dict(name="stone", kind="nuke", mp=4, cast=.5, jobs={4: 1, 5: 4}), 23: dict(name="dia", kind="weaken", mp=7, cast=1, jobs={3: 3, 5: 1}),
        230: dict(name="bio", kind="weaken", mp=15, cast=1.5, jobs={4: 10, 5: 10}), 253: dict(name="sleep", kind="sleep", mp=19, cast=2.5, jobs={4: 20, 5: 25}),
        43: dict(name="protect", kind="guard", mp=9, cast=1, jobs={3: 7, 5: 7}), 104: dict(name="enthunder", kind="enchant", mp=12, cast=3, jobs={5: 16})}
MOB = 0x1000007
T = 1000.0


def party(*jobs, level=20):
    """AI players of one team around one monster, which the first of them (the tank) fights."""
    players = []
    for n, job in enumerate(jobs, 1):
        p = Player.__new__(Player)
        p.name, p.me, p.net, p.c = f"[AI]P{n}", None, NS(entered=True, closed=False), {"ai_names": {f"[AI]P{i}" for i in range(1, 7)}, "goal_level": 25}
        p.memory, p.memory_file, p.said, p.sent, p.lines = {}, None, [], [], []
        p.shops = {"spells": BOOK, "scrolls": {}, "sold": {}, "gear": {}, "names": {}}
        p.world, p.nav_zone = NS(hunters=lambda z: {}, monsters=lambda z: {MOB: "Crab", MOB + 1: "Crab"}, notorious=lambda z: {}, spawn_levels=lambda z: {}), "west_ronfaure"
        p.nav = NS(walk=lambda a, b: [a, b], height=lambda at: at[1])
        p.counts, p.falls, p.moving, p.journal = dict(deaths=0), 0, 0, []
        p._reset()
        p.send = lambda kind, body=b"", p=p: p.sent.append((kind, body))
        p._say_to_party = lambda now, meaning, must=(), p=p, **more: p.lines.append((meaning, must, more.get("fallback")))
        players.append(p)
    for n, p in enumerate(players, 1):
        mob = Entity(MOB, 9, claim=1)
        mob.pos, mob.hpp = (0.0, 0.0, 0.0), 80
        entities = {i: Entity(i, i, player=True, name=q.name, status=ENGAGED) for i, q in enumerate(players, 1) if q is not p}
        for e in entities.values():
            e.pos = (1.5, 0.0, 0.0)
        p.me = NS(id=n, name=p.name, index=n, job=jobs[n - 1], level=level, support=0, jobs_unlocked=0, status=ENGAGED, hpp=100, hp=300, mp=200, mpp=100, mp_max=200, tp=0, pos=(1.5, 0.0, 0.0), zone=100, dead=False,
                  entities=entities | {MOB: mob}, items={}, worn={}, spells=set(BOOK), dir=0, speed=5, in_mog_house=False, gil=500, exp=0, exp_next=1000,
                  party={i: Member(i, i, q.name, 100, i == 1, 100, jobs[i - 1], level, hp=300) for i, q in enumerate(players, 1)})
        p.me.party_others = [m for i, m in p.me.party.items() if i != n]
        p.target, p.fight_started, p.foes = mob, T, {MOB: T}
        p.foe_on = {MOB: 1}
    crew = Crew(players, players[0])
    crew.wins = 5
    for p in players:
        type(p).online, p.everyone = property(lambda self: True), players
    return players


def did(p):
    """Its last action: (what, on whom, which)."""
    kind, body = p.sent[-1]
    assert kind == 0x01A, hex(kind)
    who, _, what = struct.unpack_from("<IHH", body)
    return what, who, struct.unpack_from("<I", body, 8)[0]


class Teams(unittest.TestCase):
    def setUp(self):
        self.online = Player.online

    def tearDown(self):
        Player.online = self.online


class Jobs(Teams):
    def test_behind(self):
        for direction in (0, 40, 64, 128, 200):
            x, z = facing(direction)
            self.assertTrue(is_behind((-2 * x, 0, -2 * z), (0, 0, 0), direction))
            self.assertFalse(is_behind((2 * x, 0, 2 * z), (0, 0, 0), direction))
            self.assertFalse(is_behind((2 * z, 0, -2 * x), (0, 0, 0), direction))

    def test_a_warrior_who_does_not_tank_goes_berserk(self):
        tank, other, _ = party(WAR, WAR, WHM)
        self.assertFalse(tank._abilities(T + 5, tank.target, 1.5))
        self.assertFalse(other._abilities(T + 1, other.target, 1.5))        # not before the tank has it
        self.assertTrue(other._abilities(T + 5, other.target, 1.5))
        self.assertEqual(did(other), (0x09, 2, 31))
        self.assertFalse(other._abilities(T + 60, other.target, 1.5))       # once in five minutes

    def test_a_monk_boosts_before_the_weapon_skill(self):
        _, monk, _ = party(WAR, MNK, WHM)
        self.assertFalse(monk._abilities(T + 5, monk.target, 1.5))
        monk.me.tp = 900
        self.assertTrue(monk._abilities(T + 5, monk.target, 1.5))
        self.assertEqual(did(monk)[2], 39)

    def test_a_thief_sneaks_behind(self):
        _, thief, _ = party(WAR, THF, WHM)
        thief.used = {"steal": 9e9}
        self.assertTrue(thief._sneak(T + 5, thief.target, 1.5))             # it stands in front: walks around
        self.assertLess(thief.path[-1][0], -1.5)
        thief.me.pos = (-1.8, 0.0, 0.0)
        thief._sneak(T + 6, thief.target, 1.8)
        self.assertEqual(did(thief), (0x09, 2, 44))
        thief.used, thief.foe_on = {}, {MOB: 2}                             # it looks at the thief: no use
        self.assertFalse(thief._sneak(T + 99, thief.target, 1.8))

    def test_a_healer_out_of_magic_rests_while_the_others_fight(self):
        _, _, healer = party(WAR, MNK, WHM)
        me = healer.me
        me.status, me.pos, me.mpp, me.mp, healer.last_hit = 0, (14.0, 0.0, 0.0), 20, 4, 0
        rests = lambda at: healer._fight(at, .1) or (healer.sent[-1] if healer.sent else None)
        self.assertEqual(rests(T + 10), (0x0E8, struct.pack("<I", 1)))
        me.status, me.mpp, me.mp = HEALING, 45, 90
        healer.sent.clear()
        self.assertIsNone(rests(T + 20))                            # stays down until it has enough
        me.party_others[0].hpp = 48
        self.assertEqual(rests(T + 30), (0x0E8, struct.pack("<I", 2)))     # up for someone in danger
        me.status = 0
        healer._fight(T + 32, .1)
        self.assertEqual(did(healer)[0], 0x03)                      # and heals
        me.party_others[0].hpp, me.status, me.mpp = 100, HEALING, 65
        self.assertEqual(rests(T + 50), (0x0E8, struct.pack("<I", 2)))
        me.status, me.mpp, healer.foe_on, healer.foes = 0, 10, {MOB: me.id}, {MOB: time.monotonic()}
        healer.sent.clear()
        healer._fight(T + 60, .1)
        self.assertNotIn((0x0E8, struct.pack("<I", 1)), healer.sent)       # not while the monster is after it

    def test_a_healer_steps_back_before_it_rests(self):
        _, _, healer = party(WAR, MNK, WHM)
        healer.me.status, healer.me.pos, healer.me.mpp, healer.me.mp, healer.last_hit = 0, (3.0, 0.0, 0.0), 20, 4, 0
        healer._fight(T + 10, .1)
        self.assertTrue(healer.backing)
        self.assertNotIn((0x0E8, struct.pack("<I", 1)), healer.sent)

    def test_nobody_uses_what_their_level_does_not_have(self):
        for job in range(1, 7):
            _, p, _ = party(WAR, job, WHM, level=4)
            p.me.tp, p.me.hpp = 900, 65
            self.assertFalse(p._abilities(T + 5, p.target, 1.5), job)

    def test_a_mage_waits_for_the_tank_and_stops_when_it_is_chased(self):
        _, mage, _ = party(WAR, BLM, WHM)
        self.assertFalse(mage._may_nuke(T + 1, mage.target))
        self.assertTrue(mage._may_nuke(T + 5, mage.target))
        mage.foes, mage.foe_on = {MOB: time.monotonic()}, {MOB: 2}
        self.assertFalse(mage._may_nuke(T + 5, mage.target))

    def test_a_chased_mage_stands_still_until_the_tank_has_it_back(self):
        now = time.monotonic()
        tank, mage, _ = party(WAR, BLM, WHM)
        for p in (tank, mage):
            p.foes, p.foe_on, p.fight_started, p.last_provoke = {MOB: now}, {MOB: 2}, now - 20, now - 99
            p._look_at_magic = lambda now: None
        mage._way_back = lambda spot, far: [(16.0, 0.0, 0.0)]
        mage.me.spells = set()
        for i in range(10):
            mage._fight(now + i * 0.3, 0.3)
        self.assertEqual(mage.me.pos, (1.5, 0.0, 0.0))          # didn't run
        mage.claims = {"tank": mage.name}                       # not without a tank either
        mage._fight(now + 4, 0.3)
        self.assertEqual(mage.me.pos, (1.5, 0.0, 0.0))
        mage.claims = {}
        self.assertFalse(mage._may_nuke(now, mage.target))
        self.assertIs(tank._to_provoke(tank.target, 1.5), tank.target)
        tank._change_habit("save provoke", 1)
        self.assertIs(tank._to_provoke(tank.target, 1.5), tank.target)
        for p in (tank, mage):
            p.foe_on = {MOB: 1}
        self.assertIsNone(tank._to_provoke(tank.target, 1.5))   # it has it: keeps Provoke
        mage.next_back = 0
        for i in range(10):
            mage._fight(now + 5 + i * 0.3, 0.3)
        self.assertGreater(mage.me.pos[0], 5)                   # now it steps back
        self.assertTrue(mage._may_nuke(now, mage.target))

    def test_bound_mages_stay_and_still_heal(self):
        _, healer, _ = party(WAR, WHM, BLM)
        person = Member(50, 50, "Kbtaru", 100)
        healer.me.party[50] = person
        healer.on_chat(T, 3, "[AI]P3", "[AI] bind 50")
        self.assertIsNone(healer.bound)                         # only the server says so
        healer.on_chat(T, 29, "", "[AI] bind 50")
        healer.path = [(9.0, 0.0, 0.0)]
        healer._walk(1.0)
        self.assertEqual((healer.me.pos, healer.path), ((1.5, 0.0, 0.0), []))
        self.assertTrue(healer._follow(T))
        healer.me.party_others[0].hpp = 60
        self.assertTrue(healer._cast(T + 5))
        self.assertEqual(did(healer)[:2], (0x03, 1))
        healer._still_bound()
        self.assertEqual(healer.bound, 50)
        person.zone = 101                                       # they left: it is free again
        healer._still_bound()
        self.assertIsNone(healer.bound)

    def test_the_tank_takes_the_second_monster_off_the_healer(self):
        now = time.monotonic()
        tank, _, _ = party(WAR, BLM, WHM)
        second = Entity(MOB + 1, 10)
        second.pos = (6.0, 0.0, 0.0)
        tank.me.entities[MOB + 1], tank.foes, tank.foe_on = second, {MOB: now, MOB + 1: now}, {MOB: 1, MOB + 1: 3}
        self.assertIs(tank._to_provoke(tank.target, 1.5), second)

    def test_the_second_monster_is_put_to_sleep(self):
        _, mage, _ = party(WAR, BLM, WHM)
        second = Entity(MOB + 1, 10)
        second.pos = (3.0, 0.0, 0.0)
        mage.me.entities[MOB + 1], mage.foes = second, {MOB: T + 5, MOB + 1: T + 5}
        self.assertTrue(mage._cast(T + 5))
        self.assertEqual(did(mage), (0x09, 2, 75))      # Elemental Seal first, so that it works
        mage._cast(T + 7)
        self.assertEqual(did(mage), (0x03, MOB + 1, 253))
        mage._cast(T + 20)
        self.assertNotEqual(did(mage)[2], 253)          # it sleeps already

    def test_protect_goes_to_the_tank_first_and_not_in_town(self):
        tank, healer, _ = party(WAR, WHM, BLM)
        healer.target, healer.me.status, healer.foes = None, 0, {}
        got = []
        for i in range(4):
            if healer._cast(T + 10 + i * 10):
                got.append(did(healer)[1:])
        self.assertEqual(got, [(1, 43), (3, 43), (2, 43)])
        healer.buffed, healer.world = {}, NS(hunters=lambda z: {}, monsters=lambda z: {})
        self.assertFalse(healer._cast(T + 90))

    def test_bio_does_not_undo_dia(self):
        _, mage, _ = party(WAR, BLM, WHM)
        self.assertEqual(mage._useful([230]), [])
        mage.me.party_others, mage.me.spells = [], {230}
        self.assertEqual(mage._useful([230]), [230])


class Learning(Teams):
    def test_who_hears_about_it(self):
        slips = [(T, "a", "hate")] * 3 + [(T, "b", "let fall")] * 2
        self.assertEqual(worst(slips, {}, T + 10), ("b", "let fall"))
        self.assertEqual(worst(slips, {("b", "let fall"): T}, T + 10), ("a", "hate"))
        self.assertIsNone(worst(slips[:2], {}, T + 10))
        self.assertIsNone(worst(slips, {}, T + 3600))

    def test_pulling_the_monster_off_the_tank_is_noticed_once_a_fight(self):
        tank, mage, healer = party(WAR, BLM, WHM)
        for _ in range(3):
            mage._hit_by(T + 5, mage.target)
        healer._hit_by(T + 5, healer.target)
        self.assertEqual([s[1:] for s in tank.crew.slips], [(mage.name, "hate"), (tank.name, "lost hate")])

    def test_is_teased_learns_and_is_praised(self):
        tank, mage, healer = party(WAR, BLM, WHM)
        for p in (tank, mage, healer):
            p.target, p.foes = None, {}
        tank.crew.slips.extend([(T, mage.name, "hate")] * 3)
        before = mage._habit("patience")
        tank._review(T + 10)
        said = tank.lines + healer.lines
        self.assertEqual((len(said), mage.lines), (1, []))      # a teammate says it, and not to itself
        self.assertEqual(said[0][1], (mage.name,))
        self.assertGreater(mage._habit("patience"), before)
        self.assertIn("habits", mage.memory)
        tank._review(T + 30)
        self.assertEqual(len(tank.lines + healer.lines), 1)     # no nagging
        tank._review(T + 500)
        self.assertEqual(sum("got better" in line[0] for line in tank.lines + healer.lines), 1)

    def test_habits_belong_to_a_job_and_have_limits(self):
        _, healer, _ = party(WAR, WHM, BLM)
        for _ in range(20):
            healer._change_habit("cure at", 4)
        self.assertEqual(healer._habit("cure at"), 88)
        healer.me.job = RDM
        self.assertEqual(healer._habit("cure at"), 75)

    def test_a_fall_is_the_healers_if_it_had_magic_left(self):
        tank, healer, _ = party(WAR, WHM, BLM)
        tank._look_at_fall(T)
        healer.me.mpp = 3
        tank._look_at_fall(T)
        self.assertEqual([s[1:] for s in tank.crew.slips], [(healer.name, "let fall"), (healer.name, "dry")])

    def test_a_person_is_never_judged(self):
        tank, mage, _ = party(WAR, BLM, WHM)
        tank._slip(T, "Kbtaru", "hate")
        self.assertFalse(tank.crew.slips)

    def test_knows_what_it_needs(self):
        _, mage, _ = party(WAR, BLM, WHM)
        mage.shops = mage.shops | {"sold": {4861: 2500}, "scrolls": {4861: 253}, "names": {4861: "Scroll of Sleep"}}
        mage.me.spells, mage.me.spells_known = {159}, True
        most = mage._priorities()[0]
        self.assertIn("2000 more gil for a Scroll of Sleep", most[1])
        self.assertEqual(mage._best_option({"level": 1, "farm": 1}), "farm")
        self.assertEqual(mage._best_option({"level": 1}), "level")


if __name__ == "__main__":
    unittest.main()
