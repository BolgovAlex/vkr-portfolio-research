"""Сдвиги цены на тех же входящих состояниях с закрытиями R154"""

import csv
from itertools import combinations
import json
from math import fsum, log
from pathlib import Path
import sys

import numpy as np


MEASURES = ("mean", "expense", "purchase", "equity")
UNITS = {"mean": 10000, "expense": 10000, "purchase": 100, "equity": 100}
CAUSES = ("budget", "caps", "H_inversion", "B_inversion")
OUTCOMES = ("positive", "zero", "negative")


def _inverted(left, right, available):
    return any(
        (left[i] > left[j] and right[i] < right[j])
        or (left[i] < left[j] and right[i] > right[j])
        for i, j in combinations(available, 2)
    )


def _sensitivity(base, row, feed, api):
    common = tuple(
        i for i, (x, y) in enumerate(zip(base["caps"], row["caps"], strict=True))
        if min(x, y) > feed.EPS
    )
    return dict(
        budget=abs(base["budget"] - row["budget"]) > feed.EPS,
        caps=api._different(base["caps"], row["caps"], feed.EPS),
        **{f"{law}_inversion": _inverted(base["scores"][law], row["scores"][law], common)
           for law in feed.LAWS},
    )


def _check_envelope(row, feed):
    a, b = row["a"], row["b"]
    A, P, S = row["A"], row["budget"], row["sales"]
    hold = fsum(row["hold"])
    feed.require(
        abs(A - (1 - a * P - b * S)) <= feed.EPS
        and abs(P - min(row["total"], row["cash"] / (1 + a))) <= feed.EPS
        and all(
            abs(fsum(row["p"][k]) - P) <= feed.EPS
            and abs(fsum(row["x"][k]) - hold - P) <= feed.EPS
            for k in feed.RULES
        ),
        "Общие расходы, покупка и доля",
    )
    actual = row["actual"]
    for k in feed.RULES:
        multiplier = A + feed.change(row["x"][k], actual)
        feed.require(
            multiplier > 0 and abs(log(multiplier) - row["net"][k]) <= feed.EPS,
            "Парный итог",
        )


def _aligned(base, row, feed):
    feed.require(
        all(base[k] == row[k] for k in ("day", "end", "ready", "c", "e", "cash", "actual"))
        and all(np.array_equal(base["paths"][law], row["paths"][law]) for law in base["paths"])
        and base["paths"].keys() == row["paths"].keys(),
        "Один сигнал, сценарии и исход",
    )


def _collect(panels, api, feed):
    expected = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
    for rows in panels.values():
        feed.require(tuple((r["day"], r["end"]) for r in rows) == expected, "Календарь")
        feed.require(sum(r["ready"] for r in rows) == 205, "Активные месяцы")
    results = {
        bp: dict(raw={field: [] for field in MEASURES}, changed=0, any_cause=0,
                 causes=dict.fromkeys(CAUSES, 0), net_months=dict.fromkeys(OUTCOMES, 0))
        for bp in feed.SLIPS
    }
    refs = []
    controls = []
    for group in zip(*(panels[bp] for bp in feed.SLIPS), strict=True):
        base = group[0]
        refs.append((base["cash"], base["e"], base["sales"], base["total"], int(base["ready"])))
        controls.append((
            *(base["net"][k] for k in feed.RULES),
            *(base["y"][k] for k in feed.RULES),
            *(feed.loss(base["y"][k]) for k in feed.RULES),
            *(max(0.0, 1 - base["A"] * (1 + base["y"][k])) for k in feed.RULES),
        ))
        for bp, row in zip(feed.SLIPS, group, strict=True):
            feed.require(row["rho_pct"] == 0 and row["slip_bp"] == bp, "Режим расчета")
            _aligned(base, row, feed)
            _check_envelope(row, feed)
            r = results[bp]
            metrics = api._metrics(row, feed.EPS)
            for field in MEASURES:
                r["raw"][field].append(metrics[field])
            r["changed"] += metrics["changed"]
            effect = metrics["mean"]
            outcome = "positive" if effect > feed.EPS else "negative" if effect < -feed.EPS else "zero"
            r["net_months"][outcome] += 1
            if row["ready"]:
                reasons = _sensitivity(base, row, feed, api)
                for key, changed in reasons.items():
                    r["causes"][key] += changed
                r["any_cause"] += any(reasons.values())
            else:
                feed.require(not metrics["changed"] and effect == 0, "Общий выход в деньги")
    for result in results.values():
        result["raw"] = {name: np.asarray(values) for name, values in result["raw"].items()}
    return results, np.asarray(refs).T, np.asarray(controls).T


