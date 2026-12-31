"""Сводка чувствительности выбора доли к комиссии и цене исполнения"""

import csv
from math import fsum, log, log1p
import json
from pathlib import Path
import sys

import numpy as np


MEAN_FIELDS = ("mean", "fixed")
COUNT_FIELDS = ("switches", "H_changed", "B_changed", "H_buy_changed", "B_buy_changed")


def _trial_rows(rows, api, feed):
    dates = tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
    feed.require(tuple((r["day"], r["end"]) for r in rows) == dates, "Календарь")
    feed.require(sum(r["ready"] for r in rows) == 205, "Активные месяцы")
    results = {
        rate: dict(mean=[], fixed=[], directions=[], **dict.fromkeys(COUNT_FIELDS, 0))
        for rate in api.GRID
    }
    references = []
    baseline_components = []
    controls = []
    for row in rows:
        base, decisions = api._decisions(feed, row, api.GRID)
        # Исход используется после формирования всех девяти решений данного месяца
        y_e, y_half = (row["y"][key] for key in feed.SIZES)
        log_e, log_half = log1p(y_e), log1p(y_half)
        move = log_e - log_half
        references.append((log_e, log_half, feed.loss(y_e), feed.loss(y_half)))
        baseline_components.append((base.direction * move, base.direction * base.cost_gap))
        cost_e, cost_half = (log(row["points"][key]["A"]) for key in feed.SIZES)
        h, b = (int(key == "E") for key in base.choices)
        # Ориентиры общей сборки на постоянных размерах и на исходных решениях
        controls.append((
            cost_e, cost_half,
            b * move, (b - 1) * move, h * move, (h - 1) * move,
            b * base.cost_gap, (b - 1) * base.cost_gap,
            h * base.cost_gap, (h - 1) * base.cost_gap,
        ))
        for rate, trial in decisions.items():
            dest = results[rate]
            payoff = move + trial.cost_gap
            dest["mean"].append(trial.direction * payoff)
            dest["fixed"].append(base.direction * payoff)
            dest["directions"].append(trial.direction)
            dest["switches"] += trial.direction != 0
            for i, law in enumerate(feed.LAWS):
                dest[f"{law}_changed"] += trial.choices[i] != base.choices[i]
                dest[f"{law}_buy_changed"] += abs(trial.buys[i] - base.buys[i]) > feed.EPS
    return results, np.asarray(references).T, np.asarray(baseline_components).T, np.asarray(controls).T


def _number(value=None, reason=""):
    return dict(status="UNKNOWN" if value is None else "OK", bp=value, reason=reason)


def _identity():
    return dict(status="IDENTITY", bp=0.0, reason="")


def _admit(vector, guard, publication):
    if publication.support(vector) < 5:
        return _number(reason="LOW_SUPPORT")
    if not guard.admit((vector,)):
        return _number(reason="DISCLOSURE")
    return _number(round(10000 * fsum(vector) / len(vector), 6))


def _conclusion(interval, delta):
    if interval["mean"] >= delta and interval["low"] > 0:
        return "B"
    if interval["mean"] <= -delta and interval["high"] < 0:
        return "H"
    if -delta < interval["low"] and interval["high"] < delta:
        return "CLOSE"
    return "UNKNOWN"


def _release_interval(mean, info, edges, guard, delta):
    disposition = "UNKNOWN"
    if mean["status"] == "IDENTITY":
        return dict(status="IDENTITY", low_bp=0.0, high_bp=0.0, reason=""), "CLOSE"
    if mean["status"] != "OK":
        reason = mean["reason"]
    elif min(info["support"]) < 5:
        reason = "LOW_SUPPORT"
    elif guard.admit(edges):
        return dict(
            status="OK", low_bp=round(10000 * info["low"], 6),
            high_bp=round(10000 * info["high"], 6), reason="",
        ), _conclusion(info, delta)
    else:
        reason = "DISCLOSURE"
    return dict(status="UNKNOWN", low_bp=None, high_bp=None, reason=reason), disposition


