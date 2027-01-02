"""R212. Два ориентира для стоимости фиксированных долей после затрат"""

from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r212 import feed


# Запас на численный допуск долей R131. Старые доли с выходами могут занимать до 1
C = D("0.800000001")
U = 1 + C
G, PAD = feed.G, feed.PAD


def _intersection(a, b):
    lo, hi = max(a[0], b[0]), min(a[1], b[1])
    feed.require(lo <= hi, "пустое пересечение")
    return lo, hi


def _anchors(account, n):
    """S при 3 б.п., S0 без комиссии и остаток логарифмических затрат сверх gS"""
    free = account["archive"]["FREE"]
    feed.require(free["fee_bp"] == free["slip_bp"] == 0, "ориентир FREE")
    v, v0 = D(account["nav"]), D(free["nav"])
    s, s0 = D(account["turnover"]), D(free["turnover"])
    feed.require(min(v, v0) > 0 and n > 0 and 0 <= min(s, s0) <= max(s, s0) <= n * U,
                 "капитал или оборот")
    low, high = max(D(0), s - PAD), s + PAD
    _, free_high = _intersection((s0 - PAD, s0 + PAD),
                                 ((1 - G * C) * low, (1 + G * C) * high))
    log_cost = (v0 / v).ln()
    remainder = _intersection(
        (log_cost - 2 * PAD - G * high, log_cost + 2 * PAD - G * low),
        (G**2 * low**2 / (2 * n), G**2 * U * high / (2 * (1 - G * U))),
    )
    return v, v0, low, high, free_high, remainder


def _loss(f, low, high, free_high, remainder):
    """Границы суммы -ln A_f для f > g"""
    feed.require(G < f <= D("0.005"), "тариф")
    r_low, r_high = remainder
    a = (1 + G * C) / (1 + f * C)
    b = (1 - G * C) / (1 - f * C)

    # Верх среднего наклона между A_g и 1. Взвешенная выпуклость дает низ оборота
    h = min(C, (free_high - low) / (G * low)) if low else C
    flow_low = low * (1 + G * h) / (1 + f * h)
    # Хорда T между 0 и A_g, с нижней оценкой суммы квадратов прежних оборотов
    squares = 2 * (1 - G * U) * r_low / G**2
    chord = (1 - G) / (1 - f) * (high - (f - G) * squares / (1 - f + (f - G) * U))
    flow_high = min(b * high, chord)
    feed.require(0 <= flow_low <= flow_high, "границы оборота")

    extra_low = (f * a / G)**2 * r_low
    extra_high = (f * b / G)**2 * (1 - G * U) / (1 - f * b * U) * r_high
    return f * flow_low + extra_low, f * flow_high + extra_high


def _band(account, rate):
    bounds = account["bands"][str(rate)]
    return D(bounds["nav_lo"]), D(bounds["nav_hi"])


def _capital(account, n):
    v, v0, *inputs = _anchors(account, n)
    result = {}
    for rate in feed.RATES:
        f = D(rate) / feed.BP
        if f == 0 or f == G:
            anchor = v0 if f == 0 else v
            limits = anchor * (-PAD).exp(), anchor * PAD.exp()
        else:
            lo, hi = _loss(f, *inputs)
            limits = v0 * (-hi - PAD).exp(), v0 * (-lo + PAD).exp()
        result[rate] = _intersection(_band(account, rate), limits)
    return result


def _mean(left, right, months):
    return ((left[0] / right[1]).ln() * feed.BP / months,
            (left[1] / right[0]).ln() * feed.BP / months)


def _interval(pair):
    def plain(v):
        whole, _, digits = format(v, "f").partition(".")
        return whole + "." + digits.ljust(12, "0")

    return dict(low=plain(pair[0]), high=plain(pair[1]))


def _decision(lo, hi):
    if lo > 0 and hi < feed.DELTA:
        return dict(decision="PASS")
    if hi <= 0 or lo >= feed.DELTA:
        return dict(decision="FAIL")
    return dict(decision="UNKNOWN", reason="Граница решения внутри охвата или на его краю")


def theorem(c) -> dict:
    with localcontext() as ctx:
        ctx.prec = 60
        n = c["months"]
        left, right = (_capital(c[key], n) for key in ("left", "right"))
        levels = {}
        for rate in feed.RATES:
            mean = _mean(left[rate], right[rate], n)
            levels[str(rate)] = dict(left_nav=_interval(left[rate]),
                                     right_nav=_interval(right[rate]),
                                     mean_bp=_interval(mean), **_decision(*mean))
        return dict(status="OK", levels=levels)


def _show(bounds, places):
    unit = D(1).scaleb(-places)
    low = D(bounds["low"]).quantize(unit, rounding=ROUND_FLOOR)
    high = D(bounds["high"]).quantize(unit, rounding=ROUND_CEILING)
    return f"от {low:,f} до {high:,f}".replace(",", " ").replace(".", ",")


def _panel(cases):
    rows = []
    for period in feed.PERIODS:
        for pair in feed.PAIRS:
            level = cases[f"{period}/{pair}"]["levels"]["10"]
            rows.append([period, pair, _show(level["left_nav"], 2),
                         _show(level["right_nav"], 2), _show(level["mean_bp"], 4)])
    main = cases["STRICT/H-M"]["levels"]["10"]
    return dict(
        title="Достигает ли преимущество Келли порога 0,5% в год?",
        answer=(f"За 270 месяцев при 10 б.п. на сторону преимущество H над M "
                f"составляет {_show(main['mean_bp'], 4)} лог. б.п. в месяц. "
                f"Весь диапазон ниже порога {format(feed.DELTA, '.4f').replace('.', ',')}"),
        columns=["Окно", "Пара", "Слева, USD", "Справа, USD", "Разница, б.п./мес."],
        rows=rows,
        note=("Внешние границы при фиксированных долях после затрат. "
              "STRICT по июнь 2019 года, FLAT по декабрь 2021 с условной заменой пропусков. "
              "Статистического интервала при 10 б.п. нет"),
    )


def study() -> dict:
    with localcontext() as ctx:
        ctx.prec = 60
        inputs = feed.cases()
        cases = {c["id"]: theorem(c) for c in inputs}
        main = next(c for c in inputs if c["id"] == "STRICT/H-M")
        initial = _mean(_band(main["left"], 10), _band(main["right"], 10), main["months"])
        level = cases[main["id"]]["levels"]["10"]
        final = level["mean_bp"]
        summary = dict(id=main["id"], rate=10, decision=level["decision"],
                       delta_bp=str(feed.DELTA), previous_bp=_interval(initial),
                       width_ratio=str((initial[1] - initial[0]) /
                                       (D(final["high"]) - D(final["low"]))))
        return dict(cases=cases, summary=summary, panel=_panel(cases))
