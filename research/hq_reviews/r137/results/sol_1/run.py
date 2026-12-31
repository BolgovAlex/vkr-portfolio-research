"""Состав оборота и удержание на готовых одношаговых пакетах R137"""

import csv
import json
import sys
from collections import Counter
from math import fsum
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r137 import feed
from r137.results.sol_1.api import structure


STRICT, LATE = "STRICT", "LATE"
UNKNOWN, WITHHELD = "UNKNOWN", "WITHHELD"
MIN_PUBLIC = 5
NOMINAL = 100_000
KEYS = tuple((name, mode) for name in feed.RULES for mode in feed.MODES)
PRIMARY = ("robust", "delayed")
ORDERED_KEYS = (PRIMARY, *(key for key in KEYS if key != PRIMARY))
PACKAGE_FIELDS = ("F", "kept", "bought", "forced", "voluntary", "turnover", "loss_F", "cost", "hhi")
PAIR_FIELDS = ("gain_F", "gain_kept", "change_bought", "save_voluntary", "save_turn", "save_cost", "change_hhi")
CASH_FIELDS = ("extra_cash_sales", "loss_cash_F")
EVENTS = ("day", "end", "ready")


def require(ok, code):
    if not ok:
        raise ValueError(code)


def measure(s, name, mode, method):
    package = s["plans"][name, mode][method]
    v, c, w = package["v"], s["c"], s["targets"][name]
    amount = structure(s, name, mode, method)
    stock, kept, buy, forced, voluntary, turn = (
        package["F"], *(amount[key] for key in ("kept", "bought", "forced", "voluntary", "turnover"))
    )
    cost = feed.BUY * buy + feed.SELL * fsum((forced, voluntary))
    require(
        abs(stock - fsum((kept, buy))) <= feed.TOL
        and abs(package["B"] - buy) <= feed.TOL
        and abs(package["S"] - fsum((forced, voluntary))) <= feed.TOL
        and abs(package["turn"] - turn) <= feed.TOL
        and abs(package["A"] - (1 - cost)) <= feed.TOL,
        "ACCOUNTING",
    )
    return {
        **amount, "F": stock, "loss_F": fsum(w) - stock, "cost": cost,
        "hhi": fsum((value / stock) ** 2 for value in v) if stock > 0 else None,
        "liquidated": sum(old > 0 and value == 0 for old, value in zip(c, v, strict=True)),
    }


def difference(method, radial, matched):
    gain = method["F"] - radial["F"]
    retained = method["kept"] - radial["kept"]
    saved_voluntary = radial["voluntary"] - method["voluntary"]
    saved_turn = radial["turnover"] - method["turnover"]
    saved_cost = radial["cost"] - method["cost"]
    bought = method["bought"] - radial["bought"]
    require(
        abs(retained + bought - gain) <= feed.TOL
        and abs(saved_voluntary - retained) <= feed.TOL
        and abs(saved_turn - (2 * retained - gain)) <= feed.TOL
        and abs(saved_cost - ((feed.BUY + feed.SELL) * retained - feed.BUY * gain)) <= feed.TOL,
        "RETENTION_IDENTITY",
    )
    if matched:
        require(abs(gain) <= feed.TOL and saved_turn >= -feed.TOL, "MATCHED_EXPOSURE")
    else:
        require(gain >= -feed.TOL, "RETAIN_EXPOSURE")
    a, b = method["hhi"], radial["hhi"]
    return {
        "gain_F": gain, "gain_kept": retained, "change_bought": bought,
        "save_voluntary": saved_voluntary, "save_turn": saved_turn, "save_cost": saved_cost,
        "change_hhi": a - b if a is not None and b is not None else None,
        "change_liquidated": method["liquidated"] - radial["liquidated"],
    }


def cash_effect(s, name, delayed, available):
    """Отделить продажи, вызванные снижением максимального масштаба из-за кассы"""
    cash = max(0.0, 1 - fsum((*s["c"], s["e"])))
    shortage = (1 + feed.BUY) * available["bought"] - cash
    extra = delayed["voluntary"] - available["voluntary"]
    lost = available["F"] - delayed["F"]
    require(extra >= -feed.TOL and lost >= -feed.TOL, "CASH_ORDER")
    delay_v = s["plans"][name, "delayed"]["radial"]["v"]
    avail_v = s["plans"][name, "available"]["radial"]["v"]
    require(
        abs(extra - fsum(
            min(c, a) - min(c, d) for c, a, d in zip(s["c"], avail_v, delay_v, strict=True)
        )) <= feed.TOL,
        "CASH_SALE_IDENTITY",
    )
    return {
        "cash_binding": shortage > feed.TOL,
        "cash_binding_with_extra_sales": shortage > feed.TOL and extra > feed.TOL,
        "cash_new_sales": sum(
            a >= c and c - d > feed.TOL for c, a, d in zip(s["c"], avail_v, delay_v, strict=True)
        ) if shortage > feed.TOL else 0,
        "extra_cash_sales": extra, "loss_cash_F": lost,
    }


