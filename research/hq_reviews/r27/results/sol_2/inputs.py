"""Прием только закрепленных таблиц штаба для авторской проверки"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from research.hq_reviews.r22 import packets
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger

from .window import (
    END, FILL_FIELDS, PACKET_FIELDS, START, Close, DatedSession, PacketFiles, SignalData,
    TrustedHashes, Window, csv_rows, encode_csv,
)


HQ = Path("research/hq_reviews")
BASE, R25 = HQ / "r27", HQ / "r25"
ARCHIVE = R25 / "pilot/nominal"
R21 = HQ / "r21/market"
R26_LEDGER = HQ / "r26/results/sol_2/output"
ASSIGNMENT = "b12496b98e1b77ac84e141ae7253bd4adc5ce3cb"
JAN, FEB = "2020-01-31", "2020-02-03"
BOOKS = ("B", "H", "M")
FE = "CUSIP.337932107"
RIGHT_FIELDS = ("model", "security_id", "origin", "scheduled_date", "amount_usd")


def table(root, path):
    with (root / path).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file, strict=True))


def require(ok, action, reason, **key):
    ledger.require(ok, action, reason, **key)


def lock():
    spec = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
    require(spec["assignment_commit"] == ASSIGNMENT and spec["role"] == "sol_2", "input_gate", "assignment_pin")
    return spec


def verified_group(root, entries):
    hashes = {}
    for entry in entries:
        path = entry["path"]
        try:
            digest = sha256((root / path).read_bytes()).hexdigest()
        except OSError as exc:
            raise ledger.LedgerError("STOP", "input_gate", "missing_pinned_file", source=path) from exc
        require(digest == entry["sha256"], "input_gate", "source_hash_mismatch", source=path)
        hashes[path] = digest
    return hashes


@dataclass
class Grid:
    sessions: ledger.Calendar
    windows: dict[str, dict]
    terms: dict[str, dict]
    universe: dict[str, tuple[dict, ...]]
    marks: dict[str, tuple[dict, ...]]

    def window(self, signal, model, mode):
        row = self.terms[signal]
        return Window(model, signal, row["execution"], row["boundary"], row["boundary_type"], mode)

    def signal_data(self, signal):
        return SignalData(self.windows[signal], self.universe[signal], self.marks[signal])


def grid(root):
    windows = {r["signal"]: r for r in table(root, R25 / "inputs/windows.csv")}
    terms = {r["signal"]: r for r in table(root, BASE / "inputs/settlement.csv")}
    dates = tuple(r["date"] for r in table(root, R25 / "inputs/sessions.csv"))
    require(len(dates) == 252 and dates == tuple(sorted(set(dates))) and dates[-1] == END,
            "calendar", "session_keys")
    require(len(terms) == 12 and terms.keys() == windows.keys(), "calendar", "window_keys")
    rules = {}
    for signal, row in sorted(terms.items()):
        exec_day, due, on, after, cut = (row[k] for k in (
            "execution", "t_plus_2", "first_on_or_after", "strictly_after", "boundary",
        ))
        require((exec_day, cut) == (windows[signal]["execution"], windows[signal]["end"]) and
                row["boundary_type"] == ("END" if cut == END else "SIGNAL") and
                exec_day < due <= on < after <= cut <= END, "calendar", "settlement_window", signal=signal)
        i, j = bisect_left(dates, due), bisect_right(dates, due)
        require((on, after) == (dates[i], dates[j]) and row["account_cash"] == "UNKNOWN", "calendar",
                "settlement_open_dates_or_actual_cash", signal=signal)
        rules[exec_day] = ledger.Settlement(due, on, after)

    def by_signal(path):
        result = defaultdict(list)
        for row in table(root, path):
            if row["signal"] in windows:
                result[row["signal"]].append(row)
        return {key: tuple(value) for key, value in result.items()}

    universe = by_signal(R25 / "inputs/universe.csv")
    marks = by_signal(R25 / "results/sol_1/output/marks.csv")
    return Grid(ledger.Calendar(dates, rules), windows, terms, universe, marks)


def seal_files(window, orders, fills):
    """Фиксация только искусственных пакетов"""
    envelopes = packets.seal([window.key], orders)
    return PacketFiles(encode_csv(PACKET_FIELDS, envelopes), encode_csv(packets.FIELDS, orders),
                       encode_csv(FILL_FIELDS, fills))


def trusted(snapshot_sha, files):
    return TrustedHashes(snapshot_sha, sha256(files.packets).hexdigest(), sha256(files.orders).hexdigest())


@dataclass
class PilotTape:
    packets: tuple[dict, ...]
    orders: tuple[dict, ...]
    fills: tuple[dict, ...]
    sessions: dict[tuple[str, str], DatedSession]

    def packet(self, window):
        key = tuple(window.key.values())

        def selected(rows):
            return [r for r in rows if tuple(r[c] for c in packets.PACKAGE) == key]

        # Срез наследует исходную строку описи и ее хеш подач
        return PacketFiles(encode_csv(PACKET_FIELDS, selected(self.packets)),
                           encode_csv(packets.FIELDS, selected(self.orders)),
                           encode_csv(FILL_FIELDS, selected(self.fills)))

    def feed(self, model):
        return tuple(v for (m, _), v in sorted(self.sessions.items()) if m == model)


def pilot_tape(root, common, signal, through, stage):
    home = root / ARCHIVE / stage
    # Родительские таблицы уже независимо проверены по SHA-256
    envelopes = csv_rows((home / "packets.csv").read_bytes(), PACKET_FIELDS)
    orders = csv_rows((home / "orders.csv").read_bytes(), packets.FIELDS)
    fills = csv_rows((home / "fills.csv").read_bytes(), FILL_FIELDS)
    require(len(orders) == len(fills) == (30 if stage == "prefix" else 64), "pilot", "fill_count", signal=signal)
    days = tuple(d for d in common.sessions.sessions if signal < d <= through)
    quotes = defaultdict(list)
    for r in table(root, R21 / signal / "closes.csv"):
        d, sid = r["date"], r["security_id"]
        if signal < d <= through:
            approved = r["status"] == "conditional_nominal_vendor_close"
            quotes[d].append(Close(signal, d, sid, r["close_usd"] if approved else None,
                                   "PASS" if approved else "UNKNOWN", r["status"] if not approved else ""))
    terms = {}
    for row in table(root, R21 / signal / "events.csv"):
        if signal < row["date"] <= through:
            key = row["security_id"], row["date"]
            require(key not in terms, "event_input", "duplicate_pilot_terms", signal=signal, security_id=key[0],
                    date=key[1])
            terms[key] = row["scheduled_date"], ledger.money(row["per_share_usd"])
    events, between = defaultdict(list), defaultdict(list)
    counts = defaultdict(int)
    for r in table(home, "events.csv"):
        model, d, sid, typ, origin = (r[f] for f in ("model", "date", "security_id", "type", "origin"))
        if not signal < d <= through:
            continue
        require(model in BOOKS and typ in (ledger.ENTITLEMENT, ledger.PAYMENT), "pilot", "event_type_or_model",
                model=model, signal=signal, date=d, security_id=sid)
        date_and_rate = terms.get((sid, origin), (None, None)) if typ == ledger.ENTITLEMENT else (None, None)
        item = ledger.Event(model, d, sid, typ, origin, ledger.money(r["amount_usd"]), *date_and_rate)
        if d in days:
            events[model, d].append(item)
        else:
            between[model, days[bisect_right(days, d)]].append(item)
        counts[typ] += 1
    want = (15, 6) if stage == "prefix" else (0, 3)
    require((counts[ledger.ENTITLEMENT], counts[ledger.PAYMENT]) == want, "pilot", "event_count", signal=signal)
    sessions = {
        (m, d): DatedSession(d, tuple(quotes[d]), tuple(events[m, d]), True, tuple(between[m, d]))
        for m in BOOKS for d in days
    }
    return PilotTape(tuple(envelopes), tuple(orders), tuple(fills), sessions)


def normalized(rows, keys, numeric):
    result = {}
    for row in rows:
        key = tuple(row[f] for f in keys)
        require(key not in result, "pilot_compare", "duplicate_key", **dict(zip(keys, key)))
        result[key] = {k: ledger.money(v) if k in numeric else v for k, v in row.items()}
    return result


def compare(actual, control, keys, numeric, label):
    left, right = normalized(actual, keys, numeric), normalized(control, keys, numeric)
    require(left.keys() == right.keys(), "pilot_compare", label + "_keys")
    for key, row in left.items():
        require(row == right[key], "pilot_compare", label + "_values", **dict(zip(keys, key)))


def rights_rows(snapshot):
    return [
        dict(zip(RIGHT_FIELDS, (snapshot["model"], r["security_id"], r["origin"], r["planned"], r["amount"])))
        for r in snapshot["rights"]
    ]
