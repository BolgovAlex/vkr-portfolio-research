"""Итог по росту и денежным потерям с контролем публикации"""

import csv
from math import fsum, log
import json
from pathlib import Path
import sys

import numpy as np


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import _transition, feed
from disclosure import MIN_MONTHS, Release, traces


BLOCKS = (6, 3, 12)
RATES = ((0, 0), (3, 0), (5, 0), (10, 0), (25, 0), (50, 0), (10, 1), (10, 10), (10, 100))
FORMS = ("simple", "correction", "cost")


def _rate_neighbors(rows, stock):
    # Точки сетки нужны здесь для проверки разностей с выпуском Sol 4
    for fee, slip in RATES:
        fees, costs, turnover = [], [], []
        for row in rows:
            v, e = (feed.point(row["c"], row["e"], row["w"][k], fee, slip) for k in feed.SIZES)
            costs.append(log(v["A"]) - log(e["A"]))
            fees.append(fsum((v["commission"], v["slippage"], -e["commission"], -e["slippage"])))
            turnover.append(fsum((v["buys"], v["sales"], -e["buys"], -e["sales"])))
        costs = np.asarray(costs)
        yield from (costs, stock + costs, np.asarray(fees), np.asarray(turnover))


def _parts(rows):
    if tuple((row["day"], row["end"]) for row in rows) != tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True)):
        raise ValueError("Календарь переходов")
    active = np.array([row["ready"] for row in rows], dtype=bool)
    if len(rows) != 270 or np.count_nonzero(active) != 205:
        raise ValueError("Опора опыта")
    monthly = [_transition(row) for row in rows]
    series = {key: np.array([month[key] for month in monthly]) for key in monthly[0]}
    return series, active


def _bp(value):
    return round(10_000 * value, 6)


def _mean(series):
    return _bp(fsum(series) / len(series))


def _limits(release, values, estimate, indices, mean_allowed):
    if mean_allowed and min(estimate["support"]) >= MIN_MONTHS:
        if release.allow(tuple(traces(values, indices, estimate))):
            return {key: _bp(estimate[key]) for key in ("low", "high")}
    return dict(low=None, high=None)


def _direction(estimate, comparable):
    if not comparable:
        return "UNKNOWN"
    if estimate["high"] < 0:
        return "DECREASE"
    if estimate["low"] > 0:
        return "INCREASE"
    return "NOT_ESTABLISHED"


def _growth_assessment(estimate, comparable):
    if not comparable:
        return "UNKNOWN", "UNKNOWN"
    if estimate["mean"] >= feed.DELTA and estimate["low"] > 0:
        finding = "ADVANTAGE"
    elif estimate["mean"] <= -feed.DELTA and estimate["high"] < 0:
        finding = "DISADVANTAGE"
    else:
        finding = "NOT_ESTABLISHED"
    retained = "CONFIRMED" if estimate["low"] > -feed.DELTA else "NOT_ESTABLISHED"
    return finding, retained


def _joint(loss, retained):
    if "UNKNOWN" in (loss, retained):
        return "UNKNOWN"
    return "CONFIRMED" if loss == "DECREASE" and retained == "CONFIRMED" else "NOT_ESTABLISHED"


def summarize(rows):
    series, active = _parts(rows)
    n = len(rows)
    n_active = int(active.sum())
    samples = {block: feed.block_indices(n, block) for block in BLOCKS}
    net = {block: feed.interval(series["net"], block=block) for block in BLOCKS}
    below = feed.interval(series["downside"], block=6)
    loss = tuple(-value if flag else None for flag, value in zip(active, series["correction"], strict=True))
    active_l = {block: feed.interval(loss, block=block) for block in BLOCKS}
    if abs(fsum(series["correction"]) / n + active_l[6]["mean"] * n_active / n) > feed.EPS:
        raise ValueError("Сверка с поправкой на активных датах")

    # Возможные значения других ролей вводятся в проверку совместного выпуска
    neighbors = list(_rate_neighbors(rows, series["simple"] + series["correction"]))
    neighbors.extend(series[key] * n / n_active for key in ("loss_v", "loss_e"))
    neighbors.append(-series["correction"] * n / n_active)
    for block, estimate in active_l.items():
        if min(estimate["support"]) >= MIN_MONTHS:
            neighbors.extend(traces(loss, samples[block], estimate))
    release = Release(n, neighboring=neighbors)

    net_allowed = release.allow((series["net"],))
    risk_allowed = release.allow((series["downside"],))
    net_limits = {
        str(block): _limits(release, series["net"], net[block], samples[block], net_allowed)
        for block in BLOCKS
    }
    risk_limits = _limits(release, series["downside"], below, samples[6], risk_allowed)
    log_levels = release.allow((series["log_v"], series["log_e"]))
    components = net_allowed and release.allow(tuple(series[key] for key in FORMS))
    risk_levels = release.allow((series["downside_v"], series["downside_e"]))

    finding, retained = _growth_assessment(net[6], net_limits["6"]["low"] is not None)
    loss_finding = _direction(active_l[6], min(active_l[6]["support"]) >= MIN_MONTHS)
    risk_finding = _direction(below, risk_limits["low"] is not None)
    growth = dict(
        V=_mean(series["log_v"]) if log_levels else None,
        E=_mean(series["log_e"]) if log_levels else None,
        V_minus_E=_bp(net[6]["mean"]) if net_allowed else None,
        **{key: _mean(series[key]) if components else None for key in FORMS},
        intervals=net_limits, assessment=finding, noninferiority=retained,
    )
    risk = dict(V_minus_E=_bp(below["mean"]) if risk_allowed else None,
                interval=risk_limits, assessment=risk_finding)
    for k in feed.SIZES:
        vector = series[f"downside_{k.lower()}"]
        count = int((vector > 0).sum())
        risk[k] = dict(loss_months=count, loss_share_pct=round(100 * count / n, 6),
                       mean_bp=_mean(vector) if risk_levels else None)

    return dict(
        status="OK", scope=dict(months=n, active=n_active, cash=n - n_active),
        fee_bp=feed.FEE_BP, delta_log_bp=_bp(feed.DELTA), growth=growth, downside=risk,
        realized_L_assessment=loss_finding, joint_assessment=_joint(loss_finding, retained),
        annual_risk="UNKNOWN",
    )


