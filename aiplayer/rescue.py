"""Help from outside when somebody lies knocked out in a party with AI players and nobody there can raise them.

One AI player of the party says "!pl raise <number>". The server (scripts/globals/power_level.lua) marks the person the way it
marks a beginner who said !pl, so that the desk gives them a free healer. The server tells that healer where they lie. It goes to
the home point nearest to them, runs from there and raises them. Then the mark is taken off, and the healer is free again.
"""
import logging
import re
from collections import deque

from .nav import distance
from .raising import PEOPLE_WITH_IT, REACH

log = logging.getLogger("rescue")
PARTY, SAY = 4, 0
LIES, ANSWER_TAKES, COMES_FOR = 4, 30, 600      # seconds: before anyone is called, until it asks again, and how long a call is good for
WHERE_AGAIN, TOO_LONG, PUT_AGAIN = 20, 240, 15  # seconds between two looks where they are; of running, before the server puts it there
CURED, CURES = 80, 30       # health in percent, and seconds: it cures who it raised until one of these
NEAREST = 6                     # home points it looks at closely
TOLD = re.compile(r"\[PL\] (\d+) (coming|no)")
CALLED = re.compile(r"\[PL\] (\d+) raise (\d+) (-?\d+\.\d) (-?\d+\.\d) (-?\d+\.\d)")
# number: (zone, where one arrives), from scripts/globals/homepoint.lua
HOMES = {
    0: ("southern_san_doria", (-85.554, 1, -64.554)), 1: ("southern_san_doria", (44.1, 2, -34.5)), 2: ("southern_san_doria", (140.5, -2, 121)),
    3: ("northern_san_doria", (-178, 4, 71)), 4: ("northern_san_doria", (10, -0.2, 95)), 5: ("northern_san_doria", (70, -0.2, 10)), 6: ("port_san_doria", (-38, -4, -63)),
    7: ("port_san_doria", (48, -12, -105)), 8: ("port_san_doria", (-6, -13, -150)), 9: ("bastok_mines", (39, 0, -43)), 10: ("bastok_mines", (118, 1, -58)),
    11: ("bastok_markets", (-342, -10, -154)), 12: ("bastok_markets", (-328, -12, -33)), 13: ("bastok_markets", (-189, -8, 26)), 14: ("port_bastok", (124, 8, 7)),
    15: ("port_bastok", (42, 8.5, -244)), 16: ("metalworks", (46, -14, -19)), 17: ("windurst_waters", (-32, -5, 132)), 18: ("windurst_waters", (138.5, 0, -14)),
    19: ("windurst_walls", (-72, -5, 125)), 20: ("windurst_walls", (-212, 0, -99)), 21: ("windurst_walls", (31, -6.5, -40)), 22: ("port_windurst", (-188, -4, 101)),
    23: ("port_windurst", (-207, -8, 210)), 24: ("port_windurst", (180, -12, 226)), 25: ("windurst_woods", (9, -2, 0)), 26: ("windurst_woods", (107, -5, -56)),
    27: ("windurst_woods", (-92, -5, 62)), 28: ("windurst_woods", (74, -7, -139)), 29: ("rulude_gardens", (-6, 3, 0)), 30: ("rulude_gardens", (53, 9, -57)),
    31: ("rulude_gardens", (-67, 6, -25)), 32: ("upper_jeuno", (-99, 0, 167)), 33: ("upper_jeuno", (32, -1, -44)), 34: ("upper_jeuno", (-52, 1, 16)),
    35: ("lower_jeuno", (-99, 0, -183)), 36: ("lower_jeuno", (18, -1, 54)), 37: ("port_jeuno", (37, 0, 9)), 38: ("port_jeuno", (-155, -1, -4)),
    39: ("kazham", (78, -13, -94)), 40: ("mhaura", (-13, -15, 87)), 41: ("norg", (-27, 0, -47)), 42: ("rabao", (-29, 0, -76)), 43: ("selbina", (36, -11, 35)),
    52: ("yughott_grotto", (434, -40, 171)), 53: ("palborough_mines", (109, -38, -147)), 54: ("giddeus", (-132, -3, -303)), 55: ("feiyin", (243, -24, 62)),
    56: ("quicksand_caves", (-984, 17, -289)), 57: ("den_of_rancor", (-80, 46, 62)), 58: ("castle_zvahl_keep", (-554, -70, 66)), 59: ("ruaun_gardens", (5, -42, 526)),
    60: ("ruaun_gardens", (-312, -42, -422)), 61: ("ruaun_gardens", (-499, -42, 167)), 62: ("ruaun_gardens", (500, -42, 158)), 63: ("ruaun_gardens", (305, -42, -427)),
    64: ("tavnazian_safehold", (-1, -28, 107)), 65: ("aht_urhgan_whitegate", (-21, 0, -21)), 66: ("nashmau", (-20, 0, -25)),
    71: ("upper_delkfutts_tower", (-365, -176.5, -36)), 72: ("the_shrine_of_ruavitau", (-13, 48, 61)), 73: ("riverne_site_b01", (-520, -18, 505)),
    74: ("bhaflau_thickets", (-98, -10, -493)), 75: ("caedarva_mire", (-449, 13, -497)), 76: ("uleguerand_range", (64, -196, 181)),
    77: ("uleguerand_range", (380, 23, -62)), 78: ("uleguerand_range", (424, -32, 221)), 79: ("uleguerand_range", (64, -96, 461)),
    80: ("uleguerand_range", (-220, -1, -62)), 81: ("attohwa_chasm", (-200, -10, 342)), 82: ("psoxja", (-58, 40, 14)), 83: ("newton_movalpolos", (445, 27, -22)),
    84: ("riverne_site_a01", (189, 0, 362)), 85: ("altaieu", (7, 0, 709)), 86: ("altaieu", (-532, 0, 447)), 87: ("altaieu", (569, 0, 410)),
    88: ("grand_palace_of_huxzoi", (-12, 0, -288)), 89: ("the_garden_of_ruhmet", (-426, 0, 368)), 90: ("mount_zhayolm", (-540.844, -4, 70.809)),
    91: ("cape_teriggan", (-303, -8, 526)), 92: ("the_boyahda_tree", (88, -15, -217)), 93: ("den_of_rancor", (182, 34, -62)), 94: ("feiyin", (102, 0, 269)),
    95: ("ifrits_cauldron", (-63, 50, 81)), 96: ("quicksand_caves", (573, 9, -500)), 97: ("southern_san_doria", (-165, -1, 12)),
    98: ("northern_san_doria", (-132, 12, 194)), 99: ("bastok_mines", (87, 7, 1)), 100: ("bastok_markets", (-192, -6, -69)), 101: ("port_bastok", (-127, -6, 8)),
    102: ("metalworks", (-76, 2, 3)), 103: ("windurst_waters", (5, -4, -175)), 104: ("norg", (-65, -5, 54)), 105: ("rabao", (-21, 8, 110)),
    106: ("aht_urhgan_whitegate", (130, 0, -16)), 107: ("aht_urhgan_whitegate", (-108, -6, 108)), 108: ("aht_urhgan_whitegate", (-99, 0, -68)),
    114: ("qufim_island", (-212, -21, 93)), 115: ("toraimarai_canal", (-257.5, 24, 82)), 117: ("misareaux_coast", (-65, -17.5, 563)),
    118: ("windurst_waters", (-92, -2, 54)), 119: ("windurst_woods", (-43.5, 0, -145)), 120: ("tavnazian_safehold", (14, -9.96, -5)),
    121: ("tavnazian_safehold", (73.59, -36.149, 38.87)),
}


