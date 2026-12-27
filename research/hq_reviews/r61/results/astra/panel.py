"""Статическая сетка одной акции, без портфельного отбора и платежной модели"""
import csv
import hashlib
import importlib.util
from collections import defaultdict
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
SOURCE = HQ / "r25"
MODELS = ("history", "boosted_market")
LEVELS = ("05", "50", "95")


def require(ok, key, reason):
    if not ok:
        raise ValueError(f"{key}: {reason}")


def verify(root):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        expected, path = line.split()
        require(hashlib.sha256((root / path).read_bytes()).hexdigest() == expected, path, "SHA256")


def table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def index(rows, *columns):
    result = {}
    for row in rows:
        key = tuple(row[c] for c in columns)
        require(key not in result, key, "DUPLICATE")
        result[key] = row
    return result


def price(row):
    if row is None:
        return None, "NO_PRICE_ROW"
    if row["admissible"] != "OK":
        return None, row["reason"] or "NOT_ADMITTED"
    if (row["source_rows"] != "1" or row["source_status"] != "conditional_nominal_vendor_close"
            or row["unit"] != "USD" or row["basis_failure"] != "false"
            or row["cash_failure"] != "false" or row["reason"]):
        return None, "PRICE_BASIS_OR_SOURCE"
    try:
        p = Q(row["admissible_close_usd"])
        if p > 0 and p == Q(row["source_close_usd"]) and Q(row["share_factor_from_anchor"]) == 1:
            return p, ""
    except (ValueError, ZeroDivisionError):
        pass
    return None, "PRICE_OR_FACTOR_INVALID"


def amount(row):
    if (row["event_type"] != "dividends" or row["basis_failure"] != "False"
            or row["cash_failure"] != "False" or row["usability"] != "CONDITIONAL"
            or row["source_status"] != "cash_amount_and_payable_supported"):
        return None
    try:
        cash = Q(row["cash_per_share_usd"])
        if cash >= 0 and cash == Q(row["source_cash_usd"]):
            return cash
    except (ValueError, ZeroDivisionError):
        pass
    return None


def interval(grid, signal, following):
    days = [(signal, d) for d in grid[signal][0][1:]]
    if following:
        days.append((following, grid[following][0][0]))
    return days


def rights(days, sid, coverage, events):
    checks = zero = 0
    known = Q()
    gaps, details = [], []
    for source, date in days:
        key = source, date, sid
        marker = coverage.get(key)
        rows = events.get(key, [])
        state = "REPORTED" if rows else "NO_SOURCE_ROW"
        if marker is None:
            gaps.append((date, "MISSING_COVERAGE"))
        elif marker["event_rows"] != str(len(rows)) or marker["source_observation"] != state:
            gaps.append((date, "COVERAGE_MISMATCH"))
        else:
            checks += 1
            zero += int(not rows)
        seen = set()
        for row in rows:
            kind = row["event_type"]
            value = amount(row)
            if kind in seen:
                gaps.append((date, "DUPLICATE_" + kind))
            seen.add(kind)
            if value is None:
                gaps.append((date, kind + "/" + row["source_status"]))
            else:
                known += value
            details.append(dict(source_signal=source, ex=date, event=kind,
                                source_status=row["source_status"], source_use=row["usability"],
                                basis_failure=row["basis_failure"], cash_failure=row["cash_failure"],
                                source_cash_usd=row["source_cash_usd"], admitted_usd=value))
    audit = dict(through=days[-1][1], required_days=len(days), checked_days=checks,
                 explicit_empty_days=zero, event_rows=len(details), rights_checked_usd=None if gaps else known)
    return audit, gaps, details


def predictions(active, rows):
    pairs = index(rows, "signal", "security_id", "method")
    require(set(pairs) == {(*k, m) for k in active for m in MODELS}, "forecasts", "KEYS")
    results = {}
    for key, ordinal in active.items():
        pred = {}
        for method in MODELS:
            row = pairs[*key, method]
            require(int(row["ordinal"]) == ordinal and row["status"] == "PASS"
                    and all(row[f] == "1" for f in ("order_ok", "rank_grid_ok", "quantiles_ok"))
                    and row["training_end"] < row["last_train_exit"] <= key[0], key, "FORECAST")
            values = [Q(row["q" + t]) for t in LEVELS]
            require(values == sorted(values), key, "ORDER")
            pred.update({method + "_q" + t: row["q" + t] for t in LEVELS})
            pred[method + "_train_exit"] = row["last_train_exit"]
            pred[method + "_release"] = row["release_at_utc"]
        results[key] = pred
    return results


def load(root):
    verify(root)
    spec = importlib.util.spec_from_file_location("calendar_r58", root / HQ / "r58/common.py")
    if spec is None or spec.loader is None:
        raise ValueError("common.py: NO_CALENDAR_MODULE")
    common = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(common)
    grid = common.calendar()
    universe = index(table(root / SOURCE / "inputs/universe.csv"), "signal", "security_id")
    active = {k: int(v["ordinal"]) for k, v in universe.items() if v["active"] == "1"}
    for signal in grid:
        require(sorted(n for (s, _), n in active.items() if s == signal) == list(range(1, 17)),
                signal, "ORDINALS")
    data = root / SOURCE / "results"
    pred = predictions(active, table(data / "astra/forecasts.csv"))
    cols = ("signal", "date", "security_id")
    prices = index(table(data / "terra_a/execution.csv"), *cols)
    actions = data / "terra_b/final"
    require(not table(actions / "off_grid_events.csv"), "events", "OFF_GRID")
    coverage = index(table(actions / "coverage.csv"), *cols)
    events = defaultdict(list)
    for row in table(actions / "events.csv"):
        key = tuple(row[c] for c in cols)
        require(key in coverage, key, "UNCOVERED_EVENT")
        events[key].append(row)
    panel, issues, log = [], [], []
    signals = list(grid)
    for s, nxt in zip(signals, signals[1:] + [None], strict=True):
        entry = grid[s][0][0]
        end = grid[nxt][0][0] if nxt else None
        days = interval(grid, s, nxt)
        for ordinal, sid in sorted((n, i) for (k, i), n in active.items() if k == s):
            ident = dict(signal=s, security_id=sid)
            p0, bad0 = price(prices.get((s, entry, sid)))
            p1, bad1 = price(prices.get((nxt, end, sid))) if nxt else (None, "NO_NEXT_EXECUTION")
            audit, gaps, records = rights(days, sid, coverage, events)
            log.extend({**ident, **r} for r in records)
            if bad0:
                gaps.append((entry, "ENTRY/" + bad0))
            if bad1:
                gaps.append((end, "EXIT/" + bad1))
            for date, reason in gaps:
                issues.append(dict(key=s + "/" + sid, date=date, status="UNKNOWN", reason=reason))
            div = audit["rights_checked_usd"] if nxt else None
            y = None
            if p0 is not None and p1 is not None and div is not None:
                y = (p1 - p0 + div) / p0
            panel.append(dict(**ident, ordinal=ordinal, month=entry[:7], entry=entry, entry_usd=p0,
                              next_signal=nxt, exit=end, exit_usd=p1, active_at_exit=int((nxt, sid) in active)
                              if nxt else None, **audit, dividends_usd=div, **pred[s, sid], y=y,
                              status="UNKNOWN" if gaps else "OK",
                              reasons="|".join(reason for _, reason in gaps)))
    return panel, issues, log
