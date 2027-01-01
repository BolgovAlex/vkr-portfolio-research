"""R203. Знаки ценовой потери по замороженным пакетам целых акций"""

from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r203 import feed


def _number(x):
    return str(x) if isinstance(x, Fraction) else x


def _bounds(base, slopes):
    # None означает отсутствие конечной границы с этой стороны
    lo = None if any(x < 0 for x in slopes) else base
    hi = None if any(x > 0 for x in slopes) else base
    if lo is not None and lo > 0:
        sign = "POS"
    elif hi is not None and hi < 0:
        sign = "NEG"
    elif lo == hi == 0:
        sign = "ZERO"
    else:
        sign = feed.UNKNOWN
    return {"lo": _number(lo), "hi": _number(hi), "sign": sign}


def _witness(base, coeff):
    """Только условные лучи от нулевой границы, прочие неизвестные равны нулю"""
    directions = {}
    for key, slope in coeff.items():
        if base * slope <= 0:
            root = -Fraction(base) / slope
            sign = "POS" if slope > 0 else "NEG"
            directions.setdefault(sign, {
                "key": key, "zero_micros": str(root), "above_micros": root // 1 + 1,
            })
    return directions


def _form(base, slopes):
    coeff = {k: v for k, v in slopes.items() if v}
    result = {
        "constant": base, "coeff": coeff, "exact": None if coeff else base,
        **_bounds(base, coeff.values()),
    }
    if result["sign"] == feed.UNKNOWN:
        result["rays"] = _witness(base, coeff)
    return result


def _reversal(execution, form):
    if execution == 0:
        return "NO"
    if form["sign"] == ("NEG" if execution > 0 else "POS"):
        return "YES"
    edge = form["lo"] if execution > 0 else form["hi"]
    if edge is None or edge * execution < 0:
        return feed.UNKNOWN
    return "NO"


def _price_part(lines, end, before, after, offset=0):
    base = offset
    slopes = {}
    for row in lines:
        missing = row[before] - row[after]
        base -= missing * row["m"]
        if row["v"] is None:
            slopes[end + "/" + row["security"]] = missing
        else:
            base += missing * row["v"]
    return _form(base, slopes)


def _execution(row):
    n, sent, q = row["n"], row["sent"], row["q"]
    price, fee = row["price"], row["fee"]
    feed.require(
        min(0, n) <= sent <= max(0, n) and min(0, sent) <= q <= max(0, sent),
        "знак или количество",
    )
    feed.require(row["m"] > 0 and (row["v"] is None or row["v"] >= 0), "отметка")
    if q == 0:
        feed.require(price is None and fee == 0, "нулевое исполнение")
        return 0
    feed.require(
        price is not None and price > 0 and q * (price - row["limit"]) <= 0
        and fee * 10000 == 3 * abs(q) * price,
        "цена или комиссия",
    )
    return q * (price - row["m"]) + fee


def loss(c):
    """Разбор после открытия конца периода, деньги в миллионных USD"""
    rows = list(feed.lines(c))
    execution = sum(_execution(row) for row in rows)
    end = c["end"]
    submission = _price_part(rows, end, "sent", "q", execution)
    total = _price_part(rows, end, "n", "q", execution)
    # Условный срез v = t * m только для пропусков, исходные отметки не меняем
    slope = sum((r["n"] - r["q"]) * r["m"] for r in rows if r["v"] is None)
    if slope and slope * total["constant"] <= 0:
        total["scale_zero"] = str(Fraction(-total["constant"], slope))
    parts = {
        "cut": _price_part(rows, end, "n", "sent"),
        "unfilled": _price_part(rows, end, "sent", "q"),
        "submission": submission,
        "total": total,
    }
    exact = {"execution": execution, **{k: f["exact"] for k, f in parts.items()}}
    return {
        "phase": c["phase"], "end": end, "start": c["start"],
        "execution": execution,
        **parts,
        "exact_bp": {
            k: None if x is None else str(feed.bp(x, c["start"])) for k, x in exact.items()
        },
        "submission_reversal": _reversal(execution, submission),
        "reversal": _reversal(execution, total),
    }