def _fmt(number, signed=False, places=3):
    if number is None:
        return "UNKNOWN"
    spec = f"+.{places}f" if signed else f".{places}f"
    return format(round(number, places) or 0, spec).replace(".", ",")


def _interval(limits):
    low, high = limits["low"], limits["high"]
    if low is None or high is None:
        return "UNKNOWN"
    return f"от {_fmt(low, True)} до {_fmt(high, True)}"


def section(result):
    title = "# Чистый рост и денежные потери при равной доле акций"
    if result["status"] != "OK":
        return f"{title}\n\n**{result['status']}** - {result['reason']}\n"

    growth, risk = result["growth"], result["downside"]
    lines = [
        title,
        "",
        "На 270 месячных переходах США от конца декабря 1996 года до июня 2019 года "
        "V и E каждый раз начинали с одного сохраненного состояния M. На 205 активных месяцах "
        "V распределяет 80% капитала по минимуму дисперсии исторических сценариев, E - поровну "
        "между бумагами. Еще 65 переходов включены как выход в деньги или их удержание. "
        "Ставка нового перехода равна 10 б.п. на сторону, ставка сохраненного состояния M - 3 б.п. на сторону",
        "",
        "Пусть A - доля капитала после оплаты, а y - простой прирост на этот капитал. "
        "Месячный чистый логарифмический прирост равен ln A + y − L(y), где L(y) = y − ln(1 + y). "
        "Разность V минус E складывается из изменения среднего y, вклада −L и изменения ln A",
        "",
        "| Величина за месяц | Оценка, б.п. |",
        "| --- | ---: |",
    ]
    for key, label in (
        ("V", "Чистый лог-рост V"), ("E", "Чистый лог-рост E"), ("V_minus_E", "Чистый лог-рост V минус E"),
        ("simple", "Разность простого прироста"), ("correction", "Вклад нелинейной поправки"),
        ("cost", "Вклад расходов в лог-рост"),
    ):
        lines.append(f"| {label} | {_fmt(growth[key], True)} |")
    lines.extend(["", "| Длина блока | 95% интервал чистого эффекта, логарифмические б.п. |", "| ---: | --- |"])
    for block in BLOCKS:
        lines.append(f"| {block} | {_interval(growth['intervals'][str(block)])} |")
    lines.extend([
        "",
        "Средний вклад поправки равен среднему V минус E для L на активных датах, "
        "умноженному на −205/270. На денежных датах оба y равны нулю. Бутстрэп использует "
        "10 000 общих круговых выборок по календарю. Основной блок - шесть месяцев",
        "",
        "| Структура | Убыточные пробы из 270 | Доля, % | Средняя денежная потеря, б.п. |",
        "| --- | ---: | ---: | ---: |",
    ])
    for key in feed.SIZES:
        item = risk[key]
        lines.append(f"| {key} | {item['loss_months']} | {_fmt(item['loss_share_pct'], places=2)} | {_fmt(item['mean_bp'])} |")
    lines.extend([
        "",
        "Денежная потеря на единицу входящего капитала равна max(0, 1 − A(1 + y)). "
        "Среднее включает месяцы без убытка с нулевым вкладом",
        "",
        f"Разность средних денежных потерь V минус E составляет {_fmt(risk['V_minus_E'], True)} б.п. "
        f"95% интервал при блоке 6 - {_interval(risk['interval'])}",
        "",
        "В вымышленном примере при 100 денежных единицах и продаже акций на 40 единиц "
        "комиссия 10 б.п. уменьшает капитал до 99,96. При y = 0 обе пробы несут "
        "денежную потерю в 4 б.п., а разность потерь и разность роста равны нулю",
        "",
    ])
    lines.extend(_interpretation(result))
    lines.extend([
        "",
        "Сравнение относится к отдельным решениям на данных разработки при условной "
        "доступности выручки в пределах перехода. Годовой риск, фактическое исполнение "
        "и результат на независимой истории остаются UNKNOWN. В таблицах UNKNOWN означает "
        "также закрытую оценку при недостаточной опоре самой величины или ее восстановимой разности",
    ])
    return "\n".join(lines) + "\n"