def on_signal(s):
    # Все 30 пакетов измеряются до текущего исхода и без изменения s
    boxes, pairs, cash = {}, {}, {}
    for name, mode in KEYS:
        for method in feed.METHODS:
            boxes[name, mode, method] = measure(s, name, mode, method)
        radial = boxes[name, mode, "radial"]
        for method in ("retain", "matched"):
            pairs[name, mode, method] = difference(boxes[name, mode, method], radial, method == "matched")
    for name in feed.RULES:
        cash[name] = cash_effect(s, name, boxes[name, "delayed", "radial"], boxes[name, "available", "radial"])
    return {**{key: s[key] for key in EVENTS}, "boxes": boxes, "pairs": pairs, "cash": cash}


def study(root, *, source=feed):
    rows, errors = [], Counter()
    try:
        for index, (s, row, _) in enumerate(source.walk(root, on_signal)):
            require(
                index < len(source.DAYS) and s["day"] == source.DAYS[index]
                and (not rows or rows[-1]["end"] == s["day"]),
                "CALENDAR",
            )
            rows.append(row)
    except OSError:
        errors["UNKNOWN_INPUT"] += 1
    except (ValueError, KeyError, TypeError, ArithmeticError, EOFError) as exc:
        known = ("STRUCTURE_INPUT", "ACCOUNTING", "RETENTION_IDENTITY", "MATCHED_EXPOSURE",
                 "RETAIN_EXPOSURE", "CASH_ORDER", "CASH_SALE_IDENTITY", "CALENDAR")
        reason = str(exc)
        errors[reason if reason in known else "STOP_FEED_OR_DATA"] += 1
    if not errors and len(rows) != len(source.DAYS):
        errors["STOP_INCOMPLETE_CALENDAR"] += 1
    return rows, errors


def mix_counts(values):
    known = [v for v in values if v is not None]
    return {
        "known": len(known), "positive": sum(v > 0 for v in known), "negative": sum(v < 0 for v in known),
        "zero": sum(v == 0 for v in known), "near": sum(0 < abs(v) <= feed.TOL for v in known),
    }


class Publication:
    """Спрятать разреженные суммы и разности с уже выпущенными суммами"""

    def __init__(self, complete, period):
        self.enable = complete and period == STRICT
        self.exposed = []

    def mean(self, values):
        if not self.enable:
            return UNKNOWN
        known = [x for x in values if x is not None]
        if not known:
            return UNKNOWN
        if sum(abs(x) > feed.TOL for x in known) < MIN_PUBLIC:
            return WITHHELD
        vector = np.array([0 if x is None else x for x in values], dtype=np.float64)
        for previous in self.exposed:
            d = vector - previous
            if np.any(d) and np.count_nonzero(np.abs(d) > feed.TOL) < MIN_PUBLIC:
                return WITHHELD
        self.exposed.append(vector)
        return fsum(known) / len(known)


def box_rollup(rows, name, mode, method, period, publication):
    items = [r["boxes"][name, mode, method] for r in rows]
    result = {
        "period": period, "name": name, "mode": mode, "method": method,
        "signals": len(items), "nonempty": sum(r["F"] > 0 for r in items),
        "liquidated_linked": sum(r["liquidated"] for r in items),
        "forced_exit_signals": sum(r["forced"] > 0 for r in items),
        "voluntary_sale_signals": sum(r["voluntary"] > 0 for r in items),
        "shortfall_positive": sum(r["loss_F"] > 0 for r in items),
        "shortfall_near": sum(0 < abs(r["loss_F"]) <= feed.TOL for r in items),
    }
    if period == STRICT:
        vectors = {field: [r[field] for r in items] for field in PACKAGE_FIELDS}
        sparse = {
            field for field in ("kept", "bought", "forced", "voluntary")
            if any(abs(x) > feed.TOL for x in vectors[field])
            and sum(abs(x) > feed.TOL for x in vectors[field]) < MIN_PUBLIC
        }
        dependents = {
            "F": {"kept", "bought"}, "turnover": {"bought", "forced", "voluntary"},
            "cost": {"bought", "forced", "voluntary"},
        }
        for field in PACKAGE_FIELDS:
            result[f"mean_{field}"] = (
                WITHHELD if sparse & dependents.get(field, set())
                else publication.mean(vectors[field])
            )
    return result


