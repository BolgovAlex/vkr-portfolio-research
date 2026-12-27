"""Время однократной попытки М04 и безопасное ограничение одной команды"""
from datetime import datetime, timezone, timedelta
from time import monotonic_ns

LIMIT = datetime(2026, 12, 27, 23, 40, tzinfo=timezone.utc)
NANO = 1_000_000_000


class Expired(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc)


def begin(utc=now, ticks=monotonic_ns):
    start = ticks()
    wall = utc()
    if wall.utcoffset() != timedelta(0) or wall.date() != LIMIT.date() or wall > LIMIT - timedelta(hours=2):
        raise Expired("START_WINDOW")
    return Clock(wall, start, utc, ticks)


class Clock:
    def __init__(self, wall, start, utc, ticks):
        self.wall = self.last_wall = wall
        self.start = self.last = start
        self.utc, self.ticks = utc, ticks
        self.deadline = min(LIMIT, wall + timedelta(minutes=100))

    def seconds(self):
        stamp = self.utc()
        current = self.ticks()
        if current < self.last or stamp < self.last_wall:
            raise ValueError("CLOCK_REVERSED")
        self.last, self.last_wall = current, stamp
        remaining = min(6000 - (current - self.start) / NANO, (self.deadline - stamp).total_seconds())
        if remaining <= 0:
            raise Expired("TIME_STOP")
        return remaining

    def command_timeout(self):
        # Оставить время на закрытие процесса и запись результата
        timeout = min(120, self.seconds() - 2.0)
        if timeout <= 0:
            raise Expired("NO_TIME_FOR_COMMAND")
        return timeout
