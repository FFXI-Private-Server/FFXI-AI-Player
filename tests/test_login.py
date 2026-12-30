import logging
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aiplayer import run


class Clock:
    """Time that only passes when someone plays or waits. Stops everything after `rounds` waits."""
    def __init__(self, rounds):
        self.now, self.waits, self.rounds = 0.0, [], rounds

    def monotonic(self):
        return self.now

    def is_set(self):
        return len(self.waits) > self.rounds            # the first wait is the delay before the first log-in

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


class Someone:
    def __init__(self, clock, played):
        self.clock, self.played = clock, iter(played)

    def connect(self):
        self.lasts = next(self.played)
        if self.lasts is None:
            raise OSError("handshake timed out")

    def run(self, _):
        self.clock.now += self.lasts
        raise OSError("the game server stopped answering")


def waits(played, spread=0):
    clock = Clock(len(played))
    with mock.patch.object(run, "time", clock):
        run.play(Someone(clock, played), clock, spread=spread)
    return clock.waits[1:]


class LogIn(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def test_waits_longer_each_time_it_fails(self):
        self.assertEqual(waits([None] * 6), [30, 60, 120, 240, 480, 600])

    def test_starts_over_after_the_server_cut_off_someone_who_was_playing(self):
        self.assertEqual(waits([None, None, None, 3600, None]), [30, 60, 120, 30, 60])

    def test_everyone_has_a_turn_of_their_own(self):
        self.assertEqual(waits([3600, None], spread=100), [130, 160])

    def test_programs_split_off_from_one_get_different_turns(self):
        turns = set()
        for _ in range(8):
            read, write = os.pipe()
            if not (pid := os.fork()):
                os.write(write, str(run.random.uniform(0, run.SPREAD)).encode())
                os._exit(0)
            os.waitpid(pid, 0)
            turns.add(os.read(read, 99))
            os.close(read), os.close(write)
        self.assertEqual(len(turns), 8)
