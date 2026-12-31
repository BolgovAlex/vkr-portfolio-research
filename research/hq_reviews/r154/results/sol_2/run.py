"""Рост, денежный недобор и проверка опоры открытой выдачи"""

import csv
from math import fsum, isfinite, log, log1p
import json
from pathlib import Path
import sys

import numpy as np


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import _pairs, feed
from disclosure import MIN_MONTHS, Release, traces


BLOCKS = (6, 3, 12)
UNKNOWN_LIMITS = {"low": None, "high": None}


def _money(row):
    a, b, retained, budget, sales = (row[k] for k in ("a", "b", "A", "budget", "sales"))
    fee = feed.FEE_BP / 10_000
    if row["rho_pct"] != 0 or row["slip_bp"] != 0 or a != fee or b != fee:
        raise ValueError("Условия основной пробы")
    spending = budget * (1 + a)
    if not 0 < retained <= 1 or spending > row["cash"] + feed.EPS:
        raise ValueError("Капитал или касса")
    if abs(retained - (1 - a * budget - b * sales)) > feed.EPS:
        raise ValueError("Баланс расходов")

    expected = fsum(row["hold"]) + budget
    shortfall = {}
    for key in feed.RULES:
        if abs(fsum(row["p"][key]) - budget) > feed.EPS or abs(fsum(row["x"][key]) - expected) > feed.EPS:
            raise ValueError("Общий номинал покупок и позиций")
        y, net = row["y"][key], row["net"][key]
        if not isfinite(y) or y <= -1 or not isfinite(net):
            raise ValueError("Невалидная оценка закрытия")
        value = retained * (1 + y)
        stated = retained + feed.change(row["x"][key], row["actual"])
        if abs(value - stated) > feed.EPS or abs(net - (log(retained) + log1p(y))) > feed.EPS:
            raise ValueError("Сверка денежного результата")
        if not row["ready"] and (row["p"][key] or y != 0):
            raise ValueError("Денежный месяц")
        shortfall[key] = max(0.0, 1 - value)
    return shortfall


def _prior_reference(rows):
    # Сопоставимые опубликованные моменты E в R153. Только опора разностей
    money = []
    for row in rows:
        a_e = 1 - row["a"] * row["total"] - row["b"] * row["sales"]
        x_e = tuple(h + d for h, d in zip(row["hold"], row["caps"], strict=True))
        money.append(a_e + feed.change(x_e, row["actual"]))
    return np.log(money), np.maximum(0.0, 1 - np.asarray(money))


def _bp(value):
    return round(10_000 * value, 6)


def _mean(values):
    return _bp(fsum(values) / len(values))


def _limits(release, values, estimate, indices, mean_allowed):
    if mean_allowed and min(estimate["support"]) >= MIN_MONTHS:
        if release.allow(*traces(values, indices, estimate)):
            return {key: _bp(estimate[key]) for key in UNKNOWN_LIMITS}
    return UNKNOWN_LIMITS.copy()


def _counts(effects, changed):
    selected = [value for value, flag in zip(effects, changed, strict=True) if flag]
    up = sum(1 for value in selected if value > feed.EPS)
    down = sum(1 for value in selected if value < -feed.EPS)
    return dict(changed=len(selected), up=up, down=down, tie=len(selected) - up - down)


def _assessment(estimate, available):
    if not available:
        return "UNKNOWN"
    if estimate["mean"] >= feed.DELTA and estimate["low"] > 0:
        return "ADVANTAGE"
    if estimate["mean"] <= -feed.DELTA and estimate["high"] < 0:
        return "CONTROL_ADVANTAGE"
    if -feed.DELTA < estimate["low"] and estimate["high"] < feed.DELTA:
        return "CLOSE"
    return "NOT_ESTABLISHED"


def _joint(main, control):
    if main == control == "ADVANTAGE":
        return "CONFIRMED"
    if any(status not in ("ADVANTAGE", "UNKNOWN") for status in (main, control)):
        return "NOT_ESTABLISHED"
    return "UNKNOWN"


