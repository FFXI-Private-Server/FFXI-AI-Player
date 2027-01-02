"""What the party does with its time: level, farm things to sell, hunt a notorious monster or do a mission.

When a party of AI players has nothing agreed, the leader asks and everyone votes, each with its own
model. Most votes win; on a tie the leader's choice counts. A person's suggestion always comes first.
"""
import logging
import random
import re
import struct
import time

from .brain import clean
from .grounds import SPREAD_FROM
from .nav import distance

log = logging.getLogger("goals")
PARTY = 4
MINUTES = {"level": 60, "farm": 40, "nm": 40, "mission": 60}
WORDS = {"level": r"\b(level|lvl|exp|xp)", "farm": r"\bfarm", "nm": r"\bnms?\b|notorious|camp", "mission": r"mission|quest"}
FAR = 3                         # how many zones they walk for a camp
STEP_TIME = 5 * 60              # for everyone to do one step of a mission, once they are there

# The first mission of each nation. (what, zone, who or what, how the conversation ends)
# "talk" and "trade" are done by every player, "collect" goes on until each has the item.
MISSIONS = {
    "San d'Oria": dict(name="Smash the Orcish Scouts", level=5, about="get an orcish axe from an orc for each of you, and bring it to Ambrotien", steps=[
        ("talk", "southern_san_doria", "Ambrotien", 0), ("collect", "west_ronfaure", "orcish_axe", 16656), ("trade", "southern_san_doria", "Ambrotien", 16656)]),
    "Bastok": dict(name="The Zeruhn Report", level=3, about="fetch a report from Makarim in the Zeruhn Mines and bring it to Naji in the Metalworks", steps=[
        ("talk", "bastok_mines", "Rashid", 0), ("talk", "zeruhn_mines", "Makarim", 0), ("talk", "metalworks", "Naji", 0)]),
    "Windurst": dict(name="The Horutoto Ruins Experiment", level=8, about="find the broken gizmo in the Inner Horutoto Ruins and report to Hakkuru-Rinkuru", steps=[
        ("talk", "port_windurst", "Janshura-Rashura", 1), ("talk", "port_windurst", "Hakkuru-Rinkuru", 0), ("talk", "inner_horutoto_ruins", "_5c5", 0),
        *[("talk", "inner_horutoto_ruins", gizmo, 0) for gizmo in ("_5cp", "_5cq", "_5cr", "_5cs", "_5ct", "_5cu")], ("talk", "port_windurst", "Hakkuru-Rinkuru", 0)]),
}

# The quest that lets them have a support job, from level 18. Each half of the world has its own.
_DUNES = {"magicked_skull": 538, "damselfly_worm": 537, "crab_apron": 539}
_BUBURIMU = {"wild_rabbit_tail": 542, "cup_of_dhalmel_saliva": 541, "bloody_robe": 540}
ELDER_MEMORIES = dict(name="Elder Memories", steps=[("talk", "selbina", "Isacio", 40), ("collect", "valkurm_dunes", _DUNES, None),
                                                    *[("trade", "selbina", "Isacio", item) for item in _DUNES.values()]])
OLD_LADY = dict(name="The Old Lady", steps=[("talk", "mhaura", "Vera", 40), ("collect", "buburimu_peninsula", _BUBURIMU, None),
                                            *[("trade", "mhaura", "Vera", item) for item in _BUBURIMU.values()]])
SUPPORT_QUEST = {"San d'Oria": ELDER_MEMORIES, "Bastok": ELDER_MEMORIES, "Windurst": OLD_LADY}
SUPPORT_LEVEL = 18


def to_collect(step):
    """{name: number} of what a "collect" step is after."""
    return step[2] if isinstance(step[2], dict) else {step[2]: step[3]}


ORDER = re.compile(r"\b(go|do|start|try|farm|hunt|camp|kill|should|shouldn'?t|lets|let's|time to|want you)\b", re.I)
ASKING = re.compile(r"^\W*(what|which|who|where|when|is|are|how|why|did|have|do you|does)\b", re.I)


