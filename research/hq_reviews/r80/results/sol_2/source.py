"""Закрепленные входы группы tape и проверка описи."""

import csv
from dataclasses import dataclass
from hashlib import sha256
from io import StringIO


BASE = "research/hq_reviews/r80"
SOURCE = "dd6d911ecf85171c9ecf8a95aac421a0e8282c8b"
MANIFEST = f"{BASE}/tape.sha256"
MANIFEST_SHA = "385b5eb74a8226f8ec5f9914ea552e8e4da88e139f1688597e9c3f4076b2b6ee"
PANEL = f"{BASE}/panel"
PANEL_MANIFEST = f"{PANEL}/files.sha256"
SIGNALS = "research/hq_reviews/r79/decision_dates.csv"
ACTIVE = "research/hq_reviews/r79/shared/active.csv"
YEARS = ("2019", "2020", "2021")


class TapeIssue(ValueError):
    def __init__(self, status, key, reason, scope):
        super().__init__(f"{status} {key}: {reason}")
        self.fields = {"status": status, "key": key, "reason": reason, "scope": scope}


def check(condition, key, reason, scope, status="STOP"):
    if not condition:
        raise TapeIssue(status, key, reason, scope)


@dataclass(frozen=True)
class Rows:
    calendar: tuple[dict, ...]
    signals: tuple[dict, ...]
    active: tuple[dict, ...]
    marks: tuple[dict, ...]
    closes: tuple[dict, ...]
    events: tuple[dict, ...]


def manifest(data, name):
    pins = {}
    for line in data.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        check(relative not in pins, relative, f"duplicate entry in {name}", "input provenance")
        pins[relative] = digest
    return pins


def load(root, verified):
    def read(path):
        try:
            return (root / path).read_bytes()
        except FileNotFoundError as exc:
            raise TapeIssue("UNKNOWN", path, "pinned input missing", "input provenance") from exc

    raw = read(MANIFEST)
    check(sha256(raw).hexdigest() == MANIFEST_SHA, MANIFEST, "SHA-256 differs", "input provenance")
    verified[MANIFEST] = MANIFEST_SHA
    pins = manifest(raw, MANIFEST)

    def verify(path, panel_pins=None):
        data = read(path)
        digest = sha256(data).hexdigest()
        check(digest == pins.get(path), path, "SHA-256 differs from tape manifest", "input provenance")
        if panel_pins is not None:
            check(digest == panel_pins.get(path), path, "SHA-256 differs from panel manifest", "input provenance")
        verified[path] = digest
        return data

    panel = manifest(verify(PANEL_MANIFEST), PANEL_MANIFEST)

    def parse(path):
        data = verify(path, panel if path.startswith(PANEL + "/") else None)
        return tuple(csv.DictReader(StringIO(data.decode("utf-8"))))

    return Rows(
        calendar=parse(f"{PANEL}/calendar.csv"),
        signals=parse(SIGNALS),
        active=parse(ACTIVE),
        marks=parse(f"{PANEL}/marks.csv"),
        closes=tuple(row for year in YEARS for row in parse(f"{PANEL}/closes_{year}.csv")),
        events=parse(f"{PANEL}/events.csv"),
    )
