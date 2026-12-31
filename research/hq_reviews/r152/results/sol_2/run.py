"""Экономические сравнения на общем входе R152"""

from copy import deepcopy
import csv
import json
from math import fsum
from pathlib import Path
import sys

import numpy as np

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CONTROLS, METRICS, _effect, _logs, _monthly, feed
from r143.results.sol_1.api import bounds
from release import MIN_MONTHS, Release, supported


BLOCKS = (6, 3, 12)
RATES_FOR_RELEASE = ((0, 0), (3, 0), (5, 0), (25, 0), (50, 0), (10, 1), (10, 10), (10, 100))
NAMES = dict(H="выбор по H", E="постоянные 80%", HALF="постоянные 40%")
UNITS = ("mean_log_bp", "exposure_log_bp", "cost_log_bp")
SIGNAL_FIELDS = ("c", "e", "w", "stats", "ready")


def _rate_vectors(rows):
    # Возможные соседние публикации Sol 4, только для проверки опоры
    signal = [{k: row[k] for k in SIGNAL_FIELDS} for row in rows]
    exposure = [_logs(row["points"], row["y"])[1] for row in rows]
    for fee, slip in RATES_FOR_RELEASE:
        new, fixed = [], []
        for before, row, stock in zip(signal, rows, exposure, strict=True):
            points, choice = feed.action(before, fee, slip)
            costs = _logs(points, row["y"])[2]
            new.append(_effect(choice["B"], choice["H"], stock, costs)["total"])
            fixed.append(_effect(row["choice"]["B"], row["choice"]["H"], stock, costs)["total"])
        for series in (new, fixed):
            if supported(series):
                yield np.asarray(series)


def _screen(vector, adjacent):
    return not any(0 < np.count_nonzero(np.abs(vector - previous) > feed.EPS) < MIN_MONTHS
                   for previous in adjacent)


def _parity(rows):
    result = {h: {b: 0 for b in feed.SIZES} for h in feed.SIZES}
    for row in rows:
        if row["ready"]:
            points, stats = row["points"], row["stats"]
            for law in feed.LAWS:
                if feed.choose(stats, points, law) != row["choice"][law]:
                    raise ValueError("Сверка выбора из двух размеров")
            result[row["choice"]["H"]][row["choice"]["B"]] += 1
    return result


def _counts(effects):
    switched = [row for row in effects if row["switched"]]
    return dict(
        switches=len(switched),
        stock_wins=sum(item["exposure"] > 0 for item in switched),
        net_wins=sum(item["total"] > 0 for item in switched),
        retained_wins=sum(item["exposure"] > 0 and item["total"] > 0 for item in switched),
        stock_win_lost=sum(item["exposure"] > 0 and item["total"] <= 0 for item in switched),
        new_wins=sum(item["exposure"] <= 0 and item["total"] > 0 for item in switched),
    )


def _decision(raw, mean, lower, upper, switches):
    if switches == 0:
        return "IDENTICAL_CHOICES"
    if mean is None or lower is None or upper is None:
        return "UNKNOWN"
    if raw["mean"] >= feed.DELTA and raw["low"] > 0:
        return "B_ADVANTAGE"
    if raw["mean"] <= -feed.DELTA and raw["high"] < 0:
        return "CONTROL_ADVANTAGE"
    if -feed.DELTA < raw["low"] and raw["high"] < feed.DELTA:
        return "PRACTICALLY_CLOSE"
    return "INCONCLUSIVE"


def _add_intervals(raw, series, estimates, release, adjacent):
    for control, block in (("H", 6), ("E", 6), ("HALF", 6), ("H", 3), ("H", 12)):
        value = estimates[control]
        limits = dict(low_log_bp=None, high_log_bp=None)
        value["intervals"][str(block)] = limits
        interval = raw[control, block]
        if value["mean_log_bp"] is None or min(interval["support"]) < MIN_MONTHS:
            continue
        vector = series[control]["total"]
        # Общие блоки R143 также дают вес каждого исходного месяца в границе
        observed, evidence = bounds(vector, feed.block_indices(len(vector), block))
        if max(abs(observed[0] - interval["low"]), abs(observed[1] - interval["high"])) > feed.EPS:
            raise ValueError("Сверка опоры границ")
        trial = deepcopy(release)
        if all(_screen(trace, adjacent) and trial.allow(trace, origin=vector) for trace in evidence):
            limits.update(low_log_bp=round(10_000 * interval["low"], 6),
                          high_log_bp=round(10_000 * interval["high"], 6))
            release = trial


