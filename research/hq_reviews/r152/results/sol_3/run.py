"""Проверка кассы в разовых пакетах при фиксированном выборе размера"""

from collections import Counter
import csv
from itertools import combinations
import json
from math import fsum, isclose
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import EPS, FEE, RULES, SIZES, funding, payments


LEVELS = (0, 25, 50, 75, 100)
FIELDS = ("day", "ready", "c", "e", "w", "points", "choice")
STOP_REASONS = {"BALANCE", "CALENDAR", "DISCLOSURE_CHECK", "FUNDING_CHECK", "OPENING_CASH",
                "OPENING_POSITIONS", "ORDER_TOTALS"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def close(x, y):
    return isclose(x, y, rel_tol=0.0, abs_tol=EPS)


def check_balance(row, by_rule):
    for size in SIZES:
        point = row["points"][size]
        cap, target = point["A"], row["w"][size]
        changes = tuple(cap * w - c for w, c in zip(target, row["c"], strict=True))
        buys = fsum(x for x in changes if x > 0)
        sales = fsum((row["e"], *(-x for x in changes if x < 0)))
        reserve = cap * (1 - fsum(target))
        pay = by_rule[size]
        require(
            cap > 0 and close(buys, point["buys"]) and close(sales, point["sales"])
            and close(point["commission"], FEE * (buys + sales))
            and close(point["slippage"], 0) and close(cap, 1 - point["commission"])
            and close(fsum((pay.initial, pay.proceeds, -pay.required)), reserve),
            "BALANCE",
        )


def enough(values):
    return sum(abs(value) > EPS for value in values) >= 5


def supported_contrasts(parts):
    """Каждая оценка и разность двух оценок опираются на разные исходные месяцы"""
    if not all(enough(v) for v in parts):
        return False
    for a, b in combinations(parts, 2):
        difference = tuple(x - y for x, y in zip(a, b, strict=True))
        if any(difference) and not enough(difference):
            return False
    return True


def threshold_interval(series, feed):
    n = len(series)
    empty = dict(status="UNKNOWN", n=n, mean_pp=None, low_pp=None, high_pp=None)
    if any(x is None for x in series):
        return empty
    if not any(series):
        return dict(status="STRUCTURAL_ZERO", n=n, mean_pp=0.0, low_pp=0.0, high_pp=0.0)
    if not enough(series):
        return dict(empty, status="SUPPRESSED")

    from r143.results.sol_1.api import bounds

    result = feed.interval(series, block=6)
    indices = feed.block_indices(n, 6)
    endpoints, evidence = bounds(series, indices)
    require(close(endpoints[0], result["low"]) and close(endpoints[1], result["high"]), "DISCLOSURE_CHECK")
    if min(result["support"]) < 5 or not supported_contrasts((series, *evidence)):
        return dict(empty, status="SUPPRESSED")
    return dict(status="OK", n=result["n"], **{f"{k}_pp": round(result[k] * 100, 6) for k in ("mean", "low", "high")})


def summarize(rows, feed, expected_days, active_count):
    data = tuple({key: row[key] for key in FIELDS} for row in rows)
    require(tuple(row["day"] for row in data) == tuple(expected_days)
            and len({row["day"] for row in data}) == len(data), "CALENDAR")
    ready = sum(bool(row["ready"]) for row in data)
    require(ready == active_count, "CALENDAR")
    authoritative = funding(data)
    levels = {q: Counter() for q in LEVELS}
    tiers = {rule: Counter() for rule in RULES}
    pairs = {q: Counter() for q in LEVELS}
    series = []
    switches = 0
    switches_to_e = 0

    for row in data:
        prepared = payments(row)
        check_balance(row, prepared)
        differs = row["choice"]["H"] != row["choice"]["B"]
        require(row["ready"] or row["choice"]["H"] == row["choice"]["B"] == "HALF", "FUNDING_CHECK")
        switches += differs
        switches_to_e += differs and row["choice"]["B"] == "E"
        minimum = {rule: p.minimum() for rule, p in prepared.items()}
        e, half = minimum["E"], minimum["HALF"]
        require(e is None or (half is not None and e >= half - EPS), "FUNDING_CHECK")
        series.append(e - half if e is not None and half is not None else None)
        admitted = {
            rule: tuple(p.permits(q / 100) for q in LEVELS)
            for rule, p in prepared.items()
        }
        for rule in RULES:
            first = next((q for q, ok in zip(LEVELS, admitted[rule], strict=True) if ok), None)
            require((first is None) == (minimum[rule] is None), "FUNDING_CHECK")
            tiers[rule][first] += 1
        for i, q in enumerate(LEVELS):
            by_rule = {rule: admitted[rule][i] for rule in RULES}
            for rule, ok in by_rule.items():
                levels[q][rule] += ok
            require(not by_rule["E"] or by_rule["HALF"], "FUNDING_CHECK")
            h, b = by_rule["H"], by_rule["B"]
            if h and b:
                name = "both"
            elif h:
                name = "only_H"
            elif b:
                name = "only_B"
            else:
                name = "neither"
            pair = pairs[q]
            pair[name] += 1
            pair["active_both"] += h and b and row["ready"]
            pair["changed"] += h != b
            pair["all_rules"] += all(by_rule.values())
            if differs:
                group = "both" if h and b else "only_one" if h or b else "neither"
                pair[f"switches_{group}"] += 1
            require(h == b or differs, "FUNDING_CHECK")

    n = len(data)
    require(all(n - levels[0][rule] == authoritative[rule] for rule in RULES)
            and pairs[0]["both"] == authoritative["common"] and pairs[0]["changed"] == authoritative["changed"],
            "FUNDING_CHECK")
    ladder = [{"available_pct": q, **{k: int(levels[q][k]) for k in RULES}} for q in LEVELS]
    thresholds = [
        dict(rule=k, initial_cash=tiers[k][0], up_to_25=tiers[k][25], up_to_50=tiers[k][50],
             up_to_75=tiers[k][75], up_to_100=tiers[k][100], impossible=tiers[k][None])
        for k in RULES
    ]
    pair_keys = ("both", "only_H", "only_B", "neither", "active_both", "changed", "all_rules",
                 "switches_both", "switches_only_one", "switches_neither")
    overlap = [dict(available_pct=q, **{k: int(pairs[q][k]) for k in pair_keys}) for q in LEVELS]
    for row in overlap:
        require(sum(row[k] for k in ("both", "only_H", "only_B", "neither")) == n
                and row["changed"] == row["only_H"] + row["only_B"]
                and sum(row[k] for k in ("switches_both", "switches_only_one", "switches_neither")) == switches,
                "FUNDING_CHECK")

    return dict(status="OK", actual_settlement="UNKNOWN", actual_execution="UNKNOWN",
                scope=dict(months=n, active=ready, switches=switches, switches_to_E=switches_to_e),
                funding=authoritative, by_availability=ladder, threshold_bands=thresholds,
                paired=overlap, fixed_threshold_gap=threshold_interval(series, feed))


def metric(value):
    return f"{value:+.4f}".replace(".", ",").replace("-", "−")


def section(result):
    n = result["scope"]["months"]
    pairs = result["paired"]
    zero = pairs[0]
    full = pairs[-1]
    lines = [
        "# Сколько выручки нужно при выборе доли акций",
        "",
        f"На {n} месячных переходах США сравнили два заранее заданных размера одной равновесной "
        "корзины, 80% и 40%, и правила H и B, выбирающие один из них. Каждый план рассчитан "
        "с одного прежнего состояния M и комиссией 10 б.п. на сторону. Ставка 3 б.п. "
        "относится к уже сохраненному входящему счету",
        "",
        "| Доступность чистой выручки | H | B | E, 80% | HALF, 40% | Обе H и B | "
        "Только H | Только B | Ни одно из H и B |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row, pair in zip(result["by_availability"], pairs, strict=True):
        cells = tuple(row[k] for k in RULES) + tuple(pair[k] for k in ("both", "only_H", "only_B", "neither"))
        lines.append(f"| {row['available_pct']}% | " + " | ".join(map(str, cells)) + " |")
    first_all = next((r["available_pct"] for r in pairs if r["all_rules"] == n), None)
    all_text = ("По всей сетке остаются пакеты с нехваткой"
                if first_all is None else f"Для каждого из четырех правил впервые хватает {first_all}% на проверенной сетке")
    switches = result["scope"]["switches"]
    lines += [
        "",
        f"Без выручки обе пробы H и B можно оплатить на {zero['both']} из {n} дат, в том числе "
        f"на {zero['active_both']} активных. Из {switches} переключений число дат, на которых "
        f"можно оплатить оба действия, равно {zero['switches_both']}, только одно - "
        f"{zero['switches_only_one']}, ни одного - {zero['switches_neither']}. "
        f"Число расхождений в кассовом допуске без выручки равно {zero['changed']}. {all_text}",
        "",
        "Если F = 1 − Σc − e означает свободную кассу до покупки, P означает покупки, "
        "а L означает продажи вместе с обязательными выходами, условие оплаты имеет вид "
        "F + ρ(1 − f)L ≥ (1 + f)P. При нехватке D = (1 + f)P − F > 0 нужна доля "
        "D/[(1 − f)L]. При достаточной кассе минимум равен нулю даже без продаж. "
        "Если положительную нехватку не покрывает полная чистая выручка, пакет нельзя оплатить. "
        "Для машинных остатков применяется допуск 10⁻¹⁰ доли входящего капитала",
        "",
        "Вымышленный пример. Касса 10 060 USD, покупки на 35 000 USD, продажи на 50 000 USD, "
        "из них 30 000 USD приходится на обязательный выход. С учетом комиссии надо заплатить "
        "35 035 USD, а чистая выручка равна 49 950 USD. Нехватка составляет 24 975 USD. "
        "При доступности ровно половины чистых продаж остаток равен нулю и покупка допустима",
        "",
    ]
    result_ci = result["fixed_threshold_gap"]
    if result_ci["status"] in ("OK", "STRUCTURAL_ZERO"):
        lines += [
            f"Для фиксированной доли 80% относительно 40% средняя прибавка к необходимой доле чистых "
            f"продаж равна {metric(result_ci['mean_pp'])} п.п., интервал от "
            f"{metric(result_ci['low_pp'])} до {metric(result_ci['high_pp'])} п.п. "
            f"по шестимесячным блокам. Для каждого пакета доля выражена от его собственной чистой "
            f"выручки. Знаменатель среднего равен {result_ci['n']} датам, включая нулевые потребности",
            "",
        ]
    else:
        status = "скрыта по порогу публикации" if result_ci["status"] == "SUPPRESSED" else "остается UNKNOWN"
        lines += [f"Средняя разность необходимых долей между E и HALF {status}", ""]
    if switches < 5:
        lines += [
            f"При совпадении действия месячный множитель H и B одинаков. Значит, ненулевой "
            f"вклад в контраст логарифмического роста возможен максимум на {switches} датах "
            f"полного календаря и на {zero['switches_both']} датах общей кассовой группы без выручки. "
            "Численное сравнение роста по такому числу вкладов в открытой выдаче подавлено",
            "",
        ]
    lines += [
        f"Сравнение логарифмического роста H и B на полном календаре относится к модели "
        f"доступной внутри перехода выручки. При полном зачислении обе пробы проходят кассу на "
        f"{full['both']} датах. Выборка общих допусков до зачисления задает другой знаменатель. "
        "Исходные действия при проверке кассы сохраняются. Фактическое зачисление, расходуемость "
        "выручки и рыночное исполнение остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    for key in ("by_availability", "threshold_bands", "paired"):
        rows = result[key]
        with (out / f"{key}.csv").open("w", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            table.writeheader()
            table.writerows(rows)


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r152 import feed
    from threadpoolctl import threadpool_limits

    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            days = feed.DAYS[:-1]
            require(len(days) == 270 and feed.FEE_BP == 10 and feed.EPS == EPS, "CALENDAR")
            result = summarize(feed.walk(data), feed, days, 205)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            reason = str(error) if str(error) in STOP_REASONS else type(error).__name__
            stop = dict(status="STOP", reason=reason, actual_settlement="UNKNOWN", actual_execution="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(f"# STOP\n\nПричина остановки {reason}. Результат UNKNOWN\n", encoding="utf-8")
            raise SystemExit(1) from None
    write(out, result)


if __name__ == "__main__":
    main()