def _public_means(results, refs, components, controls, api, feed, publication):
    baseline = np.asarray(results[api.BASE]["mean"])
    original_dirs = results[api.BASE]["directions"]
    n = len(baseline)
    guard = publication.Disclosure(refs, n)
    by_rate = {}

    if not any(original_dirs):
        main = _identity()
    elif any(0 < publication.support(v) < 5 for v in components):
        main = _number(reason="LOW_SUPPORT_COMPONENT")
    else:
        main = _admit(baseline, guard, publication)
    by_rate[api.BASE] = dict(mean=main, fixed=main)

    guard.protect((*components, baseline, *controls))
    for block in (3, 12, 6):
        info = feed.interval(baseline, block=block)
        edges = publication.percentile_vectors(baseline, feed.block_indices(n, block), info)
        if block == 6:
            bounds, disposition = _release_interval(main, info, edges, guard, feed.DELTA)
            by_rate[api.BASE].update(interval=bounds, usefulness=disposition)
        guard.protect(edges)

    for rate in api.GRID:
        if rate == api.BASE:
            continue
        row = results[rate]
        mean, fixed = (np.asarray(row[key]) for key in MEAN_FIELDS)
        same = row["directions"] == original_dirs
        pair_effect = mean - fixed
        if not any(row["directions"]):
            shown_mean = _identity()
        elif same:
            shown_mean = None
        elif publication.support(pair_effect) < 5:
            shown_mean = _number(reason="LOW_SUPPORT_RESELECTION")
        else:
            shown_mean = _admit(mean, guard, publication)

        if not any(original_dirs):
            shown_fixed = _identity()
        else:
            shown_fixed = _admit(fixed, guard, publication)
        if same:
            shown_mean = shown_fixed
        by_rate[rate] = dict(mean=shown_mean, fixed=shown_fixed)

    indices = feed.block_indices(n, 6)
    for rate in api.GRID:
        if rate == api.BASE:
            continue
        series = np.asarray(results[rate]["mean"])
        info = feed.interval(series)
        mean = by_rate[rate]["mean"]
        edges = publication.percentile_vectors(series, indices, info) if mean["status"] == "OK" else ()
        bounds, disposition = _release_interval(mean, info, edges, guard, feed.DELTA)
        by_rate[rate].update(interval=bounds, usefulness=disposition)
    return by_rate

def analyze(rows, api, feed, publication):
    raw, refs, parts, controls = _trial_rows(rows, api, feed)
    released = _public_means(raw, refs, parts, controls, api, feed, publication)
    return dict(
        status="OK",
        transitions=len(rows),
        active_months=205,
        block_months=6,
        materiality_bp=10000 * feed.DELTA,
        actual_execution="UNKNOWN",
        market_depth="UNKNOWN",
        annual_effect="UNKNOWN",
        grid=[
            dict(fee_bp=fee, slip_bp=slip, **{key: raw[fee, slip][key] for key in COUNT_FIELDS},
                 **released[fee, slip])
            for fee, slip in api.GRID
        ],
    )


def _bp(metric, key="bp"):
    value = metric[key]
    return "UNKNOWN" if value is None else f"{value:+.6f}".replace(".", ",").replace("-", "−")