def _interpretation(result):
    growth, risk = result["growth"], result["downside"]
    point = growth["V_minus_E"]
    delta = _fmt(result["delta_log_bp"])
    finding = {
        "ADVANTAGE": "V выполняет критерий преимущества по росту",
        "DISADVANTAGE": "V выполняет критерий ухудшения роста",
        "NOT_ESTABLISHED": "Критерий преимущества или ухудшения роста не выполнен",
        "UNKNOWN": "Проверка преимущества или ухудшения роста остается UNKNOWN",
    }[growth["assessment"]]
    retained = {
        "CONFIRMED": "Нижняя граница выше −δ, поэтому допустимость потери роста подтверждена отдельно",
        "NOT_ESTABLISHED": "Нижняя граница не выше −δ, поэтому допустимость потери роста не установлена",
        "UNKNOWN": "Допустимость потери роста остается UNKNOWN",
    }[growth["noninferiority"]]
    joint = {
        "CONFIRMED": "Снижение L и допустимость потери роста подтверждены по двум отдельным условиям плана",
        "NOT_ESTABLISHED": "Совместный критерий снижения L без существенной потери роста не выполнен",
        "UNKNOWN": "Проверка совместного критерия снижения L и допустимости потери роста остается UNKNOWN",
    }[result["joint_assessment"]]
    criterion_l = {
        "DECREASE": "Верхняя граница интервала разности L на активных датах ниже нуля",
        "INCREASE": "Нижняя граница интервала разности L на активных датах выше нуля",
        "NOT_ESTABLISHED": "Интервал разности L на активных датах включает ноль",
        "UNKNOWN": "Проверка направления разности L на активных датах остается UNKNOWN",
    }[result["realized_L_assessment"]]
    rows = [f"Ориентир S01 δ равен {delta} логарифмического б.п. за месяц. {finding}. {retained}",
            "", f"{criterion_l}. {joint}"]
    if (growth["assessment"] == "NOT_ESTABLISHED" and point is not None and point < 0
            and growth["simple"] is not None and growth["simple"] < point
            and growth["correction"] > 0 and growth["cost"] > 0
            and growth["intervals"]["6"]["high"] > 0):
        rows.extend([
            "",
            "В точечной оценке меньший простой прирост V перевешивает выигрыш от нелинейной "
            "поправки и меньших расходов. Интервал чистой разницы допускает выигрыш и потерю",
        ])
    direction = {
        "DECREASE": "Интервал разности средних денежных потерь целиком ниже нуля",
        "INCREASE": "Интервал разности средних денежных потерь целиком выше нуля",
        "NOT_ESTABLISHED": "Интервал разности средних денежных потерь включает ноль",
        "UNKNOWN": "Интервальный вывод по разности денежных потерь остается UNKNOWN",
    }[risk["assessment"]]
    return rows + ["", direction]


def _write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    growth, risk = result["growth"], result["downside"]
    unknown = dict(low=None, high=None)
    records = [(key, "net_log_growth", "log_bp", 0, growth[key], unknown) for key in feed.SIZES]
    records.extend(
        ("V_minus_E", name, unit, 0, growth[key], unknown)
        for key, name, unit in (
            ("simple", "simple_return", "bp"),
            ("correction", "nonlinear_correction", "log_bp"),
            ("cost", "cost_contribution", "log_bp"),
        )
    )
    records.extend(("V_minus_E", "net_log_growth", "log_bp", block, growth["V_minus_E"], limits)
                   for block, limits in growth["intervals"].items())
    records.extend((key, "downside", "bp", 0, risk[key]["mean_bp"], unknown) for key in feed.SIZES)
    records.append(("V_minus_E", "downside", "bp", 6, risk["V_minus_E"], risk["interval"]))
    with (out / "metrics.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("key", "metric", "unit", "block_months", "n", "mean", "low", "high"))
        for key, metric, unit, block, mean, limits in records:
            values = (mean, limits["low"], limits["high"])
            writer.writerow((key, metric, unit, block, result["scope"]["months"],
                             *("UNKNOWN" if value is None else value for value in values)))


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    try:
        result = summarize(tuple(feed.walk(data)))
    except FileNotFoundError:
        result = dict(status="UNKNOWN", reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", reason="Нарушена структура, оценка закрытия или сверка результата")
    _write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
