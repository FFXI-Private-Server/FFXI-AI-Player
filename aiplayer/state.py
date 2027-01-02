"""Turns the server's packets into what the character knows about itself and its surroundings."""
import functools
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

U16, U32 = "<H", "<I"


def u16(d, at):
    return struct.unpack_from(U16, d, at)[0] if at + 2 <= len(d) else 0


def u32(d, at):
    return struct.unpack_from(U32, d, at)[0] if at + 4 <= len(d) else 0


@functools.cache
def phrases():
    """What the game's auto-translate codes stand for: {(P phrase, I item, K key item; number): words}. Without the list they stay "(phrase)"."""
    file, found = Path(__file__).parents[1] / "data/phrases.tsv", {}
    for line in file.read_text().splitlines() if file.exists() else ():
        kind, *number, words = line.split("\t")
        found[kind, int(number[0]) << 8 | int(number[1]) if kind == "P" else int(number[0])] = words.strip("\u3010\u3011 ")
    return found


def phrase(code):
    """One code: kind, language and two bytes of number. Kinds from 7 on are items, from 0x13 key items; a zero byte is written as FF."""
    kind, _, high, low = code
    if kind >= 7:
        zero = (kind - 7) % 4
        high, low = 0 if zero in (1, 2) else high, 0 if zero in (1, 3) else low
    words = phrases().get(("P" if kind < 7 else "I" if kind < 0x13 else "K", high << 8 | low))
    return (words or "(phrase)").encode("shift_jis", "ignore")


def text(d, start, end=None):
    """Chat uses Shift-JIS plus auto-translate codes."""
    raw = d[start:end].split(b"\0")[0]
    raw = re.sub(rb"\xfd(.{4})\xfd", lambda m: phrase(m[1]), raw, flags=re.S)
    return "".join(c for c in raw.decode("shift_jis", "ignore") if c.isprintable()).strip()


MAGIC_START, INTERRUPTED = 8, 0x7073        # "sp.." instead of "ca..": the spell came to nothing (src/map/enums/four_cc.h)


def bits(d, at, count):
    return int.from_bytes(d, "little") >> at & ((1 << count) - 1)


@dataclass
class Entity:
    id: int
    index: int
    pos: tuple = (0.0, 0.0, 0.0)
    dir: int = 0
    hpp: int = 100
    status: int = 0
    claim: int = 0
    target: int = 0
    name: str = ""
    player: bool = False
    seen: float = 0.0


@dataclass
class Member:
    id: int
    index: int = 0
    name: str = ""
    zone: int = 0
    leader: bool = False
    hpp: int = 100
    job: int = 0
    level: int = 0                      # 0: in another zone, or anonymous
    synced_to: bool = False             # everyone's level is limited to theirs
    pos: tuple | None = None            # on the map, if in the same zone: asked for with 0x0D2
    hp: int = 0


