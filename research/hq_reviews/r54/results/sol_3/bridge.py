"""Прием искусственного свидетельства и начисление прав до сделок R54."""

import csv
import hashlib
import io
from pathlib import Path
from typing import NamedTuple

SCOPE = "SYNTHETIC_ONLY"
SESSION = "S"
FE = "CUSIP.337932107"
COMMON_PACKET_KEYS = frozenset("""
CUSIP.00206R102 CUSIP.023608102 CUSIP.233331107 CUSIP.26441C204
CUSIP.29364G103 CUSIP.478160104 CUSIP.494368103 CUSIP.580135101
CUSIP.61174X109 CUSIP.65473P105 CUSIP.704326107 CUSIP.713448108
CUSIP.74834L100 CUSIP.760759100 CUSIP.871829107 CUSIP.92343V104
CUSIP.92345Y106 CUSIP.931142103 CUSIP.94106L109
""".split())
PACKET_KEYS = {"H": COMMON_PACKET_KEYS | {FE}, "B": COMMON_PACKET_KEYS, "M": COMMON_PACKET_KEYS | {FE}}
CERT_FIELDS = (
    "session", "data_version", "scope", "universe_sha256", "events_sha256", "records",
    "cash_events", "completeness", "market_completeness", "authorization",
)
UNIVERSE_FIELDS = ("security_id", "correction_tick", "need_price", "need_events", "scope")
EVENT_FIELDS = ("session", "security_id", "event_type", "rate_micro", "scope")
OLD_FIELDS = ("model", "security_id", "origin", "amount_micro", "non_session", "scope")


def require(ok, reason):
    if not ok:
        raise ValueError(f"STOP: {reason}")


def read_bytes(folder, filename):
    try:
        return (Path(folder) / filename).read_bytes()
    except OSError as error:
        raise ValueError(f"STOP: недоступен вход {filename}") from error


def rows(body, filename, columns):
    try:
        reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline=""), strict=True)
        fields = reader.fieldnames or []
        require(set(columns) <= set(fields) and len(set(fields)) == len(fields), f"заголовок {filename}")
        records = list(reader)
    except (UnicodeError, csv.Error) as error:
        raise ValueError(f"STOP: формат {filename}") from error
    require(all(None not in row and None not in row.values() for row in records), f"поля {filename}")
    return records


def integer(value, key):
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"STOP: целое значение {key}") from error


class Declaration(NamedTuple):
    sid: str
    event_type: str
    rate: int


class Witness(NamedTuple):
    declarations: dict
    universe: dict


class OldRight(NamedTuple):
    sid: str
    origin: str
    amount: int
    non_session: bool


class Posting(NamedTuple):
    sid: str
    origin: str
    kind: str
    held: int | None
    rate: int | None
    old: int
    earned: int
    paid: int
    opened: bool

    @property
    def open_amount(self):
        return self.old + self.earned - self.paid


def certified_events(certificate, universe_body, event_body):
    certificates = rows(certificate, "certificate.csv", CERT_FIELDS)
    require(len(certificates) == 1, "единственная запись certificate.csv")
    cert = certificates[0]
    require(
        (cert["session"], cert["data_version"], cert["scope"], cert["completeness"],
         cert["market_completeness"], cert["authorization"]) ==
        (SESSION, "TEST_V1", SCOPE, "FIXTURE_ONLY", "UNKNOWN", "NOT_GRANTED"),
        "версия, сессия или область certificate.csv",
    )
    require(cert["universe_sha256"] == hashlib.sha256(universe_body).hexdigest(), "SHA-256 universe.csv")
    require(cert["events_sha256"] == hashlib.sha256(event_body).hexdigest(), "SHA-256 events.csv")
    record_count = integer(cert["records"], "certificate.records")
    cash_count = integer(cert["cash_events"], "certificate.cash_events")
    require((record_count, cash_count) == (24, 3), "число событий certificate.csv")
    universe = {}
    for row in rows(universe_body, "universe.csv", UNIVERSE_FIELDS):
        sid = row["security_id"]
        require(sid and sid == sid.strip() and sid not in universe
                and row["scope"] == SCOPE and row["need_events"] == "YES", f"ключ состава {sid!r}")
        universe[sid] = row
    require(len(universe) == record_count, "состав из 24 выпусков")
    declarations = {}
    for row in rows(event_body, "events.csv", EVENT_FIELDS):
        sid, kind = row["security_id"], row["event_type"]
        require(row["session"] == SESSION and row["scope"] == SCOPE
                and sid in universe and sid not in declarations, f"ключ декларации {sid!r}")
        rate = integer(row["rate_micro"], f"ставка {sid}")
        require((kind == "CASH" and rate > 0) or (kind == "NONE" and rate == 0), f"декларация {sid}")
        declarations[sid] = Declaration(sid, kind, rate)
    missing = universe.keys() - declarations.keys()
    require(not missing, f"UNKNOWN неполные декларации {', '.join(sorted(missing))}")
    require(sum(d.event_type == "CASH" for d in declarations.values()) == cash_count, "число CASH")
    return Witness(declarations, universe)


