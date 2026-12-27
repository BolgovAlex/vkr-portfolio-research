"""R58.1 - подготовка прогноза по срезу сигнала, без внешнего состояния"""
import hashlib
import math
import struct
from datetime import date
from fractions import Fraction


METHOD = {"H": "history", "M": "history", "B": "boosted_market"}
BOOKS = {"history": "HM", "boosted_market": "B"}
MODES = ("separate", "once")
RANKS = tuple(f"rank_{i:02}" for i in range(1, 17))
TRAIN = ("training_rows", "training_start", "training_end", "last_train_exit", "cutoff_days")
FIELDS = {
    "universe": "signal security_id active ordinal".split(),
    "forecasts": ["signal", "method", "books", "ordinal", "security_id", "q05", "q50", "q95",
                  *TRAIN, "order_ok", "rank_grid_ok", "quantiles_ok", "release_at_utc", "status"],
    "intervals": ["signal", "scenario", "origin", "entry", "exit", "weight", "days_before_signal",
                  "ordered", "complete", "status", *RANKS],
}


class Issue(ValueError):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(key, reason)
        self.response = {"status": status, "issues": [{"key": key, "reason": reason}]}


def check(condition, key, reason):
    if not condition:
        raise Issue(key, reason)


def day(value, key):
    try:
        d = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise Issue(key, "INVALID_DATE") from None
    check(d.isoformat() == value, key, "DATE_FORMAT")
    return d


def number(value, key, limit=None):
    check(value.isascii() and value.isdecimal() and len(value) <= 16, key, "INVALID_INTEGER")
    n = int(value)
    check(0 < n and str(n) == value and (limit is None or n <= limit), key, "OUT_OF_RANGE")
    return n


def records(req, name):
    rows = req.get(name)
    if rows is None or rows == []:
        raise Issue(name, "SOURCE_MISSING", "UNKNOWN")
    check(type(rows) is list, name, "EXPECTED_LIST")
    expected = set(FIELDS[name])
    for i, row in enumerate(rows, 1):
        key = f"{name}/{i}"
        check(type(row) is dict and row.keys() == expected, key, "CSV_SCHEMA")
        check(all(type(v) is str for v in row.values()), key, "CSV_STRINGS")
        check(row["signal"] == req["date"], key, "WRONG_SIGNAL")
        for field in FIELDS[name]:
            if name == "universe" and field == "ordinal" and row["active"] != "1":
                continue
            if field == "release_at_utc":
                continue
            if row[field] in ("", "UNKNOWN"):
                raise Issue(f"{key}/{field}", "VALUE_MISSING", "UNKNOWN")
        if name != "universe":
            check(row["status"] == "PASS", key, "SOURCE_NOT_PASS")
        yield row


def ordered(items, count, name):
    for i in range(1, count + 1):
        if i not in items:
            raise Issue(f"{name}/{i}", "ROW_MISSING", "UNKNOWN")
    return [items[i] for i in range(1, count + 1)]


def universe(req):
    active, seen = {}, set()
    for r in records(req, "universe"):
        sid = r["security_id"]
        key = f"universe/{sid}"
        check(sid.strip() == sid and sid not in seen, key, "INVALID_OR_DUPLICATE_ID")
        seen.add(sid)
        check(r["active"] in ("0", "1"), key, "ACTIVE_FLAG")
        if r["active"] == "0":
            check(r["ordinal"] == "", key, "INACTIVE_ORDINAL")
            continue
        i = number(r["ordinal"], key, 16)
        check(i not in active, key, "DUPLICATE_ORDINAL")
        active[i] = sid
    return ordered(active, 16, "universe")


def parameters(req, ids, method):
    rows, diagnostics = {}, []
    for r in records(req, "forecasts"):
        sid = r["security_id"]
        key = f"forecasts/{sid}"
        i = number(r["ordinal"], key, 16)
        check(i not in rows and ids[i-1] == sid, key, "ID_OR_ORDINAL_CONFLICT")
        check((r["method"], r["books"]) == (method, BOOKS[method]), key, "METHOD_OR_BOOKS")
        check(r["order_ok"] == r["rank_grid_ok"] == r["quantiles_ok"] == "1", key, "CHECK_FLAGS")
        if r["release_at_utc"] in ("", "UNKNOWN"):
            diagnostics.append({"key": key + "/release_at_utc", "reason": "UNKNOWN"})
        else:
            raise Issue(key + "/release_at_utc", "UNEXPECTED_R25_VERSION")
        rows[i] = r
    rows = ordered(rows, 16, "forecasts")
    meta = rows[0]
    number(meta["training_rows"], "training_rows")
    triples = []
    for r in rows:
        key = "forecasts/" + r["security_id"]
        check(all(r[f] == meta[f] for f in TRAIN), key, "MIXED_TRAINING")
        try:
            q = [float(r[f]) for f in ("q05", "q50", "q95")]
        except (ValueError, OverflowError):
            raise Issue(key, "INVALID_QUANTILES") from None
        check(all(map(math.isfinite, q)) and -1 <= q[0] <= q[1] <= q[2], key, "QUANTILE_ORDER_OR_RANGE")
        triples.append(q)
    return triples, meta, sorted(diagnostics, key=lambda x: x["key"])


