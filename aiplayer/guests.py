"""People who join an AI party.

Someone with the looking-for-party flag up gets one party invite, from the nearest party. The AI player
with the same job makes room if the party is full, and plays alone until they leave again. The person is made the party's leader,
and may have any mix of jobs: they can take players out and invite others. While they are in it there are no votes: what they say is done.
"""
import logging
import re
import struct
import threading
import time

from .nav import distance
from .net import LEVEL_SYNC, MAKE_LEADER

log = logging.getLogger("guests")
TELL, PARTY = 3, 4
PARTY_SIZE = 6
BIG_GROUP = 3           # pairs and loners don't look for people, but they do join who asks
FAR = (99, 999)
LOOK_EVERY = 1                  # often, to notice a flag that is quickly turned off and on again
ASK_AGAIN = 15                  # only if the flag was down in between
ANSWER_TIME = 10 * 60
JOIN_TIME = 5 * 60
THINK_TIME = 90                 # how long an invite nobody asked for stays open
INVITE_EVERY = 25
HAND_OVER = 5                   # seconds a person is with them before they get to lead: the level sync is set first
ORDER_LASTS = 6 * 3600
SYNC_FROM = 10                  # the server doesn't sync to anyone lower
# Jobs none of the AI players start with: whose place they take. Tanks for the warrior, and so on
STANDS_IN = {7: 1, 13: 1, 8: 2, 9: 2, 12: 2, 14: 2, 18: 2, 19: 2, 10: 5, 11: 6, 17: 6, 15: 3, 20: 3, 16: 4}
YES = re.compile(r"^\W*(oh |hell |ok |well )?(yes|yeah|yea|yep|yup|ya|ye|y|sure|ok|okay|k|kk|(please|pls|plz)\W*$|(inv|invite)(?! \w*(the|others?|your|my|every\w+)\b)|absolutely|definitely|of course|why not|sounds (good|great|fun)|let'?s (go|do it)|count me in|i'?m in|i'?d (love|like) to|gladly)\b", re.I)
NO = re.compile(r"^\W*(no(?! (prob|worries|doubt))|nah|nope|n|not|later|maybe later|i'?m (good|fine|ok)|busy)\b|\b(no thanks|not now|don'?t want|rather not|no thank you)\b", re.I)


def said_yes(text):
    """True, False, or None if it is neither."""
    if NO.search(text):
        return False
    if "?" in text and not re.search(r"\b(inv|invite)\b", text, re.I):
        return None                     # they want to know something first
    return True if YES.search(text) else None


NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "a couple": 2, "a few": 3}
CALLS = re.compile(r"\b([1-5]|one|two|three|four|five|a couple|a few)\s+(of (you|u|ya|the ai\w*)|more|people|players?|ppl|ai\w*|guys|(to )?(join|come|help))\b", re.I)
JOIN = re.compile(r"\b(join|come|help|need|want|lf|looking for)\b", re.I)
JOIN_ME = re.compile(r"\b(join|come (with|to)|come help|help) (me|us)\b", re.I)


def calls_for(text):
    """How many players someone calls for: "can i have 5 join me?". 5 if they give no number, None if they don't call for anyone."""
    found = CALLS.search(text)
    if found and JOIN.search(text):
        return NUMBERS.get(found[1].lower()) or int(found[1])
    return 5 if JOIN_ME.search(text) else None


def makes_room(job, team, leader=None):
    """Which of these [(name, job)] leaves for a person with this job: the same job, or the nearest thing to it.
    None if there is room: two of a job are fine, and the person decides what the party is made of."""
    if len(team) < PARTY_SIZE:
        return None
    same = next((name for name, theirs in team if theirs == job), None)
    if same:
        return same
    alike = next((name for name, theirs in team if theirs == STANDS_IN.get(job)), None)
    return alike or next((name for name, _ in reversed(team) if name != leader), None)


