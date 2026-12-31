"""Реализованная L, центрированная дисперсия и удаление месяцев"""

import csv
import json
from math import fsum, isclose
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from api import block_result, feed, panel, variance_terms
from disclosure import safe_group, supported

BLOCKS = (6, 3, 12)
SCALES = dict(loss=10000, variance=100000000)


def signs_on_subset(mask, y, delta):
    n = int(mask.sum())
    if not n:
        return None
    loss = fsum(delta[mask]) / n
    variance = fsum(variance_terms(y, mask)) / n
    return tuple(int(v > 0) - int(v < 0) for v in (loss, variance))


def deletion_counts(active, y, delta, block=12):
    baseline = signs_on_subset(active, y, delta)
    modes = {
        "one_active_month": [(i, i + 1) for i in np.flatnonzero(active)],
        "consecutive_calendar_block": [(i, i + block) for i in range(len(active) - block + 1)],
    }
    results = {}
    for name, periods in modes.items():
        counts = dict(tested=len(periods), undefined=0, loss_flips=0, variance_flips=0, loss_zero=0, variance_zero=0)
        for start, stop in periods:
            kept = active.copy()
            kept[start:stop] = False
            signs = signs_on_subset(kept, y, delta)
            if signs is None:
                counts["undefined"] += 1
                continue
            for kind, a, b in zip(("loss", "variance"), baseline, signs, strict=True):
                counts[f"{kind}_flips"] += a * b < 0
                counts[f"{kind}_zero"] += b == 0
        results[name] = counts
    return results


def decomposed(active, y, delta, centered):
    # L ≡ y²/2 + остаток. Квадрат раскладывается после усреднения
    mu = y[active].mean(axis=0)
    squared = y ** 2
    square_delta = np.where(active, (squared[:, 0] - squared[:, 1]) / 2, 0.0)
    location = np.where(active, (y[:, 0] * mu[0] - y[:, 1] * mu[1]) / 2, 0.0)
    part = dict(half_variance=0.5 * centered, half_squared_mean=location, higher_orders=delta - square_delta)
    feed.require(
        isclose(fsum(delta), fsum(fsum(term) for term in part.values()), rel_tol=1e-11, abs_tol=1e-14),
        "Разложение потери",
    )
    return part


def publish_metric(kind, blocks, raw, references):
    result = dict(mean=None, status="UNKNOWN", support=blocks[6][kind]["support"][0], intervals={})
    for block in BLOCKS:
        v = blocks[block][kind]
        result["intervals"][str(block)] = dict(
            low=None, high=None, support_low=v["support"][1], support_high=v["support"][2], status="UNKNOWN"
        )
    if result["support"] < 5 or not safe_group([raw], references):
        return result
    scale = SCALES[kind]
    result.update(mean=scale * blocks[6][kind]["mean"], status="OK")
    references.append(raw)
    for block in BLOCKS:
        points = blocks[block][f"{kind}_points"]
        v = blocks[block][kind]
        if min(v["support"][1:]) >= 5 and safe_group(points, references):
            references.extend(points)
            result["intervals"][str(block)].update(low=scale * v["low"], high=scale * v["high"], status="OK")
    return result


def summarize(rows):
    feed.require(
        [(r["day"], r["end"]) for r in rows] == list(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))
        and sum(r["ready"] for r in rows) == 205, "Календарь",
    )
    active, y, losses = panel(rows)
    n = int(active.sum())
    delta = losses[:, 0] - losses[:, 1]
    centered = variance_terms(y, active)
    loss_levels = [losses[:, i] / n for i in range(2)]
    simple = (y[:, 0] - y[:, 1]) / len(active)
    # E доступна из прежней оценки, simple предусмотрена в разложении Sol 2
    references = [np.full(len(active), 1 / len(active)), loss_levels[1], simple]
    blocks = {b: block_result(active, y, losses, b) for b in BLOCKS}
    results = {
        "L_bp": publish_metric("loss", blocks, delta / n, references),
        "variance_bp2": publish_metric("variance", blocks, centered / n, references),
    }
    means = dict(V=None, E=None, status="UNKNOWN")
    if all(supported(col * n) for col in loss_levels) and supported(delta) and safe_group(loss_levels, references):
        means.update(V=10000 * fsum(loss_levels[0]), E=10000 * fsum(loss_levels[1]), status="OK")
        references.extend(loss_levels)
    part = decomposed(active, y, delta, centered)
    columns = [v / n for v in part.values()]
    components = dict.fromkeys(part)
    components["status"] = "UNKNOWN"
    if all(map(supported, part.values())) and safe_group(columns, references):
        components.update({key: 10000 * fsum(v) for key, v in zip(part, columns, strict=True)}, status="OK")
    improved = int((delta[active] < 0).sum())
    return dict(
        scope=dict(months=len(rows), active_months=n, cash_months=len(rows) - n),
        contrast=results,
        levels_L_bp=means,
        improvements=dict(smaller_L=improved, equal_L=int((delta[active] == 0).sum()),
                          denominator=n, pct=100 * improved / n),
        decomposition_L_bp=components,
        deletion=deletion_counts(active, y, delta),
    )


def fmt(value, status="UNKNOWN", decimals=3):
    return status if value is None else f"{value:+.{decimals}f}".replace(".", ",")


