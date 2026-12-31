"""Одна проверка кассы в памяти. В файлы выходят только счетчики и статусы"""

from collections import Counter, defaultdict
import csv
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FEE, ONE, ZERO, funding


BOOKS = ("H", "B", "M")
LEVELS = (0, 50, 100)
FIELDS = ("book", "day", "ready", "c", "e", "a", "plans")
STOP_REASONS = {"BALANCE", "COVERAGE", "DUPLICATE_SIGNAL", "FULL_FUNDING",
                "FUNDING_CHECK", "SCOPE", "TRIM", "VOLUME"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def check_balance(row, plan, share):
    orders = tuple(q - c for q, c in zip(plan["q"], row["c"], strict=True))
    buys = sum((d for d in orders if d > 0), ZERO)
    sells = row["e"] - sum((d for d in orders if d < 0), ZERO)
    fees = FEE * (buys + sells)
    stock = sum(plan["q"], ZERO)
    cash = 1 - fees - stock
    free = cash - (1 - share) * (1 - FEE) * sells
    require(
        (buys, sells, fees, stock, cash, free) ==
        (plan["buys"], plan["sells"], plan["cost"], plan["stock"], plan["cash"], plan["free"])
        and min(free, *plan["margins"]) >= 0,
        "BALANCE",
    )


def inspect_pair(row, pct, full, opening, answer):
    share = Q(pct, 100)
    stage = row["plans"][pct]
    j, k = stage["best"], stage["simple"]
    for plan in (j, k):
        check_balance(row, plan, share)

    spend = (1 + FEE) * full["buys"]
    budget = opening + share * (1 - FEE) * full["sells"]
    scale = min(ONE, budget / spend) if spend else ONE
    target = tuple(min(c, q) + scale * max(ZERO, q - c) for c, q in zip(row["c"], full["q"], strict=True))
    require(
        k["q"] == target and k["factor"] == scale and k["sells"] == full["sells"]
        and k["buys"] == scale * full["buys"],
        "TRIM",
    )
    require((k["q"] == full["q"]) == (share >= answer["required_k"]), "FUNDING_CHECK")
    if answer["required_j"] is not None:
        require((j["stock"] == full["stock"]) == (share >= answer["required_j"]), "FUNDING_CHECK")
    if pct == 50:
        require(answer["same_half"] == (j["buys"] == k["buys"]), "FUNDING_CHECK")

    saved_buy = k["buys"] - j["buys"]
    saved_sale = k["sells"] - j["sells"]
    gap = j["stock"] - k["stock"]
    saved_fee = k["cost"] - j["cost"]
    require(gap >= 0, "VOLUME")
    require(
        gap == saved_sale - saved_buy
        and saved_fee == FEE * (saved_buy + saved_sale)
        and j["free"] - k["free"] == (1 + FEE) * saved_buy - share * (1 - FEE) * saved_sale,
        "BALANCE",
    )
    return saved_buy, saved_sale, gap, saved_fee


def band(share):
    return "zero" if share == 0 else "to_half" if share <= Q(1, 2) else "over_half"


def record_cash(slot, full, answer):
    slot["admitted"] += 1
    slot[f"k_{band(answer['required_k'])}"] += 1
    j = answer["required_j"]
    if j is None:
        slot["j_unknown"] += 1
    else:
        slot[f"j_{band(j)}"] += 1
        slot["thresholds_equal"] += j == answer["required_k"]
        slot["j_earlier"] += j < answer["required_k"]
    slot["no_buys"] += full["buys"] == 0
    slot["no_sales"] += full["sells"] == 0
    slot["cash_funds_buy"] += full["buys"] > 0 and answer["required_k"] == 0
    slot["buy_needs_receipts"] += answer["required_k"] > 0


def record_mechanism(slot, values):
    saved_buy, saved_sale, gap, saved_fee = values
    slot["admitted"] += 1
    for name, value in (("buy", saved_buy), ("sale", saved_sale), ("fee", saved_fee)):
        key = f"same_{name}" if value == 0 else f"j_less_{name}" if value > 0 else f"j_more_{name}"
        slot[key] += 1
    slot["saved_buy_and_sale"] += saved_buy > 0 and saved_sale > 0
    slot["saved_sale_only"] += saved_buy == 0 and saved_sale > 0
    slot["j_larger_stock"] += gap > 0


def summarize(rows, feed, expected_days):
    signals = []
    for row in rows:
        require("r" not in row, "SCOPE")
        signals.append({field: row[field] for field in FIELDS})
    scope = feed.scope(signals)
    days = defaultdict(set)
    cash_counts, mechanisms, transitions = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    for row in signals:
        book, day = row["book"], row["day"]
        require(book in BOOKS and book not in days[day], "DUPLICATE_SIGNAL")
        days[day].add(book)
        active = cash_counts[book, "active"] if row["ready"] else None
        all_dates = cash_counts[book, "all"]
        plans = row["plans"]
        available = plans[100] is not None
        require(all((plans[p] is not None) == available for p in LEVELS), "SCOPE")
        answer = funding(row)
        if not available:
            require(answer is None, "SCOPE")
            all_dates["stop"] += 1
            if active is not None:
                active["stop"] += 1
            for pct in LEVELS:
                mechanisms[book, pct]["stop"] += 1
            transitions[book]["stop"] += 1
            continue

        full = plans[100]["best"]
        opening = 1 - sum(row["c"], row["e"])
        require(answer is not None and opening >= 0, "FULL_FUNDING")
        require(answer["required_k"] * (1 - FEE) * full["sells"]
                == max(ZERO, (1 - FEE) * full["sells"] - full["free"]), "FUNDING_CHECK")
        record_cash(all_dates, full, answer)
        if active is not None:
            record_cash(active, full, answer)

        gaps = {}
        for pct in LEVELS:
            result = inspect_pair(row, pct, full, opening, answer)
            record_mechanism(mechanisms[book, pct], result)
            gaps[pct] = result[2]
        require(gaps[100] == 0, "VOLUME")
        step = transitions[book]
        step["common"] += 1
        step["smaller_at_half"] += gaps[50] < gaps[0]
        step["same_at_half"] += gaps[50] == gaps[0]
        step["larger_at_half"] += gaps[50] > gaps[0]
        step["closed_at_half"] += gaps[0] > 0 and gaps[50] == 0
        step["new_gap_at_half"] += gaps[0] == 0 and gaps[50] > 0
        step["closed_at_full"] += gaps[0] > 0

    require(set(days) == set(expected_days) and all(books == set(BOOKS) for books in days.values()), "COVERAGE")
    thresholds, mechanism, progress = [], [], []
    cash_fields = ("admitted", "stop", "k_zero", "k_to_half", "k_over_half", "j_zero", "j_to_half",
                   "j_over_half", "j_unknown", "thresholds_equal", "j_earlier", "no_buys", "no_sales",
                   "cash_funds_buy", "buy_needs_receipts")
    method_fields = ("admitted", "stop", "same_buy", "j_less_buy", "j_more_buy", "same_sale", "j_less_sale",
                     "j_more_sale", "same_fee", "j_less_fee", "j_more_fee", "saved_buy_and_sale",
                     "saved_sale_only", "j_larger_stock")
    progress_fields = ("common", "stop", "smaller_at_half", "same_at_half", "larger_at_half",
                       "closed_at_half", "new_gap_at_half", "closed_at_full")
    for book in BOOKS:
        for period in ("all", "active"):
            slot = cash_counts[book, period]
            require(slot["admitted"] == sum(slot[k] for k in ("k_zero", "k_to_half", "k_over_half")), "SCOPE")
            require(slot["admitted"] == sum(slot[k] for k in ("j_zero", "j_to_half", "j_over_half", "j_unknown")),
                    "SCOPE")
            require(slot["admitted"] == slot["thresholds_equal"] + slot["j_earlier"] + slot["j_unknown"], "SCOPE")
            if period == "all":
                require(slot["admitted"] + slot["stop"] == len(days)
                        and all(scope[book][str(p)] == slot["admitted"] for p in LEVELS), "SCOPE")
            thresholds.append(dict(book=book, scope=period, **{k: slot[k] for k in cash_fields}))
        for pct in LEVELS:
            slot = mechanisms[book, pct]
            for name in ("buy", "sale", "fee"):
                require(sum(slot[k] for k in (f"same_{name}", f"j_less_{name}", f"j_more_{name}"))
                        == slot["admitted"], "SCOPE")
            require(slot["admitted"] + slot["stop"] == len(days), "SCOPE")
            mechanism.append(dict(book=book, available_pct=pct, **{k: slot[k] for k in method_fields}))
        slot = transitions[book]
        require(slot["common"] == sum(slot[k] for k in ("smaller_at_half", "same_at_half", "larger_at_half")), "SCOPE")
        progress.append(dict(book=book, **{k: slot[k] for k in progress_fields}))
    return dict(status="OK", actual_settlement="UNKNOWN", annual_var="UNKNOWN", publication="COUNTS_ONLY",
                scope=scope, dates=len(days), thresholds=thresholds, mechanism=mechanism, transitions=progress,
                checks=dict(payment_identity="OK", fixed_sales="OK", cash_margin_identity="OK",
                            volume_identity="OK", fee_identity="OK"))


def section(result):
    rows = result["thresholds"]
    main = [r for r in rows if r["scope"] == "all"]
    total = sum(r["admitted"] for r in main)
    same = sum(r["thresholds_equal"] for r in main)
    unknown = sum(r["j_unknown"] for r in main)
    no_buy = sum(r["no_buys"] for r in main)
    no_sale = sum(r["no_sales"] for r in main)
    half_needs_more = sum(r["k_over_half"] for r in main)
    half_gap = sum(r["j_larger_stock"] for r in result["mechanism"] if r["available_pct"] == 50)
    lines = [
        "# Учесть выручку в покупке или изменить продажи",
        "",
        f"На {result['dates']} датах США с декабря 1996 по июнь 2019 сравнили одношаговые планы "
        "из прежних состояний счетов H, B и M. План K сокращает только покупки полного пакета, "
        "а J совместно выбирает покупки и удерживаемые позиции",
        "",
        "| Счет | База | K: ноль | K: до половины | K: больше половины | "
        "J: ноль | J: до половины | J: больше половины | Порог J неизвестен | STOP |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in main:
        fields = ("book", "admitted", "k_zero", "k_to_half", "k_over_half",
                  "j_zero", "j_to_half", "j_over_half", "j_unknown", "stop")
        lines.append("| " + " | ".join(str(row[k]) for k in fields) + " |")

    lines += [
        "",
        f"Из {total} допустимых пар «счет, дата» пороги совпали на {same}. "
        f"Число неустановленных порогов J равно {unknown}. В таблице промежуточный интервал "
        f"исключает ноль и включает половину. Покупки отсутствовали на {no_buy} парах, продажи "
        f"отсутствовали на {no_sale}. Выходы из состава уже входят в продажи",
        "",
        "| Доступность выручки | Покупки равны | J покупает меньше | J покупает больше | "
        "J продает меньше | J платит меньшую комиссию |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pct in LEVELS:
        group = [r for r in result["mechanism"] if r["available_pct"] == pct]
        fields = ("same_buy", "j_less_buy", "j_more_buy", "j_less_sale", "j_less_fee")
        lines.append(f"| {pct}% | " + " | ".join(str(sum(r[k] for r in group)) for k in fields) + " |")

    shifts = result["transitions"]
    smaller = sum(r["smaller_at_half"] for r in shifts)
    closed = sum(r["closed_at_half"] for r in shifts)
    larger = sum(r["larger_at_half"] for r in shifts)
    unchanged = sum(r["same_at_half"] for r in shifts)
    lines += [
        "",
        f"При переходе от нуля к половине выручки отставание K стало меньше на {smaller} парах, "
        f"включая {closed}, где оно исчезло. На {unchanged} парах разность номиналов сохранилась, "
        f"число случаев увеличения равно {larger}. Из {half_needs_more} пар с порогом выше половины "
        f"на {half_gap} J сохранял больший номинал при 50% выручки",
        "",
        "Пусть F - исходная касса, P* и L* - покупки и продажи полного пакета, f - комиссия. "
        "K оставляет все L* и масштабирует только P*. Его полный состав становится доступен при "
        "ρ ≥ max(0, (1 + f)P* − F) / [(1 − f)L*]. Если потребности нет, порог нулевой, в том числе "
        "без продаж. Равенство на кассовой границе включает весь пакет",
        "",
        "В строгой области R148 полный максимальный номинал достижим только одним составом. Если сумма "
        "промежуточная, все позиции заполняют границы min(aᵢ,h), а один из сроков защиты связывает. "
        "Перенос при том же номинале, повышающий крупнейшую позицию на Δ, может сэкономить на расходах "
        "не больше 2f(n − 1)Δ при n положительных целях. Потеря запаса по связывающему сроку "
        "до учета экономии не меньше 0,75(1 − f)Δ, что строго больше в области R148. "
        "Поэтому тот же порог нужен для достижения максимального номинала J. Если строгий сертификат "
        "отсутствует, порог K дает верхнюю границу. Нижнюю дает минимальная потребность в покупках "
        "max(0,Y* − Σmin(aᵢ,cᵢ)) на том же номинале, поскольку запас кассы строго убывает с покупками",
        "",
        "Обозначим S = Lₖ − Lⱼ и B = Pₖ − Pⱼ. Тогда прирост номинала J равен S − B, "
        "экономия текущей комиссии равна f(S + B), а прирост расходуемой кассы равен "
        "(1 + f)B − ρ(1 − f)S. До поступления выручки продажа влияет на комиссию, "
        "а доступная касса зависит от покупки. При половине выручки сохраненная акция одновременно "
        "уменьшает продажу и доступное поступление. Если K исчерпал кассу, для допуска J требуется "
        "(1 + f)B ≥ ρ(1 − f)S. При равном нулю остатке в обоих пакетах и ρ = 0,5 получаем "
        "B = 0,5(1 − f)S/(1 + f). Тогда экономия продаж превышает прирост номинала",
        "",
        "Вымышленный пример. Касса нулевая, 10% капитала в одной старой бумаге и 90% в обязательных "
        "выходах. Обычная цель десяти бумаг составляет по 7,5% капитала. При дальнем пороге 78% "
        "и ближайшем пороге 75% полный максимум ставит каждую позицию на 292/4353 капитала. "
        "При половине выручки K "
        "сохраняет этот номинал старой бумаги. J может оставить ее на цели 7,5%, сократить продажи "
        "и оплатить меньшую покупку новых бумаг. Для обеих операций касса после покупок равна нулю",
        "",
        "Сравнение относится к фиксированному сигналу при гарантированном погашении остатка к следующей "
        "оценке. Фактическое зачисление и годовой VaR остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for key in ("thresholds", "mechanism", "transitions"):
        rows = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            table.writeheader()
            table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r149 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS[:-1]
            require(len(days) == 270 and feed.BOOKS == BOOKS and feed.rates(0) == (FEE, FEE), "COVERAGE")
            result = summarize(feed.walk(data), feed, days)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, scope=None, publication="COUNTS_ONLY",
                        actual_settlement="UNKNOWN", annual_var="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