def _number(value=None, reason=""):
    return dict(value=value, status="OK" if value is not None else "UNKNOWN", reason=reason)


def _mean(values, field, guard, publication):
    if publication.support(values) < 5:
        return _number(reason="LOW_SUPPORT")
    if not guard.admit(values):
        return _number(reason="DISCLOSURE")
    value = fsum(values) * UNITS[field] / len(values)
    return _number(round(value, 6))


def _sign(number):
    if number is None:
        return "UNKNOWN"
    return "positive" if number > 0 else "negative" if number < 0 else "zero"


def _adjacent(results, published, slips, publication):
    pairs = []
    for left, right in zip(slips[:-1], slips[1:], strict=True):
        a, b = (_sign(published[bp]["mean"]["value"]) for bp in (left, right))
        if "UNKNOWN" in (a, b):
            status = "UNKNOWN"
        elif not np.any(results[left]["raw"]["mean"] != results[right]["raw"]["mean"]):
            status = "SAME"
        elif publication.support(results[right]["raw"]["mean"] - results[left]["raw"]["mean"]) < 5:
            status = "UNKNOWN"
        elif a == b:
            status = "SAME"
        elif "zero" in (a, b):
            status = "TOUCH"
        else:
            status = "FLIP"
        pairs.append(dict(left_bp=left, right_bp=right, status=status))
    return pairs


def analyze(panels, api, feed, publication):
    results, refs, controls = _collect(panels, api, feed)
    n = len(panels[0])
    guard = publication.Disclosure(refs, n)
    base = results[0]["raw"]
    published = {
        0: {field: _mean(base[field], field, guard, publication) for field in MEASURES}
    }
    # Общая сборка использует те же исходные контрасты, даже если наш отчет их подавил
    guard.protect(*base.values(), *controls)
    for bp in feed.SLIPS[1:]:
        published[bp] = {}
    for field in MEASURES:
        for bp in (100, 10, 1):
            published[bp][field] = _mean(results[bp]["raw"][field], field, guard, publication)
    return dict(
        status="OK",
        transitions=n,
        active_months=205,
        fee_bp_per_side=feed.FEE_BP,
        available_sale_proceeds_pct=0,
        actual_execution="UNKNOWN",
        market_depth="UNKNOWN",
        annual_effect="UNKNOWN",
        grid=[
            dict(slip_bp=bp, **{k: v for k, v in results[bp].items() if k != "raw"},
                 **published[bp])
            for bp in feed.SLIPS
        ],
        adjacent=_adjacent(results, published, feed.SLIPS, publication),
    )


def _display(metric):
    value = metric["value"]
    return "UNKNOWN" if value is None else f"{value:+.6f}".replace(".", ",").replace("-", "−")


