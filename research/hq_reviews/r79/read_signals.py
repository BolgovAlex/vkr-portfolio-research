"""Проверка дат, порядка активов, сетки рангов и размерности прогнозов без вызова моделей"""
import ast
import csv
import hashlib
import io
import json
import math
import os
from datetime import date
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
BASE = "a8f9e38b6b6ebd6d7553b0bf5209d1171d1f83b0"
INDEX = "b19cfccc64f0455d0411cf3ec69fb60c0034f8e05abc8fb118c031d825420f3f"
CALENDAR = "94df8cf18c0efe1145e0a8aa1f7af1549cc9a0fca53d3420ef06d02825cab304"
GRID = {(k - 0.5) / 60: k for k in range(1, 61)}
METHODS = ("history", "boosted_market")
FIELDS = ("year", "signal", "status", "reason", "replaced", "base_matched", "selected_complete_intervals", "changed",
          "basket_set", "basket_order", "last_train_exit", "gap_days", "published",
          "valuation_inputs", "original_training", "trading_calendar", "events")


class Gap(Exception):
    """Фиксированная причина недопуска одной даты"""


def check(value, code):
    if not value:
        raise Gap(code)


def unique(items):
    result = dict(items)
    check(len(items) == len(result), "DUPLICATE")
    return result


def numeric(value):
    check(type(value) in (float, int, str), "NUMBER")
    if type(value) is str:
        check(re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value), "NUMBER")
    result = float(value)
    check(math.isfinite(result), "NUMBER")
    return result


def parse(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_float=numeric,
                      parse_constant=numeric)


def fixed_table(name, expected):
    raw = (HERE / name).read_bytes()
    check(hashlib.sha256(raw).hexdigest() == expected, "VERSION")
    return list(csv.DictReader(io.StringIO(raw.decode("ascii"))))


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=HERE,
                                   stderr=subprocess.DEVNULL,
                                   env=dict(os.environ, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1"))


def blob(oid):
    raw = git("cat-file", "blob", oid)
    check(hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() == oid, "BLOB")
    return raw


def replacement(code, allowed):
    tree = ast.parse(code)
    nodes = [n for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "REPLACED" for t in n.targets)]
    check(len(nodes) == 1 and len(nodes[0].targets) == 1, "REPLACED")
    value = nodes[0].value
    check(isinstance(value, ast.Constant) and type(value.value) is str
          and value.value in allowed, "REPLACED")
    return value.value


def load_sources(rows, dates):
    for row in rows:
        for path, oid in (("source", "data_oid"), ("method", "method_oid")):
            check(git("rev-parse", BASE + ":" + row[path]).decode().strip() == row[oid], "OBJECT")
    years = ("2019", "2021", "2020", "2019", "2021", "2019", "2021", "2020", "2021")
    allowed = {y: {d["signal"] for d in dates if d["year"] == y} for y in set(years)}
    replace = replacement(blob(rows[1]["method_oid"]), allowed["2021"])
    data = {}
    for year, row in zip(years, rows, strict=True):
        group = row["domain"]
        signals = parse(blob(row["data_oid"]))["signals"]
        scope = {replace} if group == "rank_addition" else allowed[year]
        check(type(signals) is dict and signals.keys() <= scope, "SCOPE")
        data[year, group] = signals
    return data, replace


def vector(row):
    ids = row["ids"]
    check(isinstance(ids, list) and len(ids) == 16 and
          all(isinstance(s, str) and re.fullmatch(r"CUSIP\.[A-Z0-9]{9}", s) for s in ids)
          and len(set(ids)) == 16, "IDS")
    return ids


def before(value, signal):
    check(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value), "DATE")
    day = date.fromisoformat(value)
    check(date(2013, 1, 1) <= day < signal, "CUTOFF")
    return value


def history(row, forecast, signal):
    check(type(row["matched"]) is int and row["matched"] == 60, "INCOMPLETE")
    source = row["complete_intervals"]
    check(isinstance(source, list) and len(source) == 60, "INTERVALS")
    spans = []
    for item in source:
        check(isinstance(item, list) and len(item) == 3, "SPAN")
        start, entry, end = [before(d, signal) for d in item]
        check(start < entry < end, "ORDER")
        check(not spans or (spans[-1][1] < start and spans[-1][2] == entry), "CHAIN")
        spans.append([start, entry, end])
    origins = [s[0] for s in spans]
    training = forecast["training_dates"]
    last = forecast["last_train_exit"]
    check(training in (origins, [origins[0], origins[-1]]) and last == spans[-1][2], "TRAINING")
    count = forecast["training_rows"]
    check(type(count) is int and count > 0, "TRAINING_ROWS")
    return spans


def ranks(matrix):
    check(isinstance(matrix, list) and len(matrix) == 60, "RANK_ROWS")
    columns = [set() for _ in range(16)]
    numbers = []
    for values in matrix:
        check(isinstance(values, list) and len(values) == 16, "RANK_WIDTH")
        line = []
        for column, value in zip(columns, values, strict=True):
            check(type(value) in (int, float), "RANK_TYPE")
            k = GRID.get(value)
            check(k is not None and k not in column, "RANK_GRID")
            line.append(k)
            column.add(k)
        numbers.append(line)
    return numbers


