"""Teleports for AI players: from a town to an outpost, Selbina or Mhaura, so that they reach their party sooner.

"!ai go ZONE" on the server (scripts/commands/ai.lua) moves them and checks the same levels and towns.
"""
import logging
import time

log = logging.getLogger("player")
FEWEST = 2                  # zones of walking that it has to save
AGAIN = 60.0
# zone: (level, where they arrive)
PLACES = {
    "west_ronfaure": (10, (-437.7, -20.3, -219.2)), "valkurm_dunes": (10, (148.2, -8.0, 93.5)), "north_gustaberg": (10, (-580.2, 39.6, 62.7)),
    "west_sarutabaruta": (10, (-17.9, -13.3, 318.2)), "buburimu_peninsula": (10, (-480.2, -30.9, 58.1)), "selbina": (10, (36, -11, 35)), "mhaura": (10, (-13, -15, 87)),
    "jugner_forest": (15, (62.0, 0.5, -2.0)), "pashhow_marshlands": (15, (465.8, 23.6, 423.2)), "meriphataud_mountains": (15, (-297.0, 17.0, 418.0)),
    "qufim_island": (15, (-243.0, -20.0, 306.7)), "the_sanctuary_of_zitah": (25, (-37.7, 0.4, -141.2)), "yuhtunga_jungle": (25, (-240.9, 0.0, -388.4)),
    "eastern_altepa_desert": (30, (-250.0, 8.0, -253.0)), "beaucedine_glacier": (35, (-18.7, -60.0, -109.2)), "yhoator_jungle": (35, (207.8, -0.1, -86.6)),
    "xarcabard": (40, (211.2, -24.0, -207.3)), "cape_teriggan": (50, (-176.4, 7.6, -63.6)),
}
TOWNS = {"southern_san_doria", "northern_san_doria", "port_san_doria", "bastok_mines", "bastok_markets", "port_bastok", "metalworks", "windurst_waters",
         "windurst_walls", "port_windurst", "windurst_woods", "rulude_gardens", "upper_jeuno", "lower_jeuno", "port_jeuno", "selbina", "mhaura"}


def best(world, here, there, spot, level, goal=None):
    """The place to teleport to on the way to a zone, or None if walking is about as quick."""
    if here not in TOWNS or here == there or there in TOWNS - {"selbina", "mhaura"} or level < 10:
        return None
    ways = []
    for slug, (least, arrival) in PLACES.items():
        if level >= least and slug != here and slug in world.exits:
            way = world.onward(slug, there, arrival)
            if way is not None:
                ways.append((way, least, slug))
    if not ways:
        return None
    after, _, slug = min(ways)      # of two as near, the one for lower levels
    if goal:
        way = world.way(slug, there, PLACES[slug][1], goal)
        if way is None:
            return None
        after = len(way)
    walk = world.way(here, there, spot, goal)
    return slug if walk is None or len(walk) - after >= FEWEST else None


class Teleports:
    """The part of Player that uses them."""

    next_teleport = 0.0

    def _full_level(self):
        """Its level without level sync."""
        return max(self.me.level, self.me.jobs.get(self.me.job, 0))

    def _teleport(self, slug, goal=None):
        """Teleports towards a zone if that saves a walk. True if it is on its way."""
        me, now = self.me, time.monotonic()
        if now < self.next_teleport or self.nav_zone not in TOWNS or me.in_mog_house:
            return False
        if any(m.name not in self.c["ai_names"] and (not m.zone or m.zone == me.zone) for m in me.party_others):
            return False                # a person is here: walk with them
        level = self._full_level()
        if self.team and self.leader is self and not self._alone():
            # The others come after their leader: all of them have to be able to
            level = min([level, *(p._full_level() for p in self.team if p.me and p.me.level and p.me.zone == me.zone)])
        place = best(self.world, self.nav_zone, slug, me.pos, level, goal)
        if not place:
            return False
        self.next_teleport = now + AGAIN
        self.path = []
        log.info("teleporting to %s, on the way to %s", place.replace("_", " "), slug.replace("_", " "))
        self.send(0x0B5, bytes([0, 0]) + f"!ai go {self.world.ids[place]}".encode() + b"\0")
        self.leaving_at = now
        return True