def section(summary):
    base = summary["grid"][0]
    high = summary["grid"][-1]
    lines = [
        "# Сдвиг цены, бюджет и очередность покупок",
        "",
        f"При комиссии 10 б.п. без сдвига B и H различались по покупкам в "
        f"{base['changed']} из {summary['active_months']} активных месяцев. "
        f"При сдвиге цены на 1% различия возникли в {high['changed']} месяцах "
        f"на том же календаре. Средний чистый эффект B минус H по "
        f"{summary['transitions']} переходам составил {_display(base['mean'])} б.п. "
        f"при нулевом сдвиге и {_display(high['mean'])} б.п. при сдвиге 1%",
        "",
        "На каждой цене правила U, H и B начинают из сохраненного счета M. "
        "Выручка от продаж недоступна к моменту покупки. При общей продаже S, "
        "едином бюджете по отметке P и ставках на покупку a и продажу b "
        "начальные расходы равны aP + bS для каждого правила. У них также "
        "одинакова общая доля акций после оплаты. Сдвиг цены меняет A = 1 − aP − bS, "
        "границы и бюджет, а значит может менять и состав покупок",
        "",
        "| Сдвиг, б.п. | Сдвиг цены, % | B − H, б.п. лог-роста | Расходы, б.п. исходного капитала | "
        "Покупки, % исходного капитала | Акции, % капитала после затрат | Разные пакеты B и H |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["grid"]:
        pct = f"{row['slip_bp'] / 100:.2f}".replace(".", ",")
        measures = " | ".join(_display(row[key]) for key in MEASURES)
        lines.append(f"| {row['slip_bp']} | {pct} | {measures} | {row['changed']} |")

    lines += [
        "",
        "Для средних знаменатель равен 270, включая 65 общих выходов или "
        "удержаний денег. Чистая разность равна "
        "ln[(A + x_Bᵀr)/(A + x_Hᵀr)]. Общий член ln A сокращается при "
        "вычитании записей ln A + ln(1 + y). A входит в нормировку "
        "результата, а новые бюджет, границы и порядок меняют x_B и x_H",
        "",
        "| Сдвиг, б.п. | Изменился бюджет P | Изменились границы d | "
        "Инверсия порядка H | Инверсия порядка B | Хотя бы одна причина |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["grid"]:
        counts = " | ".join(str(row["causes"][key]) for key in CAUSES)
        lines.append(f"| {row['slip_bp']} | {counts} | {row['any_cause']} |")

    lines += [
        "",
        "Знаменатель причин - 205 активных сигналов, сравнение с нулевым "
        "сдвигом. Для бюджета и границ значимо изменение больше 10⁻¹⁰ "
        "входящего капитала. В проверку очередности входят пары с "
        "положительными границами покупки больше 10⁻¹⁰ в обоих расчетах. "
        "Строгая инверсия означает противоположный порядок двух градиентов, "
        "равенство на любой стороне исключается. Один месяц может иметь "
        "несколько причин. Инверсия оценивает порядок приоритета, даже если "
        "бюджет позволяет заполнить обе покупки",
        "",
        f"При сдвиге 1% бюджет и границы изменились в {high['causes']['budget']} "
        f"и {high['causes']['caps']} активных месяцах соответственно. У H "
        f"строгих инверсий {high['causes']['H_inversion']}, у B "
        f"{high['causes']['B_inversion']}. Это отделяет изменение доступных "
        "номиналов от перестановки приоритетов",
        "",
    ]
    flips = [f"{p['left_bp']} и {p['right_bp']} б.п." for p in summary["adjacent"] if p["status"] == "FLIP"]
    unknown = sum(p["status"] == "UNKNOWN" for p in summary["adjacent"])
    if flips:
        lines.append("Соседние точки со сменой знака среднего эффекта - " + ", ".join(flips))
    else:
        lines.append("Среди соседних точек с подтвержденным знаком смена знака отсутствует")
    if unknown:
        lines.append(f"Число соседних пар с неопределенным знаком или малой опорой разности - {unknown}")
    lines += [
        "",
        "Наибольшее показанное среднее ниже ориентира практического эффекта "
        "ln(1,005)/12, около 4,16 б.п. за месяц. Положительный средний знак "
        "сам по себе не подтверждает пользу по критерию плана",
        "",
        "В вымышленном расчете увеличение цены покупки и снижение цены "
        "продажи на 1% при комиссии 10 б.п. дает расходы 110,1 б.п. на "
        "исходный номинал покупки и 109,9 б.п. на номинал продажи. "
        "Допустимый объем по отметке при той же кассе определяется из "
        "полной цены покупки с комиссией",
        "",
        "UNKNOWN сохраняется при недостаточной опоре или опасной "
        "восстановимой разности. Средние номиналы покупок в открытой таблице "
        "подавлены, число изменений бюджета сохранено. Это разовые пробы "
        "на прежних состояниях. "
        "Фактические исполнения, глубина стакана и годовой эффект "
        "имеют статус UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = (
        "slip_bp", "changed", *CAUSES, "any_cause", *OUTCOMES,
        *(f"{field}_{key}" for field in MEASURES for key in ("value", "status", "reason")),
    )
    with (out / "friction.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in summary["grid"]:
            visible = {key: row[key] for key in ("slip_bp", "changed", "any_cause")}
            visible.update(row["causes"])
            visible.update(row["net_months"])
            for field in MEASURES:
                visible.update({f"{field}_{key}": val for key, val in row[field].items()})
            writer.writerow(visible)
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r154 import feed
    from r154.results.sol_4 import api, publication

    panels = {
        bp: tuple(feed.walk(data, with_close=True, rho_pct=0, slip_bp=bp))
        for bp in feed.SLIPS
    }
    write(out, analyze(panels, api, feed, publication))


if __name__ == "__main__":
    main(sys.argv[1:])
