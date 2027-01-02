"""R211. Денежные вклады с усреднением по всем порядкам годовых замен"""

from decimal import Decimal as D, localcontext
from math import comb
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r211 import feed


def _other_products(pairs, skip):
    """Среднее произведение множителей остальных лет в момент замены skip"""
    n = len(pairs)
    coeff = [D(1)]
    for j, (x, z) in enumerate(pairs):
        if j == skip:
            continue
        # Домножение на z + x*t, от старших степеней к младшим
        coeff.append(D(0))
        for k in range(len(coeff) - 1, 0, -1):
            coeff[k] = coeff[k] * z + coeff[k - 1] * x
        coeff[0] *= z
    averages = (value / comb(n - 1, k) for k, value in enumerate(coeff))
    return sum(averages, D(0)) / n


def _usd(value):
    """Десятичная запись без округления или экспоненты"""
    if not value:
        return "0.000000"
    whole, _, part = format(value, "f").partition(".")
    return whole + "." + part.ljust(6, "0")


def _amounts(values):
    return {key: _usd(value) for key, value in values.items()}


def attribution(c) -> dict:
    """Разность слева минус справа, веса и денежные вклады в USD"""
    with localcontext() as ctx:
        ctx.prec = 60
        rows = c["years"]
        feed.require(rows, "пустое окно")
        pairs = [feed.factors(row) for row in rows]
        delta = D(c["left"]["nav_usd"]) - D(c["right"]["nav_usd"])
        totals: dict[str, dict[str, D]] = {
            m: {k: D(0) for k in feed.KEYS} for m in feed.MODES
        }
        years = []
        bridge = D(0)
        for i, (row, (x, z)) in enumerate(zip(rows, pairs, strict=True)):
            scale = feed.START * _other_products(pairs, i)
            weight = scale * feed.logmean(x, z)
            movement = scale * (x - z)
            bridge += movement
            for mode in feed.MODES:
                values = {k: weight * a for k, a in feed.components(row, mode).items()}
                total = sum(values.values())
                feed.require(abs(total - movement) <= feed.CENT, "остаток отрезка")
                for k, v in values.items():
                    totals[mode][k] += v
                if mode == "mean":
                    years.append(dict(year=row["year"], weight_usd=_usd(weight),
                                      **_amounts(values), total=_usd(total)))

        feed.require(abs(bridge - delta) <= feed.CENT, "разность конечных капиталов")
        for values in totals.values():
            feed.require(abs(sum(values.values()) - delta) <= feed.CENT, "остаток пути")
        return dict(status="OK", delta_usd=_usd(delta), years=years,
                    modes={m: _amounts(v) for m, v in totals.items()})


def _criterion(delta, selection):
    if abs(delta) <= feed.CENT or abs(delta - selection) <= feed.CENT:
        return dict(status="UNKNOWN", reason="Различие в пределах одного цента")
    return dict(status="PASS" if selection < delta < 0 else "FAIL")


def _summary(case):
    delta = D(case["delta_usd"])
    checks = {}
    for mode, parts in case["modes"].items():
        offset = D(parts["q"]) + D(parts["fee"])
        checks[mode] = dict(compensation_usd=_usd(offset),
                            **_criterion(delta, D(parts["r"])))
    leaders = sorted(case["years"], key=lambda y: (-abs(D(y["r"])), y["year"]))
    return dict(checks=checks, largest_abs_r=[y["year"] for y in leaders[:3]])


def _money(amount):
    return format(D(amount), ",.2f").replace(",", " ").replace(".", ",")


def _panel(cases, summary):
    rows = []
    for period in feed.WINDOWS:
        for pair in feed.PAIRS:
            case = cases[f"{period}/{pair}"]
            parts = case["modes"]["mean"]
            rows.append([period, pair, _money(parts["r"]), _money(parts["q"]),
                         _money(parts["fee"]), _money(case["delta_usd"])])
    main = cases["STRICT/B-H"]
    offset = summary["STRICT/B-H"]["checks"]["mean"]["compensation_usd"]
    return dict(
        title="Что дало разницу конечных капиталов?",
        answer=(f"За 270 месяцев по июнь 2019 года вклад выбора бумаг в разницу B-H "
                f"составил {_money(main['modes']['mean']['r'])} USD. Доля акций с учетом "
                f"комиссии компенсировала {_money(offset)} USD"),
        columns=["Период", "Пара", "Выбор, USD", "Доля, USD", "Комиссия, USD", "Итог, USD"],
        rows=rows,
        note=("Слева минус справа. Выбор отражает доходность внутри акций. "
              "STRICT до 28.06.2019, FLAT до 31.12.2021 с условной заменой пропусков "
              "нулевым изменением. Общий старт 31.12.1996"),
    )


def study() -> dict:
    with localcontext() as ctx:
        ctx.prec = 60
        cases = {c["id"]: attribution(c) for c in feed.cases()}
        summary = {k: _summary(cases[k]) for k in ("STRICT/B-H", "FLAT/B-H")}
        return dict(cases=cases, summary=summary, panel=_panel(cases, summary))
