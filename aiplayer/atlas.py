"""How far apart zones are, and which zone a character is in."""
import json
import logging
import re
from collections import defaultdict, deque
from pathlib import Path

import pymysql

from .net import dial

log = logging.getLogger("atlas")
# {zone: [[scale x, offset x, scale z, offset z, then boxes of two corners]]}, one entry per map of the zone.
# The numbers come from the community's map.ini for ApRadar (github.com/kosmika/ApRadar-Maps).
MAPS = {int(zone): maps for zone, maps in json.loads((Path(__file__).parent / "maps.json").read_text()).items()}


def grid(zone, pos):
    """The square on the zone's map, such as "(J-9)": what <pos> gives in the game client. None if the map isn't known."""
    x, height, z = pos
    for scale_x, offset_x, scale_z, offset_z, *boxes in MAPS.get(zone, ()):
        for i in range(0, len(boxes) - 5, 6):
            if all(min(boxes[i + k], boxes[i + k + 3]) <= v <= max(boxes[i + k], boxes[i + k + 3]) for k, v in enumerate(pos)):
                # Maps are 256 wide with squares of 16, and A and 1 start half a square in
                column, row = int((offset_x + x * scale_x - 8) // 16), int((offset_z + z * scale_z + 8) // 16)
                return f"({chr(65 + column)}-{row})" if 0 <= column < 15 and 1 <= row <= 15 else None
    return None


class Atlas:
    """All zones of the game, joined where one can walk from one to the other."""

    def __init__(self, server_dir):
        server_dir = Path(server_dir)
        names = re.findall(r"^  (\w+):\s+(\d+)", (server_dir / "data/enums/zone.yaml").read_text(), re.M)
        self.slugs = {int(number): name.lower() for name, number in names}
        self.next_to, self.cities = defaultdict(set), set()
        numbers = {name: number for number, name in self.slugs.items()}
        for path in (server_dir / "data/zones").glob("*/zone.yaml"):
            about = path.read_text()
            if re.search(r"^type:.*\bcity\b", about, re.M):
                self.cities.add(numbers.get(path.parent.name))
            for to in re.findall(r"^    to:\s+(\w+)", about, re.M):
                self.next_to[path.parent.name].add(to)
                self.next_to[to].add(path.parent.name)

    def apart(self, a, b):
        """The number of zone lines between two zones (numbers), or None if one can't walk there."""
        a, b = self.slugs.get(a), self.slugs.get(b)
        queue, seen = deque([(a, 0)]), {a}
        while queue:
            zone, steps = queue.popleft()
            if zone == b:
                return steps
            for other in self.next_to.get(zone, ()):
                if other not in seen:
                    seen.add(other)
                    queue.append((other, steps + 1))
        return None


class Whereabouts:
    """Looks up a character's zone with a database login that can only read a few columns: see setup.py."""

    def __init__(self, user=None, password=None, host="127.0.0.1"):
        self.host = host
        self.login = (user, password) if user else None

    def zone(self, name):
        row = self._look("IF(pos_zone = 0, pos_prevzone, pos_zone)", name)
        return row and int(row[0])

    def person(self, name):
        """{"id", "job", "zone"} of someone who is online, or None."""
        found = self._people("c.charname = %s", (name,))
        return (found or {}).get(name)

    def seekers(self):
        """{name: {"id", "job", "zone"}} of everyone online with the looking-for-party flag up and no party. None if that can't be found out."""
        return self._people("c.settings & 1 AND NOT EXISTS (SELECT 1 FROM accounts_parties p WHERE p.charid = c.charid)")

    def _people(self, which, values=()):
        rows = self._query("SELECT c.charname, c.charid, s.mjob, IF(c.pos_zone = 0, c.pos_prevzone, c.pos_zone), "
                           "EXISTS (SELECT 1 FROM accounts_parties p WHERE p.charid = c.charid) FROM chars c JOIN accounts_sessions a ON a.charid = c.charid "
                           f"JOIN char_stats s ON s.charid = c.charid WHERE {which}", values)
        return None if rows is None else {r[0]: {"id": int(r[1]), "job": int(r[2]), "zone": int(r[3]), "partied": bool(r[4])} for r in rows}

    def crowds(self):
        """{zone: how many people are there}, without the AI players. None if that can't be found out."""
        rows = self._query("SELECT IF(c.pos_zone = 0, c.pos_prevzone, c.pos_zone), COUNT(*) FROM chars c JOIN accounts_sessions a ON a.charid = c.charid "
                           "WHERE c.charname NOT LIKE %s GROUP BY 1", ("[AI]%",))
        return None if rows is None else {int(zone): int(n) for zone, n in rows}

    def wanting(self):
        """{number: {"name", "zone", "online", "asked"}} of everyone who said !pl and still wants a healer. None if that can't be found out."""
        rows = self._query("SELECT c.charid, c.charname, c.pos_zone, a.charid IS NOT NULL, v.expiry FROM char_vars v JOIN chars c ON c.charid = v.charid "
                           "LEFT JOIN accounts_sessions a ON a.charid = c.charid WHERE v.varname = '[PL]Wanted' AND v.value = 1 AND (v.expiry = 0 OR v.expiry > UNIX_TIMESTAMP())", ())
        return None if rows is None else {int(r[0]): {"name": r[1], "zone": int(r[2]), "online": bool(r[3]), "asked": int(r[4])} for r in rows}

    def account(self, name):
        """The account number of a character, 0 if there is no such character, None if that can't be found out."""
        row = self._look("accid", name, missing=(0,))
        return row and int(row[0])

    def _look(self, what, name, missing=None):
        rows = self._query(f"SELECT {what} FROM chars WHERE charname = %s", (name,))
        return None if rows is None else rows[0] if rows else missing

    def _query(self, question, values):
        if not self.login:
            return None
        try:
            db = pymysql.connect(user=self.login[0], password=self.login[1], database="xidb", read_timeout=2, defer_connect=True)
            db.connect(dial(self.host, 3306, 2))
            try:
                with db.cursor() as c:
                    c.execute(question, values)
                    return c.fetchall()
            finally:
                db.close()
        except (pymysql.MySQLError, OSError) as e:
            log.warning("could not look that up: %s", e)
            return None
