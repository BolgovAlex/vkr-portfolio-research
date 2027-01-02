"""Достижимые интервалы конечной оценки при сдвиге цен R216"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r216 import feed


BP = 10_000
LEAD_STRESS = "100"
MODES = ("common", "independent")
PHASES = ("MODEL", "PLAN_CLOSE_3")


def _positions(book, prices):
    if book.get("nav") is None or book.get("shares") is None or prices is None:
        return None
    nav = book["nav"]
    feed.require(type(nav) is int and nav > 0, "капитал")
    values = {}
    for symbol, amount in book["shares"].items():
        price = prices.get(symbol)
        if price is None:
            return None
        feed.require(type(amount) is int and amount > 0 and type(price) is int and price > 0,
                     "позиция или цена")
        values[symbol] = amount * price
    equity = sum(values.values())
    if book.get("equity") is not None:
        feed.require(book["equity"] == equity, "оценка акций")
    static = tuple(book.get(k) for k in ("cash", "pending", "rights"))
    if all(v is not None for v in static):
        feed.require(all(type(v) is int for v in static) and nav == equity + sum(static),
                     "денежный баланс")
    return values


def _targets(c, pair):
    if c["id"] == feed.FINAL:
        year = (c.get("history") or {}).get("2020") or {}
        books = year.get("books") or {}
        values = [(books.get(m) or {}).get(k) for m in pair.split("-") for k in ("open", "close")]
        if not all(v is not None and v != "" for v in values):
            return dict(ORDER=Q(1), SCALE=Q(201, 200), YEAR=None)
        feed.require(all(Q(v) > 0 for v in values), "годовой капитал")
    return feed.targets(c, pair)


def _radius(gap, norm):
    if not gap:
        return Q(0), None
    if not norm:
        return None, "ZERO_PRICE_SENSITIVITY"
    rho = abs(gap) * BP / norm
    if rho > BP:
        return None, "NONNEGATIVE_PRICE_BOUND"
    return rho, None


def _sign(value):
    return (value > 0) - (value < 0)


def _sign_range(lo, hi):
    if lo > 0:
        return "POSITIVE"
    if hi < 0:
        return "NEGATIVE"
    if lo == hi:
        return "TIE"
    if lo == 0:
        return "NONNEGATIVE"
    if hi == 0:
        return "NONPOSITIVE"
    return "BOTH_SIGNS"


def _usd(value):
    return str(Q(value) / feed.USD)


def _stress(gap, norm, stress_bp):
    movement = norm * Q(stress_bp, BP)
    lo, hi = gap - movement, gap + movement
    return dict(gap_usd=dict(low=_usd(lo), high=_usd(hi)), sign=_sign_range(lo, hi))


def _unknown(q, reason):
    return dict(
        status="UNKNOWN", reason=reason, q=None if q is None else str(q),
        gap_usd=None, norm_usd=None, rho_bp=None, independent_bp=None, independent_status="UNKNOWN",
        independent_norm_usd=None, independent_reason=reason, independent_saving_bp=None, stress={},
    )


def _target(snapshot, pair, q, left, right, final):
    gap, terms = feed.linear(snapshot, pair, q)
    norm = sum(abs(v) for v in terms.values())
    independent_norm = sum(left.values()) + q * sum(right.values())
    rho, reason = _radius(gap, norm)
    independent, independent_reason = _radius(gap, independent_norm)
    saving = None if rho is None or independent is None else str(rho - independent)
    row = dict(
        status="OK" if rho is not None else "NONE", q=str(q),
        gap_usd=_usd(gap), norm_usd=_usd(norm), rho_bp=None if rho is None else str(rho),
        independent_status="OK" if independent is not None else "NONE",
        independent_bp=None if independent is None else str(independent),
        independent_norm_usd=_usd(independent_norm), independent_saving_bp=saving,
        stress={
            str(s): {mode: _stress(gap, sensitivity, s)
                     for mode, sensitivity in zip(MODES, (norm, independent_norm), strict=True)}
            for s in feed.STRESS
        },
    )
    if reason is not None:
        row["reason"] = reason
    if independent_reason is not None:
        row["independent_reason"] = independent_reason

    direction = -_sign(gap)
    if final and rho is not None:
        common = {i: direction * _sign(a) * rho for i, a in terms.items() if a and rho}
        feed.require(gap + sum(terms[i] * z / BP for i, z in common.items()) == 0, "свидетель")
        row["shifts_bp"] = {i: str(z) for i, z in common.items()}
    if final and independent is not None:
        move = direction * independent
        feed.require(gap + move * independent_norm / BP == 0, "раздельный свидетель")
        row["independent_shifts_bp"] = dict(
            left={i: str(move) for i in left} if move else {},
            right={i: str(-move) for i in right} if move else {},
        )
    return row


def frontier(c):
    """Точный радиус касания для каждой пары и каждого заданного ориентира"""
    day = c["id"]
    phase = PHASES[0] if day <= feed.CUT else PHASES[1]
    feed.require(c.get("phase", phase) == phase, "фаза")
    books = c.get("books") or {}
    prices = c.get("prices")
    values = {k: _positions(books.get(k) or {}, prices) for k in feed.BOOKS}
    pairs = {}
    for pair in feed.PAIRS:
        l, r = (values[k] for k in pair.split("-"))
        snapshot = None
        if l is not None and r is not None:
            snapshot = dict(books=books, prices={i: prices[i] for i in sorted(l.keys() | r.keys())})
        targets = {}
        for label, q in _targets(c, pair).items():
            if q is None:
                targets[label] = _unknown(q, "MISSING_YEAR")
            elif snapshot is None:
                targets[label] = _unknown(q, "MISSING_SNAPSHOT_VALUES")
            else:
                targets[label] = _target(snapshot, pair, q, l, r, day == feed.FINAL)
        pairs[pair] = dict(targets=targets)
    unknown = any(
        row["status"] == "UNKNOWN" for pair in pairs.values() for row in pair["targets"].values()
    )
    result = dict(status="UNKNOWN" if unknown else "OK", phase=phase, pairs=pairs)
    if unknown:
        result["reason"] = "MISSING_INPUT"
    return result


def _both_ahead(case, mode):
    signs = []
    for pair in ("B-M", "B-H"):
        stress = case["pairs"][pair]["targets"]["ORDER"]["stress"].get(LEAD_STRESS)
        if stress is None:
            signs.append("UNKNOWN")
        else:
            signs.append(stress[mode]["sign"])
    if any(s not in ("UNKNOWN", "POSITIVE") for s in signs):
        return "FAIL"
    return "UNKNOWN" if "UNKNOWN" in signs else "PASS"


def _persist(rows, mode):
    outcomes = [(day, _both_ahead(case, mode)) for day, case in rows]
    first = None
    for day, state in reversed(outcomes):
        if state == "FAIL":
            break
        if state == "UNKNOWN":
            return dict(
                status="UNKNOWN", reason="UNCHECKED_SNAPSHOT", first_date=None,
                proven_from=first, checked=len(rows), guaranteed=sum(s == "PASS" for _, s in outcomes),
            )
        first = day
    return dict(
        status="OK" if first else "NONE", first_date=first, checked=len(rows),
        guaranteed=sum(s == "PASS" for _, s in outcomes),
    )


def _display(value, missing="Недостижимо"):
    if value is None:
        return missing
    n = Q(value)
    with localcontext() as ctx:
        ctx.prec = 55
        return f"{D(n.numerator) / D(n.denominator):,.2f}".replace(",", " ").replace(".", ",")


def _panel(cases, summary):
    first = summary["leadership_at_1pct"]["all"]
    common, independent = (first[m]["first_date"] for m in MODES)
    answer = "Радиусы касания на последней оценке R67 за 2020 год"
    if common and independent:
        answer = (
            f"При стрессе 1% B впереди H и M на всех оставшихся проверенных снимках "
            f"с {common} для общих цен и с {independent} для раздельных"
        )
    rows = []
    for pair, row in cases[feed.FINAL]["pairs"].items():
        for key, v in row["targets"].items():
            stress = v["stress"].get(LEAD_STRESS)
            rows.append([
                f"{pair} {key}", _display(v["gap_usd"], "UNKNOWN"),
                _display(v["rho_bp"], "UNKNOWN" if v["status"] == "UNKNOWN" else "Недостижимо"),
                _display(v["independent_bp"], "UNKNOWN" if v["independent_status"] == "UNKNOWN" else "Недостижимо"),
                _display(v["independent_saving_bp"], "нет разности"),
                _display(stress["common"]["gap_usd"]["low"] if stress else None, "UNKNOWN"),
            ])
    return dict(
        title="Радиусы касания при переоценке 30.12.2020",
        answer=answer,
        columns=[
            "Пара и ориентир", "Разность до сдвига, USD", "Общие цены, б.п.",
            "Раздельные цены, б.п.", "Снижение радиуса, б.п.", "Низ при общих ±1%, USD",
        ],
        rows=rows,
        note=(
            "Сдвиг от цены каждой акции на снимке. ORDER сравнивает порядок счетов R67. "
            "SCALE задает отношение 1,005, YEAR берет отношение годовых множителей R133 "
            "за 2020 год с концом 31 декабря. Оба ориентира применены к снимку R67 от 30 декабря"
        ),
    )


def study():
    cases = {c["id"]: frontier(c) for c in feed.cases()}
    final = cases[feed.FINAL]
    checked = list(cases.items())
    phases = {"all": checked}
    phases.update({phase: [entry for entry in checked if entry[1]["phase"] == phase] for phase in PHASES})
    summary = dict(
        final_date=feed.FINAL,
        final_targets={
            pair: {key: {k: row[k] for k in (
                "gap_usd", "status", "rho_bp", "independent_status", "independent_bp", "independent_saving_bp",
            )} for key, row in entry["targets"].items()}
            for pair, entry in final["pairs"].items()
        },
        leadership_at_1pct={
            k: {mode: _persist(rows, mode) for mode in MODES} for k, rows in phases.items()
        },
    )
    return dict(cases=cases, summary=summary, panel=_panel(cases, summary))
