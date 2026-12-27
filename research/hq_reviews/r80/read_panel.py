"""Однократная подготовка датированной выборки, см. PANEL_PROTOCOL.md"""
import csv
import hashlib
import io
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = "667befc6b4d16ecb31bdf8b2c286aa98ed4b2824"
PINS = "3c1d6b4d4b894bac9b5c490405f958342c680ac6dad1cbf393f4b3c5b96b8b6f"
YEARS = {"2019": ("2018-12-31", "2019-12-31"), "2020": ("2019-12-31", "2020-12-30"),
         "2021": ("2020-12-31", "2021-12-31")}
FIELDS = {
    "marks": "signal_at_utc next_scheduled_session close_nominal_candidate_usd nominal_mark_admitted "
             "mark_status latest_anchor_session latest_anchor_published_at_utc last_provider_basis_event "
             "anchor_count anchor_accessions provider_to_nominal_scale max_relative_anchor_error",
    "paths": "date nominal_close_candidate_usd quote_status share_factor_from_anchor cash_failure basis_failure",
    "events": "date event_type event_status cash_usd split_ratio payable_on basis_failure cash_failure",
}
HEADER = {"calendar": "year,date,trading,settlement,signal",
          "marks": "year,signal,security_id,ordinal,rows,status,reason,cents",
          "closes": "year,signal,date,security_id,ordinal,rows,status,reason,cents,event_rows",
          "events": "year,signal,date,security_id,trading,kind,rows,status,cash_usd,ratio,scheduled"}


def require(ok):
    if not ok:
        raise ValueError("STOP")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], stderr=subprocess.DEVNULL).strip().decode()


def records(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)


def collect():
    pins = (HERE / "panel_sources.csv").read_bytes()
    require(digest(pins) == PINS)
    files = {}
    for item in records(pins):
        key, name = item["domain"], item["path"]
        require(key not in files and git("rev-parse", BASE + ":" + name) == item["oid"])
        data = (ROOT / name).read_bytes()
        require(hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == item["oid"])
        require(digest(data) == item["sha256"])
        files[key] = data
    require(set(files) == set(FIELDS) | {"sessions", "active", "calendar"})
    return files


def days(a, b):
    d = date.fromisoformat(a)
    while d <= date.fromisoformat(b):
        yield d.isoformat()
        d += timedelta(days=1)


def project(data, fields, allowed_days=None):
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.csv as ac

    columns = fields.split()
    opts = ac.ConvertOptions(include_columns=columns, column_types={k: pa.string() for k in columns})
    tab = ac.read_csv(pa.BufferReader(data), convert_options=opts, read_options=ac.ReadOptions(use_threads=False))
    if allowed_days is not None:
        tab = tab.filter(pc.is_in(tab["date"], value_set=pa.array(sorted(allowed_days))))
    return tab.to_pylist()


def grid(files):
    all_days = set().union(*(set(days(a, b)) for a, b in YEARS.values()))
    cal, sessions, names = {}, {}, defaultdict(dict)
    cols = "date xnys_trading_session candidate_standard_equity_settlement_day"
    for r in project(files["calendar"], cols, all_days):
        d = r["date"]
        flags = r["xnys_trading_session"], r["candidate_standard_equity_settlement_day"]
        require(d not in cal and all(x in ("0", "1") for x in flags))
        cal[d] = flags
    require(set(cal) == all_days)
    for r in project(files["sessions"], "year date model signal"):
        key = r["year"], r["date"], r["model"]
        require(key not in sessions and r["signal"] in ("0", "1"))
        sessions[key] = r["signal"]
    for m in "HBM":
        require(sessions.pop(("2020", "2020-12-31", m)) == "0")
    for r in project(files["active"], "year signal security_id ordinal"):
        bank = names[r["year"], r["signal"]]
        i, n = r["security_id"], int(r["ordinal"])
        require(i not in bank and re.fullmatch(r"CUSIP\.[0-9A-Z]{9}", i))
        bank[i] = n
    calendar, windows = [], []
    for y, (a, b) in YEARS.items():
        trading, signals, union = [], [], set()
        for d in days(a, b):
            t, p = cal[d]
            flag = "0"
            if t == "1":
                trading.append(d)
                values = {sessions.pop((y, d, m)) for m in "HBM"}
                require(len(values) == 1)
                flag = values.pop()
                if flag == "1":
                    signals.append(d)
            calendar.append((y, d, t, p, flag))
        require(len(trading) == 253 and len(signals) == 12 and a == signals[0] and b == trading[-1])
        for s, end in zip(signals, signals[1:] + [b]):
            current = names.pop((y, s))
            require(sorted(current.values()) == list(range(1, 17)))
            union.update(current)
            dates = [d for d in trading if s < d <= end]
            require(dates and dates[-1] == end)
            windows.append((y, s, dates, {k: current.get(k, "") for k in sorted(union)}))
    require(not sessions and not names)
    return calendar, windows


