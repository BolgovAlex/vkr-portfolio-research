"""Комбинация квантильных прогнозов и верхняя граница потери"""

import argparse, json
from decimal import (
    Decimal as D,
    ROUND_FLOOR,
    ROUND_CEILING,
    ROUND_HALF_EVEN,
    localcontext,
)
from pathlib import Path

GROUPS = ("NINE", "THREE", "OTHER_SIX")
PERIODS = ("STRICT", "LATE", "ALL")
WEIGHTS = ("EQUAL", "H", "B")
NAMES = {"EQUAL": "Поровну", "H": "Веса H", "B": "Веса B"}
TOL = D("1e-9")


def fmt(x, n=4, mode=ROUND_HALF_EVEN):
    return format(D(x).quantize(D(1).scaleb(-n), rounding=mode), "f").replace(".", ",")


def upper(values, alpha):
    h, b, m = (D(values[k]) for k in ("H", "B", "MID"))
    return (
        (1 - 2 * alpha) * h + 2 * alpha * m
        if alpha <= D(".5")
        else (2 * alpha - 1) * b + 2 * (1 - alpha) * m
    )


def evaluate(data, period, group, boost):
    with localcontext() as ctx:
        ctx.prec = 55
        pct = D(boost)
        if not pct.is_finite() or not 0 <= pct <= 100 or pct.as_tuple().exponent < -12:
            raise ValueError("доля бустинга")
        a = pct / 100
        out = []
        for w in WEIGHTS:
            row = data["cases"][period + "/" + w]
            values = row["groups"][group]["loss_bp"]
            high = upper(values, a)
            gap = min(D(values["H"]), D(values["B"])) - high
            out.append(
                dict(
                    weight=w,
                    loss_bp=values,
                    loss_upper_bp=str(high),
                    gain_lower_bp=str(gap),
                )
            )
        lower = min(D(r["gain_lower_bp"]) for r in out)
        observed = a in (0, D(".5"), 1)
        return dict(
            period=period,
            group=group,
            active=row["active"],
            months=row["months"],
            end=row["end"],
            boost_pct=str(pct),
            observed=observed,
            weights=out,
            minimum_gain_bound_bp=str(lower),
            guarantee="PASS"
            if lower > TOL
            else ("NO_STRICT_GAIN" if observed else "UNKNOWN"),
            interval=data["areas"][period][group]["interval"],
            mid_account="UNKNOWN",
        )


def describe(r):
    n = r["active"]
    header = "Оценка" if r["observed"] else "Не выше"
    lines = [
        f"США   {r['period']}   {r['group']}   {n} месяцев с выбором акций из {r['months']}",
        f"Доля бустинга в прогнозе   {r['boost_pct'].replace('.', ',')}%",
        "H - история, B - бустинг, MID - полусумма квантилей",
        "Средняя потеря в б.п. изменения цены. Меньше лучше",
        "",
        f"{'Веса бумаг':<13}{'H':>12}{'B':>12}{'MID':>12}{header:>12}",
    ]
    for x in r["weights"]:
        lines.append(
            f"{NAMES[x['weight']]:<13}"
            + "".join(f"{fmt(x['loss_bp'][k]):>12}" for k in ("H", "B", "MID"))
            + f"{fmt(x['loss_upper_bp'], 4, ROUND_CEILING):>12}"
        )
    lines.append("")
    if r["guarantee"] == "PASS":
        lower = D(r["minimum_gain_bound_bp"])
        amount = fmt(lower, 4 if lower >= D(".0001") else 10, ROUND_FLOOR)
        lines.append(
            f"При всех трех схемах снижение потери против обеих моделей не менее {amount} б.п."
        )
    elif r["guarantee"] == "NO_STRICT_GAIN":
        lines.append(
            "Строгого выигрыша у обеих моделей одновременно во всех трех схемах нет"
        )
    else:
        lines.append("Верхней границы недостаточно для вывода о строгом выигрыше")
    if not r["observed"]:
        lines.append(
            "В последнем столбце показана расчетная верхняя граница ошибки смеси"
        )
    if r["period"] != "STRICT":
        lines.append(
            "В 30 последних месяцах известны 475 из 480 исходов. Веса пересчитаны по известным"
        )
    lines.append("Данные разработки. Доходность портфеля по смеси неизвестна")
    return "\n".join(lines)


def main(args):
    p = argparse.ArgumentParser(prog="vkr.py forecast", description=__doc__)
    p.add_argument("--boost", default="50", help="доля бустинга от 0 до 100%")
    p.add_argument(
        "--group", choices=GROUPS, default="NINE", help="состав уровней квантилей"
    )
    p.add_argument(
        "--period",
        choices=PERIODS,
        default="STRICT",
        help="основное окно, последние месяцы или объединение",
    )
    p.add_argument("--json", action="store_true")
    x = p.parse_args(args)
    try:
        data = json.loads((Path(__file__).parent / "output/data.json").read_bytes())
        r = evaluate(data, x.period, x.group, x.boost.replace(",", "."))
        print(json.dumps(r, ensure_ascii=False) if x.json else describe(r))
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
        p.error("STOP - проверьте долю B от 0 до 100% и данные R214")
    return 0
