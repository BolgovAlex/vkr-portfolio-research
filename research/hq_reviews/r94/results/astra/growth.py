"""Оценки на собственных границах окна, точные знаки и аддитивные логарифмы"""

from collections import defaultdict
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from functools import cache
from hashlib import sha256
from pathlib import Path
import csv
import io


BASE = "06b0e4cfadb88bb7b57d702f38baad4527b248ab"
PIN = "32129a4acc736792f9738a5636c171923d3144de24119b34bcf1030e923ae525"
YEARS = ("2019", "2020", "2021")
PARTS = tuple(map(str, range(1, 12)))
WINDOWS = ("YEAR", "CORE", *PARTS, "0", "12")
MODELS = ("B", "H", "M")
PAIRS = ("B-H", "H-M", "B-M")
PREC = 96
ERROR = Q(1, 10**86)


def read_rows(root: Path):
    raw = (root / "research/hq_reviews/r94/shared/windows.csv").read_bytes()
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("R94 windows.csv")
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def sign(x):
    return "+" if x > 0 else "-" if x < 0 else "0"


def fmt(x, digits=18):
    return format(Q(x), f".{digits}f")


@cache
def bp(g):
    """Вычисляем ln отдельно для целых, затем вычитаем и масштабируем точно"""
    if g <= 0 or max(g.numerator, g.denominator).bit_length() > 3000:
        raise ValueError("log domain")
    with localcontext() as ctx:
        ctx.prec = PREC
        return 10_000 * (Q(Decimal(g.numerator).ln()) - Q(Decimal(g.denominator).ln()))


def order(scores):
    return ">".join("=".join(k for k in MODELS if scores[k] == level)
                    for level in sorted(set(scores.values()), reverse=True))


def group(rows):
    boxes = defaultdict(list)
    for r in rows:
        key = r["year"], r["window"], r["model"]
        if key[0] not in YEARS or key[1] not in WINDOWS or key[2] not in MODELS:
            raise ValueError("outside assigned keys")
        boxes[key].append(r)
    return boxes


def entry(box, year, window):
    if not box:
        return "UNKNOWN", "missing row", None
    if len(box) != 1:
        return "STOP", "duplicate row", None
    r = box[0]
    if not all(r.get(k) for k in ("start", "end", "start_usd", "end_usd")):
        return "UNKNOWN", "missing endpoint", None
    try:
        start, end = (date.fromisoformat(r[k]) for k in ("start", "end"))
        a, b = Q(r["start_usd"]), Q(r["end_usd"])
        if start >= end or str(end.year) != year or min(a, b) <= 0 or (window == "YEAR" and a != 100_000):
            return "STOP", "dates or NAV", None
    except (ValueError, ZeroDivisionError):
        return "STOP", "invalid endpoint", None
    return "OK", "", b/a


def measure(rows):
    boxes = group(rows)
    panel, ranks, growth = [], [], {}
    for w in WINDOWS:
        for y in YEARS:
            books = {m: boxes[y, w, m] for m in MODELS}
            items = {m: entry(box, y, w) for m, box in books.items()}
            values = {m: g for m, (_, _, g) in items.items() if g is not None}
            dates = {m: (books[m][0]["start"], books[m][0]["end"]) for m in values}
            complete = len(values) == 3 and len(set(dates.values())) == 1
            if complete:
                growth[y, w] = values
                start, end = dates["B"]
                ranks.append(dict(year=y, window=w, start=start, end=end, order=order(values),
                                  **{m+"_bp": fmt(bp(values[m])) for m in MODELS},
                                  **{p+"_bp": fmt(bp(values[p[0]])-bp(values[p[2]])) for p in PAIRS}))
            for pair in PAIRS:
                left, right = pair.split("-")
                bad = [(items[m][0], m+" "+items[m][1]) for m in (left, right) if m not in values]
                if not bad and dates[left] != dates[right]:
                    bad.append(("STOP", "different dates"))
                start, end = dates.get(left, dates.get(right, ("", "")))
                status = "STOP" if any(s == "STOP" for s, _ in bad) else "UNKNOWN" if bad else "OK"
                row: dict = dict(year=y, window=w, start=start, end=end, pair=pair, status=status,
                           growth_left_q=str(values.get(left, "")), growth_right_q=str(values.get(right, "")),
                           growth_diff_bp="", growth_sign="", reason=" / ".join(v for _, v in bad),
                           third_strictly_higher="", opposite_year="")
                if not bad:
                    l, r = values[left], values[right]
                    row.update(growth_diff_bp=fmt(bp(l)-bp(r)), growth_sign=sign(l-r))
                    if complete:
                        third = next(m for m in MODELS if m not in pair)
                        row["third_strictly_higher"] = int(values[third] > max(l, r))
                    if w in PARTS and (y, "YEAR") in growth:
                        full = growth[y, "YEAR"]
                        row["opposite_year"] = int((l-r)*(full[left]-full[right]) < 0)
                panel.append(row)
    return panel, ranks, growth


def bridges(panel):
    index = {(r["year"], r["window"], r["pair"]): r for r in panel}
    result = []
    for y in YEARS:
        for p in PAIRS:
            block = {w: index[y, w, p] for w in WINDOWS}
            if any(row["status"] != "OK" for row in block.values()):
                continue
            for side in ("growth_left_q", "growth_right_q"):
                g = {w: Q(r[side]) for w, r in block.items()}
                product = Q(1)
                for w in PARTS:
                    product *= g[w]
                if product != g["CORE"] or g["0"]*product*g["12"] != g["YEAR"]:
                    raise ValueError("broken chain "+y+" "+p)
            opposite = [w for w in PARTS if block[w]["opposite_year"]]
            known = [w for w in PARTS if block[w]["third_strictly_higher"] != ""]
            below = [w for w in known if block[w]["third_strictly_higher"]]
            result.append(dict(year=y, pair=p, year_bp=block["YEAR"]["growth_diff_bp"],
                               core_bp=block["CORE"]["growth_diff_bp"], first_bp=block["0"]["growth_diff_bp"],
                               tail_bp=block["12"]["growth_diff_bp"], opposite_count=len(opposite),
                               opposite_parts=" ".join(opposite), third_wins_count=len(below), third_known=len(known),
                               third_wins_parts=" ".join(below)))
    return result