def section(summary):
    base = next(row for row in summary["grid"] if (row["fee_bp"], row["slip_bp"]) == (10, 0))
    switch_min = min(row["switches"] for row in summary["grid"])
    switch_max = max(row["switches"] for row in summary["grid"])
    high_fee = next(row for row in summary["grid"] if (row["fee_bp"], row["slip_bp"]) == (50, 0))
    high_slip = next(row for row in summary["grid"] if (row["fee_bp"], row["slip_bp"]) == (10, 100))
    if base["mean"]["status"] == "UNKNOWN":
        estimate = "Размер и знак эффекта на чистый логарифмический прирост имеют статус UNKNOWN"
    else:
        estimate = (
            f"Средняя разность чистого логарифмического прироста B минус H составила "
            f"{_bp(base['mean'])} б.п. по {summary['transitions']} месячным переходам"
        )
    lines = [
        "# Комиссия, сдвиг цены и выбор доли акций",
        "",
        f"При комиссии 10 б.п. на сторону B и H выбрали разные доли в "
        f"{base['switches']} из {summary['active_months']} активных месяцев. "
        f"На всей сетке число расхождений составило от {switch_min} до {switch_max}. {estimate}",
        "",
        "На каждом сигнале два правила начинают с сохраненного состояния M. "
        "Состав корзины и прогноз среднего одинаковы. Между 40% и 80% акций "
        "выбирают по разнице ln A + μ_H − v. Здесь A - доля капитала после "
        "затрат перехода, а v - прогноз средней потери y − ln(1 + y). "
        "При касании порога 10⁻¹⁰ выбираются 40%. Цена меняется в обе стороны "
        "против инвестора. Каждая проба заканчивается на следующем закрытии",
        "",
        "| Комиссия, б.п. | Сдвиг цены, б.п. | Сдвиг цены, % | B ≠ H | Смена H | Смена B | "
        "Изменился номинал покупки H | Изменился номинал покупки B |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["grid"]:
        counts = " | ".join(str(row[key]) for key in COUNT_FIELDS)
        pct = f"{row['slip_bp'] / 100:.2f}".replace(".", ",")
        lines.append(f"| {row['fee_bp']} | {row['slip_bp']} | {pct} | {counts} |")

    lines += [
        "",
        "Смены H и B считаются относительно решений при 10 б.п. и нулевом "
        f"сдвиге. При комиссии 50 б.п. выбор изменился у H в {high_fee['H_changed']} "
        f"случаях и у B в {high_fee['B_changed']}. При сдвиге цены на 1% выбор "
        f"изменился у H в {high_slip['H_changed']} случаях и у B в {high_slip['B_changed']}, "
        f"а число расхождений между B и H равно {high_slip['switches']}. "
        "Номинал покупки может меняться при прежней доле корзины, поскольку "
        "расходы меняют капитал A. Для этого счетчика использован порог "
        "10⁻¹⁰ входящего капитала. На 65 денежных месяцах выходы одинаковы "
        "для обеих поправок и парная разность нулевая",
        "",
        "| Комиссия, б.п. | Сдвиг, б.п. | B − H с новым выбором, б.п. | "
        "B − H при исходном выборе, б.п. | Нижняя граница 95%, б.п. | Верхняя граница 95%, б.п. | "
        "Вывод о полезности |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    verdicts = dict(B="B", H="H", CLOSE="Практически близки", UNKNOWN="UNKNOWN")
    for row in summary["grid"]:
        bounds = row["interval"]
        lines.append(
            f"| {row['fee_bp']} | {row['slip_bp']} | {_bp(row['mean'])} | {_bp(row['fixed'])} | "
            f"{_bp(bounds, 'low_bp')} | {_bp(bounds, 'high_bp')} | {verdicts[row['usefulness']]} |"
        )

    lines += [
        "",
        "Разность в столбце исходного выбора относительно основной ставки "
        "показывает прямое влияние затрат при тех же действиях. Разность "
        "между двумя столбцами на одной ставке показывает вклад смены выбора. "
        "Для обеих средних знаменатель - 270 календарных переходов. "
        "Интервал нового выбора рассчитан по парным блокам из шести месяцев. "
        "Вывод о практической пользе B требует средней разности не ниже "
        "ln(1,005)/12 и нижней границы выше нуля. Для публикации среднего "
        "и границ нужны вклады как минимум пяти разных месяцев. "
        "UNKNOWN сохраняется при недостаточной опоре или неопределенном "
        "выводе по критерию. Совпадение действий на всех датах дает структурный ноль",
        "",
        "Вымышленная продажа по отметке 100 USD при сдвиге 1% идет по 99 USD. "
        "Комиссия 10 б.п. равна 0,099 USD от этой цены, чистая цена 98,901 USD. "
        "Без сдвига чистая цена была бы 99,900 USD",
        "",
        "Расчет относится к одной фиксированной корзине на прежних состояниях "
        "счета M. Глубина стакана, фактическое исполнение и эффект на "
        "новой годовой траектории имеют статус UNKNOWN",
        "",
    ]
    return "\n".join(lines)


def write(out, summary):
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = (
        "fee_bp", "slip_bp", *COUNT_FIELDS, "mean_bp", "mean_status", "mean_reason", "fixed_bp",
        "fixed_status", "fixed_reason", "low_bp", "high_bp", "interval_status",
        "interval_reason", "usefulness",
    )
    with (out / "friction.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in summary["grid"]:
            visible = {key: row[key] for key in ("fee_bp", "slip_bp", *COUNT_FIELDS, "usefulness")}
            for name in MEAN_FIELDS:
                visible.update({f"{name}_{key}": value for key, value in row[name].items()})
            bound = row["interval"]
            visible.update(
                low_bp=bound["low_bp"], high_bp=bound["high_bp"],
                interval_status=bound["status"], interval_reason=bound["reason"],
            )
            writer.writerow(visible)
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(argv):
    repo, out, data = (Path(arg).resolve() for arg in argv)
    if out.exists() or out.is_relative_to(repo):
        raise ValueError("Нужен новый выход вне репозитория")
    sys.path.insert(0, str(repo / "research" / "hq_reviews"))
    from r152 import feed
    from r152.results.sol_4 import api, publication

    rows = tuple(feed.walk(data))
    write(out, analyze(rows, api, feed, publication))


if __name__ == "__main__":
    main(sys.argv[1:])
