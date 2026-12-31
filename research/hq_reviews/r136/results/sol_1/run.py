"""Одна проверка пяти готовых пакетов по геометрии R136"""

import csv
import json
import sys
from collections import Counter
from math import fsum
from pathlib import Path

from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r136 import feed
from r136.results.sol_1 import api


STRICT = "STRICT"
LATE = "LATE"
UNKNOWN = "UNKNOWN"
WITHHELD = "WITHHELD"
MIN_PUBLIC = 5
NOMINAL = 100_000
COMPONENTS = ("forced_exit", "clip_to_cap", "stock_balance", "optional")
GEOMETRY = (*COMPONENTS, "full_turn", "floor_turn", "unavoidable_lower", "unavoidable_upper",
            "conservative_gap", "maximum_saving")


def check_signal(s):
    geometry, factors = api.details(s)
    full, floor = geometry["full_turn"], geometry["floor_turn"]
    t, c, e, x, z, y = (s[k] for k in ("t", "c", "e", "x", "z", "y"))
    stock = fsum(z)
    a = s["a"]
    m = max(fsum(x) / 0.8, max(x, default=0.0) / 0.1)
    condition = a * m + t * full
    if (
        t != feed.BASE or not 0 <= a <= 1 or condition > 1 + feed.TOL
        or (a < 1 and abs(condition - 1) > feed.TOL)
        or any(abs(v - a * raw) > feed.TOL for v, raw in zip(z, x, strict=True))
        or abs(s["u"] - 0.1 * (1 - t * full)) > feed.TOL
        or abs(geometry["optional"] - 2 * min(s["P"], s["N"])) > feed.TOL
    ):
        raise ValueError("SCALE_OR_FIXED_CAP")
    post_fee_full = stock / (1 - t * full)
    cash_before = 1 - fsum((*c, e))
    rules = {}
    for name in feed.RULES:
        w, l = s["weights"][name], s["lambdas"][name]
        volume = api.turnover(c, e, w)
        wealth = 1 - t * volume
        sale = fsum((e, *(max(old - new, 0) for old, new in zip(c, w, strict=True))))
        buy = fsum(max(new - old, 0) for old, new in zip(c, w, strict=True))
        cash = wealth - stock
        stock_gap = 0.8 * wealth - stock
        name_gap = 0.1 * wealth - max(w, default=0)
        if (
            not 0 <= l <= 1
            or any(abs(v - ((1 - l) * p + l * q)) > feed.TOL for v, p, q in zip(w, y, z, strict=True))
            or abs(fsum(w) - stock) > feed.TOL
            or abs(volume - (floor + l * (full - floor))) > feed.TOL
            or min(cash, stock_gap, name_gap, min(w, default=0)) < -feed.TOL
            or abs(fsum((cash_before, sale, -buy, -t * volume, -cash))) > feed.TOL
        ):
            raise ValueError("PACKAGE_INVARIANTS")
        rules[name] = {
            "turn": volume, "reduction": full - volume,
            "post_fee_stock": stock / wealth, "stock_reduction": post_fee_full - stock / wealth,
            "stock_binding": s["ready"] and abs(stock_gap) <= feed.TOL,
            "name_binding": s["ready"] and abs(name_gap) <= feed.TOL,
            "limit_roundoff": min(stock_gap, name_gap) < 0,
        }

    return {
        **geometry, **factors, "day": s["day"], "end": s["end"], "ready": s["ready"],
        "scaled": a < 1, "same_ends": y == z, "rules": rules,
    }


def study(root, *, source=feed):
    """Решения готовятся callback до закрытия, изменения здесь не используются"""
    rows = []
    errors = Counter()
    try:
        for index, (s, row, _) in enumerate(source.walk(root, check_signal)):
            if index >= len(source.DAYS) or s["day"] != source.DAYS[index] or (
                rows and rows[-1]["end"] != s["day"]
            ):
                raise ValueError("CALENDAR")
            rows.append(row)
    except OSError:
        errors["UNKNOWN_INPUT"] += 1
    except (ValueError, KeyError, TypeError, ArithmeticError, EOFError) as exc:
        known = ("GEOMETRY_INPUT", "MOVING_DOMAIN", "MOVING_CAPACITY", "FIXED_BOX", "FIXED_MINIMUM",
                 "MOVING_MINIMUM", "SCALE_OR_FIXED_CAP", "PACKAGE_INVARIANTS", "CALENDAR")
        reason = str(exc)
        errors[reason if reason in known else "STOP_FEED_OR_DATA"] += 1
    if not errors and len(rows) != len(source.DAYS):
        errors["STOP_INCOMPLETE_CALENDAR"] += 1
    return rows, errors


def signs(values):
    total = Counter((x > 0) - (x < 0) for x in values)
    return {
        "positive": total[1], "zero": total[0], "negative": total[-1],
        "above_tolerance": sum(x > feed.TOL for x in values),
        "near_nonzero": sum(0 < abs(x) <= feed.TOL for x in values),
    }


def enough(values):
    return sum(abs(x) > feed.TOL for x in values) >= MIN_PUBLIC