def history(req, signal, meta):
    rows = {}
    for r in records(req, "intervals"):
        i = number(r["scenario"], "intervals/scenario", 60)
        key = f"intervals/{i}"
        check(i not in rows, key, "DUPLICATE_SCENARIO")
        check(r["weight"] == "1/60" and r["ordered"] == r["complete"] == "1", key, "WEIGHT_OR_FLAGS")
        rows[i] = r
    spans, ranks = [], []
    seen = [set() for _ in RANKS]
    for i, r in enumerate(ordered(rows, 60, "intervals"), 1):
        key = f"intervals/{i}"
        span = [r[f] for f in ("origin", "entry", "exit")]
        origin, entry, end = [day(t, key) for t in span]
        check(origin < entry < end < signal, key, "LOOKAHEAD_OR_ORDER")
        check(not spans or (spans[-1][1] < span[0] and spans[-1][2] == span[1]), key, "BROKEN_CHAIN")
        check(r["days_before_signal"] == str((signal-end).days), key, "EXIT_GAP")
        spans.append(span)
        rank = []
        for field, column in zip(RANKS, seen):
            k = number(r[field], key + "/" + field, 60)
            check(k not in column, key + "/" + field, "DUPLICATE_RANK")
            column.add(k)
            rank.append((k - .5) / 60)
        ranks.append(rank)
    check((meta["training_start"], meta["training_end"], meta["last_train_exit"], meta["cutoff_days"])
          == (spans[0][0], spans[-1][0], spans[-1][2], rows[60]["days_before_signal"]),
          "forecasts/training", "TRAINING_CUTOFF")
    return spans, ranks


def interpolate(u, q, mode):
    """Арифметика R22 scenarios.interpolate на сетке без попаданий в узлы"""
    a, b, c = q
    knots = (0., .05, .5, .95, 1.)
    values = (max(-1., a - (b-a)/6), a, b, c, c + (c-b)/6)
    i = next(j for j in range(4) if knots[j] < u < knots[j+1])
    slope = (values[i+1]-values[i]) / (knots[i+1]-knots[i])
    delta = u - knots[i]
    if mode == "separate":
        return values[i] + slope * delta
    return float(Fraction(values[i]) + Fraction(slope) * Fraction(delta))


def matrix(doc, mode):
    triples, = doc["forecasts"].values()
    rows = []
    for i, ranks in enumerate(doc["ranks"], 1):
        vals = []
        for sid, u, q in zip(doc["ids"], ranks, triples, strict=True):
            key = f"{mode}/{i}/{sid}"
            try:
                value = interpolate(u, q, mode)
            except (ArithmeticError, ValueError):
                raise Issue(key, "INTERPOLATION_RANGE") from None
            check(math.isfinite(value) and value >= -1, key, "INTERPOLATION_RANGE")
            vals.append(value)
        rows.append(vals)
    return rows


def digest(rows):
    return hashlib.sha256(struct.pack("<960d", *(x for r in rows for x in r))).hexdigest()


def process(request) -> dict:
    """Чистая операция forecast над одной книгой на дату сигнала"""
    try:
        check(type(request) is dict, "request", "EXPECTED_OBJECT")
        check(request.get("op") == "forecast", "op", "EXPECTED_FORECAST")
        check(not request.keys() - {"op", "date", "model", *FIELDS}, "request", "UNEXPECTED_FIELD")
        model = request.get("model")
        check(type(model) is str and model in METHOD, "model", "UNKNOWN_BOOK")
        signal = day(request.get("date"), "date")
        ids = universe(request)
        method = METHOD[model]
        q, meta, diagnostics = parameters(request, ids, method)
        spans, ranks = history(request, signal, meta)
        doc = dict(signal=request["date"], ids=ids, training_dates=[meta["training_start"], meta["training_end"]],
                   last_train_exit=meta["last_train_exit"], intervals=spans, weight="1/60", ranks=ranks,
                   forecasts={method: q})
        return dict(status="OK", forecast=doc, matrix_sha256={m: digest(matrix(doc, m)) for m in MODES},
                    diagnostics=diagnostics)
    except Issue as problem:
        return problem.response
