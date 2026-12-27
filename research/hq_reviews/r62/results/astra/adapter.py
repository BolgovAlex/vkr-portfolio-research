"""Парная ошибка с весами сохраненных книг. Обращений к движку нет"""
import csv
from collections import defaultdict
from datetime import date
from fractions import Fraction as Q
from itertools import islice
from pathlib import Path

HQ = Path(__file__).resolve().parents[3]
CAL = HQ / "r25/inputs"
PANEL = HQ / "r61/results/astra/output/panel.csv"
BOOKS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
LEVELS = ("05", "50", "95")
BP = 10000
START, LIMIT = "2019-12-31", "2020-12-30"


class Problem(Exception):
    def __init__(self, status, key, reason):
        super().__init__(f"{key} {reason}")
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(ok, key, reason, status="STOP"):
    if not ok:
        raise Problem(status, key, reason)


def integer(row, field, key):
    value = row.get(field)
    need(value not in (None, "", "UNKNOWN"), key, "MISSING_" + field, "UNKNOWN")
    try:
        return int(value)
    except ValueError:
        raise Problem("STOP", key, "INVALID_" + field) from None


def records(path):
    with path.open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def calendar(end):
    try:
        valid = date.fromisoformat(end).isoformat() == end and START <= end <= LIMIT
    except (ValueError, TypeError):
        valid = False
    need(valid, "end", "OUT_OF_CALENDAR")
    days = [START] + [r["date"] for r in records(CAL / "sessions.csv") if r["date"] <= end]
    need(days[-1] == end and days == sorted(set(days)), "end", "NOT_SESSION")
    windows = list(records(CAL / "windows.csv"))
    pairs = [(r["signal"], r["execution"], nxt["execution"])
             for r, nxt in zip(windows, windows[1:]) if nxt["execution"] <= end]
    return days, pairs


def frames(pairs):
    """Только блоки с завершенным выходом, порядок закреплен описью"""
    if not pairs:
        return
    active = {(r["signal"], r["security_id"]): r["ordinal"]
              for r in records(CAL / "universe.csv") if r["active"] == "1"}
    with PANEL.open(encoding="utf-8", newline="") as file:
        source = csv.DictReader(file)
        for signal, entry, exit_day in pairs:
            group = list(islice(source, 16))
            need(len(group) == 16, signal, "INCOMPLETE_PANEL", "UNKNOWN")
            need(len({r["security_id"] for r in group}) == 16, signal, "DUPLICATE_FORECAST")
            for r in group:
                key = signal + "/" + r["security_id"]
                need((r["signal"], r["entry"], r["exit"]) == (signal, entry, exit_day)
                     and active.get((signal, r["security_id"])) == r["ordinal"], key, "PANEL_KEY")
                need((r["status"], bool(r["y_exact"])) in (("OK", True), ("UNKNOWN", False)),
                     key, "LABEL_STATUS")
            yield group


