"""Предельная цена на сигнале и отдельный разбор опубликованных агрегатов"""

import argparse, json, sys
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r201 import feed
from r201.feed import require
from r201.results.astra.api import joint
from r201.results.sol_1.api import interval
from r201.results.sol_2.api import threshold
from r201.results.sol_3.api import money
from r201.results.sol_4.api import tail


def quote(s, size):
    feed.validate_signal(s)
    require(size in feed.SIZES, "размер")
    d = s["d"]

    def rate(price):
        mid = Q(s["mid2"], 2)
        return (d * (price - mid) * feed.DEN + feed.FEE * price) / mid

    cost = rate(s["safe"])
    other = rate(s["safe"] + d)
    require(cost <= 10 < other, "бюджет")
    # Центы на одну акцию с комиссией, переведенные в миллионные доли USD
    return dict(
        signal_id=s["signal_id"],
        side=s["side"],
        shares=size,
        safe_cents=s["safe"],
        mid2=s["mid2"],
        rate_bp=str(cost),
        next_tick_bp=str(other),
        reserve_micros=(size * s["safe"] * (feed.DEN + feed.FEE) if d == 1 else 0),
    )


def last_tick(rows):
    """Наименьший возможный последний шаг общей лестницы из четырех префиксов"""
    previous = total = lower = 0
    for c in rows:
        n = c["n"] - previous
        s = c["ticks"] - total
        if n > 0:
            require(s // n >= max(1, lower), "несовместимые блоки")
            lower = (s + n - 1) // n
        else:
            require(n == s == 0, "разные префиксы")
        previous, total = c["n"], c["ticks"]
    require(lower <= rows[-1]["width"] - int(rows[-1]["tail"]), "видимая цена")
    return lower


def gross_bounds(rows, c, lo, hi):
    """Известные полные префиксы и один блок, пересекающий предельную цену"""
    parts = []
    last_n = last_ticks = 0
    for row in rows:
        if row["n"] > last_n:
            parts.append((row["n"] - last_n, row["ticks"] - last_ticks))
            last_n, last_ticks = row["n"], row["ticks"]

    def pick(count, maximize):
        # Для продажи больший номинал отвечает меньшему ухудшению цены
        greatest_ticks = maximize == (c["d"] == 1)
        remaining = count - c["q0"]
        gross = c["g0"]
        lower = 1
        for i, (n, total) in enumerate(parts):
            if remaining == 0:
                break
            high = c["width"] - int(rows[-1]["tail"])
            if i + 1 < len(parts):
                next_n, next_sum = parts[i + 1]
                high = next_sum // next_n
            q = min(n, remaining)
            least = max(q * lower, total - (n - q) * high)
            most = min(
                q * min(high, c["cap"]), total - (n - q) * max(lower, c["cap"] + 1)
            )
            require(least <= most, "блок сумм")
            gross += q * c["p0"] + c["d"] * (most if greatest_ticks else least)
            remaining -= q
            lower = (total + n - 1) // n
        require(not remaining, "лишние акции")
        return gross

    return pick(lo, False), pick(hi, True)


def combine(rows, c, j, edge):
    single = interval(c)
    inverse = threshold(c)
    funds = money(c)
    depth = tail(c)
    require(
        all(
            (x["visible_lo"], x["visible_hi"]) == (j["single_lo"], j["single_hi"])
            for x in (single, inverse, funds, depth)
        ),
        "границы суммы",
    )
    lo = j["visible_lo"]
    visible = j["visible_hi"]
    require(
        c["q0"]
        <= single["visible_lo"]
        <= lo
        <= visible
        <= single["visible_hi"]
        <= c["q10"],
        "количество",
    )
    require(
        (inverse["certain_bp"] is not None and Q(inverse["certain_bp"]) <= 10)
        == (single["full"] == "PASS"),
        "обратная задача",
    )
    # Во входных данных при усечении есть положительное видимое приращение
    require(not c["tail"] or c["n"] > 0, "нет последней видимой цены", "UNKNOWN")
    possible = c["tail"] and edge < c["cap"]
    if possible:
        require(depth["tail_possible"] and visible == c["q10"], "скрытая часть")
    hi = c["q_hi"] if possible else visible
    require(hi <= min(depth["refined_hi"], j["outer_hi"]), "верхняя граница")
    ten = depth["ten_prices"]
    dry = feed.status(c, lo, hi)
    # Отдельная необходимая граница при десяти различных видимых ценах
    if ten is None:
        sensitive = dry
    else:
        require(ten["status"] == "PASS", "неизвестны уровни", "UNKNOWN")
        left = max(ten["visible_lo"], lo)
        right = min(ten["refined_hi"], hi)
        sensitive = feed.status(c, left, right)
    d = c["d"]
    mult = feed.DEN + d * feed.FEE
    gross_lo, gross_hi = gross_bounds(rows, c, lo, visible)
    require(
        funds["gross_lo"] <= gross_lo <= gross_hi <= funds["gross_hi"],
        "денежная граница",
    )
    cash_lo = gross_lo * mult
    cash_hi = gross_hi * mult
    if possible:
        extra = c["q_hi"] - c["q10"]
        price = c["safe"] if d > 0 else c["p0"] - edge - 1
        cash_hi = max(cash_hi, (c["g10"] + extra * price) * mult)
    if d > 0:
        require(cash_hi <= quote(c, c["shares"])["reserve_micros"], "резерв")
    return dict(
        id=c["id"],
        signal_id=c["signal_id"],
        side=c["side"],
        shares=c["shares"],
        delay_ms=c["delay_ms"],
        q0=c["q0"],
        q10=c["q10"],
        p0=c["p0"],
        p10=c["p10"],
        safe_cents=c["safe"],
        baseline=feed.status(c, c["q0"], c["q0"]),
        single_lo=single["visible_lo"],
        single_hi=single["visible_hi"],
        single=single["full"],
        joint=j["full"],
        lo=lo,
        visible_hi=visible,
        hi=hi,
        full=dry,
        ten_outer=sensitive,
        truncated=c["tail"],
        tail_single=depth["tail_possible"],
        edge=edge if c["tail"] else None,
        tail_possible=possible,
        single_required_bp=inverse["certain_bp"],
        visible_gross_min_cents=gross_lo,
        single_gross_min_cents=funds["gross_lo"],
        visible_gross_max_cents=gross_hi,
        single_gross_max_cents=funds["gross_hi"],
        amount_lo_micros=cash_lo,
        amount_hi_micros=cash_hi,
    )


def results(signal=None):
    for _, rows in feed.groups():
        if signal is not None and rows[0]["signal_id"] != signal:
            continue
        common = joint(rows)
        edge = last_tick(rows)
        for c in rows:
            yield combine(rows, c, common[c["id"]], edge)


def inspect(signal, size, post=False):
    selected = [s for s in feed.signals() if s["signal_id"] == signal]
    require(len(selected) == 1, "неизвестный сигнал")
    plan = quote(selected[0], size)
    if not post:
        return plan
    rows = [r for r in results(signal) if r["shares"] == size]
    require(
        tuple(r["delay_ms"] for r in rows) == feed.DELAYS,
        "не хватает задержек",
        "UNKNOWN",
    )
    return dict(plan, rows=rows, full=feed.all_delays([r["full"] for r in rows]))


def dec(value, scale=1):
    return f"{Q(value, scale):.6f}".rstrip("0").rstrip(".").replace(".", ",")


def describe(p):
    rows = [
        f"Nasdaq 21.06.2012 | {p['signal_id']} | {p['shares']} акций",
        f"Середина {dec(p['mid2'], 200)} USD    Лимит {dec(p['safe_cents'], 100)} USD",
        f"До {dec(Q(p['rate_bp']))} б.п. с комиссией    Следующий цент {dec(Q(p['next_tick_bp']))} б.п.",
    ]
    buy = p["side"] == "BUY"
    rows.append(
        "Резерв " + dec(p["reserve_micros"], 10**6) + " USD"
        if buy
        else "До зачисления прирост доступной кассы 0 USD"
    )
    if "rows" not in p:
        return "\n".join(
            rows + ["Цена известна на сигнале. Объем до прихода не установлен"]
        )
    rows.extend(
        [
            "После прихода | условная модель",
            "мс    Видимые акции    С учетом глубины    "
            + ("Списание" if buy else "К расчету")
            + ", USD",
        ]
    )
    for r in p["rows"]:

        def bounds(k):
            return f"{r['lo']}..{r[k]}"

        rows.append(
            f"{r['delay_ms']:<6}{bounds('visible_hi'):<17}{bounds('hi'):<20}{dec(r['amount_lo_micros'], 10**6)}..{dec(r['amount_hi_micros'], 10**6)}"
        )
    rows.extend(
        [
            "Весь запрос на всех задержках - " + p["full"],
            "Границы денег условны на сетке в один цент. Факт сделки неизвестен",
        ]
    )
    return "\n".join(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("signal", help="например AMZN-36000-BUY")
    parser.add_argument("shares", type=int, choices=feed.SIZES)
    parser.add_argument(
        "--outcome", action="store_true", help="добавить последующий расчет"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        p = inspect(args.signal, args.shares, args.outcome)
        print(json.dumps(p, ensure_ascii=False, indent=2) if args.json else describe(p))
    except (ValueError, TypeError, KeyError, OSError, ArithmeticError) as e:
        sys.exit(
            "UNKNOWN - недостаточно данных"
            if str(e).startswith("UNKNOWN")
            else "STOP - проверьте сигнал и входы"
        )


if __name__ == "__main__":
    main()