def load_certificate(folder):
    return certified_events(
        read_bytes(folder, "certificate.csv"), read_bytes(folder, "universe.csv"), read_bytes(folder, "events.csv"),
    )


def held_quantities(folder, universe):
    held = {}
    for row in rows(read_bytes(folder, "packets.csv"), "packets.csv", ("model", "security_id", "held", "scope")):
        model, sid = row["model"], row["security_id"]
        key = model, sid
        require(model in PACKET_KEYS and sid in universe and key not in held and row["scope"] == SCOPE, f"ключ позиции {key}")
        amount = integer(row["held"], f"held {key}")
        require(amount >= 0, f"held {key}")
        held[key] = amount
    for model, expected in PACKET_KEYS.items():
        actual = {sid for m, sid in held if m == model}
        require(
            actual == expected,
            f"состав сохраненных позиций {model}: пропущены {sorted(expected - actual)}, лишние {sorted(actual - expected)}",
        )
    return held


def old_rights(folder, universe):
    claims = {model: [] for model in PACKET_KEYS}
    seen = set()
    for row in rows(read_bytes(folder, "old.csv"), "old.csv", OLD_FIELDS):
        model, sid, origin = row["model"], row["security_id"], row["origin"]
        key = model, sid, origin
        require(model in claims and sid in universe and origin and origin != SESSION
                and key not in seen and row["scope"] == SCOPE, f"ключ старого права {key}")
        amount = integer(row["amount_micro"], f"сумма {key}")
        require(amount >= 0 and row["non_session"] in ("YES", "NO"), f"старое право {key}")
        seen.add(key)
        claims[model].append(OldRight(sid, origin, amount, row["non_session"] == "YES"))
    for model, records in claims.items():
        non_session = [r.sid for r in records if r.non_session]
        require(len(records) == 6 and non_session == [FE], f"старая очередь или срок FE {model}")
    return claims


def postings(folder, model, policy):
    if policy == "STRICT":
        raise ValueError("STOP: FE_NONSESSION CUSIP.337932107")
    require(model in PACKET_KEYS and policy in ("KEEP", "PLAN_CLOSE"), f"книга или режим {model}/{policy}")
    witness = load_certificate(folder)
    held = held_quantities(folder, witness.universe)
    old = old_rights(folder, witness.universe)[model]
    result = []
    for claim in sorted(old, key=lambda x: (x.sid, x.origin)):
        closed = policy == "PLAN_CLOSE" and claim.non_session
        result.append(Posting(
            claim.sid, claim.origin, "OLD", None, None, claim.amount, 0, claim.amount if closed else 0, not closed,
        ))
    for d in sorted(witness.declarations.values()):
        if d.event_type == "CASH":
            shares = held.get((model, d.sid), 0)
            result.append(Posting(d.sid, SESSION, "NEW", shares, d.rate, 0, shares*d.rate, 0, True))
    return result


def entitlements(folder, model, policy):
    entries = postings(folder, model, policy)
    return dict(
        old_micro=sum(row.old for row in entries),
        earned_micro=sum(row.earned for row in entries),
        paid_micro=sum(row.paid for row in entries),
        open_micro=sum(row.open_amount for row in entries),
        open_count=sum(row.opened for row in entries),
    )
