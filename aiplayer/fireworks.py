"""A firework at each new level. If it is in a fight, right after that. The server gives AI players a stack in each zone (ai_fireworks.lua)."""
import logging
import struct

log = logging.getLogger("fireworks")
FIREWORK = 4168                 # Twinkle Shower
LASTS = 600                     # seconds a new level is worth celebrating
KNEELING = 33


class Fireworks:
    """The part of Player that celebrates."""

    to_celebrate = ()           # when it reached each new level that hasn't had its firework yet

    def _plan_firework(self, now):
        self.to_celebrate = (*self.to_celebrate, now)

    def _celebrate(self, now):
        """Between fights. True while it is getting up or lighting one."""
        me = self.me
        self.to_celebrate = tuple(t for t in self.to_celebrate if now - t < LASTS)
        slot = next((s for s, item in list(me.items.items()) if item == FIREWORK), None) if self.to_celebrate else None
        if slot is None:
            return False
        if me.status == KNEELING:
            if now >= self.next_sit:
                self.next_sit = now + 1
                self.send(0x0E8, struct.pack("<I", 2))
            return True
        self.to_celebrate = self.to_celebrate[1:]
        self.casting_until = now + 4            # it has to stand still
        self._stand_still()
        self.send(0x037, struct.pack("<IIHBxI", me.id, 0, me.index, slot, 0))
        log.info("sets off a firework for its new level")
        return True