def summarize(rows):
    if tuple((row["day"], row["end"]) for row in rows) != tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True)):
        raise ValueError("Календарь проб")
    n, active = len(rows), sum(1 for row in rows if row["ready"])
    if n != 270 or active != 205:
        raise ValueError("Опора опыта")
    losses = tuple(map(_money, rows))
    shortfall = {key: np.array([item[key] for item in losses]) for key in feed.RULES}
    y = {key: np.array([row["y"][key] for row in rows]) for key in feed.RULES}
    correction = {key: np.array([feed.loss(t) for t in values]) for key, values in y.items()}
    samples = {block: feed.block_indices(n, block) for block in BLOCKS}
    release = Release(n, prior=_prior_reference(rows))
    results = {}
    vectors = {}
    for left, right, effects, changed in _pairs(rows):
        contrast = f"{left}_{right}"
        g = np.asarray(effects)
        simple = y[left] - y[right]
        nonlinear = correction[right] - correction[left]
        if np.any(np.abs(g - (simple + nonlinear)) > feed.EPS):
            raise ValueError("Разложение чистого эффекта")
        estimates = {block: feed.interval(g, block) for block in BLOCKS}
        allowed = release.allow(g)
        results[contrast] = dict(**_counts(g, changed), mean_log_bp=_bp(estimates[6]["mean"]) if allowed else None,
                                 simple_bp=None, nonlinear_log_bp=None, cost_log_bp=0.0)
        vectors[contrast] = (left, right, g, simple, nonlinear, estimates)

    for name, (left, right, g, simple, nonlinear, estimates) in vectors.items():
        item = results[name]
        mean_allowed = item["mean_log_bp"] is not None
        item["intervals"] = {
            str(block): _limits(release, g, estimates[block], samples[block], mean_allowed)
            for block in BLOCKS
        }
        item["assessment"] = _assessment(estimates[6], item["intervals"]["6"]["low"] is not None)
        if mean_allowed and release.allow(simple, nonlinear):
            item.update(simple_bp=_mean(simple), nonlinear_log_bp=_mean(nonlinear))

        loss = shortfall[left] - shortfall[right]
        loss_estimate = feed.interval(loss, 6)
        allowed = release.allow(loss)
        item["shortfall_bp"] = _bp(loss_estimate["mean"]) if allowed else None
        item["shortfall_interval"] = _limits(release, loss, loss_estimate, samples[6], allowed)

    levels = {}
    for key in feed.RULES:
        net = np.array([row["net"][key] for row in rows])
        count = int((shortfall[key] > feed.EPS).sum())
        levels[key] = dict(
            mean_log_bp=_mean(net) if release.allow(net) else None,
            loss_months=count, loss_share_pct=round(100 * count / n, 6),
            shortfall_bp=_mean(shortfall[key]) if release.allow(shortfall[key]) else None,
        )
    return dict(
        status="OK", scope=dict(months=n, active=active, cash=n - active),
        fee_bp=feed.FEE_BP, proceeds_pct=0, slip_bp=0, delta_log_bp=_bp(feed.DELTA),
        rules=levels, comparisons=results,
        joint_assessment=_joint(results["B_H"]["assessment"], results["B_U"]["assessment"]),
        annual_risk="UNKNOWN",
    )


def _fmt(number, signed=False, places=3):
    if number is None:
        return "UNKNOWN"
    spec = f"+.{places}f" if signed else f".{places}f"
    return format(round(number, places) or 0, spec).replace(".", ",")


def _interval(limits):
    if limits["low"] is None or limits["high"] is None:
        return "UNKNOWN"
    return f"от {_fmt(limits['low'], True)} до {_fmt(limits['high'], True)}"


FINDINGS = {
    "ADVANTAGE": "преимущество первого",
    "CONTROL_ADVANTAGE": "преимущество контроля",
    "CLOSE": "практическая близость",
    "NOT_ESTABLISHED": "вывод неопределенный",
    "UNKNOWN": "UNKNOWN",
}