def safe_difference(a, b):
    difference = tuple(x - y for x, y in zip(a, b, strict=True))
    return not any(difference) or enough(difference)


def mean(values):
    return fsum(values) / len(values)


def summarize_geometry(rows, period, money_ok):
    series = {key: tuple(row[key] for row in rows) for key in GEOMETRY}
    result = {
        "period": period, "signals": len(rows), "ready": sum(row["ready"] for row in rows),
        "scaled": sum(row["scaled"] for row in rows),
        "same_ends": sum(row["same_ends"] for row in rows),
        "zero_full_turnover": sum(row["full_turn"] == 0 for row in rows),
        "numeric_edge": sum(row["numerical_edge"] for row in rows),
        **{f"{key}_positive": signs(series[key])["positive"] for key in COMPONENTS},
        **{f"gap_{key}": value for key, value in signs(series["conservative_gap"]).items()},
        **{f"optional_{key}": value for key, value in signs(series["optional"]).items() if key != "positive"},
    }
    if period == LATE:
        return result

    # Публикуемые компоненты взаимно определимы, поэтому проверяется и покрытие их разностей
    fixed = money_ok and all(
        enough(series[key]) or not any(series[key])
        for key in COMPONENTS
    )
    moving = fixed and safe_difference(series["floor_turn"], series["unavoidable_upper"])
    if not enough(series["conservative_gap"]):
        moving = False
    denominator = fsum(series["full_turn"])
    result.update({
        "mean_" + key: mean(series[key]) if enough(series[key]) and (fixed if key in (
            *COMPONENTS, "full_turn", "floor_turn",
        ) else moving) else WITHHELD
        for key in series
    })
    result["fixed_min_share"] = fsum(series["floor_turn"]) / denominator if fixed and denominator else UNKNOWN
    result["moving_min_share"] = fsum(series["unavoidable_upper"]) / denominator if moving and denominator else WITHHELD
    result["optional_share"] = fsum(series["optional"]) / denominator if fixed and denominator else UNKNOWN
    result["max_mean_fee_saving_usd_100k"] = (
        feed.BASE * NOMINAL * mean(series["maximum_saving"])
        if moving and enough(series["maximum_saving"]) else WITHHELD
    )
    return result


def summarize_rules(rows, period, money_ok, geometry):
    published = []
    result = []
    if period == STRICT:
        for field in ("full_turn", "floor_turn", "unavoidable_upper"):
            if isinstance(geometry["mean_" + field], (float, int)):
                published.append(tuple(row[field] for row in rows))
    for name in feed.RULES:
        part = [r["rules"][name] for r in rows]
        turn = tuple(r["turn"] for r in part)
        reduction = tuple(r["reduction"] for r in part)
        enough_to_compare = enough(reduction) or name == "full"
        show_turn = (
            money_ok and enough(turn) and enough_to_compare
            and all(safe_difference(turn, known) for known in published)
        )
        show_stock = show_turn and (name == "full" or enough(tuple(r["stock_reduction"] for r in part)))
        item = {
            "period": period, "rule": name, "signals": len(rows), "ready": sum(row["ready"] for row in rows),
            "zero_turnover": sum(r["turn"] == 0 for r in part),
            "stock_binding": sum(r["stock_binding"] for r in part),
            "name_binding": sum(r["name_binding"] for r in part),
            "both_binding": sum(r["stock_binding"] and r["name_binding"] for r in part),
            "limit_roundoff": sum(r["limit_roundoff"] for r in part),
            **{f"reduction_{key}": value for key, value in signs(reduction).items()},
        }
        if period == STRICT:
            item.update({
                "mean_turn": mean(turn) if show_turn else WITHHELD,
                "mean_reduction": mean(reduction) if show_turn and enough(reduction) else WITHHELD,
                "mean_fee_saving_usd_100k": mean(reduction) * feed.BASE * NOMINAL if show_turn and enough(reduction) else WITHHELD,
                "mean_post_fee_stock": mean([r["post_fee_stock"] for r in part]) if show_stock else WITHHELD,
                "mean_post_fee_stock_reduction": mean([r["stock_reduction"] for r in part])
                if show_stock and enough([r["stock_reduction"] for r in part]) else WITHHELD,
            })
            if show_turn:
                published.append(turn)
        result.append(item)
    return result


def report(rows, errors, strict_end=feed.STRICT_END):
    groups = {STRICT: [r for r in rows if r["end"] <= strict_end],
              LATE: [r for r in rows if r["end"] > strict_end]}
    scope = {
        "signals": len(rows), "ready": sum(r["ready"] for r in rows),
        "strict_signals": len(groups[STRICT]), "strict_ready": sum(r["ready"] for r in groups[STRICT]),
    }
    money_ok = len(groups[STRICT]) == 270
    calendar, rules = [], []
    for period, selected in groups.items():
        geometry = summarize_geometry(selected, period, money_ok)
        calendar.append(geometry)
        rules.extend(summarize_rules(selected, period, money_ok, geometry))

    return {
        "status": ("STOP" if any(k != "UNKNOWN_INPUT" for k in errors) else UNKNOWN) if errors else "OK",
        "scope": scope, "geometry": calendar, "rules": rules, "errors": dict(errors),
        "new_paths": 0, "execution": UNKNOWN,
    }