def publish(rows, effects, parity):
    size = len(rows)
    active = [i for i, row in enumerate(rows) if row["ready"]]
    series = {
        control: {key: np.asarray([item[control][key] for item in effects]) for key in METRICS}
        for control in CONTROLS
    }
    raw = {(control, block): feed.interval(series[control]["total"], block=block)
           for control in CONTROLS for block in (BLOCKS if control == "H" else (6,))}
    adjacent = tuple(_rate_vectors(rows))
    previous_losses = [np.asarray([feed.loss(row["y"][key]) for row in rows])
                       for key in ("E", "HALF")]
    release = Release(size, active, reserved=previous_losses, known=(np.ones(size),))
    for vector in adjacent:
        release.allow(vector)

    estimates = {}
    for control, vector in series.items():
        check = raw[control, 6]
        if abs(fsum(vector["exposure"]) + fsum(vector["cost"]) - fsum(vector["total"])) > feed.EPS * size:
            raise ValueError("Сверка суммы вкладов")
        mean = release.mean(vector["total"]) if check["support"][0] >= MIN_MONTHS and _screen(
            vector["total"], adjacent
        ) else None
        estimates[control] = dict(
            control=NAMES[control], n=check["n"], **_counts([item[control] for item in effects]),
            mean_log_bp=mean, exposure_log_bp=None, cost_log_bp=None, intervals={},
        )

    for control, metrics in series.items():
        if estimates[control]["mean_log_bp"] is None:
            continue
        pieces = ("exposure", "cost")
        trial = deepcopy(release)
        parts = {k: trial.mean(metrics[k]) if _screen(metrics[k], adjacent) else None for k in pieces}
        if all(v is not None for v in parts.values()):
            estimates[control].update(exposure_log_bp=parts["exposure"], cost_log_bp=parts["cost"])
            release = trial

    _add_intervals(raw, series, estimates, release, adjacent)
    for control, item in estimates.items():
        bounds6 = item["intervals"]["6"]
        item["assessment"] = _decision(raw[control, 6], item["mean_log_bp"],
                                       bounds6["low_log_bp"], bounds6["high_log_bp"], item["switches"])

    return dict(status="OK", annual_var="UNKNOWN", scope=dict(months=size, ready=len(active), cash=size - len(active)),
                fees_bp=10, delta_log_bp=round(10_000 * feed.DELTA, 6),
                choices=parity, comparisons=estimates)


def summarize(rows):
    if tuple((row["day"], row["end"]) for row in rows) != tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True)):
        raise ValueError("Календарь переходов")
    if len(rows) != 270 or sum(row["ready"] for row in rows) != 205:
        raise ValueError("Границы строгой выборки")
    parity = _parity(rows)
    effects = [_monthly(row) for row in rows]
    if parity["E"]["HALF"] + parity["HALF"]["E"] != sum(row["H"]["switched"] for row in effects):
        raise ValueError("Сверка парных решений")
    return publish(rows, effects, parity)


def number(value, signed=True):
    if value is None:
        return "UNKNOWN"
    value = round(value, 3) or 0
    return (f"{value:+.3f}" if signed else f"{value:.3f}").replace(".", ",")


def bracket(bounds):
    low, high = (bounds[key] for key in ("low_log_bp", "high_log_bp"))
    return "UNKNOWN" if low is None or high is None else f"от {number(low)} до {number(high)}"