@dataclass
class State:
    id: int
    name: str
    zone: int = 0
    index: int = 0
    pos: tuple = (0.0, 0.0, 0.0)
    dir: int = 0
    speed: float = 6.3                  # yalms a second: a tenth of BASE_SPEED in the server's map.lua
    hp: int = 1
    hpp: int = 100
    mp: int = 0
    mp_max: int = 0
    tp: int = 0
    job: int = 0
    support: int = 0
    jobs: dict = field(default_factory=dict)    # job -> level, for every job
    jobs_unlocked: int = 0              # a bit for each job; bit 0 is having a support job at all
    in_mog_house: bool = False
    level: int = 0
    exp: int = 0
    exp_next: int = 0
    status: int = 0
    event: tuple | None = None  # (entity id, index, zone, event number)
    zone_time: float = 0.0
    entities: dict = field(default_factory=dict)
    party: dict = field(default_factory=dict)
    in_party: bool = False              # also true for a party of one
    items: dict = field(default_factory=dict)  # inventory slot -> item id
    spells: set = field(default_factory=set)
    spells_known: bool = False          # the server has sent the list
    worn: dict = field(default_factory=dict)    # equipment slot -> inventory slot
    counts: dict = field(default_factory=dict)  # inventory slot -> how many
    gil: int = 0
    happenings: list = field(default_factory=list)  # (kind, details), emptied by the player each tick

    @property
    def dead(self):
        return self.hpp == 0 or self.status == 3

    @property
    def mpp(self):
        return 100 * self.mp // self.mp_max if self.mp_max else 100

    @property
    def party_others(self):
        return [m for m in self.party.values() if m.id != self.id]

    def note(self, kind, **details):
        self.happenings.append((kind, details))

    def handle(self, kind, d):
        handler = getattr(self, f"_x{kind:03x}", None)
        if handler:
            handler(d)

    def _x00a(self, d):
        self.index, self.dir = u16(d, 8), d[0x0B]
        self.pos = struct.unpack_from("<3f", d, 0x0C)
        self.hpp, self.status = d[0x1E], d[0x1F]
        self.zone, self.zone_time = u32(d, 0x30), time.monotonic()
        self.in_mog_house = u32(d, 0x80) == 1
        self.entities.clear()
        for m in self.party.values():
            m.pos = None
        self.event = (self.id, self.index, u16(d, 0x62), u16(d, 0x64)) if u16(d, 0x62) or u16(d, 0x64) else None
        self.note("zoned")

    def _x00b(self, d):
        self.note("left zone", state=d[4])

    def _x05b(self, d):
        if u32(d, 0x10) == self.id and d[0x16] in (0, 1, 3, 5, 6):
            self.pos, self.dir = struct.unpack_from("<3f", d, 4), d[0x17]
            self.note("moved by server")

    def _event(self, d, index, number):
        self.event = (u32(d, 4), u16(d, index), u16(d, number), u16(d, number + 2))

    def _x032(self, d):
        self._event(d, 8, 0x0A)

    _x033 = _x032

    def _x034(self, d):
        self._event(d, 0x28, 0x2A)

    def _entity(self, d, player):
        key, flags = u32(d, 4), d[0x0A]
        if key == self.id:
            return
        if flags & 0x20:
            self.entities.pop(key, None)
            return
        e = self.entities.setdefault(key, Entity(key, u16(d, 8), player=player))
        e.seen = time.monotonic()
        if flags & 1:
            e.pos, e.dir = struct.unpack_from("<3f", d, 0x0C), d[0x0B]
            e.target = u32(d, 0x18) >> 17
        if flags & 2:
            e.claim = u32(d, 0x2C)
        if flags & 4:
            e.hpp, e.status = d[0x1E], d[0x1F]
        if player and flags & 8:
            e.name = text(d, 0x5A)

    def _x00d(self, d):
        self._entity(d, True)

    def _x00e(self, d):
        self._entity(d, False)

    def _x017(self, d):
        self.note("chat", channel=d[4], sender=text(d, 8, 0x17), text=text(d, 0x17))

    def _x029(self, d):
        self.note("message", actor=u32(d, 4), target=u32(d, 8), a=u32(d, 0x0C), b=u32(d, 0x10), number=u16(d, 0x18))

    def _x02d(self, d):
        self.note("message", actor=u32(d, 4), target=u32(d, 8), a=u32(d, 0x10), b=u32(d, 0x14), number=u16(d, 0x18))

    def _x028(self, d):
        actor, targets = bits(d, 40, 32), bits(d, 72, 6)
        command = bits(d, 82, 4)
        if actor == self.id and command == MAGIC_START and bits(d, 86, 16) == INTERRUPTED:
            self.note("interrupted")
        if targets:
            self.note("action", actor=actor, command=command, target=bits(d, 150, 32))

    def _x037(self, d):
        if u32(d, 0x24) == self.id:
            self.hpp, self.status = d[0x2A], d[0x30]

    def _job(self, job, level):
        """Its job as of now."""
        changed = self.job and job != self.job
        self.job, self.level = job, level
        self.jobs[job] = max(level, self.jobs.get(job, 0))
        if changed:
            self.note("job", job=job, level=level)

    def _x01b(self, d):
        """All its jobs."""
        self.support, self.jobs_unlocked = d[0x0B], u32(d, 0x0C)
        self.jobs = {job: d[0x10 + job] for job in range(1, 16) if d[0x10 + job]}
        if d[8]:
            self._job(d[8], self.jobs.get(d[8], 1))

    def _x061(self, d):
        self._job(d[0x0C], d[0x0D])
        self.mp_max = u32(d, 8)
        self.exp, self.exp_next = u16(d, 0x10), u16(d, 0x12)

    def _x0df(self, d):
        key, hpp = u32(d, 4), d[0x16]
        if key == self.id:
            self.hp, self.mp, self.tp, self.hpp = u32(d, 8), u32(d, 0x0C), u32(d, 0x10), hpp
            if d[0x21]:
                self._job(d[0x20], d[0x21])
        elif key in self.party:
            self.party[key].hp, self.party[key].hpp = u32(d, 8), hpp
            self.party[key].level = d[0x21] or self.party[key].level

    def _x0dd(self, d):
        key = u32(d, 4)
        if not key:
            return
        if key == self.id:
            self.hp, self.mp, self.tp, self.hpp = u32(d, 8), u32(d, 0x0C), u32(d, 0x10), d[0x1D]
        before = self.party.get(key)
        self.party[key] = Member(key, u16(d, 0x18), text(d, 0x28, 0x38), u16(d, 0x20), bool(u32(d, 0x14) & 4), d[0x1D], d[0x22], d[0x23], bool(u32(d, 0x14) & 0x100), before.pos if before else None, u32(d, 8))

    def _x0a0(self, d):
        """Where someone in the party is, as on the map in the game."""
        m = self.party.get(u32(d, 4))
        if m and u16(d, 8) == self.zone:
            m.pos = struct.unpack_from("<3f", d, 0x0C)

    def _x0c8(self, d):
        """The full party list: forget anyone who isn't on it."""
        listed = {}
        for at in range(8, len(d) - 11, 12):
            if u32(d, at):
                listed[u32(d, at)] = (u16(d, at + 4), bool(d[at + 6] & 4), u16(d, at + 8))
        self.in_party = bool(listed)
        self.party = {k: m for k, m in self.party.items() if k in listed}
        for key, (index, leader, zone) in listed.items():
            m = self.party.setdefault(key, Member(key))
            m.index, m.leader, m.zone = index or m.index, leader, zone or m.zone

    def _x0f9(self, d):
        if u32(d, 4) == self.id and u16(d, 0x0A) == 1:      # 0: only the home point, 2: tractor
            self.note("raise")

    def _x0dc(self, d):
        self.note("invite", id=u32(d, 4), party_kind=d[0x0B], name=text(d, 0x0C, 0x1C))

    def _x04b(self, d):
        self.note("mail", command=d[4], box=d[5], slot=d[6], result=d[12], count=d[14], sender=text(d, 0x14, 0x24) if len(d) > 0x24 else "")

    def _x0d2(self, d):
        self.note("treasure", slot=d[0x14], item=u16(d, 0x10))

    def _x021(self, d):
        self.note("trade request", id=u32(d, 4), index=u16(d, 8))

    def _x022(self, d):
        self.note("trade state", id=u32(d, 4), state=u32(d, 8))

    def _x023(self, d):
        self.note("trade offer", count=u32(d, 4), item=u16(d, 0x0A))

    def _item(self, item, container, slot, count):
        if container != 0:
            return
        if slot == 0:
            self.gil = count
        elif item and count:
            self.items[slot], self.counts[slot] = item, count
        else:
            self.items.pop(slot, None)
            self.counts.pop(slot, None)

    def _x01e(self, d):
        slot, count = d[9], u32(d, 4)
        if d[8] == 0:
            self._item(self.items.get(slot, 0), 0, slot, count)

    def _x03c(self, d):
        stock = {}
        for at in range(8, len(d) - 11, 12):
            if u16(d, at + 4):
                stock[u16(d, at + 4)] = (d[at + 6], u32(d, at))
        self.note("shop list", stock=stock)

    def _x01f(self, d):
        self._item(u16(d, 8), d[0x0A], d[0x0B], u32(d, 4))

    def _x020(self, d):
        self._item(u16(d, 0x0C), d[0x0E], d[0x0F], u32(d, 4))

    def _x0aa(self, d):
        mask = int.from_bytes(d[4:132], "little")
        self.spells, self.spells_known = {n for n in range(1024) if mask >> n & 1}, True

    def _x050(self, d):
        if d[4] and d[6] == 0:
            self.worn[d[5]] = d[4]
        else:
            self.worn.pop(d[5], None)
