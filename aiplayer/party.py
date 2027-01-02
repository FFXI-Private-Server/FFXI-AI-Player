"""Who plays with whom, and what the party does when a person asks for something.

The AI players normally form one party. A person comes first: when one needs a party, an AI player
leaves the others to help and returns when that is over. Alone, it flags itself as looking for a
party and hunts by itself until someone invites it.

When a person tells one of them what the party should do, it passes that on, everyone votes, the
leader breaks a tie, and the person hears the outcome.
"""
import itertools
import json
import logging
import random
import re
import struct
import time
from collections import deque
from pathlib import Path

from .brain import clean
from .guests import BIG_GROUP
from .intent import about_others
from .names import PREFIX, mentions
from .jobs import swaps_of, turn_of

log = logging.getLogger("party")
SAY, SHOUT, TELL, PARTY = 0, 1, 3, 4
WAIT_FOR_INVITE = 300
ORDER_TIME = {"hunt": 45 * 60, "rest": 10 * 60}
NEEDS_PARTY = re.compile(r"\b(lfg|lfp|lfm|(looking for|need|want|anyone for|any) (an? |some |more )?(party|group|members?|healer|tank|help|whm|war|mnk|blm|rdm|thf)|"
                         r"(want|wanna) (to )?party)\b", re.I)
JOB_WORDS = {1: r"war|warrior|tank", 2: r"mnk|monk", 3: r"whm|white mage|healer|heals?", 4: r"blm|black mage|nuker", 5: r"rdm|red mage", 6: r"thf|thief"}


PARTY_SIZE = 6
ERRAND_TIME = 20 * 60
WAR, WHM, RDM, PLD, BRD, NIN = 1, 3, 5, 7, 10, 13
CURES = {1, 2, 3, 4, 5, 6}              # Cure to Cure VI


def can_fight_on(players):
    """Whether these (job, known spells) include a tank, a healer and someone who deals damage: three different players."""
    def roles(job, spells):
        yield "tank" if job in (WAR, PLD, NIN) else ""
        yield "healer" if job in (WHM, RDM) and CURES & set(spells) else ""
        yield "damage" if job not in (WHM, RDM, PLD, BRD) else ""
    able = [set(roles(*p)) for p in players]
    return any("tank" in a and "healer" in b and "damage" in c for a, b, c in itertools.permutations(able, 3))


def answer_invite(kind, name, ai_names, crew_names, in_party, helping, near, open_to_people=True):
    """(accept, reason for declining). Parties of up to six only, never alliances, and only with whoever is nearby."""
    if kind != 0:
        return False, "alliance"
    if in_party:
        return False, "in a party"
    if name in ai_names:
        return name in crew_names and not helping, "not my group"
    if helping and helping != name:
        return False, "helping someone else"
    if not open_to_people:
        return False, "not allowed"
    return near or helping == name, "too far"


FAR_TIME = 300          # seconds until it leaves someone who is far away and doesn't answer