class Seekers:
    """Who has the looking-for-party flag up. One look for all AI players together."""

    def __init__(self, whereabouts):
        self.whereabouts, self.lock = whereabouts, threading.Lock()
        self.looked, self.found = -999.0, {}
        self.called = {}                        # name -> when they called for players
        self.asked, self.down = {}, set()       # name -> when; whose flag has been down since

    def look(self, now, ai_names):
        """{name: {"id", "job", "zone"}} of people without a party."""
        with self.lock:
            if now - self.looked > LOOK_EVERY:
                self.looked = now
                found = self.whereabouts.seekers()
                if found is not None:
                    self.found = {n: s for n, s in found.items() if n not in ai_names}
                    self.down |= set(self.asked) - set(self.found)
            return dict(self.found)

    def first_to_hear(self, name, now):
        """Many hear the same call; one deals with it."""
        with self.lock:
            if now - self.called.get(name, -999) < 20:
                return False
            self.called[name] = now
            return True

    def may_ask(self, name, now):
        """Marks them as asked. False if they have been asked already."""
        with self.lock:
            if name in self.asked and (name not in self.down or now - self.asked[name] < ASK_AGAIN):
                return False
            self.asked[name] = now
            self.down.discard(name)
            return True


def sync_target(people, levels):
    """Which of these people [(name, level)] the party should sync to: the lowest, if some AI player's level is higher. None if there is nothing to do."""
    known = [(level, name) for name, level in people if level]
    if not known or min(known)[0] >= max(levels, default=0):
        return None
    return min(known)[1]