def pair_rollup(rows, name, mode, method, period, publication):
    items = [r["pairs"][name, mode, method] for r in rows]
    vectors = {key: [r[key] for r in items] for key in PAIR_FIELDS}
    amounts = {
        "period": period, "name": name, "mode": mode, "compared_with_radial": method,
        "signals": len(items), "delta_linked_liquidations": sum(r["change_liquidated"] for r in items),
    }
    for key in ("gain_F", "save_turn", "change_hhi"):
        amounts.update({f"{key}_{k}": value for k, value in mix_counts(vectors[key]).items()})
    if period == STRICT:
        # При одном F встречная экономия на каждой стороне равна половине экономии оборота
        if method == "matched":
            retained = [value / 2 for value in vectors["save_turn"]]
            vectors.update(
                gain_kept=retained, save_voluntary=retained, change_bought=[-v for v in retained],
                save_cost=[(feed.BUY + feed.SELL) * v for v in retained],
            )
        order = ("gain_F", "save_turn", "gain_kept", "change_bought", "save_voluntary", "save_cost", "change_hhi")
        for key in order:
            amounts[f"mean_{key}"] = publication.mean(vectors[key])
    return amounts


def cash_rollup(rows, name, period, publication):
    items = [r["cash"][name] for r in rows]
    result = {
        "period": period, "name": name, "signals": len(items),
        "cash_binding": sum(r["cash_binding"] for r in items),
        "cash_binding_with_extra_sales": sum(r["cash_binding_with_extra_sales"] for r in items),
        "cash_new_sale_positions": sum(r["cash_new_sales"] for r in items),
    }
    for field in CASH_FIELDS:
        values = [r[field] for r in items]
        result.update({f"{field}_{key}": val for key, val in mix_counts(values).items()})
        if period == STRICT:
            result[f"mean_{field}"] = publication.mean(values)
    return result


def report(rows, errors, strict_end=feed.STRICT_END):
    groups = {STRICT: [r for r in rows if r["end"] <= strict_end],
              LATE: [r for r in rows if r["end"] > strict_end]}
    scope = {
        "signals": len(rows), "ready": sum(r["ready"] for r in rows),
        "strict_signals": len(groups[STRICT]), "strict_ready": sum(r["ready"] for r in groups[STRICT]),
    }
    packages, pairs, cash = [], [], []
    for period, group in groups.items():
        publication = Publication(len(groups[STRICT]) == 270, period)
        for name, mode in ORDERED_KEYS:
            for method in ("retain", "matched"):
                pairs.append(pair_rollup(group, name, mode, method, period, publication))
        for name in ("robust", *(rule for rule in feed.RULES if rule != "robust")):
            cash.append(cash_rollup(group, name, period, publication))
        for name, mode in ORDERED_KEYS:
            for method in feed.METHODS:
                packages.append(box_rollup(group, name, mode, method, period, publication))
    status = ("STOP" if any(k != "UNKNOWN_INPUT" for k in errors) else UNKNOWN) if errors else "OK"
    return {
        "status": status, "scope": scope, "packages": packages, "pairs": pairs, "cash": cash,
        "errors": dict(errors), "new_paths": 0, "execution": UNKNOWN,
    }


def show(value, scale=1, digits=2):
    if not isinstance(value, (int, float)):
        return value
    return f"{scale * value:,.{digits}f}".replace(",", " ").replace(".", ",")


