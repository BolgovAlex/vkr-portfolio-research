"""R215. Счет совместных повторов по опубликованным границам R134"""

from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r215 import feed


def _range(terms, n):
    """Сумма интервалов со знаками и максимум числа выходов на одну сторону"""
    low = high = D(0)
    tail = 0
    # Интерполяция 2,5% на позиции (n - 1) / 40 при нумерации с нуля
    whole, remainder = divmod(n - 1, 40)
    for left, right, sign in terms:
        feed.require(left.is_finite() and right.is_finite() and left <= right
                     and sign in (1, -1), "границы и направление")
        low += left if sign == 1 else -right
        high += right if sign == 1 else -left
        tail += whole + int(remainder != 0 and left < right)
    return {
        "low": format(low, "f"), "high": format(high, "f"),
        "repeats": n, "guaranteed_count": n - 2 * tail,
        "at_least_low_count": n - tail, "at_most_high_count": n - tail,
    }


def _missing(reason):
    return {"direct_status": "UNKNOWN", "growth_rule": "UNKNOWN", "reason": reason,
            "low": None, "high": None, "guaranteed_count": None,
            "at_least_low_count": None, "at_most_high_count": None}


def _block(c, pair, block, mean):
    route = feed.ROUTES[pair]
    terms = []
    point = D(0)
    for key, sign in route.items():
        row = c["direct"].get(key, {}).get("intervals", {}).get(str(block))
        if not row or not row.get("seed") or not int(row.get("repeats") or 0):
            return _missing("Нет подтверждения полного набора индексов R134")
        # Общая матрица установлена по циклу intervals в R134 для этого окна и блока
        feed.require(int(row["repeats"]) == 10000 and int(row["seed"]) == 1729,
                     "протокол R134")
        terms.append((D(row["lower_bps"]), D(row["upper_bps"]), sign))
        point += sign * D(row["mean_bps"])
    feed.require(abs(mean - point) < D("1e-10"), "шкала и направление пары")
    result = _range(terms, 10000)
    if pair in feed.DIRECT:
        direct = c["direct"][pair]["intervals"][str(block)]
        result.update(direct_status="OK", growth_rule=direct["growth_rule"],
                      reason="Прямой интервал R134, не более 250 выходов с каждой стороны")
    else:
        expression = "".join((" + " if s == 1 else " - ") + f"({k})"
                             for k, s in route.items()).removeprefix(" + ")
        result.update(
            direct_status="UNKNOWN", growth_rule="UNKNOWN",
            reason=(f"Прямой интервал не опубликован. {expression} на общих "
                    "индексах R134, не более 500 выходов с каждой стороны"),
        )
    return result


def evidence(c):
    """Два вида свидетельств по всем шести парам, только на исходной ставке"""
    feed.require(c["id"] in feed.PERIODS and c["start"] == feed.START
                 and D(c["open_usd"]) == 100000
                 and (c["months"], c["ready"], c["end"]) == feed.PERIODS[c["id"]]
                 and c["months"] == c["ready"] + c["cash"], "сопоставимость окна")
    pairs = {}
    with localcontext() as ctx:
        ctx.prec = 60
        for pair in feed.PAIRS:
            mean = feed.compare(c, pair)["mean_bp"]
            pairs[pair] = {
                "mean_bp": format(mean, "f"),
                "blocks": {str(b): _block(c, pair, b, mean) for b in feed.BLOCKS},
            }
    return {"status": "OK", "pairs": pairs}


def _display(block):
    if block["low"] is None:
        return "Неизвестно"
    unit = D("0.0001")
    low = D(block["low"]).quantize(unit, rounding=ROUND_FLOOR)
    high = D(block["high"]).quantize(unit, rounding=ROUND_CEILING)
    return f"от {low} до {high}".replace(".", ",")


def _panel(cases):
    labels = {"PRACTICALLY_EQUAL": "Практически равны", "INCONCLUSIVE": "Неопределенно",
              "CANDIDATE": "Выше у H", "CONTROL": "Выше у M", "UNKNOWN": "Нет оценки"}
    rows = []
    for period, case in cases.items():
        for b in feed.BLOCKS:
            bm, hm = (case["pairs"][k]["blocks"][str(b)] for k in ("B-M", "H-M"))
            rows.append([period, str(b), _display(bm), _display(hm), labels[hm["growth_rule"]]])
    main = cases["STRICT"]["pairs"]["B-M"]
    count = main["blocks"]["6"]["guaranteed_count"]
    mean = format(D(main["mean_bp"]), ".4f").replace(".", ",")
    answer = f"За 270 месяцев по 28.06.2019 оценка B-M равна {mean} б.п./мес."
    if count is not None:
        minimum = format(count, ",").replace(",", " ")
        answer += f" При блоке 6 месяцев внутри границ не менее {minimum} из 10 000 сумм"
    return {
        "title": "Что дают общие индексы повторов для сравнения B и M?",
        "answer": answer,
        "columns": ["Окно", "Блок, мес.", "B-M, границы суммы, б.п./мес.",
                    "H-M, 95%-й интервал, б.п./мес.", "H-M по росту"],
        "rows": rows,
        "note": ("Логарифмы за месяц при 3 б.п. на сторону. Прямой интервал B-M неизвестен. "
                 "Счет сумм относится только к повторам R134. FLAT включает STRICT и "
                 "30 условных месяцев по 31.12.2021"),
    }


def study():
    cases = {c["id"]: evidence(c) for c in feed.cases()}
    feed.require(cases.keys() == feed.PERIODS.keys(), "окна")
    summary = {"primary_block": 6, "threshold_bp": format(feed.DELTA, "f")}
    for period, case in cases.items():
        summary[period] = {}
        for pair in ("B-M", "H-M"):
            row = case["pairs"][pair]
            main = row["blocks"]["6"]
            summary[period][pair] = {
                "mean_bp": row["mean_bp"],
                **{k: main[k] for k in ("low", "high", "guaranteed_count",
                                        "direct_status", "growth_rule")},
            }
    with localcontext() as ctx:
        ctx.prec = 60
        effect = {}
        for pair in ("B-M", "H-M"):
            change = D(summary["FLAT"][pair]["mean_bp"]) - D(summary["STRICT"][pair]["mean_bp"])
            effect[pair] = {
                "flat_minus_strict_bp": format(change, "f"),
                "growth_rules": {
                    p: {b: info["growth_rule"] for b, info in case["pairs"][pair]["blocks"].items()}
                    for p, case in cases.items()
                },
            }
        summary["window_effect"] = effect
    return {"cases": cases, "summary": summary, "panel": _panel(cases)}
