"""Агрегаты нехватки до покупки при недоступности выручки"""

import csv
import json
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r136.results.sol_3.api import TOL, deficit_bounds, funding


PRIORITY = ("robust", "full", "half", "history", "floor")
CAPITAL_USD = 100_000


def assess(s, turnover):
    packages = {name: funding(s, name) for name in s["weights"]}
    bounds = deficit_bounds(s)
    if abs(packages["floor"]["gap"] - bounds["common_cap"]) > TOL:
        raise ValueError("COMMON_CAP_BOUND")
    if min(z["gap"] for z in packages.values()) + TOL < bounds["universal"]:
        raise ValueError("UNIVERSAL_BOUND")

    # Сверка главного числа через фиксированный объем вложений и оборот
    old_equity = fsum((*s["c"], s["e"]))
    net_buy = fsum((fsum(s["z"]), -old_equity))
    turn = turnover(s["c"], s["e"], s["weights"]["robust"])
    purchases = fsum((turn, net_buy)) / 2.0
    check_gap = max(0.0, fsum(((1.0 + s["t"]) * purchases, old_equity, -1.0)))
    return packages, bounds, s["e"] > TOL, check_gap


def public_means(series):
    """Защищает малую поддержку вклада и разности двух средних"""
    released = {}
    means = {}
    for name in PRIORITY:
        values = series[name]
        known = [v for v in values if v is not None]
        numeric = tuple(0.0 if v is None else v for v in values)
        sufficient = sum(abs(v) > TOL for v in numeric) >= 5
        separated = all(
            sum(abs(a - b) > TOL for a, b in zip(numeric, other, strict=True)) not in range(1, 5)
            for other in released.values()
        )
        if sufficient and separated:
            released[name] = numeric
            means[name] = fsum(known) / len(known)
        else:
            means[name] = None
    return means


def by_rule(name, decisions):
    packages = [p[name] for p, _, _, _ in decisions]
    return dict(
        method=name, dates=len(packages),
        deficit_no_proceeds=sum(z["gap"] > TOL for z in packages),
        near_zero_gap=sum(0.0 < z["gap"] <= TOL for z in packages),
        deficit_with_all_proceeds=sum(z["cash_after"] < -TOL for z in packages),
        near_zero_common_cash=sum(abs(z["cash_after"]) <= TOL for z in packages),
        required_known=sum(z["required"] is not None for z in packages),
        no_sale_funded=sum(z["sales"] == 0.0 and z["required"] == 0.0 for z in packages),
        no_sale_impossible=sum(z["sales"] == 0.0 and z["required"] is None for z in packages),
        deficit_with_mandatory_exit=sum(
            p[name]["gap"] > TOL and forced for p, _, forced, _ in decisions
        ),
        deficit_removable_at_common_cap=sum(
            p[name]["gap"] > TOL and bounds["common_cap"] <= TOL
            for p, bounds, _, _ in decisions
        ),
    )


def compare(control, decisions):
    counts = dict.fromkeys((
        "robust_only_funded_no_proceeds", "control_only_funded_no_proceeds",
        "robust_only_funded_all_proceeds", "control_only_funded_all_proceeds",
        "robust_lower_gap", "robust_higher_gap",
    ), 0)
    for p, _, _, _ in decisions:
        r, c = p["robust"], p[control]
        r_zero, c_zero = r["gap"] <= TOL, c["gap"] <= TOL
        r_all, c_all = r["cash_after"] >= -TOL, c["cash_after"] >= -TOL
        counts["robust_only_funded_no_proceeds"] += r_zero and not c_zero
        counts["control_only_funded_no_proceeds"] += c_zero and not r_zero
        counts["robust_only_funded_all_proceeds"] += r_all and not c_all
        counts["control_only_funded_all_proceeds"] += c_all and not r_all
        counts["robust_lower_gap"] += c["gap"] - r["gap"] > TOL
        counts["robust_higher_gap"] += r["gap"] - c["gap"] > TOL
    return dict(control=control, dates=len(decisions), **counts)