def _contrast(left, right, rates):
    def terms(row):
        form = row["total"]

        def units(x):
            return feed.bp(x, row["start"]) if rates else x

        return units(form["constant"]), {k: units(v) for k, v in form["coeff"].items()}

    a, x = terms(left)
    b, y = terms(right)
    base = a - b
    independent = _bounds(base, [*x.values(), *(-v for v in y.values())])
    slopes = {k: x.get(k, 0) - y.get(k, 0) for k in sorted(x.keys() | y.keys())}
    shared = _form(base, slopes)
    if rates:
        # В ставке коэффициент имеет единицы б.п. на миллионную USD цены
        shared["offset_bp"] = str(shared.pop("constant"))
        shared["slope_bp"] = {k: str(v) for k, v in shared.pop("coeff").items()}
        shared["exact_bp"] = _number(shared.pop("exact"))
    shared["independent"] = independent
    shared["bounds_changed"] = any(shared[k] != independent[k] for k in ("lo", "hi"))
    shared["sign_changed"] = shared["sign"] != independent["sign"]
    return shared


def _pair(a, b, results):
    feed.require(
        all(a[k] == b[k] for k in ("signal", "end", "phase")), "границы периода"
    )
    left, right = results[a["id"]], results[b["id"]]
    keys = sorted(left["total"]["coeff"].keys() & right["total"]["coeff"].keys())
    for key in keys:
        security = key.split("/", 1)[1]
        feed.require(
            a["positions"][security]["m"] == b["positions"][security]["m"],
            "несовместимые основания",
        )
    return {
        "phase": a["phase"], "end": a["end"], "shared_keys": keys,
        "usd_micros": _contrast(left, right, False),
        "bp": _contrast(left, right, True),
    }


def _tally(rows):
    result: dict[str, int | dict[str, int]] = {"count": len(rows)}
    for field in ("reversal", "submission_reversal"):
        counts = Counter(r[field] for r in rows)
        result[field] = {k: counts[k] for k in ("YES", "NO", feed.UNKNOWN)}
    for field in ("cut", "unfilled", "submission", "total"):
        result[field + "_exact"] = sum(r[field]["exact"] is not None for r in rows)
    return result


def _pair_summary(rows):
    stats: dict = {"count": len(rows), "linked": sum(bool(r["shared_keys"]) for r in rows)}
    for field in ("usd_micros", "bp"):
        counts = Counter(r[field]["sign"] for r in rows)
        stats[field] = {
            "sign": {k: counts[k] for k in ("POS", "NEG", "ZERO", feed.UNKNOWN)},
            "bounds_changed": sum(r[field]["bounds_changed"] for r in rows),
            "sign_changed": sum(r[field]["sign_changed"] for r in rows),
        }
    return stats


def study():
    cases, pairs = {}, {}
    dates, books, phases = defaultdict(dict), defaultdict(list), defaultdict(list)
    for c in feed.cases():
        days = c["days"]
        feed.require(
            days[-1]["date"] == c["end"] and days[-1]["nav"] == c["final"]
            and sum(d["fee"] for d in days) == sum(r["fee"] for r in c["fills"].values())
            and sum(d["price_change"] + d["earned"] - d["fee"] for d in days)
            == c["final"] - c["start"],
            "период или денежный баланс",
        )
        result = cases[c["id"]] = loss(c)
        dates[c["signal"]][c["book"]] = c
        books[c["book"]].append(result)
        phases[c["phase"]].append(result)
    by_pair = defaultdict(list)
    for signal, group in sorted(dates.items()):
        feed.require(set(group) == set(feed.BOOKS), "книги на дату")
        for a, b in feed.PAIRS:
            name = a + "-" + b
            pair = pairs[name + "/" + signal] = _pair(group[a], group[b], cases)
            by_pair[name].append(pair)
    return {
        "cases": cases,
        "pairs": pairs,
        "summary": {
            "overall": _tally(cases.values()),
            "by_book": {k: _tally(v) for k, v in books.items()},
            "by_phase": {k: _tally(v) for k, v in phases.items()},
            "pairs": _pair_summary(pairs.values()),
            "by_pair": {k: _pair_summary(v) for k, v in by_pair.items()},
            "pairs_by_phase": {
                k: _pair_summary([p for p in pairs.values() if p["phase"] == k])
                for k in phases
            },
        },
    }
