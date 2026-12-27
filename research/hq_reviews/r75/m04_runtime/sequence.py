"""Опись мест и учет пропусков. Функции не дают допуска к командам"""
from hashlib import sha256
from pathlib import Path
import csv
import io


PIN = "9a2aaa603811cf35fe4e162b808ee1220b557b45b9636f87bd7d1ef93d3a5c72"
CALENDAR = Path(__file__).resolve().parents[2] / "r74/m04/calendar.csv"
LOCAL = {"REQUIRED_EXIT", "DEPENDENT_UNKNOWN"}


def calendar(data):
    if sha256(data).hexdigest() != PIN:
        raise ValueError("SCHEDULE_CHANGED")
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def key(row):
    return row["regime"], row["stage"], row["model"]


def groups(data):
    from itertools import groupby
    for identity, rows in groupby(calendar(data), key):
        yield identity, list(rows)


class Ledger:
    """Каждое место учитывается ровно один раз, включая несовершенные действия"""

    def __init__(self):
        self.rows = calendar(CALENDAR.read_bytes())
        self.entries = []
        self.pending = None
        self.lost = {}
        self.closed = False

    def _next(self):
        if self.closed or self.pending is not None or len(self.entries) >= len(self.rows):
            raise ValueError("SLOT_UNAVAILABLE")
        return self.rows[len(self.entries)]

    def reserve(self, row):
        expected = self._next()
        if row != expected or key(expected) in self.lost:
            raise ValueError("UNEXPECTED_SLOT")
        self.pending = dict(expected)
        return len(self.entries) + 1

    def finish(self, row, state):
        if self.closed or self.pending is None or self.pending != row:
            raise ValueError("NO_RESERVATION")
        if state not in ("VERIFIED", "GLOBAL_STOP", "TIME_STOP"):
            raise ValueError("COMMAND_RESULT")
        self.entries.append({"slot": int(row["slot"]), "requested": True, "state": state})
        self.pending = None
        if state != "VERIFIED":
            self.close(state)

    def abandon_path(self, identity, reason):
        # Вызывается после доказательства причины до решения или на закрытии
        if (self.closed or self.pending is not None or reason not in LOCAL
                or identity in self.lost):
            raise ValueError("LOCAL_NOT_CONFIRMED")
        pos = len(self.entries)
        previous = self.rows[pos-1] if pos else None
        following = self.rows[pos] if pos < len(self.rows) else None
        after_command = (previous is not None and key(previous) == identity
                         and self.entries[-1]["state"] == "VERIFIED")
        before_command = (following is not None and key(following) == identity
                          and reason == "DEPENDENT_UNKNOWN")
        if not (after_command or before_command):
            raise ValueError("WRONG_PATH")
        regime, stage, model = identity
        self.lost[identity] = reason
        if stage == "prefix":
            self.lost[regime, "year", model] = "PREFIX_INCOMPLETE"
        self.skip()

    def skip(self):
        while len(self.entries) < len(self.rows):
            row = self._next()
            if key(row) not in self.lost:
                return
            self.entries.append({"slot": int(row["slot"]), "requested": False,
                                 "state": self.lost[key(row)]})

    def close(self, reason):
        if self.closed or reason not in ("TIME_STOP", "GLOBAL_STOP", "DONE"):
            raise ValueError("END_REASON")
        if self.pending is not None:
            raise ValueError("OPEN_RESERVATION")
        if reason == "DONE" and len(self.entries) != len(self.rows):
            raise ValueError("EARLY_END")
        for r in self.rows[len(self.entries):]:
            self.entries.append({"slot": int(r["slot"]), "requested": False, "state": reason})
        self.closed = True

    def totals(self):
        if not self.closed:
            raise ValueError("OPEN_LEDGER")
        result = {}
        for stage in ("prefix", "year"):
            for model in "HBM":
                selected = [e for r,e in zip(self.rows,self.entries,strict=True)
                            if (r["stage"], r["model"]) == (stage, model)]
                reserved = sum(e["requested"] for e in selected)
                result[stage+"_"+model] = dict(reserved=reserved, search_ceiling=4*reserved,
                                              unused=len(selected)-reserved)
        return result