def window(decisions, rules, publish_amounts):
    table = [by_rule(name, decisions) for name in rules]
    if publish_amounts:
        actual = [p["robust"]["gap"] for p, _, _, _ in decisions]
        check = [reference for _, _, _, reference in decisions]
        if (abs(fsum(actual) - fsum(check)) > TOL
                or sum(g > TOL for g in actual) != sum(g > TOL for g in check)):
            raise ValueError("ROBUST_CASH_CHECK")
        means = public_means({name: [p[name]["gap"] for p, _, _, _ in decisions] for name in rules})
        required = public_means({
            name: [p[name]["required"] for p, _, _, _ in decisions] for name in rules
        })
        for row in table:
            mean = means[row["method"]]
            fraction = required[row["method"]]
            row.update(
                mean_gap_fraction=round(mean, 8) if mean is not None else None,
                mean_gap_usd_per_100k=round(CAPITAL_USD * mean, 2) if mean is not None else None,
                mean_required_fraction=round(fraction, 6) if fraction is not None else None,
            )
    return dict(
        dates=len(decisions),
        mandatory_exit=sum(forced for _, _, forced, _ in decisions),
        universal_positive_gap=sum(b["universal"] > TOL for _, b, _, _ in decisions),
        common_cap_positive_gap=sum(b["common_cap"] > TOL for _, b, _, _ in decisions),
        funding=table,
        comparisons=[compare(control, decisions) for control in ("full", "half")],
    )


def summarize(rows, strict_end, rules, scope):
    splits = {"strict": [], "later": []}
    for s, decision, _ in rows:
        strict = s["end"] <= strict_end
        scope["signals"] += 1
        scope["ready"] += int(s["ready"])
        scope["strict_signals"] += int(strict)
        scope["strict_ready"] += int(strict and s["ready"])
        splits["strict" if strict else "later"].append(decision)
    return dict(status="OK", actual_sale_cash="UNKNOWN", scope=scope,
                strict=window(splits["strict"], rules, True),
                later=window(splits["later"], rules, False))


def number(value, scale=1.0):
    if value is None:
        return "-"
    return f"{scale * value:,.2f}".replace(",", " ").replace(".", ",")