class Guests:
    """The part of Player that asks people to join, and makes room for them."""

    next_look = next_sync = 0.0
    call = None                         # (name, how many): someone called for players, and this group is the nearest
    asking_for = None                   # (name, the party's levels): whom it should ask to join
    dropped = {}                        # who is no longer in a party that a person leads -> since when
    sync_told = None                    # who has heard about level sync

    def _guest(self, name):
        """The person's entry, if they are in this player's party."""
        g = self.crew.guests.get(name) if self.team else None
        return g if g and g["joined"] else None

    # ---- a person leads ----

    def _person_leading(self):
        """The name of the person who leads this party, or None."""
        return next((m.name for m in self.me.party_others if m.leader and m.name and m.name not in self.c["ai_names"]), None)

    def _back_with_boss(self, now):
        """After a restart it can be in a person's party already. Whoever of the group notices first tells the others, and nobody goes looking for the rest."""
        name = self._person_leading() if self.team and not self.helping else None
        if not name or name in self.crew.guests:
            return
        boss = next(m for m in self.me.party_others if m.name == name)
        away = [p.name for p in self.crew.players if p.me and p.me.id not in self.me.party]
        out = away[0] if len(away) == 1 and len(self.me.party) >= PARTY_SIZE else None
        self.crew.guests[name] = g = {"id": boss.id, "job": boss.job, "out": out, "since": now, "invite_at": now, "joined": True, "gone": None, "unasked": None, "led": True}
        self._guest_joined(now, name, g, back=True)

    def _hand_over(self, now):
        """Makes the person it invited the party's leader, once: if they pass it on, that is what they want."""
        crew, me = self.crew, self.me
        joined = {n: g for n, g in crew.guests.items() if g["joined"]}
        boss = self._person_leading()
        if boss in joined and not joined[boss].get("led"):
            joined[boss]["led"] = True
            log.info("%s leads the party now", boss)
            self._say_to_party(now, f"{boss}, you're the party leader now. We go where you go.", (boss,), urgency=0)
        if boss or any(g.get("led") for g in joined.values()) or not (me.id in me.party and me.party[me.id].leader):
            return
        for name, g in joined.items():
            m = me.party.get(g["id"])
            if not m or m.zone and m.zone != me.zone:
                g["with_us"] = None             # still in another zone
                continue
            g["with_us"] = g.get("with_us") or now
            if now - g["with_us"] > HAND_OVER and now > g.get("hand_at", 0) and not me.event:
                g["hand_at"], crew.captain = now + 10, self
                log.info("making %s the leader", name)
                self.send(0x077, name.encode()[:15].ljust(16, b"\0") + bytes([0, MAKE_LEADER, 0, 0]))
            return

    def _ask_for_invites(self, now, online):
        """Only the party's leader can invite, so they hear who has dropped out. Once for each."""
        out = [p.name for p in online if p.me.id not in self.me.party and not p.me.party_others]
        self.dropped = {n: self.dropped.get(n, now) for n in out}
        for name, since in self.dropped.items():
            if since and now - since > 20:
                self.dropped[name] = 0          # said
                boss = self._person_leading()
                self._say_to_party(now, f"{boss}, {name} dropped out of the party. Can you invite {name} again?", (boss, name), urgency=1)
                return

    # ---- the leader ----

    def _host(self, now):
        """Each tick, for the leader: looks for people, invites who said yes, notices who left."""
        crew = self.crew
        if not self.team or self.leader is not self:
            return
        for name, g in list(crew.guests.items()):
            here = g["id"] in self.me.party
            if g["joined"]:
                if not g["out"] and len(self.me.party) >= PARTY_SIZE:
                    g["out"] = next((p.name for p in crew.players if p.me and p.me.id not in self.me.party), None)
                g["gone"] = None if here else g["gone"] or now
                if g["gone"] and now - g["gone"] > 15:
                    self._guest_left(now, name)
            elif here:
                self._guest_joined(now, name, g)
            elif g["unasked"] and now - g["since"] > THINK_TIME:
                log.info("%s didn't take the invite", name)
                del crew.guests[name]           # one invite is enough: no nagging
            elif now - g["since"] > JOIN_TIME:
                log.info("%s didn't join", name)
                self._tell(now, name, "I guess something came up, so we're carrying on. Send me a tell if you still want to join.", ("tell",))
                del crew.guests[name]
            elif self._person_leading():
                del crew.guests[name]           # it can't invite any more
            elif now > g["invite_at"] and len(self.me.party) < PARTY_SIZE and not self.me.event and not self._still_here(g["out"]):
                g["invite_at"] = now + (JOIN_TIME if g["unasked"] else INVITE_EVERY)
                log.info("inviting %s", name)
                self.send(0x06E, struct.pack("<IHBB", g["id"], 0, 0, 0))
        self._hand_over(now)
        crew.asking = {n: t for n, t in crew.asking.items() if now - t < ANSWER_TIME}
        if now > self.next_look and not self._person_leading():
            self.next_look = now + LOOK_EVERY
            self._look_for_people(now)

    def _still_here(self, name):
        return any(p.name == name and p.me.id in self.me.party for p in self.crew.players if p.me)

    def _look_for_people(self, now):
        crew, seekers = self.crew, self.c["seekers"]
        if crew.asking or any(not g["joined"] for g in crew.guests.values()) or crew.moogle or len(self.me.party) < 2 or len(crew.players) < BIG_GROUP:
            return                      # one at a time
        for name, who in seekers.look(now, self.c["ai_names"]).items():
            if name in crew.guests or any(p.helping and p.helping["name"] == name for p in crew.players):
                continue
            mine = self._steps_to(who["zone"])
            if mine is None:
                continue
            if not seekers.may_ask(name, now):
                continue
            nearest = min(self._team(), key=lambda p: p._how_near(who))

            def ask(now, name=name, nearest=nearest):
                levels = [p.me.level for p in self._team()]
                if not levels or crew.asking:
                    return
                crew.asking[name] = crew.offered[name] = now
                span = f"level {min(levels)}" + (f" to {max(levels)}" if max(levels) > min(levels) else "")
                log.info("%s is looking for a party, %s is nearest", name, nearest.name)
                nearest.asking_for = (name, span)
            # The other groups see the flag too: the nearest one asks
            self.brain.bid(self.answers, ask, f"seek {name}", nearest._how_near(who), wait=2.5, hold=10, unless=[f"helped {name}"])
            return

    def _ask_to_join(self, now):
        """The one who is nearest to them tells them an invite is coming."""
        if self.asking_for:
            (name, span), self.asking_for = self.asking_for, None
            self._welcome(now, name, unasked=span)

    def _how_near(self, who):
        """(zones away, yalms away) for comparing. Yalms count only when it sees them."""
        steps = self._steps_to(who["zone"])
        e = self.me.entities.get(who["id"])
        return FAR if steps is None else (steps, distance(e.pos, self.me.pos) if e else 999)

    def _steps_to(self, zone):
        return None if zone not in self.world.slugs or self._too_far(zone) else self.c["atlas"].apart(self.me.zone, zone)

    # ---- somebody calls for players ----

    def _called(self, now, name, count):
        """Shouted or yelled for everyone to hear. For four or more a whole group comes if there is one, else those who play alone or in pairs."""
        if not self.c["seekers"].first_to_hear(name, now):
            return
        crew = self.crew
        who = self.c["whereabouts"].person(name)
        free = [p for p in crew.players if p.free]
        if not who or not free or set(crew.guests) - {name}:
            return
        group = len(crew.players) >= BIG_GROUP
        near = min(p._how_near(who) for p in free)
        if near == FAR or not group and len(free) > count:
            return

        def come(now):
            log.info("%s calls for %d players, and is answered", name, count)
            if group:
                crew.leader.call = (name, count)
                return
            for p in free:
                p._join_too(now, name)
                p._tell(now, name, f"I'm coming! I'm a level {p.me.level} {p.job_name()}. Send me a party invite.", (str(p.me.level), "invite"))
        self.brain.bid(self.answers, come, f"call {name}", [group != (count >= 4), *near], count=count, weight=count if group else len(free), wait=1.5, hold=20)

    def _answer_call(self, now):
        if not self.call:
            return
        (name, count), self.call = self.call, None
        g = self.crew.guests.get(name)
        if g and g["joined"] and g["id"] not in self.me.party:
            self._guest_left(now, name)         # they left a moment ago and call again
        elif g:
            return
        who, here = self.c["whereabouts"].person(name), self._where()
        if not who or not self.team:
            return
        if self._steps_to(who["zone"]) is None:
            return self._tell(now, name, f"We heard you, but we're too far away, at {here}. Come closer and call again.", (here, "far"))
        if count >= 4 and not who["partied"]:
            return self._welcome(now, name)     # the whole group: one invite, and they are in charge
        team = sorted((p for p in self._team() if p is not self), key=lambda p: p._how_near(who))[:count]
        if not team:
            return
        for p in team:
            p._join_too(now, name)
        names = [p.name for p in team]
        log.info("%s go to %s", ", ".join(names), name)
        self._say_to_party(now, f"{name} needs people, so {', '.join(names)} will go and help.", tuple(names), urgency=1)
        self._tell(now, name, f"Sure! {', '.join(names)} can come. Send them a party invite.", (*names, "invite"))

    # ---- level sync ----

    def _sync_levels(self, now):
        """With a person in the party, everyone plays at their level. Only the party's leader can set that."""
        me = self.me
        people = [m for m in me.party_others if m.name and m.name not in self.c["ai_names"]]
        if not people:
            self.sync_told = None
            return
        if now < self.next_sync or me.event or me.dead or any(m.synced_to for m in me.party.values()):
            return
        self.next_sync = now + 20
        names = {m.id: m.name for m in people if not m.zone or m.zone == me.zone}
        team = [p for p in self.everyone if p.me and p.me.id in me.party and p.me.zone == me.zone]
        who = sync_target([(names[m.id], m.level) for m in people if m.id in names], [p.me.level for p in team])
        if not who:
            return
        level = next(m.level for m in people if m.name == who)
        leads = me.id in me.party and me.party[me.id].leader
        news = (who, level >= SYNC_FROM)        # said again once they have reached the level for it
        first, self.sync_told = self.sync_told != news, news
        if level < SYNC_FROM:
            if leads and first:
                self._say_to_party(now, f"{who} is level {level}, and level sync only works from level {SYNC_FROM}. We'll fight things that suit {who} until then.", (who, str(SYNC_FROM)), urgency=1)
        elif leads:
            log.info("level sync to %s, level %d", who, level)
            self.send(0x077, who.encode()[:15].ljust(16, b"\0") + bytes([0, LEVEL_SYNC, 0, 0]))
            if first:
                self._say_to_party(now, f"I'm setting the level sync to {who}, so we all play at level {level}.", (who, str(level)), urgency=1)
        elif first and self.name == min(p.name for p in team) and not any(p.sync_told == news for p in team if p is not self) and not any(p.me.party[p.me.id].leader for p in team if p.me.id in p.me.party):
            self._say_to_party(now, f"You lead this party, so only you can set the level sync. Set it to {who} and we'll all play at level {level}.", ("level sync", str(level)), urgency=1)

    # ---- the answer ----

    def _answered(self, now, sender, text, channel):
        """Is this their answer to being asked? True if that has been dealt with."""
        g = self.crew.guests.get(sender)
        if g and g["unasked"] and not g["joined"] and not self.helping:
            yes = said_yes(text)
            if yes is False:
                del self.crew.guests[sender]
                log.info("%s doesn't want to join", sender)
                self._tell(now, sender, "No problem, have fun! Send me a tell if you change your mind.", (), channel)
            elif yes:
                g["unasked"], g["since"] = None, now        # they want to: keep inviting
                g["invite_at"] = max(g["since"] + 1, min(g["invite_at"], now + 7))
                self._tell(now, sender, "The invite is on its way, just a moment.", ("invite",), channel)
            return yes is not None
        if self.helping or sender not in self.crew.asking or now - self.crew.asking[sender] > ANSWER_TIME:
            return False
        yes = said_yes(text)
        if yes is None:
            return False
        if yes:
            self._welcome(now, sender, channel)
        else:
            del self.crew.asking[sender]
            log.info("%s doesn't want to join", sender)
            self._tell(now, sender, "No problem, have fun! Send me a tell if you change your mind.", (), channel)
        return True

    def _on_the_way(self, now, sender, channel):
        """They say yes, or ask again, while their invite is still coming: nobody has to leave for that."""
        g = self.crew.guests.get(sender)
        if self.helping or not g or g["joined"]:
            return False
        g["invite_at"], g["unasked"] = min(g["invite_at"], now + 1), None
        self._tell(now, sender, "The invite is on its way, just a moment.", ("invite",), channel)
        return True

    def _welcome(self, now, name, channel=TELL, unasked=None):
        """They want to join: whoever has the same job makes room. `unasked`: they only have their flag up; the party's levels."""
        crew, leader = self.crew, self.leader
        crew.asking.pop(name, None)
        boss = self._person_leading()
        if boss:
            return None if unasked else self._tell(now, name, "A player leads our party, so I can't invite you. Another group may have room: just raise your looking-for-party flag.", None, channel)
        who = self.c["whereabouts"].person(name)
        if unasked and (not who or who["partied"] or self._steps_to(who["zone"]) is None):
            return
        if not who:
            return self._tell(now, name, "Something went wrong and I can't invite you. Ask me to join your party instead.", None, channel)
        here = self._where()
        if self._steps_to(who["zone"]) is None:
            return self._tell(now, name, f"You're too far away now. We're in {here}: come closer and tell me again.", (here, "far"), channel)
        team = [p for p in crew.players if p.free]
        out = makes_room(who["job"], [(p.name, p.me.job) for p in team], leader.name)
        leaving = next((p for p in team if p.name == out), None)
        log.info("%s joins, %s", name, f"{out} makes room" if out else "there is room")
        if leaving:
            crew.goal = None if crew.goal and crew.goal[0] == out else crew.goal
            leaving._say_to_party(now, f"{name} is joining as {self._job_words(who['job'])}, so I'm making room. Have fun, I'll be back later!", (name,), urgency=0)
            leaving.leave_at = now + 6
            leaving.solo = leaving.asked_to_vote = None
            leaving.path, leaving.following = [], None
        crew.guests[name] = {"id": who["id"], "job": who["job"], "out": out, "since": now, "invite_at": now + (7 if out else 1), "joined": False, "gone": None, "unasked": unasked}
        room = f"{out} makes room for you. " if out else ""
        if unasked:
            return self._tell(now, name, f"Hey, saw you're looking for a party. Sending you an invite! We're {unasked} at {here}.", (unasked, here, "invite"), channel)
        self._tell(now, name, f"Cool! {room}Invite coming in a sec, we're at {here}.", tuple(filter(None, (out, "invite", here))), channel)

    def _job_words(self, job):
        from .jobs import NAMES
        return NAMES[job].replace("-", " ") if 0 < job < len(NAMES) else "a new member"

    def _guest_joined(self, now, name, g, back=False):
        crew = self.crew
        g["joined"], g["gone"] = True, None
        # From here on they say what happens
        crew.trip = crew.errand = crew.activity = crew.goal = crew.moogle = None
        # Until they say something else, the party goes where they go
        crew.order = {"kind": "follow", "zone": None, "who": g["id"], "until": now + ORDER_LASTS}
        self.path, self.exit = [], None
        crew.waiting_since = None
        for p in crew.players:
            p.asked_to_vote = None
        log.info("%s joined the party", name)
        self._remember(f"{name} joined the party")
        if back:
            return self._say_to_party(now, f"You were all gone for a moment and are back in {name}'s party now. Tell {name} that you're back and follow them.", (name,), fallback=f"we're back {name}! lead the way", urgency=0)
        here = self._where()
        self._say_to_party(now, f"Welcome {name}! We're at {here} and coming to you. Where do you want to go?", (name, here), urgency=0)
        roles = self._roles()
        if roles["puller"] and name in [m.name for m in self.me.party_others]:
            self._say_to_party(now, f"Our jobs: {self._roles_said()}. When {name} stops somewhere, {roles['puller']} starts pulling.", tuple(n for n in roles.values() if n))

    def _guest_left(self, now, name):
        crew = self.crew
        g = crew.guests.pop(name)
        log.info("%s left the party%s", name, f", {g['out']} comes back" if g["out"] else "")
        self._remember(f"{name} left the party")
        crew.order = crew.waiting_since = None
        crew.next_decision = now + 30
        for p in crew.players:
            if p.told_by == name:
                p.told_job = p.told_by = None
        if g["out"]:
            self._say_to_party(now, f"{name} left, so {g['out']} can come back now.", (g["out"],), urgency=1)

    def _guests_missing(self):
        """People in the party who aren't close by."""
        found = []
        for name, g in self.crew.guests.items():
            e = self.me.entities.get(g["id"])
            if g["joined"] and not (e and distance(e.pos, self.me.pos) < 45):
                found.append(name)
        return found

    def _attend(self, dt):
        """The leader, told to follow a person or to stay: the others stay with the leader. True while that is so."""
        order = self.crew.order
        if not self.team or self.leader is not self or not order or order["kind"] not in ("follow", "stay") or time.monotonic() > order["until"]:
            return False
        self._gather(time.monotonic())      # whoever dropped out gets an invite; nobody is waited for
        if order["kind"] == "stay":
            self.path = []
            return True
        self.following = order["who"]
        self._look_at_map(time.monotonic())     # out of sight, only the map says where they are
        if self.path:
            self._walk(dt)
        if not self.path:
            self._follow(time.monotonic())
        return True

    # ---- what they say ----

    def _guest_says(self, now, wants, zone, sender):
        """Done without a vote. Returns the answer, and the words that must be in it."""
        crew, leader, g = self.crew, self.leader, self._guest(sender)
        if wants == "leave":
            return "I'm staying with my group. If you've had enough of us, just leave the party, no hard feelings!", None
        if wants != "stay":
            for p in crew.players:
                p._break_camp(f"{sender} said {wants}")
        if wants in ("follow", "join", "stay"):
            kind = "stay" if wants == "stay" else "follow"
            crew.order = {"kind": kind, "zone": None, "who": g["id"], "until": now + ORDER_LASTS}
            crew.trip = crew.activity = None
            leader.path, leader.exit = [], None
            if kind == "follow":
                for p in crew.players:
                    if p.me:
                        p._move_on(sender)
            log.info("%s says: %s", sender, kind)
            return ("OK, we'll wait right here.", None) if kind == "stay" else ("OK, we're following you.", ("following you",))
        if wants == "level" and leader.nav_zone and self.world.monsters(leader.nav_zone):
            wants, zone = "hunt", self.world.title(leader.nav_zone)
        words = self._obey(now, wants, zone, sender)
        if crew.order:
            crew.order["who"] = g["id"]
            crew.order["until"] = now + (ORDER_LASTS if crew.order["kind"] == "hunt" else 10 * 60)
        return words
