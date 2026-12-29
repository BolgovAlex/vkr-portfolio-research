"""Только опись R87 и таблица напечатанных оценок R86."""

import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
import re

from geometry import METHODS

BASE = "02c751ef5fe7051a118a6eb96872096a91879f84"
MANIFEST = "dd762ba232ac990ecbe7268b6656116395cbe5e701b93b348324d8c88017b618"
ROOT = Path("research/hq_reviews")
KEY = ("year", "signal", "date", "security_id")


class Stop(ValueError):
    def __init__(self, key, reason):
        self.key = "/".join(key) if isinstance(key, tuple) else key
        self.reason = reason
        super().__init__(self.key, reason)


@dataclass(frozen=True)
class Case:
    key: tuple[str, str, str, str]
    status: str
    candidate: int
    estimates: dict[str, Q]

    def fields(self) -> dict:
        return dict(zip(KEY, self.key, strict=True))


def require(ok, key, reason):
    if not ok:
        raise Stop(key, reason)


def verify(root):
    listing = (root / ROOT / "r87/astra.sha256").read_bytes()
    require(sha256(listing).hexdigest() == MANIFEST, "astra.sha256", "MANIFEST")
    for record in listing.decode().splitlines():
        expected, file = record.split("  ")
        path = root / file
        require(path.resolve() == path and sha256(path.read_bytes()).hexdigest() == expected,
                file, "INPUT_SHA256")


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def parse(row):
    k = tuple(row[name] for name in KEY)
    year, signal, day, code = k
    try:
        valid = all(date.fromisoformat(d).isoformat() == d for d in (day, signal))
    except ValueError:
        valid = False
    require(valid and year in ("2019", "2021") and day[:4] == year and signal < day
            and code.startswith("CUSIP."), k, "KEY")
    status = row["price_status"]
    raw = row["candidate_cents"]
    require(re.fullmatch(r"[1-9][0-9]*", raw), k, "CANDIDATE_CENTS")
    require((status == "UNKNOWN" and row["conditional_cents"] == "") or
            (status == "CASH_ONLY" and row["conditional_cents"] == raw), k, "PRICE_STATUS")
    estimates = {}
    for method in METHODS:
        value = row[method.lower() + "_cents"]
        if value == "" and method in ("MEAN5", "MED5"):
            continue
        require(re.fullmatch(r"[0-9]+\.[0-9]{6}", value) and Q(value) > 0, k, method)
        estimates[method] = Q(value)
    require(("MEAN5" in estimates) == ("MED5" in estimates), k, "FIVE_PRICE_PAIR")
    return Case((year, signal, day, code), status, int(raw), estimates)


def load(root):
    verify(root)
    base = root / ROOT
    focus = [tuple(r[name] for name in KEY) for r in rows(base / "r87/keys.csv") if r["focus"] == "1"]
    cases = [parse(row) for row in rows(base / "r86/acceptance/output/priority.csv")]
    keys = [c.key for c in cases]
    require(len(keys) == len(set(keys)) == len(focus) == 20 and sorted(keys) == sorted(focus),
            "priority.csv", "FOCUS_KEYS")
    require(len({c.key[2] for c in cases}) == 19 and sum(c.status == "UNKNOWN" for c in cases) == 16,
            "priority.csv", "SAMPLE")
    return sorted(cases, key=lambda c: c.key)