class Crew:
    """The AI players as a group, and everything they have agreed on."""

    def __init__(self, players, first_leader=None):
        if len(players) > PARTY_SIZE:
            raise ValueError(f"A group can have {PARTY_SIZE} players at most, not {len(players)}: {', '.join(p.name for p in players)}")
        self.players, self.first_leader = players, first_leader
        self.swaps = swaps_of(min(p.name for p in players)) if len(players) == PARTY_SIZE else {}
        self.captain = None             # who made a person the party's leader, and leads the AI players since
        self.trip = None                # the open question or shopping trip
        self.errand = None              # the trip of one player who went shopping alone
        self.next_errand = 0.0
        self.fetching = None            # who the leader is picking up in town
        self.warned = None              # the zone it advised the owner against
        self.told = None                # (what, when): the owner's last order
        self.goal = None                # (player, item) they are saving for
        self.activity = self.last_activity = None    # what the party voted to do, see goals.py
        self.tried, self.next_decision = {}, 0.0
        self.slips, self.told_off, self.praised, self.next_advice = deque(maxlen=60), {}, {}, 0.0      # see training.py
        self.moogle, self.moogle_since = None, 0.0   # where they all go to change jobs, see jobs.py
        self.order = None               # {"kind", "zone", "until"}: what a person talked them into
        self.wins, self.waiting_since = 0, None
        self.next_sale = self.next_trip = self.next_saving = self.next_chat = self.next_reaction = 0.0
        self.offered = {}               # people who were offered help -> when
        self.asking = {}                # people who were asked to join and haven't answered -> when
        self.guests = {}                # people in the party, or about to be: name -> see guests.py
        for p in players:
            p.crew = self

    @property
    def away(self):
        """The one player who is off shopping alone, or None."""
        if not self.errand:
            return None
        p = next((p for p in self.players if p.name == self.errand.asker), None)
        # Between two zones it isn't "free" for a moment, but still on its way
        if not p or not p.online or p.busy or p is self.leader or time.monotonic() - self.errand.asked > ERRAND_TIME:
            self.errand = None
            return None
        return p

    @property
    def company(self):
        """Whether a person is in the party. They decide then, so there is nothing to vote on."""
        return any(g["joined"] for g in self.guests.values())

    @property
    def turn(self):
        """(which of the six jobs they are leveling, all of them done?). (None, False) until everyone's levels are known."""
        if not all(p.me and p.me.jobs_unlocked and p.c.get("job") for p in self.players):
            return None, False
        return turn_of([(p.c["job"], p.me.jobs) for p in self.players], self.players[0].c["goal_level"], self.swaps)

    @property
    def leader(self):
        """Whoever the server says leads; before there is a party, the one from the config."""
        free = [p for p in self.players if p.free]
        leading = [p for p in free if len(p.me.party) > 1 and p.me.id in p.me.party and p.me.party[p.me.id].leader]
        if leading:
            return max(leading, key=lambda p: len(p.me.party))
        if self.company:
            # A person leads. One of those who are with them still has to speak for the AI players
            people = {g["id"] for g in self.guests.values() if g["joined"]}
            there = [p for p in free if people & set(p.me.party)]
            if there:
                return next((p for one in (self.captain, self.first_leader) for p in there if p is one), there[0])
        if self.first_leader in free or not free:
            return self.first_leader or self.players[0]
        return free[0]