def stamp(v):
    require(v.time() == time() and v.utcoffset() is None)
    return v.date().isoformat()


def select(source, domain, signal, ids, dates):
    import pyarrow as pa
    import pyarrow.parquet as pq

    filters = [("signal_date", "=", datetime.fromisoformat(signal)), ("security_id", "in", list(ids))]
    if domain != "marks":
        filters.append(("date", "in", [datetime.fromisoformat(d) for d in dates]))
    cols = ["signal_date", "security_id", *FIELDS[domain].split()]
    subset = pq.read_table(pa.BufferReader(source), columns=cols, filters=filters, use_threads=False)
    found = defaultdict(list)
    for row in subset.to_pylist():
        i = row["security_id"]
        d = signal if domain == "marks" else stamp(row["date"])
        require(stamp(row["signal_date"]) == signal and i in ids and (d == signal if domain == "marks" else d in dates))
        found[d, i].append(row)
    return found


def number(v):
    x = Decimal(str(v))
    require(x.is_finite())
    return x


def good(row):
    return row["cash_failure"] is False and row["basis_failure"] is False


def price(rows, signal=None, first=None):
    try:
        return _price(rows, signal, first)
    except (ValueError, ArithmeticError, TypeError, AttributeError):
        return "STOP", "INVALID_FIELD", ""


def _price(rows, signal, first):
    if len(rows) != 1:
        return ("STOP", "REPEAT", "") if rows else ("UNKNOWN", "ABSENT", "")
    r = rows[0]
    if signal is not None:
        if r["nominal_mark_admitted"] is not True or r["mark_status"] != "conditional_nominal_close":
            return "UNKNOWN", "BASIS", ""
        if any(r[k] in (None, "") for k in FIELDS["marks"].split() if k != "last_provider_basis_event"):
            return "UNKNOWN", "FIELD", ""
        t = r["signal_at_utc"]
        wall = datetime.combine(date.fromisoformat(signal), time(23), tzinfo=timezone.utc)
        anchor, pub, basis = r["latest_anchor_session"], r["latest_anchor_published_at_utc"], r["last_provider_basis_event"]
        if t != wall or t.utcoffset() != timedelta(0) or stamp(r["next_scheduled_session"]) != first:
            return "STOP", "CLOCK", ""
        if (pub.utcoffset() != timedelta(0) or pub > t or pub.date() < anchor.date()
                or not 0 <= (wall.date() - anchor.date()).days <= 440 or (basis and basis.date() > anchor.date())):
            return "STOP", "ANCHOR_DATE", ""
        keys = r["anchor_accessions"].split("|")
        if not (all(keys) and len(keys) in (2, 3) and len(set(keys)) == len(keys) == r["anchor_count"]
                and number(r["provider_to_nominal_scale"]) > 0
                and 0 <= number(r["max_relative_anchor_error"]) <= Decimal("0.0005")):
            return "STOP", "ANCHOR_VALUE", ""
        value = r["close_nominal_candidate_usd"]
    else:
        if (not good(r) or r["quote_status"] != "conditional_nominal_vendor_close"
                or r["share_factor_from_anchor"] is None or number(r["share_factor_from_anchor"]) != 1):
            return "UNKNOWN", "BASIS", ""
        value = r["nominal_close_candidate_usd"]
    if value is None:
        return "UNKNOWN", "FIELD", ""
    cents = Fraction(number(value)) * 100
    if cents <= 0 or cents.denominator != 1:
        return "STOP", "CENT", ""
    return "CONDITIONAL", "OK", int(cents)


def event(rows, d, end):
    try:
        return _event(rows, d, end)
    except (ValueError, ArithmeticError, TypeError, AttributeError):
        return "STOP", "", "", ""