def section(result):
    strict = result["strict"]
    base = {r["method"]: r for r in strict["funding"]}
    robust, full = base["robust"], base["full"]
    versus = {r["control"]: r for r in strict["comparisons"]}
    count = strict["dates"]
    lines = [
        "# Сколько денег нужно до покупки при задержке выручки",
        "",
        f"При 10 б.п. на сторону и недоступной выручке от текущих продаж кассы хватало на robust "
        f"в {count - robust['deficit_no_proceeds']} из {count} строгих месяцев. "
        f"Дефицит возник в {robust['deficit_no_proceeds']} месяцах у robust и в "
        f"{full['deficit_no_proceeds']} у полного перехода. Средняя нехватка на условные "
        f"100 000 USD составила {number(robust['mean_gap_usd_per_100k'])} USD у robust и "
        f"{number(full['mean_gap_usd_per_100k'])} USD у full. Среднее включает месяцы без дефицита. "
        f"В строгом окне {result['scope']['strict_ready']} дат с допуском, "
        "прочие учитывают только деньги и обязательные выходы",
        "",
        "| Пакет | Дефицит без выручки | Дефицит при всей чистой выручке | Средний дефицит, % входа | USD на 100 000 | Средний порог, % чистой выручки |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in strict["funding"]:
        lines.append(
            f"| {row['method']} | {row['deficit_no_proceeds']}/{count} | "
            f"{row['deficit_with_all_proceeds']}/{count} | {number(row['mean_gap_fraction'], 100)} | "
            f"{number(row['mean_gap_usd_per_100k'])} | {number(row['mean_required_fraction'], 100)} |"
        )
    lines += [
        "",
        "До покупки нужно оплатить объем B с комиссией, то есть (1 + t)B. "
        "Из него вычитаем исходную кассу A. Полученный положительный дефицит делим на чистую "
        "выручку (1 − t)S, чтобы узнать минимальную доступную долю продаж. "
        "При нулевом дефиците достаточно доли 0. Нулевая или недостаточная выручка при положительном "
        "дефиците оставляет пакет невыполнимым. Например, при 25 000 USD кассы, покупках на 34 000 USD "
        "и продажах на 30 000 USD с тарифом 10 б.п. нужно 34 034 USD до покупки. "
        "Дефицит 9 034 USD покрывает 30,14% чистой выручки в 29 970 USD. "
        "В таблице средняя доля рассчитана среди известных порогов",
        "",
        f"Без выручки robust финансировался при дефиците full на "
        f"{versus['full']['robust_only_funded_no_proceeds']} датах и при дефиците half на "
        f"{versus['half']['robust_only_funded_no_proceeds']} датах. В обратную сторону произошло "
        f"{versus['full']['control_only_funded_no_proceeds']} и "
        f"{versus['half']['control_only_funded_no_proceeds']} смен соответственно. "
        f"У robust на {robust['deficit_with_mandatory_exit']} дефицитных датах есть обязательный выход, "
        f"а на {robust['deficit_removable_at_common_cap']} его дефицит устранял пакет floor. "
        f"У robust было {robust['no_sale_funded']} финансируемых пакетов без продаж и "
        f"{robust['no_sale_impossible']} невозможных в этом случае. "
        f"Малый положительный расчетный дефицит до 1e-10 капитала у robust встречался "
        f"на {robust['near_zero_gap']} датах",
        "",
        "Исходная касса равна 1 − C − e, где C - стоимость прежних связанных позиций, e - прежних "
        "обязательных выходов. Обязательные продажи входят в S и при задержке оставляют A прежней. "
        "При заданном вложении F чистая покупка B − S = F − C − e одинакова. Поэтому разница в сумме "
        "покупки с комиссией до зачисления равна (1 + t)ΔT/2, где T - сумма покупок и продаж. "
        "После учета начальной кассы эта разница упирается в нулевую нижнюю границу дефицита",
        "",
        "Для любого допустимого пакета T ≥ e + |F − C|. Отсюда верхняя граница на позицию "
        "u* = 0,1 × (1 − t(e + |F − C|)) и нижняя граница покупок "
        "max(0, F − Σ min(cᵢ, u*)). Ее оплата с комиссией за вычетом A, с обрезанием в нуле, "
        "дает неизбежный дефицит при заданном F. "
        f"Она положительна на {strict['universal_positive_gap']} из {count} строгих дат. "
        f"При общем потолке u точный минимум достигает floor и положителен на "
        f"{strict['common_cap_positive_gap']} датах",
        "",
        "Перед подачей модель может показать текущую кассу, требуемые деньги и какую часть чистой выручки "
        "нужно подтвердить до покупки. Фактическое время зачисления, расходуемость и дивиденды UNKNOWN. "
        "Результат относится к одношаговым пробам на сохраненных состояниях H в разработке США. "
        "Поздние 30 месяцев приведены в таблицах только счетчиками",
    ]
    return "\n".join(lines) + "\n"


def write(out, result):
    (out / "summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8",
    )
    for table in ("funding", "comparisons"):
        rows = [dict(window=key, **row) for key in ("strict", "later") for row in result[key][table]]
        with (out / f"{table}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=tuple(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main():
    repo, out, data = map(Path, sys.argv[1:])
    sys.path.insert(0, str(repo.resolve() / "research" / "hq_reviews"))
    from r136 import feed
    from threadpoolctl import threadpool_limits

    scope = dict.fromkeys(("signals", "ready", "strict_signals", "strict_ready"), 0)
    out.mkdir()
    with threadpool_limits(limits=1):
        try:
            if feed.TOL != TOL or set(feed.RULES) != set(PRIORITY):
                raise ValueError("FEED_CONTRACT")
            rows = feed.walk(data, lambda s: assess(s, feed.turnover))
            result = summarize(rows, feed.STRICT_END, feed.RULES, scope)
        except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as error:
            stop = dict(status="STOP", scope_status="PREFIX_ONLY", scope=scope,
                        reason=type(error).__name__, actual_sale_cash="UNKNOWN")
            (out / "summary.json").write_text(json.dumps(stop, indent=2) + "\n", encoding="utf-8")
            (out / "section.md").write_text(
                "# STOP\n\nРасчет остановлен на проверке входа или баланса. Результат UNKNOWN\n",
                encoding="utf-8",
            )
            raise
    write(out, result)


if __name__ == "__main__":
    main()
