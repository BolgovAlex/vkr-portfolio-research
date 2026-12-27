"""Вымышленные исходы и проверка на конечных сетках из GRID.md"""

from fractions import Fraction as Q
from itertools import product

from adapter import process

USD = 1_000_000
K = 100_000 * USD
NAMES = ("H", "B", "M")
KEYS = ("B-M", "H-M", "B-H")
GRIDS = {"positive": (K//2, K, 107_000*USD), "partial": (0, 75_000*USD, None)}


def request(h, b, m):
    return {"op": "annual_risk", "valid_common": True,
            "terminal_micro": dict(H=list(h), B=list(b), M=list(m))}


def examples():
    flat = (K,)*3

    def thousands(*args):
        return [v*1000*USD for v in args]

    x, y = thousands(70, 110, 110), thousands(80, 100, 100)
    return {
        "opposite": request(flat, thousands(80, 105, 110), thousands(100, 70, 105)),
        "majority": request(flat, thousands(50, 107, 107), flat),
        "same_worst": request(flat, thousands(80, 90, 90), thousands(75, 120, 110)),
        "upper": request(flat, x, y),
        "lower": request(flat, y, x),
        "constant": request(flat, thousands(110, 110, 110), flat),
        "joint": request([None, K, K], [K-1, K, K], flat),
        "wider": request([None, K, K], [K-2, K, K], flat),
        "zero": request([0, K, K], [K, 0, K], flat),
        "thresholds": request(thousands(90, 75, 100), [90_000*USD-1, K, K],
                              [75_000*USD-1, None, K]),
        "missing": request([K, K, 0], [None, 0, K], [0, None, None]),
        "all_unknown": request(*[[None]*3]*3),
    }


def check_r74(previous, req, response):
    if response["status"] != "OK":
        raise AssertionError(response)
    for name in NAMES:
        values = req["terminal_micro"][name]
        ref = previous({"op": "loss_limit", "terminal_micro": values})
        now = response["books"][name]
        projection = {key: now[key] for key in ("missing_mass", "verdict", "var95_micro", "es95_micro")}
        projection.update(status="OK", bad_mass=now["p25"][0], upper_mass=now["p25"][1])
        if ref != projection:
            raise AssertionError((name, values, ref, projection))


def signs(row):
    """По одному представителю каждого достижимого порядка в одном режиме"""
    choices = {0, 1, 2}
    for v in row:
        if v is not None:
            choices.update((v, v+1, v+2))
    options = [sorted(choices) if v is None else [v] for v in row]
    result = {}
    for h, b, m in product(*options):
        result.setdefault((int(b < m), int(h < m), int(b < h)), (h, b, m))
    return result


def joint(rows):
    """Совместные вероятности в девятых и единая достройка трех счетов"""
    result = {}
    for a, b, c in product(*[s.items() for s in rows]):
        masses = tuple(i+4*j+4*k for i, j, k in zip(a[0], b[0], c[0]))
        result.setdefault(masses, (a[1], b[1], c[1]))
    return result


def regimes(req):
    return tuple(zip(*(req["terminal_micro"][k] for k in NAMES)))


def ninths(n):
    return str(Q(n, 9))


def support_rows(case, req):
    for masses, fill in sorted(joint([signs(r) for r in regimes(req)]).items()):
        # Заполнение только свидетельствует достижимость вероятностей
        yield dict(case=case, **dict(zip(KEYS, map(ninths, masses))),
                   **{f"{name}{i}_micro": value for i, row in enumerate(fill)
                      for name, value in zip(NAMES, row)})


def independent_pair(x, y, pair) -> dict:
    """Прямые порядковые статистики по девяти равновероятным копиям"""
    row = {f"{side}{i}_micro": v for side, data in zip("XY", (x, y))
           for i, v in enumerate(data)}
    row.update(p_min=pair["p_x_lower"][0], p_max=pair["p_x_lower"][1],
               missing_mass=pair["missing_mass"], var_diff_micro=pair["var_diff_micro"],
               paired_var_micro=pair["paired_var_micro"], min_diff_micro=None,
               lower_equal=None, upper_equal=None, opposite=None,
               p_win=None, log_diff_bp=pair["expected_log_diff_bp"], majority_log_loss=None)
    order = (0, 1, 1, 1, 1, 2, 2, 2, 2)
    missing = sum(x[j] is None or y[j] is None for j in order)
    if row["missing_mass"] != ninths(missing):
        raise AssertionError(row)
    if missing:
        if any(v is not None for v in (row["var_diff_micro"], row["paired_var_micro"], row["log_diff_bp"])):
            raise AssertionError(row)
        return row
    lx, ly = [K-v for v in x], [K-v for v in y]
    d = [u-v for u, v in zip(lx, ly)]
    low, high = min(d), max(d)
    delta = max(lx)-max(ly)
    eq_hi = any(v == max(ly) and t == high for v, t in zip(ly, d))
    eq_lo = any(u == max(lx) and t == low for u, t in zip(lx, d))
    if not (low <= delta <= high and eq_hi == (delta == high) and eq_lo == (delta == low)
            and delta == row["var_diff_micro"] and high == row["paired_var_micro"]):
        raise AssertionError(row)
    wins = sum(x[i] > y[i] for i in order)
    row.update(min_diff_micro=low, lower_equal=int(eq_lo), upper_equal=int(eq_hi),
               opposite=int(delta*high < 0), p_win=ninths(wins))
    if min(*x, *y) > 0:
        ratio = Q(1)
        for i in order:
            ratio *= Q(x[i], y[i])
        reported = Q(row["log_diff_bp"])
        if (ratio == 1) != (reported == 0) or (ratio < 1) != (reported < 0):
            raise AssertionError(row)
        row["majority_log_loss"] = int(wins >= 5 and ratio < 1)
    elif row["log_diff_bp"] is not None:
        raise AssertionError(row)
    return row


def grid(name, values, previous):
    local = {r: signs(r) for r in product(values, repeat=3)}
    counts = dict(grid=name, tables=0, r74_checks=0, projections=0, points=0,
                  lower_impossible=0, upper_impossible=0, both_impossible=0)
    pairs = {}
    for cells in product(values, repeat=9):
        books = [cells[j:j+3] for j in (0, 3, 6)]
        req = request(*books)
        response = process(req)
        check_r74(previous, req, response)
        counts["tables"] += 1
        counts["r74_checks"] += 3
        support = joint([local[r] for r in zip(*books)])
        counts["points"] += len(support)
        bottom = tuple(map(min, zip(*support)))
        top = tuple(map(max, zip(*support)))
        for key, lo, hi in zip(KEYS, bottom, top):
            pair = response["pairs"][key]
            if pair["p_x_lower"] != [ninths(lo), ninths(hi)]:
                raise AssertionError((cells, pair, support))
            counts["projections"] += 1
            x, y = (tuple(req["terminal_micro"][s]) for s in (key[0], key[2]))
            if (x, y) not in pairs:
                pairs[x, y] = (pair, independent_pair(x, y, pair))
            elif pairs[x, y][0] != pair:
                raise AssertionError((key, cells, "зависимость от третьей книги"))
        counts["lower_impossible"] += int(bottom not in support)
        counts["upper_impossible"] += int(top not in support)
        counts["both_impossible"] += int(bottom not in support and top not in support)
    rows = [dict(grid=name, **row) for _, row in pairs.values()]
    if len(rows) != 3**6 or counts["tables"] != 3**9:
        raise AssertionError(counts)
    counts.update(unique_pairs=len(rows),
                  full=sum(r["var_diff_micro"] is not None for r in rows),
                  positive=sum(r["log_diff_bp"] is not None for r in rows))
    for label in ("lower_equal", "upper_equal", "opposite", "majority_log_loss"):
        counts[label] = sum(r[label] for r in rows if r[label] is not None)
    return counts, rows