def inputs(folder, name, dates):
    """Файл сгруппирован по книгам, до разбора значений отбираем по второму полю"""
    grouped = defaultdict(list)
    with (folder / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        header = next(csv.reader(stream), [])
        need(header[:2] == ["model", "date"], name, "SCHEMA")
        lines = (line for line in stream if line.partition(",")[2].partition(",")[0].strip('"') in dates)
        for r in csv.DictReader(lines, fieldnames=header):
            need(r["model"] in BOOKS, str(r["model"]), "BOOK")
            grouped[r["date"], r["model"]].append(r)
    return grouped


def balance(rows, key):
    need(rows, key, "MISSING_DAILY", "UNKNOWN")
    need(len(rows) == 1, key, "DUPLICATE_DAILY")
    r = rows[0]
    cash, rights, pending, equity, nav = [integer(r, f, key) for f in
                                         ("cash", "rights", "pending", "equity", "nav")]
    need(nav > 0 and min(cash, rights, pending, equity) >= 0
         and cash + rights + pending + equity == nav, key, "BALANCE")
    return equity, nav


def holdings(rows, key, equity):
    pos = {}
    total = 0
    for r in rows:
        sid = r["security_id"]
        item = key + "/" + str(sid)
        need(sid and sid not in pos, item, "DUPLICATE_OR_EMPTY_SECURITY")
        shares, cents = integer(r, "shares", item), integer(r, "cents", item)
        need(shares > 0 and cents > 0, item, "INVALID_POSITION")
        capital = shares * cents * 10000
        pos[sid] = (shares, cents, capital)
        total += capital
    need(total >= equity, key, "MISSING_POSITION_OR_VALUE", "UNKNOWN")
    need(total == equity, key, "EQUITY_MISMATCH")
    return pos


def common_prefix(folder, days, pairs):
    daily = inputs(folder, "daily", set(days))
    entries = {entry for _, entry, _ in pairs}
    positions = inputs(folder, "positions", entries) if entries else {}
    saved, last = {}, None
    for day in days:
        try:
            snapshot = {}
            for model in BOOKS:
                name = model + "/" + day
                equity, nav = balance(daily.get((day, model)), name)
                if day in entries:
                    pos = holdings(positions.get((day, model), []), name, equity)
                    snapshot[model] = (nav, pos)
            if day in entries:
                saved[day] = snapshot
            last = day
        except Problem as error:
            return last, saved, error
    return last, saved, None


def parts(y, h, b, t) -> dict:
    """Два независимых тождества с одним исходом"""
    shift = b - h
    dh, db = abs(y - h), abs(y - b)
    lh = dh * (1 - t if y < h else t)
    lb = db * (1 - t if y < b else t)
    symmetric = (db - dh) / 2
    skew = (Q(1, 2) - t) * shift
    if y < min(h, b):
        zone, delta = "below", (1 - t) * shift
    elif y > max(h, b):
        zone, delta = "above", -t * shift
    elif b >= h:
        zone, delta = "between", (1 - t) * b + t * h - y
    else:
        zone, delta = "between", y - t * b - (1 - t) * h
    need(delta == lb - lh == symmetric + skew, "pinball", "IDENTITY")
    return dict(zone=zone, shift=shift, abs_history=dh, abs_boosted=db, symmetric=symmetric,
                asymmetry=skew, history=lh, boosted=lb, delta=delta)


def parameters(row):
    return [(Q(row["history_q" + k]), Q(row["boosted_market_q" + k]), Q(k + "/100"))
            for k in LEVELS]


def score(row):
    params = parameters(row)
    if row["y_exact"]:
        losses = [parts(Q(row["y_exact"]), *p) for p in params]
        h, b = [sum((x[k] for x in losses), Q()) / 3 for k in ("history", "boosted")]
        return h, b, b - h, b - h
    # Один и тот же y для всех трех уровней и обеих моделей
    knots = {Q(-1)} | {v for h, b, _ in params for v in (h, b) if v >= -1}
    knots.add(max(knots) + 1)
    outcomes = [sum((parts(y, *p)["delta"] for p in params), Q()) / 3 for y in knots]
    return None, None, min(outcomes), max(outcomes)


def scale(weight, lo, hi):
    return (weight * lo, weight * hi) if weight >= 0 else (weight * hi, weight * lo)


def weights(row, snapshot):
    sid = row["security_id"]
    result = {"EQUAL": Q(1, 16)}
    for model in BOOKS:
        nav, positions = snapshot[model]
        result[model] = Q(positions[sid][2], nav) if sid in positions else Q()
    for left, right in PAIRS:
        result[left + "-" + right] = result[left] - result[right]
    return result


def composition(start, batches):
    """Разделяем изменение доли активных акций и ее распределения по выпускам"""
    out = []
    for left, right in [*((m, "EQUAL") for m in BOOKS), *PAIRS]:
        change = [a[0] - b[0] for a, b in zip(batches[left], batches[right], strict=True)]
        uniform = sum(change, Q()) / len(change)
        tilt = [c - uniform for c in change]
        result = dict(**start, contrast=left + "-" + right, active_change=sum(change, Q()))
        for name, vector in (("scale", [uniform] * len(change)), ("selection", tilt), ("total", change)):
            lo, hi = Q(), Q()
            for c, base in zip(vector, batches["EQUAL"], strict=True):
                low, high = scale(c / base[0], base[3], base[4])
                lo += low * BP
                hi += high * BP
            result[name + "_lower_bp"] = lo
            result[name + "_upper_bp"] = hi
        out.append(result)
    return out


def interval(group, snapshot):
    start = {k: group[0][k] for k in ("signal", "entry", "exit")}
    active = {r["security_id"] for r in group}
    assets, inactive, coverage, effects = [], [], [], []
    batches = defaultdict(list)
    for r in group:
        sid = r["security_id"]
        h, b, lo, hi = score(r)
        for basis, c in weights(r, snapshot).items():
            low, high = scale(c, lo, hi)
            lh = c * h if h is not None else None
            lb = c * b if b is not None else None
            batches[basis].append((c, lh, lb, low, high))
            if basis in BOOKS:
                nav, pos = snapshot[basis]
                shares, cents, value = pos.get(sid, (0, None, 0))
                assets.append(dict(**start, model=basis, security_id=sid, shares=shares,
                                   cents=cents, value_micro=value, nav_micro=nav, weight=c,
                                   label=r["status"], reason=r["reasons"],
                                   history_bp=BP * lh if lh is not None else None,
                                   boosted_bp=BP * lb if lb is not None else None,
                                   lower_bp=low * BP, upper_bp=high * BP))
    for model in BOOKS:
        nav, positions = snapshot[model]
        old = Q()
        for sid in sorted(positions.keys() - active):
            shares, cents, capital = positions[sid]
            old += Q(capital, nav)
            inactive.append(dict(**start, model=model, security_id=sid, shares=shares,
                                 cents=cents, value_micro=capital, nav_micro=nav, weight=Q(capital, nav)))
        block = batches[model]
        covered = sum((c for c, h, *_ in block if h is not None), Q())
        unlabelled = sum((c for c, h, *_ in block if h is None), Q())
        other = Q(1) - Q(sum(pos[2] for pos in positions.values()), nav)
        need(covered + unlabelled + old + other == 1, start["entry"], "COVERAGE_IDENTITY")
        coverage.append(dict(**start, model=model, active_positions=len(active & positions.keys()),
                             inactive_positions=len(positions.keys() - active), nav_micro=nav,
                             active=covered + unlabelled, covered=covered, unlabelled=unlabelled,
                             inactive=old, non_equity=other, outside=1 - covered))
    for basis, block in batches.items():
        missing = sum(1 for c, h, *_ in block if c and h is None)
        lh, lb, lo, hi = [sum((v[i] for v in block if v[i] is not None), Q()) * BP
                          for i in range(1, 5)]
        effects.append(dict(**start, basis=basis, missing=missing,
                            known_history_bp=lh, known_boosted_bp=lb, known_delta_bp=lb - lh,
                            history_bp=None if missing else lh, boosted_bp=None if missing else lb,
                            delta_bp=lo if lo == hi else None, lower_bp=lo, upper_bp=hi))
    return dict(assets=assets, inactive=inactive, coverage=coverage, effects=effects,
                composition=composition(start, batches))


def averages(rows, group, fields):
    result = {}
    for value in dict.fromkeys(r[group] for r in rows):
        block = [r for r in rows if r[group] == value]
        data = {}
        for f in fields:
            data[f] = (sum((r[f] for r in block), Q()) / len(block)
                       if all(r[f] is not None for r in block) else None)
        result[value] = data
    return result


def summarize(rows, n):
    effects = averages(rows["effects"], "basis", ("history_bp", "boosted_bp", "delta_bp",
                       "lower_bp", "upper_bp", "known_history_bp", "known_boosted_bp", "known_delta_bp"))
    coverage = averages(rows["coverage"], "model", ("active", "covered", "unlabelled",
                        "inactive", "non_equity", "outside"))
    for data in effects.values():
        for k in ("lower_bp", "upper_bp"):
            data[k + "_exact"] = str(data[k])
    components = averages(rows["composition"], "contrast", [
        f"{part}_{side}_bp" for part in ("scale", "selection", "total") for side in ("lower", "upper")])
    return dict(intervals=n, keys=n * 16, effects=effects, coverage=coverage, composition=components)


def encode(value):
    if isinstance(value, Q):
        return format(value, ".16f")
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [encode(v) for v in value]
    return value


def analyze(folder, end):
    """Общий префикс H, B и M. Точечные оценки и идентифицированные границы"""
    tables = {"assets": [], "inactive": [], "coverage": [], "effects": [], "composition": []}
    last, closed, error = None, 0, None
    issues = []
    try:
        days, pairs = calendar(end)
        last, saved, error = common_prefix(folder, days, pairs)
        complete = [p for p in pairs if last and p[2] <= last]
        for group in frames(complete):
            entry = group[0]["entry"]
            block = interval(group, saved[entry])
            for name in tables:
                tables[name].extend(block[name])
            closed += 1
        for r in tables["assets"]:
            if r["label"] == "UNKNOWN" and r["shares"]:
                issues.append({"key": "/".join([r["model"], r["entry"], r["security_id"]]),
                               "reason": r["reason"] or "NO_LABEL"})
    except Problem as caught:
        error = caught
    except FileNotFoundError as caught:
        error = Problem("UNKNOWN", Path(caught.filename).name, "MISSING_FILE")
    except (KeyError, TypeError, ValueError, ZeroDivisionError, csv.Error):
        error = Problem("STOP", "input", "FORMAT")
    if error:
        issues.insert(0, error.issue)
    status = error.status if error else "UNKNOWN" if issues else "OK"
    return encode(dict(status=status, end=last, issues=issues, summary=summarize(tables, closed),
                       rows=tables))
