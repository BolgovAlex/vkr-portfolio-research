#!/usr/bin/env python3
"""Подготовить закрепленные входы для полного среза или префикса R21"""

import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
from datetime import date
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
R20 = "research/hq_reviews/r20"
R21 = "research/hq_reviews/r21"
ASSIGNMENT = "a4bf36e469be70b011ec177a6ce06bb5e0c2e7b1"
SNAPSHOT = "85e8456fc84db118d913e2a033a4f4fecaab8162"
LEDGER_RELEASE = "fe1368a5f6f4793726c5b2cb1a3463f856bc081a"
SIGNALS = ("2019-12-31", "2020-01-31")
FULL_END = "2020-02-03"
CUTOFF = {"full": FULL_END, "prefix": SIGNALS[-1]}

TRADE_KEY = ("model", "signal", "execution", "security_id")
EVENT_KEY = ("model", "date", "security_id", "type", "origin")
FILLS = (*TRADE_KEY, "archived_fill", "fill_price_usd")
COST = (*TRADE_KEY, "commission_usd")
EVENTS = (*EVENT_KEY, "amount_usd")
MARKS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
CLOSES = ("date", "security_id", "close_usd", "status")
PLAN = ("origin", "security_id", "scheduled_date")

RULES = {
    "assignment": f"{R21}/HQ_REVIEW_R21.md",
    "plan": f"{R21}/PLAN.md",
    "market_index": f"{R21}/market/manifest.csv",
    "market_provenance": f"{R21}/market_inputs.json",
    "r20_index": f"{R20}/prefix_files.csv",
    "postings": f"{R21}/postings.py",
    "ledger_r20": f"{R20}/results/sol_2/run.py",
    "roadmap": "ROADMAP.md",
    "repository_rules": "AGENTS.md",
}


class Failure(Exception):
    def __init__(self, status, source, key, reason):
        self.details = dict(status=status, source=source, key=key, reason=reason)
        super().__init__(reason)


def fail(source, reason, key=None, *, status="STOP"):
    raise Failure(status, str(source), {} if key is None else key, reason)


def diagnostic(error):
    if not isinstance(error, Failure):
        error = Failure("STOP", "CLI", {}, str(error))
    print(json.dumps(error.details, ensure_ascii=False), file=sys.stderr)
    return 2 if error.details["status"] == "UNKNOWN" else 1


def load_lock():
    lock = json.loads((HERE / "inputs.json").read_text(encoding="utf-8"))
    identity = lock["role"], lock["assignment_commit"], lock["snapshot_commit"], lock["ledger_r20_release"]
    if identity != ("sol_2", ASSIGNMENT, SNAPSHOT, LEDGER_RELEASE):
        fail("inputs.json", "закрепленные ревизии или роль не совпадают")
    return lock


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args], stderr=subprocess.PIPE)


def blob_id(revision, path):
    return git("rev-parse", "--verify", f"{revision}:{path}").decode("ascii").strip()


def pin_bytes(pin, revision, path):
    if (pin["revision"], pin["path"]) != (revision, path):
        fail("inputs.json", "неожиданный источник", {"revision": revision, "path": path})
    try:
        blob = blob_id(revision, path)
        assigned_blob = blob if revision == ASSIGNMENT else blob_id(ASSIGNMENT, path)
        payload = git("cat-file", "blob", blob)
    except (OSError, subprocess.CalledProcessError) as exc:
        fail(path, f"не удалось прочитать закрепленный объект {revision}", status="UNKNOWN")
    if blob != assigned_blob or blob != pin["git_blob"]:
        fail(path, "не совпадает Git blob", {"revision": revision})
    if hashlib.sha256(payload).hexdigest() != pin["sha256"]:
        fail(path, "не совпадает SHA-256", {"revision": revision})
    return payload


def csv_rows(payload, fields, source):
    try:
        reader = csv.reader(io.StringIO(payload.decode("utf-8"), newline=""), strict=True)
        if tuple(next(reader, ())) != fields:
            fail(source, "не совпадает заголовок")
        rows = []
        for row in reader:
            if len(row) != len(fields):
                fail(source, "не совпадает длина строки", {"line": reader.line_num})
            rows.append(dict(zip(fields, row)))
    except (UnicodeError, csv.Error) as exc:
        fail(source, f"некорректный CSV: {exc}")
    return rows


def table_index(rows, fields, source):
    out = {}
    for row in rows:
        key = tuple(row[name] for name in fields)
        if any(not value or value == "UNKNOWN" for value in key):
            fail(source, "неполный ключ", dict(zip(fields, key)), status="UNKNOWN")
        if key in out:
            fail(source, "повтор ключа", dict(zip(fields, key)))
        out[key] = row
    return out


def iso_day(value, source, field):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    fail(source, "нужна дата ISO", {field: value}, status="UNKNOWN" if value in ("", "UNKNOWN") else "STOP")


