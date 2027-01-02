from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r209 import feed


BP_DEN = 10_000
UNKNOWN = "UNKNOWN"


def _validate_group(g, books):
    d, p, cap, qty, limits = (g[k] for k in ("d", "p", "cap", "qty", "limits"))
    feed.require(
        type(d) is int and d in (-1, 1)
        and type(p) is int and p > 0 and type(cap) is int and cap >= 0
        and qty.keys() == limits.keys() and any(b in qty for b in books)
        and all(type(q) is int and q > 0 for q in qty.values())
        and all(type(price) is int and price > 0 for price in limits.values()),
        "цены или количества группы",
    )
    feed.require(cap == min(d * (limit - p) for limit in limits.values()), "общий предел группы")


def _detail(g, ticks, books, reduction):
    qty = {b: g["qty"].get(b, 0) for b in books}
    unit = feed.unit(g)
    return {
        "date": g["date"], "security": g["security"], "phase": g["phase"],
        "side": "BUY" if g["d"] > 0 else "SELL",
        "price_cents": g["p"], "price_after_cents": g["p"] + g["d"] * ticks,
        "ticks": ticks, "cap": g["cap"], "effective_bp": str(Fraction(ticks * BP_DEN, g["p"])),
        "qty": qty, "turnover": {b: q * g["p"] * feed.CENT for b, q in qty.items()},
        "extra": {b: q * ticks * unit for b, q in qty.items()},
        "margin_reduction": reduction,
        "binding_limits": [
            b for b, limit in sorted(g["limits"].items())
            if ticks == g["cap"] == g["d"] * (limit - g["p"])
        ],
    }


def stress(c, bp):
    """Точные крайние разности при общих сдвигах цен без кассового условия"""
    feed.require(type(bp) in (int, Fraction) and bp >= 0, "ставка")
    books = (c["left"], c["right"])
    delta, direction = c["delta"], c["direction"]
    result = {
        "id": c["id"], "pair": c["pair"], "window": c["window"],
        "left": books[0], "right": books[1], "bp": bp if type(bp) is int else str(bp),
        "delta": delta, "direction": direction,
    }
    missing = [key for key, g in sorted(c["groups"].items()) if g.get("p") is None or g.get("cap") is None]
    if delta is None or missing:
        return {
            **result, "low": None, "high": None, "margin": None, "status": UNKNOWN,
            "steps": None, "extra": None, "turnover": None, "extra_turnover_bp": None,
            "largest": None, "largest_detail": None, "unknown_groups": missing,
        }
    feed.require(
        type(delta) is int and type(direction) is int and direction == (delta > 0) - (delta < 0),
        "знак исходной разности",
    )

    low = high = delta
    steps, extra, turnover = {}, dict.fromkeys(books, 0), dict.fromkeys(books, 0)
    largest, worst_group = None, 0
    for key, g in sorted(c["groups"].items()):
        _validate_group(g, books)
        ticks = feed.ticks(g, bp)
        for book in books:
            turnover[book] += g["qty"].get(book, 0) * g["p"] * feed.CENT
        shift = feed.coefficient(c, g) * ticks
        low -= max(0, shift)
        high -= min(0, shift)
        reduction = direction * shift
        if reduction > 0:
            steps[key] = ticks
            for book in books:
                extra[book] += g["qty"].get(book, 0) * ticks * feed.unit(g)
            if reduction > worst_group:
                largest, worst_group = key, reduction

    margin = min(direction * low, direction * high)
    witness = delta - extra[books[0]] + extra[books[1]]
    feed.require(direction * witness == margin, "сверка направленного запаса")
    return {
        **result, "low": low, "high": high, "margin": margin,
        "status": "PASS" if margin > 0 else "FAIL", "steps": steps, "extra": extra, "turnover": turnover,
        "extra_turnover_bp": {
            b: str(Fraction(extra[b] * BP_DEN, turnover[b])) if turnover[b] else None for b in books
        },
        "largest": largest,
        "largest_detail": _detail(c["groups"][largest], steps[largest], books, worst_group)
        if largest is not None else None,
    }


def _number(value, divisor=1, places=6):
    exact = Fraction(value) / divisor
    decimal = Decimal(exact.numerator) / Decimal(exact.denominator)
    text = f"{decimal:,.{places}f}".rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",")


def _money(amount):
    return _number(amount, feed.USD) + " USD" if amount is not None else UNKNOWN


def render(result):
    """Денежный отчет владельцу на заданной ставке"""
    r = result
    heading = (
        f"{r['pair']}, окно {r['window']} - стресс {_number(r['bp'])} б.п. "
        f"({_number(r['bp'], 100)}%) от цены сделки"
    )
    lines = [
        heading,
        f"Исходная разность {_money(r['delta'])}, после стресса от {_money(r['low'])} до {_money(r['high'])}",
        f"Минимальный запас в сторону исходного знака {_money(r['margin'])}, {r['status']}",
    ]
    if r["status"] == UNKNOWN:
        return "\n".join(lines)
    if r["direction"] == 0:
        lines.append("Исходная разность равна нулю")
    for book in (r["left"], r["right"]):
        rate = r["extra_turnover_bp"][book]
        shown_rate = _number(rate, places=4) + " б.п." if rate is not None else UNKNOWN
        lines.append(
            f"{book} - оборот по ценам сделок {_money(r['turnover'][book])}, "
            f"дополнительный расход в худшем наборе {_money(r['extra'][book])} ({shown_rate} от оборота)"
        )
    g = r["largest_detail"]
    if g is not None:
        side = "покупка" if g["side"] == "BUY" else "продажа"
        details = ", ".join(f"{book} {q} шт., {_money(g['extra'][book])}" for book, q in g["qty"].items())
        lines.extend((
            f"Главная группа {g['date']}, {g['security']}, {side}, {g['phase']}",
            f"Цена {_number(g['price_cents'], 100)} → {_number(g['price_after_cents'], 100)} USD, "
            f"{g['ticks']} целых центов ({_number(g['effective_bp'], 100)}% от исходной цены)",
            f"Количества и расходы - {details}. Направленный запас уменьшился на {_money(g['margin_reduction'])}",
        ))
        if g["binding_limits"]:
            lines.append("Общий сдвиг ограничен старым лимитом " + ", ".join(g["binding_limits"]))
    lines.append("Кассовый допуск проверяется отдельно")
    return "\n".join(lines)


def study():
    cases, primary = {}, {}
    for c in feed.cases():
        levels = {str(b): stress(c, b) for b in feed.LEVELS}
        ten = levels["10"]
        cases[c["id"]] = {**ten, "levels": levels}
        primary[c["id"]] = {k: ten[k] for k in ("delta", "low", "high", "margin", "status")}
        primary[c["id"]]["first_grid_fail_bp"] = next(
            (b for b in feed.LEVELS if levels[str(b)]["status"] == "FAIL"), None
        )
    return {"cases": cases, "summary": {"at_10_bp": primary}}
