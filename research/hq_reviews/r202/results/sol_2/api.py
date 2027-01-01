from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from r202 import feed


NS_PER_MS = 1_000_000
CENTS_PER_USD = 100


def statement(c, q, gross, next_mid2):
    """Ведомость одной допустимой пары количества и суммы по лимиту safe"""
    low, high = feed.sections(c, q)
    feed.require(
        type(gross) is int and low <= gross <= high
        and ((q == 0 and gross == 0) or (q > 0 and gross > 0)),
        "сумма для данного количества",
    )
    side, d = c["side"], c["d"]
    feed.require(type(d) is int and {"BUY": 1, "SELL": -1}.get(side) == d, "сторона")
    safe, mid2, requested = c["safe"], c["mid2"], c["shares"]
    feed.require(safe > 0 and mid2 > 0 and requested > 0, "цена или размер")
    feed.require(d * (gross - q * safe) <= 0, "лимит")
    signal, arrival = c["signal_ns"], c["arrival_ns"]
    mark = signal + feed.HALF_HOUR_NS
    feed.require(
        0 <= signal <= arrival < mark and arrival - signal == c["delay_ms"] * NS_PER_MS,
        "время",
    )
    has_mark = next_mid2 is not None
    if has_mark:
        feed.require(type(next_mid2) is int and next_mid2 > 0, "отметка")

    fee = Fraction(feed.FEE * gross, feed.DEN)
    price = d * (Fraction(gross) - Fraction(q * mid2, 2))
    execution = price + fee
    execution_bp = feed.bp(c, execution)
    reserve = Fraction(safe * requested * (feed.DEN + feed.FEE), feed.DEN) if d == 1 else Fraction(0)
    debit = gross + fee if d == 1 else Fraction(0)
    receivable = gross - fee if d == -1 else Fraction(0)
    total = feed.cost(c, q, gross, next_mid2) if has_mark else None
    total_bp = feed.bp(c, total) if has_mark else None
    return {
        "panel": "PAIRED" if has_mark else "NO_MARK",
        "symbol": c["symbol"], "side": side, "safe_cents": safe,
        "signal_ns": signal, "arrival_ns": arrival, "mark_ns": mark if has_mark else None,
        "filled": q, "unfilled": requested - q, "uses_tail": q > c["visible_hi"],
        "gross_cents": gross, "fee_cents": str(fee), "price_cents": str(price),
        "execution_cents": str(execution), "execution_bp": str(execution_bp),
        "execution_status": feed.status(execution_bp, execution_bp),
        "opportunity_cents": str(total - execution) if has_mark else None,
        "total_cents": str(total) if has_mark else None,
        "total_bp": str(total_bp) if has_mark else None,
        "total_status": feed.status(total_bp, total_bp) if has_mark else None,
        "cash": {
            "initial_reserve_cents": str(reserve),
            "purchase_debit_cents": str(debit),
            "released_reserve_cents": str(reserve - debit),
            "sale_receivable_cents": str(receivable),
            "spendable_delta_cents": str(-debit),
        },
    }


def _number(value, places, divisor=1):
    exact = Fraction(value) / divisor
    value = Decimal(exact.numerator) / Decimal(exact.denominator)
    formatted = f"{value:,.{places}f}".rstrip("0").rstrip(".")
    return formatted.replace(",", " ").replace(".", ",")


def _money(cents):
    return _number(cents, 6, CENTS_PER_USD) + " USD"