class Partying:
    """The part of Player that joins, leaves and speaks for a party."""

    crew = None
    helping = None                      # {"name", "since", "joined", "alone"}: the person it plays with
    seeking = None                      # the looking-for-party flag; None: not known, so it gets sent
    unpartied_since = apart_since = lone_since = None
    everyone = ()                       # all AI players, of every group
    leave_at = report = offer = far_since = None
    led_by = None                       # the person who leads its party. Forgotten when it leaves by itself
    kicked_since = None

    @property
    def online(self):
        return bool(self.me and self.net and not self.net.closed)

    @property
    def benched(self):
        """It made room for a person, or they took it out of the party."""
        return any(self.name == g["out"] or self.name in g.get("sent", ()) for g in self.crew.guests.values())

    @property
    def busy(self):
        """Not playing with its group now."""
        return bool(self.helping or self.benched)

    @property
    def free(self):
        """Online, not off helping a person and not making room for one."""
        return bool(self.online and self.net.entered and not self.busy)

    @property
    def team(self):
        """The AI players it plays with, or nobody while it helps a person or makes room for one.
        A loner is a team of one: it decides for itself, with the same shopping, selling and job rounds."""
        return self.crew.players if (len(self.crew.players) > 1 or self.c.get("alone")) and not self.busy else []

    @property
    def grouped(self):
        """Plays with other AI players now."""
        return len(self.team) > 1

    @property
    def leader(self):
        return self.crew.leader

    # ---- people first ----

    def _help(self, now, name, allowed=False):
        """Leaves the AI party for a person."""
        if self.helping and self.helping["name"] == name:
            if not self.me.party_others:
                self.helping["since"] = now
            return
        if self.helping:
            return self._tell(now, name, f"I'm already playing with {self.helping['name']}, but the others may be free.", (self.helping["name"],))
        if not self._is_near(name):
            here = self._where()
            return self._tell(now, name, f"You're too far away for me to join you. I'm in {here}: come closer and ask again.", (here, "far"))
        boss = self._boss()
        if boss and boss.name != name and not allowed and not self._is_owner(name):
            self._tell(now, name, f"I'm in a party with {boss.name}, who decides. I'll ask.", (boss.name,))
            return self._ask_boss(now, f"joining {name}", 300, f"{name} wants you to come and play with them. Is it OK if you leave the party?", (name,), f"{name} wants me to join them. ok if i go?",
                                  lambda now: self._help(now, name, allowed=True), lambda now: self._tell(now, name, "Sorry, my party needs me right now.", ()))
        if self.me.party_others:
            self._say_to_party(now, f"{name} needs a party, so I'm leaving to help them. Carry on without me, I'll be back.", (name,), urgency=0)
            self.leave_at = now + 6
        self.crew.asking.pop(name, None)        # they have company now
        self.brain.tell("note", key=f"helped {name}", seconds=180)
        self.helping = {"name": name, "since": now, "joined": False, "alone": None}
        self._remember(f"went to help {name}")
        self._tell(now, name, "I'm free to join you now. Send me a party invite.", ("invite",))

    def _too_far(self, zone):
        """More than a few zones away, or somewhere it can't walk to."""
        steps = self.c["atlas"].apart(self.me.zone, zone) if zone else None
        return steps is None or steps > self.c.get("max_zones_apart", 3)

    def _is_near(self, name):
        """In sight, or in a zone it can walk to that is not too many zones away."""
        if any(e.player and e.name == name for e in self.me.entities.values()):
            return True
        zone = self.c["whereabouts"].zone(name)
        return zone in self.world.slugs and not self._too_far(zone)

    def _keep_company(self, now):
        """Each tick: leave when it is time to, notice when helping is over, set the looking-for-party flag."""
        me = self.me
        if self.leave_at and now > self.leave_at:
            self.leave_at = None
            if me.party_others:
                self.send(0x06F, bytes(4))
        self._back_with_boss(now)
        self._notice_kick(now)
        people = [m for m in me.party_others if m.name and m.name not in self.c["ai_names"]]
        if self.helping and not self.leave_at:
            h = self.helping
            if h["joined"]:
                # Zone 0 means the same zone as this one
                gone = bool(people) and not self.task and not self.solo and not self._job_due() and all(m.zone and m.zone != me.zone and self._too_far(m.zone) for m in people)
                self.far_since = (self.far_since or now) if gone else None
                if gone and now - self.far_since > 60:
                    def stay(now):
                        self.far_since = now + 1800
                    self._ask_boss(now, "going back", 600, "they are too many zones away for you to follow. Should you go back to your own group, or wait for them?", (), "you're really far away. should i head back to my group or wait?",
                                   lambda now: setattr(self, "far_since", now - 9999), stay, answer_time=FAR_TIME)
                if gone and now - self.far_since > FAR_TIME:
                    self.far_since = None
                    self._say_to_party(now, "You are too many zones away for me now, so I'm leaving the party and going back to my group. It was fun!", (), urgency=0)
                    self.leave_at = now + 6
                    h["alone"] = now
                h["alone"] = None if people else h["alone"] or now
                if people:
                    h["net"] = self.net
                dropped = h.get("net") not in (None, self.net)      # it lost the connection, and with that its place in the party
                if dropped and h["alone"] and now - h["alone"] > 5 and not h.get("asked"):
                    h["asked"] = True
                    self._tell(now, h["name"], "Sorry, I lost the connection and dropped out of your party. Invite me again and I'm back with you.", None)
                if h["alone"] and now - h["alone"] > (WAIT_FOR_INVITE if dropped else 20):
                    log.info("done helping %s", h["name"])
                    self.send(0x06F, bytes(4))      # even when alone: a party of one would block the others' invites
                    self.helping = self.following = self.task = self.solo = None
            elif now - h["since"] > WAIT_FOR_INVITE:
                self._tell(now, h["name"], "I didn't get an invite, so I'm going back to my group. Tell me if you still want me to come.")
                self.helping = self.following = None
        if self.team and me.party_others and not self._person_leading() and self.leader is not self and self.leader.me and self.leader.me.id not in me.party:
            # Two half parties: the smaller one breaks up, and the leader invites its members
            self.apart_since = self.apart_since or now
            if now - self.apart_since > 20:
                self.send(0x06F, bytes(4))
                self.apart_since = None
        else:
            self.apart_since = None
        if me.in_party and not me.party_others:
            # The server keeps a party going with one member left: it must not stay behind as the leader of nobody
            self.lone_since = self.lone_since or now
            if now - self.lone_since > 8:
                log.info("leaving a party with nobody else in it")
                self.send(0x06F, bytes(4))
                self.lone_since = None
        else:
            self.lone_since = None
        self.unpartied_since = None if me.party_others or me.in_party else self.unpartied_since or now
        seeking = bool(self.unpartied_since and now - self.unpartied_since > 20)
        if seeking != self.seeking:
            self.seeking = seeking
            self.send(0x0DC, struct.pack("<B11xB3x", 1, 1 if seeking else 2))
            if seeking:
                log.info("looking for a party")

    def _notice_kick(self, now):
        """A person who leads may take anyone out and invite whom they like. It plays by itself then, until they leave or want it back."""
        me = self.me
        for name, g in list(self.crew.guests.items()):
            if self.name in g.get("sent", ()):
                # With none of the group left in there, nobody else sees the person go
                if any(p.free and g["id"] in p.me.party for p in self.crew.players):
                    self.kicked_since = None
                else:
                    self.kicked_since = self.kicked_since or now
                    if now - self.kicked_since > 15:
                        self.kicked_since = None
                        self._guest_left(now, name)
                return
        self.kicked_since = self.kicked_since if self.led_by and not me.party_others else None
        if me.party_others:
            boss = self._person_leading() if self.team else None
            self.led_by = (boss, self.net) if boss else None
        elif self.led_by:
            boss, net = self.led_by
            g = self._guest(boss)
            if not g or net is not self.net:            # it was gone for a moment itself: the others ask for a new invite
                self.led_by = self.kicked_since = None
                return
            self.kicked_since = self.kicked_since or now
            if now - self.kicked_since > 4:
                self.led_by = self.kicked_since = None
                log.info("%s took it out of the party", boss)
                g.setdefault("sent", set()).add(self.name)
                if self.told_by:
                    self.told_job = None
                self.told_by, self.following, self.path, self.exit = None, None, [], None
                self._tell(now, boss, "No hard feelings! Invite me again if you want me back.", ("invite",))

    def _back_in(self, name):
        """The person wants it in the party again, with its group. False if it wasn't theirs before."""
        g = self.crew.guests.get(name)
        if not g or not g["joined"] or self.helping:
            return False
        if g["out"] == self.name:
            g["out"] = None
        g.get("sent", set()).discard(self.name)
        self.kicked_since = None
        return True

    def _wait_for_person(self, now):
        """While waiting for the invite: stay near the person if they are around."""
        if self.helping and not self.helping["joined"]:
            who = next((e for e in self.me.entities.values() if e.player and e.name == self.helping["name"]), None)
            self.following = who.id if who else None

    def _offer_help(self, now, name, text):
        """Someone nearby is looking for a party: one suitable AI player offers to join."""
        crew = self.crew
        if now - crew.offered.get(name, -999) < 300 or name in crew.guests or name in crew.asking:
            return
        free = [p for p in crew.players if p.free and p.me.zone == self.me.zone]
        if not free:
            return
        crew.offered[name] = now
        wanted = [p for p in free if re.search(rf"\b({JOB_WORDS.get(p.me.job, '-')})\b", text, re.I)]
        one = random.choice(wanted or [p for p in free if p is not crew.leader] or free)

        def offer(now):
            one.offer = (name, text)
        # Everyone who heard it bids. Those who play alone or in pairs first: then no party has to do without somebody
        self.brain.bid(self.answers, offer, f"help {name}", [len(crew.players) >= BIG_GROUP, not wanted, random.random()], unless=[f"helped {name}"])

    # ---- passing on what a person wants ----

    def _pass_idea_on(self, now, idea, zone, person, channel):
        """Puts a person's idea to the vote. Returns what has to be said to them, and the words that must be in it."""
        crew, leader = self.crew, self.leader
        option = leader._options().get(idea) if idea in ("nm", "farm", "mission") else None
        if idea in ("nm", "farm", "mission") and not option:
            return self._no_option(idea), None
        slug = self._titles().get(zone)
        if idea == "hunt" and slug == self.nav_zone and not crew.trip:
            return f"That's where we are now: {zone}. Come and say hello!", (zone,)
        if crew.trip:
            return "We're in the middle of another decision or trip right now. Ask me again in a few minutes.", None
        what = option["what"] if option else self._what_to_do(idea, slug)
        crew.trip = trip = self.new_question(now, f"{person} suggests that we {what}.")
        trip.idea, trip.zone, trip.person, trip.channel, trip.what = idea, slug, person, channel, what
        trip.votes, trip.voters, trip.option = {}, 0, option
        self._say_to_party(now, f"{person} says we should {what}. Let's vote on it.", (person,), urgency=0)
        self._open_vote(now, trip, self._team())
        log.info("passed on to the party: %s", trip.reason)
        if leader is self:
            return f"I'm the party leader. I'm asking the others now whether we should {what}, and we'll vote.", ("leader", "vote")
        return f"I passed that on to {leader.name}, our party leader. The party will vote on whether to {what}.", (leader.name, "leader")

    # ---- the server owner ----

    def _is_owner(self, name):
        """The name alone isn't proof: a character called that has to be on the owner's account.
        Without such a character, the message can only come from the owner's page on the website."""
        if not self.c.get("owner") or name != self.c["owner"]:
            return False
        return self.c["whereabouts"].account(name) in (0, self.c.get("owner_account") or 0)

    def _obey(self, now, kind, zone, owner):
        """What the owner says happens without a vote. Returns the answer, and the words that must be in it."""
        crew, leader = self.crew, self.leader
        slug = self._titles().get(zone)
        option = leader._options().get(kind) if kind in ("nm", "farm", "mission") else None
        if kind in ("nm", "farm", "mission") and not option:
            return self._no_option(kind), None
        if kind == "hunt" and crew.warned != slug and slug != self.nav_zone:
            way = self.world.way(self.nav_zone, slug, self.me.pos) if self.nav_zone else ()
            if way is None:
                return f"I'd like to, but I don't know a way to {zone} from here.", (zone,)
            against = [self._judge(slug)[0]] if self._judge(slug)[1] else []
            against += [f"it's a {len(way)} zone walk, through {', '.join(self.world.title(line[2]) for line in way[1:-1][:3])}"] if len(way) > 4 else []
            if against:
                crew.warned = slug
                return f"I don't think {zone} is a good idea: {' and '.join(against)}. Tell me again if you're sure, and we'll go.", (zone,)
        what = option["what"] if option else self._what_to_do(kind, slug)
        title = f"{owner}, the server owner," if self._is_owner(owner) else owner
        if crew.told and crew.told[0] == what and now - crew.told[1] < 60:
            return f"Yes, {leader.name} already has us on it: we {what} now.", (leader.name,)
        crew.told = (what, now)
        for p in crew.players:
            p.asked_to_vote = None
        trip = self.new_question(now, f"{title} told us to {what}")
        trip.idea, trip.zone, trip.person, trip.what, trip.votes, trip.option = kind, slug, owner, what, {}, option
        crew.trip = None
        self._carry_out(now, trip)
        log.info("%s's order: %s", owner, what)
        self._say_to_party(now, f"{title} told us to {what}. {leader.name} leads the way.", (owner,), urgency=0)
        if leader is self:
            return f"Yes, I'm on it: we {what} now.", None
        return f"Yes! I told {leader.name}, who leads the way, and we {what} now.", (leader.name,)

    def _give_as_told(self, now, owner, channel, name, amount):
        """The owner wants gil to go to one of the AI players."""
        other = next((p for p in self.everyone if p.name == name), None)
        if name == self.name:
            wants = [(self.shops["sold"][i], self.shops["names"].get(i)) for _, i, kind in self._wants() if kind == "scroll"]
            needs = f" The {wants[0][1]} costs {wants[0][0]}." if wants else ""
            return self._tell(now, owner, f"Thank you! I have {self.me.gil} gil now.{needs}", (str(self.me.gil), *([str(wants[0][0])] if wants else [])), channel)
        if not other or other not in self.team:
            return self._tell(now, owner, f"{name} isn't in my group, so I can't trade with them. Only their own party can give them gil.", (name,), channel)
        gil = min(amount or self.me.gil, self.me.gil)
        if gil < 1:
            return self._tell(now, owner, f"I would, but I have no gil to give {name}.", (name,), channel)
        self.give_order = {"to": other, "gil": gil, "until": now + 600, "owner": owner, "channel": channel}
        log.info("the owner's order: give %s %d gil", name, gil)
        self._tell(now, owner, f"Yes, I'll give {name} {gil} gil as soon as we're standing together.", (name, str(gil)), channel)

    def _report_on(self, now, owner, channel, text):
        """The owner may ask how the AI players are doing."""
        if not about_others(text, self.name, self.c["ai_names"]):
            return False
        asked = [s for n in self.c["ai_names"] if n != self.name and mentions(text, n) and (s := self._last_report(n))]
        if not asked:
            return False
        self.talking_to[owner] = now
        for s in asked[:3]:
            self._tell(now, owner, f"{s['name']}: level {s['level']} {s['job']}, {s['gil']} gil, {s['health']}% health, in {s['zone']}.", None, channel)
        return True

    def _last_report(self, name):
        """How another AI player was doing within the last minute, or None."""
        try:
            path = Path(self.c["data_dir"]) / f"{name}.json"
            return json.loads(path.read_text()) if time.time() - path.stat().st_mtime < 60 else None
        except (OSError, ValueError):
            return None

    def _idea_facts(self, trip):
        """What a voter should know about a person's idea."""
        if trip.idea == "hunt":
            return self._about_place(trip.zone) + "."
        if trip.option:
            return trip.option["why"] + "."
        return {"shop": "You would sell loot and buy what you need.", "rest": "It would last ten minutes.", "level": "That is the party's main goal."}[trip.idea]

    def _carry_out(self, now, trip):
        crew = self.crew
        if trip.option:
            self.leader._begin(now, trip.option)
        elif trip.idea == "shop":
            crew.trip = trip
            trip.idea, trip.going = None, True
        elif trip.idea == "level":
            crew.order = crew.goal = None
            self.leader._begin(now, self.leader._options()["level"])
        else:
            crew.order = {"kind": trip.idea, "zone": trip.zone, "until": now + ORDER_TIME[trip.idea]}
        self.leader.path, self.leader.exit = [], None

    def _settle_idea(self, now, trip, agreed, count, tie):
        """The leader, after the vote."""
        crew = self.crew
        crew.trip = None
        if agreed:
            self._carry_out(now, trip)
        decision = f"we will {trip.what}" if agreed else f"we will not {trip.what} now"
        self._say_to_party(now, f"{'It was a tie, so I decide as leader: ' if tie else 'The vote is in: '}{decision}.", fallback=f"OK, {decision}.")
        sides = [" and ".join(filter(None, [", ".join(names[:-1]), *names[-1:]])) for names in ([n for n, v in trip.votes.items() if v], [n for n, v in trip.votes.items() if not v])]
        if all(sides):
            decision += f". For: {sides[0]}. Against: {sides[1]}"
        messenger = next((p for p in self.team if p.name == trip.asker), self)
        messenger.report = (trip.person, trip.channel, f"The party voted {count}{f' and {self.name} as leader broke the tie' if tie else ''}: {decision}.", (count,))
        log.info("on %s's idea: %s (%s)", trip.person, decision, count)

    # ---- talking to a person ----

    def _tell(self, now, person, meaning, must=(), channel=TELL):
        """Tells a person something in the model's words, or plainly if those lose the point (always when `must` is None)."""
        asked = must is not None and self.brain.ask(self.answers, ("person line", person, channel, meaning, must), self._persona(), [{"role": "user", "content":
            f"(Tell {person} this in your own words, as one short line of chat: {meaning}" + (f" Keep these exactly: {', '.join(must)}." if must else "") + ")"}],
            {"type": "object", "required": ["say"], "properties": {"say": {"type": "string"}}}, 0)
        if not asked:
            self.outbox.append((now, channel, person, meaning))

    def _person_line(self, now, person, channel, meaning, must, answer):
        words = self._honest(clean(answer.get("say"), self.name)) if isinstance(answer, dict) else ""
        if len(words.split()) < 4 or not all(m.lower() in words.lower() or m.startswith(PREFIX) and mentions(words, m) for m in must):
            words = meaning
        if channel == PARTY and person not in [m.name for m in self.me.party_others]:
            channel = TELL
        self.outbox.append((now + 0.5, channel, person, words))

    def _errands(self, now):
        """Things the other AI players left for this one to do."""
        if self.report:
            (person, channel, meaning, must), self.report = self.report, None
            self._tell(now, person, meaning, must, channel)
        if self.offer:
            (name, text), self.offer = self.offer, None
            self.talk.append((now, name, TELL, text, self.name))
            self._tell(now, name, f"I saw you're looking for a party. I'm a level {self.me.level} {self.job_name()}. Do you want me to join you?", (str(self.me.level),))

    def _hunting_zones(self):
        """Everywhere it can walk to, towns included."""
        return self.world.reach(self.c["home"])

    def _titles(self):
        return {self.world.title(s): s for s in self._hunting_zones()}

    def _judge(self, slug):
        """How a zone's monsters compare with the party: (words, too dangerous?)."""
        low, high = self.world.levels(slug)
        level = self._team_level()
        if not high:
            return "there are hardly any monsters there", False
        words = ("far too strong for you, and you would probably all die" if low > level + 4 else "a hard but fair challenge" if low > level + 1
                 else "too weak to teach you much" if high < level - 2 else "about right for you")
        return f"monsters there are mostly level {low} to {high}: {words}, at level {level}", low > level + 4

    def _about_place(self, slug):
        """What this player knows about a zone, for the model."""
        world, name = self.world, self.world.title(slug)
        if slug == self.nav_zone:
            facts = f"{name} is where you are now"
        else:
            way = world.way(self.nav_zone, slug, self.me.pos) if self.nav_zone else None
            facts = f"{name}: " + ("you don't know a way there from here" if way is None else "it's the next zone" if len(way) == 1
                                   else f"{len(way)} zones away, through " + ", ".join(world.title(line[2]) for line in way[:-1]))
        beside = sorted({world.title(line[2]) for line in world.exits[slug]})
        return f"{facts}; {self._judge(slug)[0]}; it borders " + ", ".join(beside)

    def _no_option(self, kind):
        return {"nm": "There's no NM near us that we could beat and that drops something worth selling.", "farm": "There's nothing near us that is worth farming.",
                "mission": "Our first nation mission is done already, or we're not high enough level for it yet."}[kind]

    def _what_to_do(self, kind, slug):
        if kind == "hunt":
            return f"{'go and hunt in' if self.world.monsters(slug) else 'go to'} {self.world.title(slug)}"
        return {"shop": "go shopping in town", "rest": "take a break in town", "level": "go back to leveling"}[kind]