def section(summary):
    loss = summary["contrast"]["L_bp"]
    variance = summary["contrast"]["variance_bp2"]
    levels, parts = summary["levels_L_bp"], summary["decomposition_L_bp"]
    bound = loss["intervals"]["6"]
    if bound["status"] != "OK":
        conclusion = "Основной вывод остается " + bound["status"]
    elif bound["high"] < 0:
        conclusion = "Верхняя граница основного интервала ниже нуля, поэтому снижение L на данных разработки подтверждается по заданному критерию"
    elif bound["low"] > 0:
        conclusion = "Нижняя граница основного интервала выше нуля, поэтому на данных разработки L выросла по заданному критерию"
    else:
        conclusion = "Основной интервал включает ноль, снижение L на данных разработки остается неопределенным"
    lines = []
    for b in (3, 6, 12):
        a, v = (result["intervals"][str(b)] for result in (loss, variance))
        lines.append(
            f"| {b} | {fmt(a['low'], a['status'])} | {fmt(a['high'], a['status'])} | "
            f"{fmt(v['low'], v['status'], 1)} | {fmt(v['high'], v['status'], 1)} |"
        )
    deletions = []
    labels = dict(one_active_month="Один активный месяц", consecutive_calendar_block="12 календарных месяцев подряд")
    for key, r in summary["deletion"].items():
        deletions.append(f"| {labels[key]} | {r['tested']} | {r['loss_flips']} | {r['variance_flips']} |")
    imp = summary["improvements"]
    share = f"{imp['pct']:.2f}".replace(".", ",")
    variance_bound = variance["intervals"]["6"]
    variance_finding = (
        "Основной интервал для разности дисперсий также включает ноль"
        if variance_bound["status"] == "OK" and variance_bound["low"] <= 0 <= variance_bound["high"]
        else ""
    )
    dominant = (
        "Наибольший вклад по модулю дает изменение центрированной дисперсии. Изменение квадрата среднего и остаток усиливают тот же знак"
        if parts["status"] == "OK" and parts["half_variance"] < 0 and parts["half_squared_mean"] < 0
        and parts["higher_orders"] < 0 and abs(parts["half_variance"]) > abs(parts["half_squared_mean"]) + abs(parts["higher_orders"])
        else ""
    )
    return "\n".join([
        "# Что меняет минимизация сценарной дисперсии",
        "",
        "Сравниваем V, рассчитанный по минимуму дисперсии исторических сценариев, и равновесный E на одной корзине и при 80% в акциях после начальных расходов. В обоих случаях структура задана до исхода. L(y) = y − ln(1 + y) измеряет разницу между простым и логарифмическим приростами от начала до конца месяца. Все разности даны как V минус E",
        "",
        f"На {imp['denominator']} активных месяцах средняя L составила {fmt(levels['V'], levels['status'])} б.п. у V и {fmt(levels['E'], levels['status'])} б.п. у E. Разность равна {fmt(loss['mean'], loss['status'])} б.п. L ниже у V в {imp['smaller_L']} из {imp['denominator']} месяцев ({share}%). {conclusion}",
        "",
        f"Разность реализованных центрированных дисперсий равна {fmt(variance['mean'], variance['status'], 1)} б.п.². В каждом повторе обе структуры центрируются по своим средним в этом повторе, делитель равен числу активных попаданий",
        "",
        *([variance_finding, ""] if variance_finding else []),
        "| Блок, месяцев | Нижняя L, б.п. | Верхняя L, б.п. | Нижняя дисперсии, б.п.² | Верхняя дисперсии, б.п.² |",
        "| ---: | ---: | ---: | ---: | ---: |",
        *lines,
        "",
        "Основной блок - шесть месяцев, блоки три и 12 месяцев проверяют чувствительность. Парные 95%-ные интервалы используют 10 000 круговых выборок по исходному календарю 270 переходов, включая 65 денежных месяцев. UNKNOWN отмечает величину с недостаточной опорой для публикации",
        "",
        "## Разложение потери",
        "",
        "Поскольку средний квадрат прироста равен дисперсии плюс квадрат среднего, разность средних L распадается на половину изменения дисперсии, половину изменения квадрата среднего и разность средних остатков L(y) − y²/2",
        "",
        f"Первый вклад составляет {fmt(parts['half_variance'], parts['status'])} б.п., второй {fmt(parts['half_squared_mean'], parts['status'])} б.п., остаток {fmt(parts['higher_orders'], parts['status'])} б.п. Здесь все три члена приведены к единицам L",
        "",
        *([dominant, ""] if dominant else []),
        "## Чувствительность к удалению месяцев",
        "",
        "| Что удаляем | Проверок | Смен знака L | Смен знака дисперсии |",
        "| --- | ---: | ---: | ---: |",
        *deletions,
        "",
        "Смена знака означает строгий переход через ноль относительно оценки по полному активному срезу. При удалении календарного блока используются только последовательные окна внутри исходного периода. Обе дисперсии пересчитываются на оставшихся активных месяцах",
        "",
        "В вымышленном календаре из шести месяцев два активных наблюдения стоят на расстоянии трех месяцев. Круговой блок длины два по полному календарю их не объединяет. После сжатия до двух активных строк они входят в каждый блок. Центрирование по одной общей средней также меняет оценку. Если в выборке V были два нуля и два результата +20%, то в повторе из одних нулей заново центрированная дисперсия равна нулю, а средний квадрат отклонений от общей средней +10% равен 0,01",
        "",
        "Вывод относится к фиксированным разовым пробам на данных разработки США. Входящее состояние M сохранено при 3 б.п., расчет новой оплаты использует 10 б.п. на сторону. Эффект на чистый рост после затрат оценивается отдельно на всех 270 переходах",
    ]) + "\n"


def write(output, summary):
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    records = [
        dict(metric=metric, block=int(block), mean=r["mean"], mean_status=r["status"], **bounds)
        for metric, r in summary["contrast"].items() for block, bounds in r["intervals"].items()
    ]
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__ == "__main__":
    root, output, data = map(Path, sys.argv[1:])
    feed.require(root.resolve() == HERE.parents[4], "Корень копии")
    rows = tuple(feed.walk(data))
    write(output, summarize(rows))
