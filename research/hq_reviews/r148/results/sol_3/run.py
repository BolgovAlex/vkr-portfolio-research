"""Проверка порогов по готовым планам без следующего закрытия"""

from collections import Counter, defaultdict
from fractions import Fraction as Q
from itertools import combinations
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FEE, ZERO, threshold


BOOKS = ("H", "B", "M")
LEVELS = (0, 50, 100)
FIELDS = ("book", "day", "ready", "status", "c", "x", "e", "a", "clip", "ray", "plans")
EPS = Q(1, 10**10)
STOP_REASONS = {"BALANCE", "COVERAGE", "DUPLICATE_SIGNAL", "FUNDING_CHECK", "SCOPE"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique_full(row, plan):
    """Проверить строгий сертификат единственности при максимальном номинале"""
    targets = row["a"]
    q = plan["q"]
    stock = plan["stock"]
    high = max(q, default=ZERO)
    if not (len(q) == len(targets) and stock == sum(q, ZERO) and high == plan["high"]
            and all(0 <= v <= a for v, a in zip(q, targets, strict=True))
            and min(plan["margins"]) >= 0):
        return False

    # Крайние суммы однозначно задают все координаты
    if stock == 0 or stock == sum(targets, ZERO):
        return True
    n = sum(a > 0 for a in targets)
    loss = Q(3, 4) * (1 - FEE)
    return (
        n > 0
        and 2 * FEE * (n - 1) < loss
        and q == tuple(min(a, high) for a in targets)
        and min(plan["margins"][:2]) == 0
    )


def distinct_support(series):
    return sum(abs(value) > EPS for value in series) >= 5


def independent_from_open_basis(anchors, candidates):
    """Проверка на четырех из восьми перемежающихся групп дат"""
    import numpy as np

    if len(candidates[0]) < 8:
        return False

    def normalized(columns):
        values = np.asarray(columns, dtype=float).T
        norms = np.linalg.norm(values, axis=0)
        return values[:, norms > 0] / norms[norms > 0]

    base = normalized(anchors)
    new = normalized(candidates)
    if new.shape[1] != len(candidates):
        return False
    together = np.column_stack((base, new))

    def rank(data):
        return np.count_nonzero(np.linalg.svd(data, compute_uv=False) > 1e-9)

    groups = [np.arange(i, len(base), 8) for i in range(8)]
    for selection in combinations(groups, 4):
        idx = np.concatenate(selection)
        if rank(together[idx]) != rank(base[idx]) + len(candidates):
            return False
    return True


def disclosure(net, before, anchors, admitted):
    """Показать средние только при опоре прямых и восстанавливаемых величин"""
    change = [a - b for a, b in zip(net, before, strict=True)]
    payout_fee = [a * FEE / (1 - FEE) for a in net]
    total_fee = [a + b for a, b in zip(change, payout_fee, strict=True)]
    published = {}
    accepted = []
    for key, series, prerequisites in (
        ("net_need_pct", net, (payout_fee,)),
        ("buy_fee_addition_pp", change, (before, total_fee)),
    ):
        status = "UNKNOWN" if not admitted else "SUPPRESSED"
        value = None
        if admitted and not any(series):
            status, value = "STRUCTURAL_ZERO", 0.0
        elif (admitted and distinct_support(series)
              and all(not any(v) or distinct_support(v) for v in prerequisites)
              and independent_from_open_basis(anchors, [*accepted, series])):
            status, value = "OK", round(float(100 * sum(series, ZERO) / admitted), 8)
            accepted.append(series)
        published[key] = dict(value=value, status=status, denominator=admitted)
    return published


def record(slot, plan, exact, certified, same_zero, same_half, before):
    slot["admitted"] += 1
    slot["global_certified" if certified else "fixed_only"] += 1
    share = exact["share"]
    slot["zero" if share == 0 else "to_half" if share <= Q(1, 2) else "over_half"] += 1
    slot["full_at_zero"] += same_zero
    slot["full_at_half"] += same_half
    slot["new_full_at_half"] += same_half and not same_zero

    if exact["needed"] > 0:
        slot["needs_sales_proceeds"] += 1
        slot["fee_creates_need"] += before == 0
    elif plan["buys"] > 0:
        field = "buy_cash_no_sales" if plan["sells"] == 0 else "buy_cash_with_sales"
        slot[field] += 1
    else:
        slot["sell_only" if plan["sells"] > 0 else "idle"] += 1


def summarize(rows, feed, expected_days):
    signals = []
    for raw in rows:
        require("r" not in raw, "SCOPE")
        signals.append({key: raw[key] for key in FIELDS})
    scope = feed.scope(signals)
    counts, dates = defaultdict(Counter), defaultdict(set)
    anchors = defaultdict(dict)
    net, before = defaultdict(Q), defaultdict(Q)
    for row in signals:
        book, day = row["book"], row["day"]
        require(book in BOOKS and book not in dates[day], "DUPLICATE_SIGNAL")
        dates[day].add(book)
        slots = [counts[book, "all"]]
        if row["ready"]:
            slots.append(counts[book, "active"])
        plans = row["plans"]
        allowed = plans[100] is not None
        require(allowed == (row["status"] != "STOP") and all((plans[p] is not None) == allowed for p in LEVELS),
                "SCOPE")
        exact = threshold(row)
        if not allowed:
            require(exact == dict(status="STOP", needed=None, share=None), "FUNDING_CHECK")
            for slot in slots:
                slot["stop"] += 1
            continue

        best = plans[100]["best"]
        opening = 1 - sum(row["c"], row["e"])
        payout = (1 - FEE) * best["sells"]
        base_need = max(ZERO, best["buys"] - opening)
        require(exact["status"] == "OK" and opening >= 0 and payout >= 0, "FUNDING_CHECK")
        require(best["free"] == best["cash"] and min(best["free"], *best["margins"]) >= 0,
                "BALANCE")
        require(best["stock"] == row["clip"]["stock"] and exact["needed"] == max(ZERO, payout - best["free"]),
                "BALANCE")

        certified = unique_full(row, best)
        control = {}
        for pct in (0, 50):
            fixed_fits = exact["share"] <= Q(pct, 100)
            candidate = plans[pct]["best"]
            same = candidate["stock"] == best["stock"]
            require((not fixed_fits or same) and (not same or fixed_fits or not certified),
                    "FUNDING_CHECK")
            if same and certified:
                require(candidate["q"] == best["q"], "FUNDING_CHECK")
            control[pct] = same

        for slot in slots:
            record(slot, best, exact, certified, control[0], control[50], base_need)
        net[day] += exact["needed"]
        before[day] += base_need

        anchors[book, "raw"][day] = sum(row["x"], ZERO)
        anchors[book, "ordinary"][day] = sum(row["a"], ZERO)
        anchors[book, "old_positions"][day] = 1 - opening
        for arm in ("clip", "ray"):
            for key in ("stock", "high", "buys", "cost"):
                anchors[book, arm, key][day] = plans[100][arm][key]
        for pct in (0, 50):
            full_gap = plans[100]["clip"]["stock"] - plans[100]["ray"]["stock"]
            old_gap = plans[pct]["clip"]["stock"] - plans[pct]["ray"]["stock"]
            series = anchors["R147", pct]
            series[day] = series.get(day, ZERO) + (old_gap - full_gap)

    require(set(dates) == set(expected_days) and all(books == set(BOOKS) for books in dates.values()), "COVERAGE")
    table = []
    count_fields = ("admitted", "stop", "global_certified", "fixed_only", "zero", "to_half", "over_half",
                    "full_at_zero", "full_at_half", "new_full_at_half", "idle", "sell_only",
                    "buy_cash_no_sales", "buy_cash_with_sales", "needs_sales_proceeds", "fee_creates_need")
    for book in BOOKS:
        for period in ("all", "active"):
            slot = counts[book, period]
            require(slot["admitted"] == sum(slot[k] for k in ("zero", "to_half", "over_half")), "SCOPE")
            require(slot["admitted"] == sum(slot[k] for k in
                    ("idle", "sell_only", "buy_cash_no_sales", "buy_cash_with_sales", "needs_sales_proceeds")), "SCOPE")
            if period == "all":
                require(slot["admitted"] + slot["stop"] == len(dates)
                        and all(scope[book][str(p)] == slot["admitted"] for p in LEVELS), "SCOPE")
            table.append(dict(book=book, scope=period, **{k: slot[k] for k in count_fields}))

    seq = tuple(expected_days)
    prior = [[Q(1) for _ in seq], *([v.get(d, ZERO) for d in seq] for v in anchors.values())]
    n = sum(counts[book, "all"]["admitted"] for book in BOOKS)
    certified = sum(counts[book, "all"]["global_certified"] for book in BOOKS)
    metrics = disclosure([net[d] for d in seq], [before[d] for d in seq], prior, n)
    return dict(status="OK", global_threshold="OK" if n and n == certified else "UNKNOWN",
                actual_settlement="UNKNOWN", annual_var="UNKNOWN", dates=len(dates),
                scope=scope, thresholds=table, metrics=metrics)


def show(metric, suffix):
    if metric["value"] is None:
        return "скрыто по порогу публикации" if metric["status"] == "SUPPRESSED" else "UNKNOWN"
    return f"{metric['value']:.6f}".replace(".", ",") + suffix


def section(result):
    rows = result["thresholds"]
    main = [r for r in rows if r["scope"] == "all"]
    active = [r for r in rows if r["scope"] == "active"]
    total = sum(r["admitted"] for r in main)
    certified = sum(r["global_certified"] for r in main)
    rows_text = [
        "# Какая доля выручки возвращает весь номинал акций",
        "",
        f"На {result['dates']} датах США с декабря 1996 по июнь 2019 оценен порог для готового "
        f"максимума при полном расчете. Единственность состава доказана на {certified} из "
        f"{total} допустимых пар «счет, дата». Комиссия составляет 10 б.п. на сторону",
        "",
        "| Счет | База | Порог 0% | Порог выше 0% до 50% включительно | Порог выше 50% | "
        "Полный номинал при 50% | STOP |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in main:
        n = row["admitted"]
        bands = [f"{row[k]} ({100 * row[k] / n:.1f}%)".replace(".", ",") if n else "UNKNOWN"
                 for k in ("zero", "to_half", "over_half")]
        rows_text.append("| " + " | ".join(map(str, (row["book"], n, *bands, row["full_at_half"], row["stop"]))) + " |")

    active_n = sum(r["admitted"] for r in active)
    zero = sum(r["full_at_zero"] for r in main)
    half = sum(r["full_at_half"] for r in main)
    full_half_active = sum(r["full_at_half"] for r in active)
    new = sum(r["new_full_at_half"] for r in main)
    without_sales = sum(r["buy_cash_no_sales"] for r in main)
    no_sales = sum(r["idle"] for r in main) + without_sales
    by_cash = sum(r["buy_cash_no_sales"] + r["buy_cash_with_sales"] for r in main)
    on_sales = sum(r["needs_sales_proceeds"] for r in main)
    net = result["metrics"]["net_need_pct"]
    buy_add = result["metrics"]["buy_fee_addition_pp"]
    both_fees = ""
    if net["value"] is not None and buy_add["value"] is not None:
        # Используем только уже раскрытые числа той же точности
        nominal_add = buy_add["value"] + net["value"] * float(FEE / (1 - FEE))
        shown = f"{nominal_add:.6f}".replace(".", ",")
        both_fees = (f" С учетом обеих комиссий номинал нужных продаж в среднем на {shown} п.п. "
                     "входящего капитала больше потребности при нулевой комиссии")
    rows_text += [
        "",
        f"Без выручки полный номинал сохранялся на {zero} парах. Доступность половины выручки "
        f"вернула его еще на {new} парах. Всего половины хватило на {half} из {total} пар, "
        f"в том числе на {full_half_active} из {active_n} активных. Продаж в полном плане "
        f"нет на {no_sales} парах, из них покупки есть на {without_sales}. "
        f"Всего на {by_cash} парах покупки покрывались прежней кассой. "
        f"На {on_sales} парах требовалась часть чистых продаж",
        "",
        "Пусть c₀ = 1 − Σc − e означает деньги до покупок, P и L означают их номинал и номинал продаж. "
        "Нужно N = max(0, (1 + f)P − c₀) чистой выручки, а ее минимальная доля равна "
        "N/[(1 − f)L] при положительной потребности. При N = 0 порог равен нулю, в том числе при L = 0. "
        "Номинал продаж, дающий N чистыми, равен N/(1 − f). Потребность без комиссии на покупку "
        "равна max(0, P − c₀). При том же номинале акций дополнительная единица покупки увеличивает "
        "продажи на единицу, но уменьшает кассовый запас на 1 + f − ρ(1 − f) при доступной доле ρ",
        "",
        f"Средняя необходимая чистая выручка - {show(net, '% входящего капитала')}. "
        f"Средняя добавка комиссии на покупку к потребности без комиссии - "
        f"{show(buy_add, ' п.п. входящего капитала')}. "
        "В среднее включены все допустимые пары, включая нулевые потребности. Чтобы перейти от чистой "
        "выручки к номиналу продаваемых акций, чистую сумму делят на 0,999" + (f".{both_fees}" if both_fees else ""),
        "",
        "Для краевых сумм 0 и Σa состав единственен. Для промежуточного максимума вектор с потолком "
        "qᵢ = min(aᵢ,h) с той же крупнейшей позицией тоже единственен, поскольку все его верхние "
        "границы заполнены. Если поднять крупнейшую позицию на Δ, перераспределенный номинал "
        "не превосходит (n − 1)Δ, где n - число положительных целей. "
        "Экономия на расходах тогда не превышает 2f(n − 1)Δ, "
        "а запас по связывающему годовому сроку уменьшается как минимум на 0,75(1 − f)Δ "
        "до учета экономии. Строгое превышение потери над экономией исключает второй состав "
        "на максимальном номинале. При отсутствии строгого сертификата формула дает порог "
        "для выбранного пакета и верхнюю границу глобального порога",
        "",
        "Вымышленный пример. Перед покупкой доступно 20% капитала, покупаем четыре позиции "
        "по 5%, продаем старые бумаги на 80%. Без комиссии прежней кассы хватает. "
        "Комиссия на покупку создает потребность 0,02% капитала чистыми. "
        "Это 1/3996 чистых продаж, или около 0,02503% их суммы. Чтобы получить эту сумму, "
        "нужна продажа на 0,02002% капитала по отметке",
        "",
        "Вывод относится к мгновенно доступной доле чистых продаж в модели с гарантированным "
        "поступлением остатка к следующей оценке. Фактическое время зачисления и годовой VaR "
        "остаются UNKNOWN",
    ]
    return "\n".join(rows_text) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    with (out / "thresholds.csv").open("w", newline="", encoding="utf-8") as file:
        rows = result["thresholds"]
        table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
        table.writeheader()
        table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r148 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS[:-1]
            require(len(days) == 270 and feed.BOOKS == BOOKS and feed.rates(0) == (FEE, FEE), "COVERAGE")
            result = summarize(feed.walk(data), feed, days)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=None, global_threshold="UNKNOWN",
                        actual_settlement="UNKNOWN", annual_var="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