def verify_rules(lock):
    rules = {name: pin_bytes(lock["rules"][name], ASSIGNMENT, path) for name, path in RULES.items()}
    for name in ("postings", "ledger_r20"):
        path = RULES[name]
        if (ROOT / path).read_bytes() != rules[name]:
            fail(path, "исполняемый исходник не совпадает с закрепленным")
    if blob_id(LEDGER_RELEASE, RULES["ledger_r20"]) != lock["rules"]["ledger_r20"]["git_blob"]:
        fail(RULES["ledger_r20"], "исходник не совпадает с принятым выпуском R20")
    return rules


def source_rows(lock, group, name, path, fields, index=None):
    pin = lock[group][name]
    if index is not None:
        record = index.get((name,))
        if record is None or pin["sha256"] != record["sha256"]:
            fail(path, "хеш не совпадает с описью источника", {"file": name})
    return csv_rows(pin_bytes(pin, SNAPSHOT, path), fields, path)


def within(rows, field, end, source):
    selected = []
    for row in rows:
        day = iso_day(row[field], source, field)
        if not SIGNALS[0] <= day <= FULL_END:
            fail(source, "дата вне исходного отрезка", {field: day})
        if day <= end:
            selected.append(row)
    return selected


def write_csv(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def market_index(payload):
    source = RULES["market_index"]
    return table_index(csv_rows(payload, ("file", "sha256"), source), ("file",), source)


def market_rows(lock, manifest, group, name, fields):
    result = []
    for signal in SIGNALS:
        key = f"{signal}/{name}"
        result.extend(source_rows(lock, group, key, f"{R21}/market/{key}", fields, manifest))
    return result


def planned_dates(lock, manifest, end):
    source = "planned_dates.csv"
    fields = ("date", "security_id", "per_share_usd", "scheduled_date")
    plans = market_rows(lock, manifest, "plan_evidence", "events.csv", fields)
    dates = []
    for row in within(plans, "date", end, source):
        scheduled = iso_day(row["scheduled_date"], source, "scheduled_date")
        if scheduled < row["date"]:
            fail(source, "срок выплаты предшествует возникновению права", row)
        dates.append(dict(origin=row["date"], security_id=row["security_id"], scheduled_date=scheduled))
    table_index(dates, ("origin", "security_id"), source)
    return dates


def prepare(mode, dest):
    lock = load_lock()
    rules = verify_rules(lock)
    r20 = table_index(csv_rows(rules["r20_index"], ("path", "rows_or_top_keys", "sha256"), RULES["r20_index"]),
                      ("path",), RULES["r20_index"])
    market = market_index(rules["market_index"])
    end = CUTOFF[mode]
    output = {}
    for name, fields, bound, key in (
        ("calendar.csv", ("date",), "date", ("date",)),
        ("archive_fills.csv", FILLS, "execution", TRADE_KEY),
        ("expected_cost.csv", COST, "execution", TRADE_KEY),
    ):
        rows = source_rows(lock, "inputs", name, f"{R20}/prefix/{name}", fields, r20)
        if len(rows) != int(r20[(name,)]["rows_or_top_keys"]):
            fail(name, "число строк не совпадает с описью")
        table_index(rows, key, name)
        output[name] = fields, within(rows, bound, end, name)

    name = "all_events.csv"
    rows = source_rows(lock, "inputs", name, f"{R21}/{name}", EVENTS)
    table_index(rows, EVENT_KEY, name)
    output[name] = EVENTS, within(rows, "date", end, name)

    marks = market_rows(lock, market, "inputs", "marks.csv", MARKS)
    closes = market_rows(lock, market, "inputs", "closes.csv", CLOSES)
    table_index(marks, ("signal", "security_id"), "marks.csv")
    table_index(closes, ("date", "security_id"), "closes.csv")
    output["marks.csv"] = MARKS, within(marks, "signal", end, "marks.csv")
    output["closes.csv"] = CLOSES, within(closes, "date", end, "closes.csv")
    output["planned_dates.csv"] = PLAN, planned_dates(lock, market, end)

    calendar = [row["date"] for row in output["calendar.csv"][1]]
    expected_days = 23 if mode == "full" else 22
    if calendar != sorted(calendar) or len(calendar) != expected_days or calendar[-1] != end:
        fail("calendar.csv", "не совпадает число или порядок сессий среза", {"scope": mode})
    dest.mkdir(parents=True, exist_ok=False)
    for name, (fields, rows) in output.items():
        write_csv(dest / name, fields, rows)
    return {name: len(rows) for name, (_, rows) in output.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=CUTOFF)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    try:
        counts = prepare(args.scope, args.input)
    except (Failure, OSError, ValueError, KeyError) as exc:
        return diagnostic(exc)
    print("PASS", args.scope, ", ".join(f"{name}={count}" for name, count in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