def section(result):
    title = "# Чистый рост при разных порядках покупки"
    if result["status"] != "OK":
        return f"{title}\n\n**{result['status']}** - {result['reason']}\n"

    lines = [
        title,
        "",
        "На 270 месячных переходах США от декабря 1996 года до июня 2019 года правила U, H и B начинали каждую пробу "
        "с одного сохраненного состояния M. На одной дате фиксировались продажи, номинал покупок, "
        "доля акций и прямые расходы. U распределяет деньги пропорционально границам покупок, H и B "
        "используют порядок по предельному логарифмическому приросту в исторических сценариях "
        "и сценариях бустинга соответственно. "
        "Комиссия 10 б.п. на сторону, выручка от продаж недоступна на покупки, сдвиг цены равен нулю",
        "",
        "| Пара | Разных пакетов | Рост | Падение | Равенство | Чистый разрыв, логарифмические б.п. | Критерий S01 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for key, row in result["comparisons"].items():
        lines.append(f"| {key.replace('_', ' минус ')} | {row['changed']} | {row['up']} | {row['down']} | "
                     f"{row['tie']} | {_fmt(row['mean_log_bp'], True)} | {FINDINGS[row['assessment']]} |")
    lines.extend([
        "",
        "Знаки считаются среди различающихся пакетов по порогу 10⁻¹⁰. Средние и интервалы "
        "включают все 270 переходов, в том числе 65 денежных месяцев с нулевой парной разницей",
        "",
        "| Пара | 95% интервал, блок 6 | Блок 3 | Блок 12 |",
        "| --- | --- | --- | --- |",
    ])
    for key, row in result["comparisons"].items():
        limits = " | ".join(_interval(row["intervals"][str(block)]) for block in BLOCKS)
        lines.append(f"| {key.replace('_', ' минус ')} | {limits} |")
    lines.extend([
        "",
        "| Пара | Простой прирост, б.п. | Вклад −L, логарифмические б.п. | Вклад расходов, логарифмические б.п. |",
        "| --- | ---: | ---: | ---: |",
    ])
    for key, row in result["comparisons"].items():
        lines.append(f"| {key.replace('_', ' минус ')} | {_fmt(row['simple_bp'], True)} | "
                     f"{_fmt(row['nonlinear_log_bp'], True)} | 0 |")
    lines.extend([
        "",
        "Чистый лог-рост равен ln A + y − L(y), где A - доля капитала после затрат, "
        "y - простой прирост на этот капитал, L(y) = y − ln(1 + y). A общий на каждой дате, "
        "поэтому эффект расходов в каждой разности тождественно равен нулю",
        "",
        "| Правило | Средний чистый лог-рост, б.п. | Убыточных проб из 270 | Доля, % | Средний денежный недобор, б.п. |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for key, row in result["rules"].items():
        lines.append(f"| {key} | {_fmt(row['mean_log_bp'], True)} | {row['loss_months']} | "
                     f"{_fmt(row['loss_share_pct'], places=2)} | {_fmt(row['shortfall_bp'])} |")
    lines.extend([
        "",
        "Денежный недобор равен max(0, 1 − A(1 + y)). Его среднее включает нули. Для счета "
        "убыточных проб денежный недобор должен превышать 10⁻¹⁰ исходного капитала",
        "",
        "| Пара | Разность денежного недобора, б.п. | 95% интервал, блок 6 |",
        "| --- | ---: | --- |",
    ])
    for key, row in result["comparisons"].items():
        lines.append(f"| {key.replace('_', ' минус ')} | {_fmt(row['shortfall_bp'], True)} | "
                     f"{_interval(row['shortfall_interval'])} |")
    lines.extend([
        "",
        "В вымышленном примере перевод 5% исходного капитала из покупки одной бумаги в другую "
        "не меняет денежный итог, если обе бумаги выросли на 2%, а прочие позиции и расходы совпадают. "
        "Разные покупки в этом случае дают нулевой разрыв роста",
        "",
        f"Ориентир S01 равен {_fmt(result['delta_log_bp'])} логарифмического б.п. в месяц. "
        "Преимущество B требует среднего не ниже этого порога и нижней границы выше нуля "
        "отдельно против H и U. Основной интервал использует 10 000 общих круговых выборок блоков по шесть месяцев",
        "",
        {
            "CONFIRMED": "Преимущество B подтверждено против обоих контролей",
            "NOT_ESTABLISHED": "Преимущество B одновременно против H и U не установлено",
            "UNKNOWN": "Оценка преимущества B одновременно против H и U остается UNKNOWN",
        }[result["joint_assessment"]],
    ])
    lines.extend(_interpretation(result))
    lines.extend([
        "",
        "Сравнение относится к дробным номиналам и разовым пробам на данных разработки. "
        "Годовой риск, фактическое исполнение и перенос на независимый период остаются UNKNOWN. "
        "В таблицах UNKNOWN также обозначает недостаточную опору величины или ее восстановимой разности",
    ])
    return "\n".join(lines) + "\n"


def _interpretation(result):
    main, control = (result["comparisons"][key] for key in ("B_H", "B_U"))
    lines = []
    first, second = main["mean_log_bp"], control["mean_log_bp"]
    if first is not None and second is not None and first > 0 > second:
        lines.extend([
            "",
            f"B менял покупки относительно H в {main['changed']} активных месяцах из {result['scope']['active']}. "
            f"Чистый рост повышался в {main['up']} из этих случаев. Знак средней оценки для B "
            "положителен относительно H и отрицателен относительно U. Поэтому контроль "
            "пропорционального распределения меняет трактовку сравнения прогнозов",
        ])
    if all(item["simple_bp"] is not None and item["nonlinear_log_bp"] is not None for item in (main, control)):
        if (main["simple_bp"] > -main["nonlinear_log_bp"] > 0
                and control["simple_bp"] < control["nonlinear_log_bp"] < 0):
            lines.extend(["", "Знак обеих точечных оценок определяет простой прирост. "
                          "Нелинейная поправка уменьшает выигрыш перед H и увеличивает отставание от U"])
    if all(limits["low"] is not None and limits["low"] <= 0 <= limits["high"]
           for item in (main, control) for limits in item["intervals"].values()):
        lines.extend(["", "Для обоих контролей интервалы всех трех длин блока включают ноль"])
    risk = control["shortfall_interval"]
    if (control["shortfall_bp"] is not None and control["shortfall_bp"] > 0
            and result["rules"]["B"]["loss_months"] == result["rules"]["U"]["loss_months"]
            and risk["low"] is not None and risk["low"] <= 0 <= risk["high"]):
        lines.extend(["", "При одинаковом числе убыточных проб средний денежный недобор B "
                      "выше, чем у U, в точечной оценке. Интервал разности включает ноль"])
    return lines


def _csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()} for row in rows)


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    n = result["scope"]["months"]
    _csv(out / "rules.csv", [dict(key=key, n=n, **item) for key, item in result["rules"].items()])
    records = []
    for key, item in result["comparisons"].items():
        record = dict(key=key, n=n, **{k: v for k, v in item.items() if not isinstance(v, dict)})
        record.update({f"{tail}_{block}_log_bp": value for block, limits in item["intervals"].items()
                       for tail, value in limits.items()})
        record.update({f"shortfall_{tail}_bp": value for tail, value in item["shortfall_interval"].items()})
        records.append(record)
    _csv(out / "comparisons.csv", records)


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    try:
        result = summarize(tuple(feed.walk(data, with_close=True, rho_pct=0, slip_bp=0)))
    except FileNotFoundError:
        result = dict(status="UNKNOWN", reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", reason="Нарушена структура, оценка закрытия или баланс пробы")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