def triples(values):
    check(isinstance(values, list) and len(values) == 16, "Q_ROWS")
    result = []
    for triple in values:
        check(isinstance(triple, list) and len(triple) == 3
              and all(type(v) in (float, int) for v in triple), "Q_TYPE")
        a, b, c = map(numeric, triple)
        check(-1 <= a <= b <= c, "Q_ORDER")
        result.append([a, b, c])
    return result


def match(data, replace, item):
    year, stamp = item["year"], item["signal"]
    swap = stamp == replace
    state = dict.fromkeys(FIELDS, "UNKNOWN")
    state.update(year=year, signal=stamp, replaced=int(swap))
    try:
        base = data[year, "ranks"][stamp]
        initial = vector(base)
        count = base["matched"]
        check(type(count) is int and 0 <= count <= 60, "COUNT")
        state["base_matched"] = count
        if year != "2020":
            basket = vector(data[year, "coverage"][stamp]["basket"])
            same = set(initial) == set(basket)
            state.update(basket_set=int(same), basket_order=int(initial == basket))
            check(same, "BASKET")
        if swap:
            check(year == "2021" and count < 60, "REPLACEMENT")
            selected = data[year, "rank_addition"][stamp]
        else:
            selected = base
        ids = vector(selected)
        completed = selected["complete_intervals"]
        if isinstance(completed, list) and len(completed) <= 60:
            state["selected_complete_intervals"] = len(completed)
        state["changed"] = len(set(initial) - set(ids))
        forecast = data[year, "forecast"][stamp]
        check(ids == vector(forecast), "FORECAST_ORDER")
        signal = date.fromisoformat(stamp)
        spans = history(selected, forecast, signal)
        state.update(selected_complete_intervals=len(spans), last_train_exit=spans[-1][2],
                     gap_days=(signal - date.fromisoformat(spans[-1][2])).days)
        indices = ranks(selected["ranks"])
        forecasts = {m: triples(forecast["forecasts"][m]) for m in METHODS}
        result = dict(signal=stamp, ids=ids, training_rows=forecast["training_rows"],
                      training_dates=forecast["training_dates"], last_train_exit=spans[-1][2],
                      intervals=spans, ranks=indices, forecasts=forecasts, replaced=swap)
        state.update(status="COMPATIBLE", reason="OK")
        return state, result
    except Gap as error:
        state.update(status="STOP", reason=error.args[0])
    except KeyError:
        state.update(status="UNKNOWN", reason="MISSING")
    except (ValueError, TypeError, IndexError, OverflowError):
        state.update(status="STOP", reason="FORMAT")
    return state, None


def write(folder, dates, data, replace):
    table, accepted = [], {}
    for item in dates:
        state, row = match(data, replace, item)
        table.append(state)
        if row is not None:
            accepted[item["signal"]] = row
    with (folder / "link.csv").open("w", encoding="ascii", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)
    (folder / "compatible.json").write_text(json.dumps(accepted, sort_keys=True, allow_nan=False,
                                           separators=(",", ":")) + "\n", encoding="ascii")


def admission():
    """Проверить отдельную запись штаба и привязку к прошедшей ревью версии"""
    prefix = "research/hq_reviews/r79/"
    receipt = parse(git("show", "HEAD:" + prefix + "LINK_GRANT.json"))
    revision = receipt["reviewed"]
    check(isinstance(revision, str) and re.fullmatch("[0-9a-f]{40}", revision), "REVIEW")
    check(receipt == {"name": "US_SIGNAL_LINK_36", "reviewed": revision, "review": "PASS",
                      "decision": "GRANTED", "attempts": 1, "trades": 0}, "GRANT")
    git("merge-base", "--is-ancestor", revision, "HEAD")
    for name in ("LINK_PROTOCOL.md", "read_signals.py", "test_signals.py", "link_sources.csv",
                 "decision_dates.csv"):
        verified = git("show", revision + ":" + prefix + name)
        check((HERE / name).read_bytes() == verified, "UNREVIEWED")


def build(dest):
    admission()
    check(not dest.exists() and not dest.is_symlink(), "DESTINATION")
    dates = fixed_table("decision_dates.csv", CALENDAR)
    rows = fixed_table("link_sources.csv", INDEX)
    data, replace = load_sources(rows, dates)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        folder = Path(tmp) / "release"
        folder.mkdir()
        write(folder, dates, data, replace)
        folder.rename(dest)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "US_SIGNAL_LINK_36":
        raise SystemExit("US_SIGNAL_LINK_36: protocol and signed decision required")
    try:
        build(Path(sys.argv[2]))
    except Exception:
        raise SystemExit("STOP US_SIGNAL_LINK_36") from None