def _clock(ns):
    seconds, ms = divmod(ns // NS_PER_MS, 1000)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    stamp = f"{hours:02}:{minutes:02}:{seconds:02}"
    return f"{stamp}.{ms:03}" if ms else stamp


def render(report):
    """Текст ведомости с отметками по Нью-Йорку"""
    r, cash = report, report["cash"]
    side = "Покупка" if r["side"] == "BUY" else "Продажа"
    placed = r["filled"] + r["unfilled"]
    lines = [
        f"{side} {r['symbol']}, заявка на {placed} акций",
        f"{_clock(r['signal_ns'])} (Нью-Йорк) - лимит {_money(r['safe_cents'])} за акцию, "
        f"резерв {_money(cash['initial_reserve_cents'])}",
        f"{_clock(r['arrival_ns'])} - условно исполнено {r['filled']}, отменено {r['unfilled']}",
        f"Оборот {_money(r['gross_cents'])}, комиссия {_money(r['fee_cents'])}, "
        f"ценовой вклад {_money(r['price_cents'])}",
        f"Расход исполнения {_money(r['execution_cents'])} "
        f"({_number(r['execution_bp'], 3)} б.п. от всей заявки)",
        f"Списание {_money(cash['purchase_debit_cents'])}, "
        f"освобожденный резерв {_money(cash['released_reserve_cents'])}, "
        f"выручка к расчету {_money(cash['sale_receivable_cents'])}, "
        f"изменение свободной кассы {_money(cash['spendable_delta_cents'])}",
    ]
    if r["uses_tail"]:
        lines.append("Часть условного исполнения зависит от неизвестного хвоста стакана")
    if r["mark_ns"] is None:
        lines.append("Через полчаса - NO_MARK, оценка остатка и полный результат недоступны")
    else:
        lines.append(
            f"{_clock(r['mark_ns'])} - оценка остатка {_money(r['opportunity_cents'])}, "
            f"полная потеря {_money(r['total_cents'])} "
            f"({_number(r['total_bp'], 3)} б.п., порог 10 б.п. {r['total_status']})"
        )
    return "\n".join(lines)


def _comparison(report):
    execution, total = (Fraction(report[key]) for key in ("execution_bp", "total_bp"))
    sign_diff = (execution > 0) != (total > 0) or (execution < 0) != (total < 0)
    budget_diff = report["execution_status"] != report["total_status"]
    return {
        "sign_diff": sign_diff,
        "opposite_signs": execution * total < 0,
        "budget_diff": budget_diff,
        "sign_or_budget_diff": sign_diff or budget_diff,
        "total_over_10": report["total_status"] == feed.FAIL,
    }


def _counts(rows):
    paired = [r for r in rows if r["panel"] == "PAIRED"]
    counts = {
        "n": len(rows), "paired": len(paired), "no_mark": len(rows) - len(paired),
        "low_fill": defaultdict(int), "high_fill": defaultdict(int), "either_fill": defaultdict(int),
        "fixed_quantity_over_10": 0,
    }
    for r in paired:
        low, high = r["low_fill"], r["high_fill"]
        by_low, by_high = _comparison(low), _comparison(high)
        for key in by_low:
            counts["low_fill"][key] += by_low[key]
            counts["high_fill"][key] += by_high[key]
            counts["either_fill"][key] += by_low[key] or by_high[key]
        counts["fixed_quantity_over_10"] += (
            low["filled"] == high["filled"] and by_low["total_over_10"] and by_high["total_over_10"]
        )
    return counts


def study():
    executions = tuple(feed.cases())
    marks = feed.marks()
    feed.require({c["signal_id"] for c in executions} == marks.keys(), "связь с отметками")
    cases, by_size, by_delay = {}, defaultdict(list), defaultdict(list)
    for c in executions:
        next_mid2 = marks[c["signal_id"]]
        lo, hi = c["lo"], c["hi"]
        low_gross, _ = feed.sections(c, lo)
        _, high_gross = feed.sections(c, hi)
        low = statement(c, lo, low_gross, next_mid2)
        high = statement(c, hi, high_gross, next_mid2)
        result = {"panel": low["panel"], "low_fill": low, "high_fill": high}
        cases[c["id"]] = result
        by_size[c["shares"]].append(result)
        by_delay[c["delay_ms"]].append(result)
    return {
        "cases": cases,
        "summary": {
            "all": _counts(list(cases.values())),
            "by_size": {str(k): _counts(v) for k, v in sorted(by_size.items())},
            "by_delay_ms": {str(k): _counts(v) for k, v in sorted(by_delay.items())},
        },
    }