def nearest_home(world, there, goal):
    """(zone lines to walk through, yalms of the last stretch, number) of the home point nearest to a place, or None."""
    doors = {}
    for slug, lines in world.exits.items():
        for line in lines or ():
            doors.setdefault(line[2], set()).add(slug)
    far, queue = {there: 0}, deque([there])
    while queue:
        slug = queue.popleft()
        for before in doors.get(slug, ()):
            if before not in far:
                far[before] = far[slug] + 1
                queue.append(before)
    found = []
    for number in sorted((n for n, (slug, _) in HOMES.items() if slug in far), key=lambda n: far[HOMES[n][0]])[:NEAREST]:
        slug, at = HOMES[number]
        way = world.way(slug, there, at, goal)
        if way is not None:
            found.append((len(way), last_stretch(world, slug, at, way, goal), number))
    return min(found, default=None)


def last_stretch(world, slug, at, way, goal):
    for tag, _, to in way:
        slug, at = to, world.arrivals[slug, tag]
    return distance(at, goal)


class Rescue:
    """The part of Player that calls for a raise, and the part of a healer that comes."""

    called = {}                 # person -> (when, "asked", "coming" or "no")
    lies_since = {}             # person -> since when
    next_call = 0.0
    rescue = None               # for a healer: whom it has to raise, and where

    # ---- in the party ----

    def _raiser_elsewhere(self):
        """An AI player of this party, in another program, who should be able to."""
        ours = {p.me.id for p in self.everyone if p.me}
        return any(m.name in self.c["ai_names"] and m.hpp > 0 and m.zone in (0, self.me.zone) and m.level >= PEOPLE_WITH_IT.get(m.job, 99) and m.id not in ours for m in self.me.party_others)

    def _call_raiser(self, now, asked_for=None):
        """Calls a healer for people who lie there. `asked_for`: someone who just asked for a raise, so there is no waiting."""
        if self.sells or self.heals or now < self.next_call and not asked_for:
            return
        self.next_call = now + 1
        me, down = self.me, self._people_down()
        self.lies_since = {m.id: self.lies_since.get(m.id, now) for m in down}
        self.called = {id: c for id, c in self.called.items() if id in self.lies_since}
        if not down or self._who_raises() or self._raiser_elsewhere():
            return
        # A person who should have the spell comes first, unless the one on the ground asks for more
        people = any(m.name not in self.c["ai_names"] and m.hpp > 0 and m.zone in (0, me.zone) and m.level >= PEOPLE_WITH_IT.get(m.job, 99) for m in me.party_others)
        here = [m.name for m in me.party.values() if m.name in self.c["ai_names"] and m.zone in (0, me.zone)]
        if min([self.name, *here]) != self.name:
            return
        for m in down:
            at, state = self.called.get(m.id, (-9e9, ""))
            again = ANSWER_TAKES if state == "asked" else COMES_FOR
            if now - at < again or m.id != asked_for and (people or now - self.lies_since[m.id] < LIES):
                continue
            log.info("nobody here can raise %s: calling a healer", m.name)
            self._note_call(m.id, now, "asked")
            self.send(0x0B5, bytes([0, 0]) + f"!pl raise {m.id}".encode() + b"\0")

    def _note_call(self, id, now, state):
        for p in [self, *(p for p in self.everyone if p is not self and p.me and p.me.id in self.me.party)]:
            p.called = p.called | {id: (now, state)}

    def _told_about_call(self, now, text):
        """The server's answer to "!pl raise". True if this was it."""
        found = TOLD.fullmatch(text)
        if not found:
            return False
        id, state = int(found[1]), found[2]
        who = next((m for m in self.me.party_others if m.id == id), None)
        before = self.called.get(id, (0, ""))[1]
        self._note_call(id, now, state)
        if who and who.name and before != state:
            self.outbox.append((now + 1, PARTY, None, f"No one in our party has Raise, {who.name}. We asked another player to come and raise you, hang on!" if state == "coming" else
                                f"No one in our party has Raise, {who.name}, and nobody else can come here. Go back to your home point, and we'll wait for you."))
        return True

    def _call_in_words(self, who):
        """What comes of it, for someone who asks for a raise."""
        state = self.called.get(who.id, (0, ""))[1]
        if state == "no":
            return f" Go back to your home point, and we'll wait for {who.name}."
        return f" But another player is on the way to raise {who.name}." if state == "coming" else f" I'm asking another player to come and raise {who.name}."

    # ---- the healer ----

    def _told_rescue(self, now, text):
        """Where the person lies. True if this was it."""
        found = CALLED.fullmatch(text)
        if not found:
            return False
        id, zone, at = int(found[1]), int(found[2]), tuple(float(found[i]) for i in (3, 4, 5))
        if self.patient and self.patient["id"] == id:
            if not self.rescue or self.rescue["id"] != id or self.rescue["zone"] != zone:
                log.info("has to raise %s in %s", self.patient["name"], self.world.name(zone))
                self.rescue, self.path = {"id": id, "zone": zone, "since": now, "home": None, "straight": False, "said": False, "up": None, "put": -99.0}, []
            self.rescue["pos"] = at
        return True

    def _server(self, text):
        self.send(0x0B5, bytes([0, 0]) + text.encode() + b"\0")

    def _go_raise(self, now, dt):
        """Each tick while it has someone to raise."""
        me, r = self.me, self.rescue
        them = me.entities.get(r["id"]) if r["zone"] == me.zone else None
        if them and them.hpp > 0:
            if r["up"] is None:
                r["up"], self.next_go, self.path = now, now + 1, []
            if them.hpp < CURED and now - r["up"] < CURES:
                self.next_go = now + 1          # not without curing them first
        if now >= self.next_go:
            self.next_go = now + WHERE_AGAIN
            self._server(f"!pl go {r['id']} {self.patient['zone']}")       # if they stand again, the server takes the mark off
        if them and them.hpp > 0:
            if not self._cure(now, them, distance(them.pos, me.pos)):
                self._sit(now)
            return
        goal = them.pos if them else r["pos"]
        if them and distance(goal, me.pos) <= REACH:
            self.path = []
            if not r["said"]:
                r["said"] = True
                self.outbox.append((now, SAY, None, f"hi {self.patient['name']}, your party asked me to raise you. one moment"))
            self._raise_patient(now, them, distance(goal, me.pos))
            return
        if not self._stand(now):
            return
        slug = self.world.slugs.get(r["zone"])
        if r["home"] is None:
            return self._to_nearest_home(now, slug, goal)
        if r["straight"] or not slug or now - r["since"] > TOO_LONG:
            if now - r["put"] > PUT_AGAIN:
                log.info("can't run to %s: the server puts it there", self.patient["name"])
                r["put"], self.path = now, []
                self._server(f"!pl near {r['id']} {r['zone']}")
            return
        if me.zone != r["zone"]:
            if self.path:
                self._walk(dt)
            elif now >= self.busy_until:
                self._travel(slug, goal)
                r["straight"] = self.no_way_until > now
            return
        if self.path and distance(self.path[-1], goal) > 6:
            self.path = []
        if not self.path:
            self.path = self._way_after(goal)[1:]
            if not self.path or distance(self.path[-1], goal) > REACH - 3:
                self.path, r["straight"] = [], True
                return
        self._walk(dt, stop=REACH - 4)

    def _to_nearest_home(self, now, slug, goal):
        r, here = self.rescue, self.nav_zone
        best = nearest_home(self.world, slug, goal) if slug else None
        way = self.world.way(here, slug, self.me.pos, goal) if slug and here else None
        r["home"] = -1
        if not best:
            r["straight"] = way is None
        elif way is None or best[:2] < (len(way), last_stretch(self.world, here, self.me.pos, way, goal)):
            r["home"] = best[2]
            log.info("to the home point in %s, to raise %s", HOMES[best[2]][0].replace("_", " "), self.patient["name"])
            self._server(f"!pl home {best[2]}")
            self.path, self.busy_until = [], now + 3
            if HOMES[best[2]][0] != here:
                self.leaving_at = now