def section(data):
    scope = data["scope"]
    pairs = {
        (r["mode"], r["compared_with_radial"]): r
        for r in data["pairs"] if r["period"] == STRICT and r["name"] == "robust"
    }
    delayed = pairs["delayed", "retain"]
    matched = pairs["delayed", "matched"]
    available = pairs["available", "retain"]
    packages = {(r["mode"], r["method"]): r for r in data["packages"]
                if r["period"] == STRICT and r["name"] == "robust"}
    cash = next(r for r in data["cash"] if r["period"] == STRICT and r["name"] == "robust")
    late = next(r for r in data["pairs"] if r["period"] == LATE and r["name"] == "robust"
                and r["mode"] == "delayed" and r["compared_with_radial"] == "retain")
    lines = [
        "# Сохранение позиций при задержке выручки",
        "",
        f"На {scope['strict_signals']} строгих месяцах у robust при отложенной выручке retain "
        f"оставляет в акциях в среднем на {show(delayed['mean_gain_F'], 100)} п.п. входящего счета больше "
        f"равномерного сокращения, или {show(delayed['mean_gain_F'], NOMINAL)} USD на условные 100 000. "
        f"Изменение удержанных позиций составляет {show(delayed['mean_gain_kept'], 100)} п.п., "
        f"изменение новых покупок {show(delayed['mean_change_bought'], 10000, 4)} б.п. Знаменатель включает "
        f"все строгие месяцы, из них {scope['strict_ready']} с допуском",
        "",
        f"Относительно запроса robust при задержке radial теряет "
        f"{show(packages['delayed', 'radial']['mean_loss_F'], 100)} п.п. вложений, retain теряет "
        f"{show(packages['delayed', 'retain']['mean_loss_F'], 100)} п.п. При доступной выручке разница F "
        f"между retain и radial составляет {show(available['mean_gain_F'], 10000, 4)} б.п. счета. "
        f"Обязательные продажи остаются одинаковыми, в среднем "
        f"{show(packages['delayed', 'radial']['mean_forced'], 100)}% входящего капитала",
        "",
        "После сделки стоимость акций F состоит из сохраненной части K и покупок B. При прежней "
        "стоимости акций Q продажи равны Q − K. Они состоят из обязательной продажи без связи и "
        "дополнительных продаж оставшихся выпусков. Оборот равен F + Q − 2K. Поэтому при одном F "
        "дополнительно удержанная единица уменьшает покупки и продажи на единицу с каждой стороны",
        "",
        f"При равном F matched сокращает оборот robust в режиме delayed на "
        f"{show(matched['mean_save_turn'], 100)} п.п. входящего счета. Экономия относится целиком "
        f"к встречным покупкам и продажам. На условные 100 000 USD это "
        f"{show(matched['mean_save_turn'], NOMINAL)} USD оборота и "
        f"{show(matched['mean_save_cost'], NOMINAL)} USD платы за сделку. "
        "В плате учтены сдвиг цены и комиссия от измененной цены по обеим сторонам",
        "",
        "| Режим выручки | Пакет против radial | Прирост F, п.п. | Больше удержано, п.п. | Меньше оборот, п.п. | Разность HHI | Разность полных выходов по связанным позициям |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (mode, method), row in pairs.items():
        rendered_f = "Равная по конструкции" if method == "matched" else show(row["mean_gain_F"], 100, 4)
        lines.append(
            f"| {mode} | {method} | {rendered_f} | {show(row['mean_gain_kept'], 100, 4)} | "
            f"{show(row['mean_save_turn'], 100, 4)} | {show(row['mean_change_hhi'], digits=7)} | "
            f"{row['delta_linked_liquidations']} |"
        )
    lines.extend([
        "",
        "При сравнении концентрации HHI считается внутри акционной части и только там, где у "
        "обоих пакетов F положительна. Полный выход считается по положительной прежней связанной "
        "позиции с нулевой конечной долей. Для robust каждый метод в режиме delayed дал "
        f"{packages['delayed', 'radial']['liquidated_linked']} таких событий на строгом календаре. "
        f"При равном F средняя разность HHI matched и radial составила "
        f"{show(matched['mean_change_hhi'], digits=5)} на {matched['change_hhi_known']} общих датах. "
        "Число отдельных выходов без связи UNKNOWN",
        "",
        "При равномерном сокращении связанный выпуск начинает продаваться, если уменьшенная "
        "цель стала ниже прежней доли, а исходная цель ее покрывала. Ранее намеченная продажа "
        "увеличивается при дальнейшем уменьшении положительной цели. Задержка вынуждает снизить масштаб, "
        "когда покупки при максимальном доступном масштабе превысили бы свободную кассу. "
        f"У robust это произошло на {cash['cash_binding']} строгих сигналах, в том числе "
        f"на {cash['cash_binding_with_extra_sales']} появились или выросли продажи связанных выпусков. "
        f"Их прибавка в среднем по всему строгому календарю составляет "
        f"{show(cash['mean_extra_cash_sales'], 100)} п.п. входящего счета",
        "",
        f"В поздней части {late['signals']} сигналов, на {late['gain_F_positive']} разность F "
        "между retain и radial строго положительна. По этой части сохраняются счетчики, включая "
        "численные остатки в пределах допуска. Весь опыт состоит из независимых проб на исходном H. "
        "Фактические сроки зачисления, целые лоты и результат нового последовательного счета остаются UNKNOWN",
        "",
        "[Пакеты](packages.csv), [парные сравнения](pairs.csv), [вклад задержки](cash.csv)",
        "",
    ])
    return "\n".join(lines)


def write(destination, data):
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("packages", "pairs", "cash"):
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
        raise SystemExit("run.py REPO NEW_OUTPUT R137_DATA")
    main(*(Path(value).resolve() for value in sys.argv[1:]))