def section(result):
    if result["status"] != "OK":
        return f"# Прогноз поправки и выбор размера\n\n**{result['status']}** - {result['reason']}\n"

    text = [
        "# Прогноз нелинейной поправки и выбор размера",
        "",
        "На 270 месячных переходах США от конца декабря 1996 года до июня 2019 года "
        "оба правила начинают месяц с одного сохраненного состояния M. На 205 активных "
        "месяцах доступны два размера одной равновесной корзины, 40% и 80% в акциях после "
        "расходов. Средний прогноз H используется в обоих правилах. B меняет только прогноз "
        "v = E[L(y)], где L(y) = y − ln(1 + y). Размер выбирается до закрытия. Комиссия "
        "на переход составляет 10 б.п. на сторону, сохраненный вход M рассчитан при 3 б.п. "
        "На 65 денежных месяцах учтены одинаковые расходы по выходам",
        "",
        "| H по строкам, B по столбцам | B 80% | B 40% |",
        "| --- | ---: | ---: |",
    ]
    for key in ("E", "HALF"):
        values = result["choices"][key]
        text.append(f"| H {'80%' if key == 'E' else '40%'} | {values['E']} | {values['HALF']} |")
    text.extend([
        "",
        "| Контроль | Чистый разрыв | Вклад доли | Вклад расходов | 95% интервал, блок 6 | Разных решений | Побед по акциям | Побед после расходов | Сохранилось побед |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
    ])
    for item in result["comparisons"].values():
        values = " | ".join(number(item[k]) for k in UNITS)
        text.append(f"| {item['control']} | {values} | {bracket(item['intervals']['6'])} | "
                    f"{item['switches']} | {item['stock_wins']} | {item['net_wins']} | {item['retained_wins']} |")
    text.extend([
        "",
        "Средние и границы даны в логарифмических б.п. за календарный месяц, в направлении "
        "B минус контроль. Вклад доли равен разности ln(1 + y), вклад расходов - разности "
        "ln A. При одинаковом решении вклад равен нулю",
        "",
        "| Блок | 95% интервал B минус H |",
        "| ---: | --- |",
    ])
    main = result["comparisons"]["H"]
    for block in BLOCKS:
        text.append(f"| {block} | {bracket(main['intervals'][str(block)])} |")
    text.extend([
        "",
        "Для каждого блока использованы 10 000 круговых выборок по исходному календарю. "
        f"Ориентир S01 равен {number(result['delta_log_bp'], signed=False)} логарифмического "
        "б.п. в месяц. UNKNOWN означает недостаточную опору самой оценки или ее разности "
        "с другими публикуемыми величинами",
    ])
    if 0 < main["switches"] < MIN_MONTHS:
        down = result["choices"]["E"]["HALF"]
        up = result["choices"]["HALF"]["E"]
        text.extend([
            "",
            f"При замене поправки число переходов с 80% на 40% равно {down}, с 40% на 80% - {up}. "
            f"После расходов побед у B на этих переходах {main['net_wins']} из {main['switches']}. "
            "Числа переключений недостаточно для публикации среднего эффекта B минус H "
            "и его интервалов. Критерий экономической полезности для замены поправки "
            "по этой выдаче проверить нельзя",
        ])
    high = result["comparisons"]["E"]
    half = result["comparisons"]["HALF"]
    if half["assessment"] == "B_ADVANTAGE" and high["mean_log_bp"] is not None and high["mean_log_bp"] < 0:
        text.extend([
            "",
            f"Против постоянных 40% правило B дает {number(half['mean_log_bp'])} логарифмического "
            "б.п. в месяц и выполняет критерий преимущества. "
            f"Оно выбирает 80% в {half['switches']} активных месяцах. "
            f"Из {half['stock_wins']} выигрышей по движению акций после расходов "
            f"остается {half['retained_wins']}. При контроле 80% знак средней оценки меняется "
            f"на отрицательный ({number(high['mean_log_bp'])} логарифмического б.п. в месяц)",
        ])
        if high["assessment"] == "UNKNOWN":
            text.append("Интервал для этого контроля закрыт по правилам публикации")
        text.append(
            f"В {result['choices']['E']['E']} активных месяцах оба прогноза выбирают 80%. "
            "Поэтому преимущество перед постоянными 40% характеризует выбор размера относительно "
            "этого контроля. Дополнительный эффект замены поправки измеряет отдельное сравнение B минус H"
        )
    text.extend([
        "",
        "Оценка отражает разовые решения при фиксированном составе, общем среднем и условной "
        "доступности выручки в пределах перехода. Результат относится к данным разработки. "
        "Годовой VaR и фактическое исполнение остаются UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def _dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def _csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if value is None else value for k, value in row.items()} for row in rows)


def write(out, result):
    _dump(out / "summary.json", result)
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    comparison, intervals = [], []
    for key, item in result["comparisons"].items():
        comparison.append(dict(key=key, **{k: v for k, v in item.items() if k != "intervals"}))
        for block, limits in item["intervals"].items():
            intervals.append(dict(key=key, block=block, **limits))
    _csv(out / "comparison.csv", comparison)
    _csv(out / "intervals.csv", intervals)


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    try:
        result = summarize(tuple(feed.walk(data)))
    except FileNotFoundError:
        result = dict(status="UNKNOWN", reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", reason="Нарушена структура, оценка закрытия или сверка решения")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