def activity_order(text):
    """"go farm some items", "do your missions", "you should hunt an nm": which activity, or None."""
    if ASKING.search(text) or not ORDER.search(text):
        return None
    for kind, words in (("nm", r"\bnms?\b|notorious"), ("mission", r"\b(missions?|quests?)\b"), ("farm", r"\bfarm(ing)?\b|\bmake (some )?(gil|money)\b")):
        if re.search(words, text, re.I):
            return kind
    return None


def most_votes(votes, leader):
    """The option most players chose. The leader's choice settles a tie."""
    counts = {}
    for choice in votes.values():
        counts[choice] = counts.get(choice, 0) + 1
    best = max(counts.values())
    top = [c for c in counts if counts[c] == best]
    return (votes[leader] if votes.get(leader) in top else top[0]), len(top) > 1


def said_choice(words, choice, options):
    """What counts is what it told the party, if that names one other option and not its choice."""
    named = [k for k in options if re.search(WORDS[k], words, re.I)]
    return named[0] if len(named) == 1 and choice not in named else choice


class Goals:
    """The part of Player that decides and does more than leveling."""

    step_tries, step_at, step_talked = 0, 0.0, False

    # ---- what could we do? ----

    def _zones_near(self, most=FAR):
        """[(zones away, zone)] within a few zones that aren't too dangerous."""
        near, world = [], self.world
        for slug in self._hunting_zones():
            if self._team_level() < SPREAD_FROM and slug not in self.c["zones"]:
                continue                # beginners stay in the fields near their city
            if self.crew.tried.get("full " + slug, -9e9) > time.monotonic() - 20 * 60:
                continue
            apart = self.c["atlas"].apart(self.me.zone, world.ids[slug]) if slug != self.nav_zone else 0
            if apart is not None and apart <= most and world.calm(slug, self._team_level() + 4):
                near.append((apart, slug))
        return near

    def _options(self):
        """{kind: {"zone", "what", ...}}: everything the party could sensibly do now."""
        world, prices, level = self.world, self.shops["prices"], self._team_level()
        names, team = self.shops["loot_names"], self._team()
        found = {"level": dict(kind="level", zone=None, what="keep leveling", why="It's the party's main goal")}
        near = self._zones_near()
        farms = [(world.farm_worth(slug, level + 1, prices) / (1 + 0.15 * apart), slug) for apart, slug in near if apart <= 2]
        worth, slug = max(farms, default=(0, None))
        if worth > 5:
            goods = [names.get(i, i.replace("_", " ")) for i in world.best_loot(slug, level + 1, prices)[:3]]
            found["farm"] = dict(kind="farm", zone=slug, what=f"farm in {world.title(slug)} and sell it all on the auction house", why="You'd be after " + ", ".join(goods))
        camps = []
        reach = level + (3 if len(team) >= 5 else 0)
        for apart, slug in near:
            for nm in world.notorious(slug).values():
                pays = max(((prices.get(i, 0) * chance, i) for i, chance in nm["drops"]), default=(0, None))
                if nm["pos"] and nm["level"] <= reach and pays[0] > 100 and self.crew.tried.get(nm["name"], -9e9) < time.monotonic() - 2 * 3600:
                    camps.append((pays[0] / (1 + 0.3 * apart), nm["name"], slug, nm, pays[1]))
        if camps:
            _, name, slug, nm, item = max(camps, key=lambda c: c[0])
            found["nm"] = dict(kind="nm", zone=slug, nm=nm, what=f"camp the NM {name} in {world.title(slug)}",
                               why=f"It's level {nm['level']} and can drop a {names.get(item, item.replace('_', ' '))}, worth about {prices.get(item, 0)} gil")
        mission = MISSIONS.get(self.c["city"])
        if mission and level >= mission["level"] and any(p.memory.get("mission", 0) < len(mission["steps"]) for p in team):
            found["mission"] = dict(kind="mission", zone=None, what=f"do our nation's mission, {mission['name']}", why=f"You'd {mission['about']}. It raises your rank")
        return found

    def _doing(self):
        activity = self.crew.activity if self.team else None
        return activity["kind"] if activity else None

    # ---- the vote ----

    def _decide_next(self, now):
        """The leader's job: when nothing is agreed, put the choice to the party."""
        crew = self.crew
        if crew.company or crew.activity and now < crew.activity["until"]:
            return
        if crew.trip or crew.errand or now < crew.next_decision or (crew.order and crew.order["until"] > now) or len(self._team()) < 2:
            return
        if crew.activity:
            log.info("done with: %s", crew.activity["what"])
            crew.activity = None
            if sum(p._goods_worth() for p in self._team()) >= 300:
                self._town_trip(now, "sell what we found")
                return
        crew.next_decision = now + 120
        if self._begin_support_quest(now):
            return
        options = self._options()
        if len(options) < 2:
            return self._begin(now, options["level"])
        trip = self.new_question(now, "What should we do next?")
        trip.options, trip.votes = options, {}
        crew.trip = trip
        listed = [o["what"] for o in options.values()]
        self._say_to_party(now, "What should we do next: " + ", ".join(listed[:-1]) + f" or {listed[-1]}? Everyone say what you want.", urgency=1)
        log.info("asks what to do next: %s", " / ".join(listed))
        self._open_vote(now, trip, self._team())

    def _choose(self, trip):
        """Asks this player's model which one it wants."""
        options = list(trip.options.items())
        random.shuffle(options)         # small models like whatever comes first
        listed = " ".join(f"{kind}: {o['what']}. {o['why']}." for kind, o in options)
        last = f" Last time you all did this: {self.crew.last_activity}; a change is nice, but it's up to you." if self.crew.last_activity else ""
        needs = "; ".join(what for _, what, _ in self._priorities()[:2])
        needs = f" ({needs})" if needs else ""
        schema = {"type": "object", "required": ["say", "choice"], "properties": {"say": {"type": "string"}, "choice": {"type": "string", "enum": [k for k, _ in options]}}}
        self.brain.ask(self.answers, ("vote", trip), self._persona(to_party=True), self._party_history() + [{"role": "user", "content":
            f"(Your party decides what to do for the next hour. The options are: {listed}{last} Think about what you need most yourself{needs} and what sounds fun to you. "
            "'say' is one short line to the party with what you want to do and why. You can disagree with the others, and don't repeat them. 'choice' is the option you just argued for.)"}], schema, 1)

    def _chosen(self, now, trip, answer):
        choice = answer.get("choice") if isinstance(answer, dict) else None
        if choice not in trip.options:
            choice = self._best_option(trip.options)
        words = self._honest(clean(answer.get("say"), self.name)) if isinstance(answer, dict) else ""
        choice = trip.votes[self.name] = said_choice(words, choice, trip.options)
        if self.crew.trip is trip:
            if not re.search(WORDS[choice], words, re.I):
                words = f"{ {'level': 'leveling', 'farm': 'farming', 'nm': 'NM', 'mission': 'mission'}[choice]} for me. {words}".strip()
            self.outbox.append((now + 0.5, PARTY, None, words))
            self._next_voter(now, trip, random.uniform(2.5, 4))
        log.info("wants: %s", choice)

    def _settle_choice(self, now, trip):
        self.crew.trip = None
        choice, tie = most_votes(trip.votes, self.name) if trip.votes else ("level", False)
        count = sum(v == choice for v in trip.votes.values())
        option = trip.options[choice]
        self._say_to_party(now, f"{'It was a tie, so I decide as leader' if tie else f'{count} of {len(trip.votes)} want that'}: we {option['what']}.", fallback=f"OK, we {option['what']}.")
        self._begin(now, option)

    def _begin(self, now, option):
        crew = self.crew
        crew.activity = option | {"until": now + MINUTES[option["kind"]] * 60, "found": None, "step_since": None}
        crew.last_activity, crew.order = option["what"], None
        if option["kind"] == "nm":
            crew.tried[option["nm"]["name"]] = now
        self.leader.path, self.leader.exit = [], None
        log.info("the party will %s", option["what"])

    def _begin_support_quest(self, now):
        """Once all six jobs are done, the whole party does the support job quest, without a vote. True if there is something left to do."""
        team = self._team()
        if not self.crew.turn[1] or all(p.me.jobs_unlocked & 1 for p in team) or self._team_level() < SUPPORT_LEVEL:
            return False
        quest = SUPPORT_QUEST[self.c["city"]]
        for p in team:
            done = p.memory.get("support", 0) >= len(quest["steps"])
            if p.me.jobs_unlocked & 1:
                p._keep("support", len(quest["steps"]))
            elif done:
                p._keep("support", 0)       # something was missed
        self._say_to_party(now, f"All our jobs are level {self.c['goal_level']}! Now we get everyone a support job. The quest is called {quest['name']}, and we stay together until all of us have it.",
                           (quest["name"],), turns=2)
        self._begin(now, dict(kind="mission", zone=None, task="support", what=f"do the support job quest, {quest['name']}, for all of us", why="Everyone gets a support job"))
        self.crew.activity["until"] = now + 3 * 3600
        return True

    def _quest(self):
        """(where its progress is kept, the mission or quest) the party is doing, or would do."""
        activity = self.crew.activity
        if activity and activity.get("task") == "support":
            return "support", SUPPORT_QUEST[self.c["city"]]
        return "mission", MISSIONS.get(self.c["city"])

    # ---- hunting a notorious monster ----

    def _camp(self, now):
        """The leader at the camp. True while it is dealing with the monster itself or walking to its spot."""
        activity, me = self.crew.activity, self.me
        nm = activity["nm"]
        mob = me.entities.get(nm["id"])
        if mob and mob.hpp > 0 and distance(mob.pos, me.pos) < 60 and mob.claim in (0, me.id, *me.party) and self.skip.get(mob.id, 0) < now:
            if not activity["found"]:
                self._say_to_party(now, f"There it is, {nm['name']} is up! Let's get it.", (nm["name"],), urgency=0)
            activity["found"] = now
            self._engage(now, mob, "the NM we came for")
            return True
        if activity["found"] and now - activity["found"] > 20 and not self._party_target():
            activity["until"] = 0       # beaten, or it got away
            self._remember(f"fought the NM {nm['name']}")
            return True
        if distance(me.pos, nm["pos"]) > 45:
            if not self._go(nm["pos"]):
                if self.world.way(self.nav_zone, self.nav_zone, me.pos, nm["pos"]):
                    self._travel(self.nav_zone, nm["pos"])     # through the next zone, to the other part of this one
                else:
                    activity["until"] = 0
            return True
        return False

    # ---- missions ----

    def _mission_items(self):
        """Things not to sell yet."""
        needed = set()
        for key, quest in (("mission", MISSIONS.get(self.c["city"])), ("support", SUPPORT_QUEST.get(self.c["city"]))):
            if quest and not (key == "support" and self.me.jobs_unlocked & 1):
                needed |= {step[3] for step in quest["steps"][self.memory.get(key, 0):] if step[0] == "trade"}
        return needed

    def _quarry(self):
        """The monsters that drop what somebody in the party still needs."""
        at, step = self._step()
        mine = [p for p in self._team() if p.memory.get(self._quest()[0], 0) == at]
        missing = [name for name, item in to_collect(step).items() if any(item not in p.me.items.values() for p in mine)]
        return set().union(*(self.world.droppers(step[1], name) for name in missing))

    def _step(self):
        """(number, step) the party is at: that of whoever is furthest behind."""
        key, quest = self._quest()
        steps = quest["steps"]
        at = min((p.memory.get(key, 0) for p in self._team()), default=len(steps))
        return (at, steps[at]) if at < len(steps) else (at, None)

    def _lead_mission(self, now):
        """The leader walks the party from step to step. True unless they should be fighting."""
        activity, (at, step) = self.crew.activity, self._step()
        if not step:
            self._say_to_party(now, f"We did it, {self._quest()[1]['name']} is done! Be proud.", urgency=1)
            log.info("the mission is done")
            activity["until"] = 0
            return True
        kind, zone, who, item = step
        if kind == "collect":
            team = [p for p in self._team() if p.memory.get(self._quest()[0], 0) == at]
            if all(i in p.me.items.values() for p in team for i in to_collect(step).values()):
                for p in team:
                    p._did_step(at)
                return True
            return False                # _hunting_ground and _hunt know what to look for
        if not self._travel(zone):
            activity["step_since"] = None
            return True
        spot = self.shops["people"][f"{zone}/{who}"]["pos"]
        if distance(self.me.pos, spot) > 5:
            if not self._go(spot):
                activity["until"] = 0
            return True
        activity["step_since"] = activity["step_since"] or now
        if now - activity["step_since"] > STEP_TIME:
            log.warning("step %d of the mission takes too long", at)
            activity["until"] = 0
        return True

    def _did_step(self, at):
        key = self._quest()[0]
        if self.memory.get(key, 0) == at:
            self._keep(key, at + 1)
            self.step_tries, self.step_talked = 0, False
            self.crew.activity["step_since"] = None

    def _do_step(self, now):
        """Every player: talks to whoever this step is about, once there. True while busy with that."""
        if self._doing() != "mission" or self.crew.trip or self.helping:
            return False
        at, step = self._step()
        key, quest = self._quest()
        if not step or step[0] == "collect" or self.memory.get(key, 0) != at or self.nav_zone != step[1]:
            self.step_tries = 0
            return False
        kind, zone, who, end = step
        person = self.shops["people"][f"{zone}/{who}"]
        if distance(self.me.pos, person["pos"]) > 5:
            if self.leader is not self and distance(self.me.pos, person["pos"]) < 30 and not self.path:
                self._go(person["pos"])
            return False
        self.path = []
        if now < self.step_at:
            return True
        self._face(person["pos"])
        event = self.me.event
        if event:
            entity, index, zone_id, number = event
            ours = entity == person["npc"]
            self.send(0x05B, struct.pack("<IIHHHH", entity, end if ours and kind == "talk" else 0, index, 0, zone_id, number))
            log.info("talked to %s (%d)", who, number)
            self.me.event = self.event_since = None
            self.step_at = now + 2
            if ours:
                self._did_step(at)
            return True
        if self.step_tries >= 3:
            last = at == len(quest["steps"]) - 1
            log.info("%s had nothing to say", who)
            self.step_tries = 0
            if last:
                self._keep(key, 0)          # something was missed: from the start
                self.crew.activity["until"] = 0
            else:
                self._did_step(at)          # done before
            return True
        self.step_tries += 1
        npc = person["npc"]
        if kind == "trade":
            slot = next((s for s, i in self.me.items.items() if i == end), None)
            if slot is None:
                self._keep(key, at - 1)
                return False
            self.send(0x036, struct.pack("<I10I10sHB3x", npc, 1, *[0] * 9, bytes([slot]).ljust(10, b"\0"), npc & 0xFFF, 1))
        else:
            self.send(0x01A, struct.pack("<IHH4I", npc, npc & 0xFFF, 0, 0, 0, 0, 0))
        self.step_at = now + 4
        return True

    def on_treasure(self, now, slot, item):
        """Something dropped. Leaves mission items to those who still need one."""
        needed = item in self._mission_items()
        wanted = self._doing() == "mission" and item in {s[3] for s in self._quest()[1]["steps"] if s[0] == "trade"}
        if (needed and item in self.me.items.values()) or (wanted and not needed):
            self.send(0x042, bytes([slot, 0]))
