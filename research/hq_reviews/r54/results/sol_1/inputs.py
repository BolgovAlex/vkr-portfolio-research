"""Закрепленные данные для автономного применения модуля позиций"""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from .bridge import MODELS, SCOPE, fixture_rows, load_book


HERE = Path(__file__).resolve().parent
BASE = "66bbe6a432e4d31c155669e1b73d6e2ecda2b981"
R54 = "research/hq_reviews/r54/inputs"
FILES = ("handoff.sha256", "kit.csv", "universe.csv", "versions.csv", "packets.csv", "cash.csv",
         "old.csv", "events.csv", "certificate.csv")
METHODS = ("LOCKED", "RESTATED")
FE = "CUSIP.337932107"
RATES = {"CUSIP.00206R102": 110_000, "CUSIP.233331107": 230_000, "CUSIP.478160104": 370_000}


@dataclass(frozen=True)
class Money:
    cash: int
    old: int
    new: int
    fe: int


@dataclass(frozen=True)
class Edition:
    sid: str
    tick: int
    initial: int
    corrected: int


def check(condition, message):
    if not condition:
        raise ValueError(message)


def verify(folder):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    check(manifest["revision"] == BASE and manifest["scope"] == SCOPE
          and hashes.keys() == {f"{R54}/{name}" for name in FILES}, "другая опись Сол 1")
    raw = {}
    for name in FILES:
        path = folder / name
        check(path.is_file(), f"UNKNOWN отсутствует закрепленный вход {name}")
        check(path.resolve() == path, f"закрепленный вход заменен ссылкой {name}")
        raw[name] = path.read_bytes()
        check(sha256(raw[name]).hexdigest() == hashes[f"{R54}/{name}"], f"отличается SHA-256 {name}")
    handoff = {}
    for line in raw["handoff.sha256"].decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        check(name not in handoff, f"повтор ключа передачи {name}")
        handoff[name] = digest
    check(handoff == {k: v for k, v in hashes.items() if not k.endswith("handoff.sha256")}, "другая опись передачи")
    return hashes


def read_editions(folder, universe):
    rows = fixture_rows(folder, "versions.csv", ("security_id", "version"))
    expected = [sid for (sid,), row in sorted(universe.items()) if row["need_price"] == "YES"]
    check(len(expected) == 19 and rows.keys() == {(sid, version) for sid in expected for version in ("1", "2")},
          "неполный набор редакций")
    editions = []
    for tick, sid in enumerate(expected, 1):
        first, corrected = rows[sid, "1"], rows[sid, "2"]
        check(first["session"] == corrected["session"] == "S" and first["available_tick"] == "0"
              and corrected["available_tick"] == universe[sid,]["correction_tick"] == str(tick),
              f"конфликт доступности редакции {sid}")
        edition = Edition(sid, tick, int(first["cents"]), int(corrected["cents"]))
        check(min(edition.initial, edition.corrected) > 0, f"неизвестная цена {sid}")
        editions.append(edition)
    return tuple(editions)


def money_inputs(folder, hashes, universe, books):
    claims = fixture_rows(folder, "old.csv", ("model", "security_id", "origin"))
    events = fixture_rows(folder, "events.csv", ("security_id",))
    certificate = fixture_rows(folder, "certificate.csv", ("session",))
    check(certificate.keys() == {("S",)}, "нет свидетельства тестовой сессии")
    cert = certificate["S",]
    check(cert["universe_sha256"] == hashes[f"{R54}/universe.csv"] and cert["events_sha256"] == hashes[f"{R54}/events.csv"]
          and cert["completeness"] == "FIXTURE_ONLY" and cert["market_completeness"] == "UNKNOWN"
          and cert["authorization"] == "NOT_GRANTED" and (cert["records"], cert["cash_events"]) == ("24", "3"),
          "отличается свидетельство закрепленного состава")
    check(events.keys() == universe.keys() and len(events) == 24, "UNKNOWN неполнота списка тестовых событий")
    rates = {}
    for (sid,), row in events.items():
        rate = int(row["rate_micro"])
        check(row["session"] == "S" and (row["event_type"], rate) ==
              (("CASH", RATES[sid]) if sid in RATES else ("NONE", 0)), f"другая тестовая ставка {sid}")
        if rate:
            rates[sid] = rate
    by_model = {}
    for model in MODELS:
        book, cash, _ = books[model]
        old = [row for (name, _, _), row in claims.items() if name == model]
        amounts = [int(row["amount_micro"]) for row in old]
        fe = [int(row["amount_micro"]) for row in old if row["security_id"] == FE and row["non_session"] == "YES"]
        check(len(old) == 6 and len(fe) == 1 and min(amounts) >= 0, f"неполные старые требования {model}")
        new = sum(book[sid].held * rate for sid, rate in rates.items() if sid in book)
        by_model[model] = Money(cash, sum(amounts), new, fe[0])
    check(len(claims) == 18, "другое число старых требований")
    return by_model


def load(folder):
    hashes = verify(folder)
    universe = fixture_rows(folder, "universe.csv", ("security_id",))
    books = {model: load_book(folder, model) for model in MODELS}
    editions = read_editions(folder, universe)
    return editions, books, money_inputs(folder, hashes, universe, books)