def display(value, scale=1, digits=2):
    if not isinstance(value, (float, int)):
        return value
    return f"{scale * value:,.{digits}f}".replace(",", " ").replace(".", ",")


def section(data):
    scope = data["scope"]
    g, late = data["geometry"]
    robust = next(row for row in data["rules"] if row["period"] == STRICT and row["rule"] == "robust")
    lines = [
        "# Неизбежный оборот и экономия при той же стоимости акций",
        "",
        f"На {scope['strict_signals']} строгих месяцах, включая {scope['strict_ready']} допущенных, "
        f"при фиксированном потолке необходимы {display(g['fixed_min_share'], 100)}% полного оборота H. "
        f"С подвижным потолком минимум составляет {display(g['moving_min_share'], 100)}%. "
        "Знаменатель - сумма полного оборота по месяцам, каждый измеряется от своего входящего капитала",
        "",
        f"В среднем за строгий месяц обязательная продажа без связи дает {display(g['mean_forced_exit'], 100)}% "
        f"входящего капитала, сокращение старых долей до фиксированного потолка "
        f"{display(g['mean_clip_to_cap'], 100)}%, изменение общего вложения после этого "
        f"{display(g['mean_stock_balance'], 100)}%. Оставшиеся {display(g['optional_share'], 100)}% "
        "полного оборота приходятся на встречное изменение состава внутри отрезка",
        "",
        f"Пересчет потолка после меньшей комиссии дополнительно уменьшает минимум в среднем на "
        f"{display(g['mean_conservative_gap'], 10000, 4)} б.п. оборота от входящего капитала, "
        f"или {display(g['mean_conservative_gap'], feed.BASE * NOMINAL, 4)} USD комиссии на условные 100 000 USD "
        f"за месяц. Разница превышает допуск на {g['gap_above_tolerance']} строгих сигналах, "
        f"еще на {g['gap_near_nonzero']} она ненулевая в пределах допуска. "
        f"Максимальная средняя экономия комиссии относительно полного перехода составляет "
        f"{display(g['max_mean_fee_saving_usd_100k'])} USD за месяц на ту же условную сумму. "
        f"Готовое правило robust дает {display(robust['mean_fee_saving_usd_100k'])} USD средней экономии. "
        "Граница относится к любой допустимой перестановке при той же стоимости акций F до комиссии",
        "",
        "| Правило | Оборот, % входящего капитала | Сокращение, п.п. | Акции после комиссии, % | Снижение доли акций, б.п. | Связывание 80% / 10% |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in data["rules"]:
        if row["period"] == STRICT:
            lines.append(
                f"| {row['rule']} | {display(row['mean_turn'], 100)} | "
                f"{'База' if row['rule'] == 'full' else display(row['mean_reduction'], 100)} | "
                f"{display(row['mean_post_fee_stock'], 100)} | "
                f"{'База' if row['rule'] == 'full' else display(row['mean_post_fee_stock_reduction'], 10000, 4)} | "
                f"{row['stock_binding']} / {row['name_binding']} |"
            )
    lines.extend([
        "",
        f"Число связывающих ограничений считается на {g['ready']} допущенных месячных пакетах каждого правила. "
        f"На {g['same_ends']} строгих сигналах концы совпали, на {g['zero_full_turnover']} "
        f"полный оборот нулевой, на {g['scaled']} полный переход потребовал уменьшения исходной цели. "
        f"Численный допуск применен к вместимости на {g['numeric_edge']} строгих сигналах. "
        "Средние сохраняют и денежные месяцы. Доля акций после комиссии меняется через оставшийся капитал "
        "при одной и той же стоимости акций F. [Формула и доказательство](../README.md)",
        "",
        f"В поздней части {late['signals']} сигналов, из них {late['ready']} с допуском. "
        f"Консервативный зазор превышает допуск на {late['gap_above_tolerance']} сигналах. "
        "Счетчики правил и численного края приведены отдельно. [Агрегаты](rules.csv)",
        "",
        "Это геометрическая граница на прежних состояниях H. Экономия относится к комиссии "
        "одной локальной сделки. Ценовой результат пропущенных сделок и доходность нового "
        "последовательного счета остаются UNKNOWN",
        "",
    ])
    return "\n".join(lines)


def write(destination, data):
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("geometry", "rules"):
        rows = data[name]
        with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
            table = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            table.writeheader()
            table.writerows(rows)
    (destination / "section.md").write_text(section(data), encoding="utf-8")
    (destination / "summary.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )


def main(repo, destination, root):
    if destination.exists():
        raise FileExistsError("Каталог результатов уже существует")
    with threadpool_limits(limits=1):
        output = report(*study(root))
    write(destination, output)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO NEW_OUTPUT R136_DATA")
    main(*(Path(value).resolve() for value in sys.argv[1:]))
