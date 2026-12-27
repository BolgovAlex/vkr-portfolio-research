"""Чтение закрытий и денежных компонентов из закрепленных годовых журналов."""

import csv
from dataclasses import dataclass
import gzip
from hashlib import sha256
from io import StringIO
import json


BASE = "research/hq_reviews/r77"
SOURCE = "b212f4b1cd87c72b07c805b5fd9db9b253133f83"
START_DATE = "2019-12-31"
MICRO = 1_000_000
START = 100_000 * MICRO
REGIMES = ("0", "1", "2")
MODELS = ("H", "B", "M")
KEYS = tuple((regime, model) for regime in REGIMES for model in MODELS)
CALENDAR = "research/hq_reviews/r71/layout/sessions.csv"
PATHS = f"{BASE}/m04/paths.csv"
RECORD = f"{BASE}/m04/record"
MANIFEST = f"{RECORD}/manifest.json"
RISK = f"{RECORD}/risk.json"
ROLE_MANIFEST = f"{BASE}/role.sha256"
ROLE_DIGEST = "f1bc0d436f98236df3058ac344da48fa8bb4ac93dcda257ad7299d27e9ba43f3"


@dataclass(frozen=True)
class Close:
    date: str
    nav: int
    price: int
    earned: int
    fee: int

    @property
    def changes(self):
        return self.price, self.earned, -self.fee


@dataclass(frozen=True)
class Book:
    regime: str
    model: str
    closes: tuple[Close, ...]
    status: str
    reason: str | None
    blocked_exits: int

    @property
    def last(self):
        return self.closes[-1]


def require(condition, where, reason):
    if not condition:
        raise ValueError(f"{where}: {reason}")


def csv_rows(data):
    return csv.DictReader(StringIO(data.decode("utf-8")))


def read_book(document, calendar, regime, model):
    key = f"{regime}/{model}"
    first = document["initial"]
    require(
        (first["date"], first["model"], first["nav_micro"]) == (START_DATE, model, START),
        key, "wrong initial account",
    )
    observations = document["observations"]
    size = len(observations)
    require(0 < size <= len(calendar), key, "invalid count of closes")
    require(("end" in document) != ("local" in document), key, "expected exactly one end or local boundary")
    complete = "end" in document
    closes, previous = [], START
    for index, (date, observed) in enumerate(zip(calendar[:size], observations, strict=True), start=1):
        where = f"{key}/{date}"
        advance = observed["record"]["payload"]["advance"]
        account = advance["account"]
        require(
            observed["date"] == account["date"] == date and account["model"] == model,
            where, "dates are not the exact calendar prefix or model differs",
        )
        expected_continuation = "STOP" if index == size and not complete else "OK"
        require(
            advance["status"] == "OK" and advance["continuation"]["status"] == expected_continuation,
            where, "invalid close or continuation boundary",
        )
        day = Close(date, account["nav_micro"], advance["price_micro"], advance["earned_micro"], advance["cost_micro"])
        require(
            all(type(value) is int for value in (day.nav, day.price, day.earned, day.fee))
            and min(day.nav, day.earned, day.fee) >= 0,
            where, "invalid micro amount",
        )
        require(day.nav == previous + sum(day.changes), where, "NAV does not reconcile")
        closes.append(day)
        previous = day.nav

    last = closes[-1]
    blocked_exits = len(advance["unfilled_exits"])
    reason = None
    if complete:
        end = document["end"]
        require(
            end["completed"] == size == len(calendar) and
            (end["regime"], end["model"], end["stage"]) == (regime, model, "year") and
            (end["account"]["date"], end["account"]["nav_micro"]) == (last.date, last.nav) and
            blocked_exits == 0,
            key, "terminal account differs from last verified close",
        )
    else:
        local = document["local"]
        require(
            local["completed"] == size and
            local["last_verified"] == local["blocked_at"] == last.date and
            local["status"] == "UNKNOWN" and local["terminal_micro"] is None and
            local["reason"] == "REQUIRED_EXIT" and blocked_exits > 0,
            key, "unverified or contradictory stop boundary",
        )
        reason = local["reason"]
    return Book(regime, model, tuple(closes), "COMPLETE" if complete else "STOP", reason, blocked_exits)


def match_index(book, index):
    key = f"{book.regime}/{book.model}"
    last = book.last
    status = "COMPLETE" if book.status == "COMPLETE" else book.reason
    terminal = str(last.nav) if book.status == "COMPLETE" else ""
    actual = (last.date, last.nav, len(book.closes), status, terminal, book.blocked_exits)
    expected = (
        index["last_verified"], int(index["last_nav_micro"]), int(index["sessions"]),
        index["status"], index["terminal_micro"], int(index["unfilled_exits"]),
    )
    require(actual == expected, key, "path index differs from journal")
    actual_money = (
        sum(day.price for day in book.closes),
        sum(day.earned for day in book.closes),
        sum(day.fee for day in book.closes),
    )
    expected_money = tuple(int(index[k]) for k in ("price_micro", "earned_micro", "cost_micro"))
    require(actual_money == expected_money, key, "monetary totals differ from the path index")


def load(root):
    hashes = {}
    manifest_data = (root / ROLE_MANIFEST).read_bytes()
    require(sha256(manifest_data).hexdigest() == ROLE_DIGEST, ROLE_MANIFEST, "SHA-256 differs")
    hashes[ROLE_MANIFEST] = ROLE_DIGEST
    pins = {}
    for line in manifest_data.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        require(relative not in pins, ROLE_MANIFEST, f"duplicate entry {relative}")
        pins[relative] = digest

    def read(relative, journal_pins=None):
        data = (root / relative).read_bytes()
        digest = sha256(data).hexdigest()
        require(digest == pins.get(relative), relative, "SHA-256 differs from role manifest")
        if journal_pins is not None:
            filename = relative.rsplit("/", 1)[-1]
            require(digest == journal_pins.get(filename), relative, "SHA-256 differs from journal manifest")
        hashes[relative] = digest
        return data

    journal_pins = json.loads(read(MANIFEST))
    dates = tuple(row["date"] for row in csv_rows(read(CALENDAR)))
    require(
        len(dates) == 252 and tuple(sorted(set(dates))) == dates and dates[-1] == "2020-12-30",
        CALENDAR, "not the declared calendar",
    )
    index = {}
    for row in csv_rows(read(PATHS)):
        if row["stage"] != "year":
            continue
        key = (row["regime"], row["model"])
        require(key in KEYS and key not in index, PATHS, "unexpected or repeated year key")
        index[key] = row
    require(set(index) == set(KEYS), PATHS, "year index incomplete")

    books = {}
    for regime, model in KEYS:
        path = f"{RECORD}/{regime}_year_{model}.json.gz"
        document = json.loads(gzip.decompress(read(path, journal_pins)))
        book = read_book(document, dates, regime, model)
        match_index(book, index[regime, model])
        books[regime, model] = book
    risk = json.loads(read(RISK, journal_pins))["books"]
    weights = {regime: index[regime, "H"]["weight"] for regime in REGIMES}
    for regime, model in KEYS:
        require(index[regime, model]["weight"] == weights[regime], PATHS, "different weights by policy")
    return dates, books, weights, risk, hashes
