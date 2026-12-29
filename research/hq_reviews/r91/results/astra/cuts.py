"""Все непустые остатки календаря при одной неподвижной границе"""

from archive import PAIRS, require
from growth import bp, sign

DIRECTIONS = ("DROP_FIRST", "DROP_LAST")


def compare(reference, retained):
    if retained == 1:
        return "TIE"
    if reference == 1:
        return "FROM_TIE"
    if sign(retained-1) != sign(reference-1):
        return "OPPOSITE"
    return "SAME"


def scan(cal, pair, direction):
    """Проверяем все k от 1 до n−1, в том числе после первой смены"""
    require(direction in DIRECTIONS, direction)
    n = cal.transitions
    require(n >= 1, "empty year")
    a, b = pair.split("-")
    x = [u/v for u, v in zip(cal.nav[a], cal.nav[b], strict=True)]
    full = x[n]/x[0]
    drop_first = direction == "DROP_FIRST"
    rows = []
    for k in range(1, n):
        i, j = (k, n) if drop_first else (0, n-k)
        cut = i if drop_first else j
        retained = x[j]/x[i]
        removed = x[cut]/x[0] if drop_first else x[n]/x[cut]
        require(retained*removed == full and j-i == n-k, "cut identity")
        rows.append(dict(year=cal.year, pair=pair, direction=direction, dropped=k,
                         remaining=n-k, start=cal.dates[i], end=cal.dates[j], cut=cal.dates[cut],
                         period=cal.period[cut], next_period=cal.period[cut+1],
                         retained_ratio=retained, removed_ratio=removed,
                         diff_bp=bp(retained), growth_sign=sign(retained-1),
                         result=compare(full, retained)))
    return full, rows


def nearest(cal, pair, direction):
    full, rows = scan(cal, pair, direction)
    drop_first = direction == "DROP_FIRST"
    fixed = cal.dates[-1] if drop_first else cal.dates[0]
    original = cal.dates[0] if drop_first else cal.dates[-1]
    opposite = [r for r in rows if r["result"] == "OPPOSITE"]
    ties = [r for r in rows if r["result"] == "TIE"]
    different = [r for r in rows if r["growth_sign"] != sign(full-1)]
    if not rows:
        status = "NO_VALID_CUT"
    elif full == 1:
        status = "FULL_TIE"
    elif opposite:
        status = "REVERSED"
    else:
        status = "NO_REVERSAL"
    report = dict(year=cal.year, pair=pair, direction=direction, fixed=fixed, original=original,
                  transitions=cal.transitions, full_ratio=full, full_bp=bp(full),
                  full_sign=sign(full-1), tested=len(rows), status=status,
                  same=sum(r["result"] == "SAME" for r in rows),
                  from_tie=sum(r["result"] == "FROM_TIE" for r in rows),
                  ties=len(ties), opposite=len(opposite),
                  first_change=different[0]["dropped"] if different else None,
                  first_tie=ties[0]["dropped"] if ties else None,
                  tie_date=ties[0]["cut"] if ties else None,
                  tie_period=ties[0]["period"] if ties else None,
                  tie_status="FOUND" if ties else "NO_TIE" if rows else "NO_VALID_CUT")
    hit = opposite[0] if opposite else {}
    for field in ("dropped", "remaining", "start", "end", "cut", "period", "next_period",
                  "retained_ratio", "diff_bp", "growth_sign"):
        report[field] = hit.get(field)
    previous = {}
    if hit:
        k = hit["dropped"]
        previous = rows[k-2] if k > 1 else dict(cut=original, retained_ratio=full, diff_bp=bp(full))
    report.update(previous_cut=previous.get("cut"), previous_ratio=previous.get("retained_ratio"),
                  previous_bp=previous.get("diff_bp"))
    window = cal.windows[str(hit["period"])] if hit else None
    report.update(period_start=cal.dates[window[0]] if window else None,
                  period_end=cal.dates[window[1]] if window else None)
    # Весь префикс до первой смены, включая исходное окно
    bound = hit["dropped"]-1 if hit else len(rows)
    prefix = [dict(dropped=0, cut=original, retained_ratio=full, diff_bp=bp(full)), *rows[:bound]]
    weak = min(prefix, key=lambda x: sign(full-1)*(x["retained_ratio"]-1))
    require(sign(full-1)*(weak["retained_ratio"]-1) >= 0, "earlier reversal")
    report.update(prior_checked=bound, prior_weakest_cut=weak["cut"],
                  prior_weakest_ratio=weak["retained_ratio"], prior_weakest_bp=weak["diff_bp"])
    return report, rows


def sensitivity(cal):
    summary, trace = [], []
    for pair in PAIRS:
        pair_rows = []
        for direction in DIRECTIONS:
            report, rows = nearest(cal, pair, direction)
            pair_rows.append(report)
            trace.extend(rows)
        minimum = min((r["dropped"] for r in pair_rows if r["dropped"] is not None), default=None)
        for r in pair_rows:
            r["closest_either"] = int(minimum is not None and r["dropped"] == minimum)
            summary.append(r)
    return summary, trace