def _event(rows, d, end):
    bad = ("STOP", "", "", "")
    if len(rows) != 1 or not good(rows[0]):
        return bad
    r = rows[0]
    if (r["event_type"] == "dividends" and r["event_status"] == "cash_amount_and_payable_supported"
            and r["cash_usd"] is not None and number(r["cash_usd"]) >= 0 and r["payable_on"] is not None):
        p = stamp(r["payable_on"])
        if p >= d:
            return "CONDITIONAL", format(number(r["cash_usd"]), "f"), "", p if p <= end else "OUTSIDE"
    if (r["event_type"] == "splits" and r["event_status"] == "quantity_split_with_document"
            and r["split_ratio"] is not None and number(r["split_ratio"]) > 0):
        return "CONDITIONAL", "", format(number(r["split_ratio"]), "f"), ""
    return bad


def panel(files):
    calendar, windows = grid(files)
    result = {"calendar": calendar, "marks": [], "events": []}
    for y, signal, dates, ids in windows:
        every = list(days(signal, dates[-1]))[1:]
        marks = select(files["marks"], "marks", signal, ids, [])
        daily = select(files["paths"], "paths", signal, ids, dates)
        events = select(files["events"], "events", signal, ids, every)
        for i, ordinal in ids.items():
            raw = marks[signal, i]
            result["marks"].append((y, signal, i, ordinal, len(raw), *price(raw, signal, dates[0])))
        for (d, i), rows in sorted(events.items()):
            by_kind = defaultdict(list)
            for raw in rows:
                kind = raw["event_type"]
                by_kind[kind if kind in ("dividends", "splits") else "OTHER"].append(raw)
            for kind, subset in sorted(by_kind.items()):
                result["events"].append((y, signal, d, i, int(d in dates), kind, len(subset),
                                         *event(subset, d, YEARS[y][1])))
        output = result.setdefault("closes_" + y, [])
        for d in dates:
            for i, ordinal in ids.items():
                raw = daily[d, i]
                output.append((y, signal, d, i, ordinal, len(raw), *price(raw), len(events.get((d, i), ()))))
    return result


def release():
    import pyarrow as pa

    require(sys.implementation.name == "cpython" and sys.version_info[:3] == (3, 13, 2) and pa.__version__ == "21.0.0")
    require(sys.argv[1:] == ["--release-once"])
    grant = HERE / "PANEL_GRANT.json"
    target = HERE / "panel"
    prefix = HERE.relative_to(ROOT).as_posix() + "/"
    require(git("show", "HEAD:" + prefix + grant.name) == grant.read_text().strip())
    g = json.loads(grant.read_bytes())
    require(g["id"] == "US_S04_PANEL_36" and g["status"] == "GRANTED" and g["limit"] == 1)
    require(re.fullmatch("[0-9a-f]{40}", g["reviewed"]) and git("rev-parse", "HEAD^") == g["reviewed"])
    for name in ("PANEL_PROTOCOL.md", "panel_sources.csv", "read_panel.py", "test_panel.py"):
        require(git("rev-parse", g["reviewed"] + ":" + prefix + name) == git("hash-object", str(HERE / name)))
        require(digest((HERE / name).read_bytes()) == g["sha256"][name])
    target.mkdir()
    (target / "attempt.txt").write_text(git("rev-parse", "HEAD") + "\n")
    try:
        tables = panel(collect())
        publish(target, ROOT, tables)
    except Exception:
        (target / "STOP.txt").write_text("STOP - no release, discard partial files\n")
        raise
    (target / "status.txt").write_text("EXTRACTED\n")
    print("US_S04_PANEL_36 EXTRACTED", {k: len(v) for k, v in tables.items()})


def publish(target, root, tables):
    hashes = []
    for name, lines in tables.items():
        dest = target / (name + ".csv")
        with dest.open("x", newline="") as stream:
            out = csv.writer(stream, lineterminator="\n")
            out.writerow(HEADER[name.split("_")[0]].split(","))
            out.writerows(lines)
        hashes.append(digest(dest.read_bytes()) + "  " + dest.relative_to(root).as_posix())
    (target / "files.sha256").write_text("\n".join(sorted(hashes)) + "\n")


if __name__ == "__main__":
    try:
        release()
    except Exception:
        print("US_S04_PANEL_36 STOP")
        raise SystemExit(1) from None
