"""Открытая оценка последующего роста C с проверкой раскрытия"""

from math import fsum, isfinite, log, log1p
import json
from pathlib import Path
import sys

import numpy as np


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import BLOCKS, CONTROLS, UnknownClose, feed, growth
from disclosure import MIN_MONTHS, Release, traces
from r152.feed import block_indices


OLD = ("U", "H", "B")
LABELS = {
    "ADVANTAGE": "преимущество C",
    "CONTROL_ADVANTAGE": "преимущество контроля",
    "CLOSE": "практическое равенство",
    "INCONCLUSIVE": "вывод неопределенный",
    "UNKNOWN": "UNKNOWN",
}


def _closed(row):
    a = row["A"]
    if row["rho_pct"] != 0 or row["slip_bp"] != 0 or row["a"] != .001 or row["b"] != .001:
        raise ValueError("Условия основной пробы")
    if not 0 < a <= 1 or abs(a - (1 - row["a"] * row["budget"] - row["b"] * row["sales"])) > feed.EPS:
        raise ValueError("Баланс расходов")
    actual = row["actual"]
    if any(v is None for v in actual):
        raise UnknownClose("Нет оценки закрытия")
    if any(not isfinite(v) or v < -1 for v in actual):
        raise ValueError("Исход в окне")
    size = fsum(row["hold"]) + row["budget"]
    simple, correction, risk = {}, {}, {}
    for key in feed.RULES:
        if abs(fsum(row["p"][key]) - row["budget"]) > feed.EPS or abs(fsum(row["x"][key]) - size) > feed.EPS:
            raise ValueError("Общий номинал покупок и позиций")
        y = feed.old.change(row["x"][key], actual) / a
        if not isfinite(y) or y <= -1:
            raise ValueError("Множитель закрытия")
        value = row["net"][key]
        if value is None:
            raise UnknownClose("Нет оценки закрытия")
        if not isfinite(value) or abs(value - (log(a) + log1p(y))) > feed.EPS:
            raise ValueError("Сверка чистого роста")
        if not row["ready"] and (row["p"][key] or y != 0):
            raise ValueError("Денежный месяц")
        simple[key] = y
        correction[key] = -feed.old.loss(y)
        risk[key] = max(0.0, 1 - a * (1 + y))
    return dict(net=row["net"], simple=simple, correction=correction, risk=risk)


def _vectors(rows):
    closed = tuple(map(_closed, rows))
    return {
        label: {k: np.array([item[label][k] for item in closed]) for k in feed.RULES}
        for label in closed[0]
    }


def _r154_reference(groups, samples):
    """Те же три закрытых пакета и опубликованные парные моменты R154"""
    for key in OLD:
        yield groups["net"][key]
        yield groups["risk"][key]
    for left, right in (("B", "H"), ("B", "U"), ("H", "U")):
        for label, series in groups.items():
            vector = series[left] - series[right]
            yield vector
            lengths = BLOCKS if label == "net" else (6,) if label == "risk" else ()
            for block in lengths:
                stage = feed.interval(vector, block)
                if min(stage["support"]) >= MIN_MONTHS:
                    yield from traces(vector, samples[block], stage)


def _historical_bounds(rows, net):
    """Проверка опоры относительно прежних границ с известным исходом"""
    # Уже подготовленные пакеты дают внутренние оценки. Перенос всей суммы
    # по крайним доходностям дает внешние оценки без построения заявок
    outer_low, outer_high = [], []
    for row in rows:
        center = row["A"] + feed.old.change(row["hold"], row["actual"])
        returns = [r for d, r in zip(row["caps"], row["actual"], strict=True) if d > 0]
        outer_low.append(log(center + row["budget"] * min(returns, default=0)))
        outer_high.append(log(center + row["budget"] * max(returns, default=0)))
    inner_low, inner_high = np.min(tuple(net.values()), axis=0), np.max(tuple(net.values()), axis=0)
    outer_low, outer_high = np.asarray(outer_low), np.asarray(outer_high)

    def enough(data):
        for anchor in OLD:
            for sign in (-1, 1):
                target = net[anchor] + sign * data
                below = (target - inner_low > feed.EPS) | (outer_low - target > feed.EPS)
                above = (inner_high - target > feed.EPS) | (target - outer_high > feed.EPS)
                if min(np.count_nonzero(below), np.count_nonzero(above)) < MIN_MONTHS:
                    return False
        return True

    return enough


def _release(report, groups, samples, guard):
    net = groups["net"]
    results = {
        key: dict(changed=report[key]["changed"], signs=report[key]["signs"], intervals={})
        for key in CONTROLS
    }
    decomposition = {}
    for block, indices in samples.items():
        key = str(block)
        for control in CONTROLS:
            estimate = report[control]["intervals"][key]
            values = net["C"] - net[control]
            public = None
            if min(estimate["support"]) >= MIN_MONTHS and guard.allow(values, *traces(values, indices, estimate)):
                public = {field: estimate[field] for field in ("mean", "low", "high")}
            results[control]["intervals"][key] = public
    for control in CONTROLS:
        simple = groups["simple"]["C"] - groups["simple"][control]
        correction = groups["correction"]["C"] - groups["correction"][control]
        if np.any(np.abs((net["C"] - net[control]) - simple - correction) > feed.EPS):
            raise ValueError("Разложение чистого роста")
        decomposition[control] = None
        if results[control]["intervals"]["6"] is not None and guard.allow(simple, correction):
            decomposition[control] = dict(simple=fsum(simple) / len(simple), correction=fsum(correction) / len(correction))
    return results, decomposition


def summarize(rows):
    if (len(rows) != 270 or sum(1 for row in rows if row["ready"]) != 205
            or tuple((row["day"], row["end"]) for row in rows)
            != tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))):
        raise ValueError("Календарь проб")
    groups = _vectors(rows)
    report = growth(rows)
    samples = {block: block_indices(len(rows), block) for block in BLOCKS}
    prior = tuple(_r154_reference(groups, samples))
    bridges = tuple(series[key] - series["U"] for label, series in groups.items()
                    for key in ("H", "B") if label != "risk")
    guard = Release(len(rows), prior=prior, bridges=bridges, oracle=_historical_bounds(rows, groups["net"]))
    results, decomposition = _release(report, groups, samples, guard)
    return dict(status="OK", result=results, decomposition=decomposition)


def _assessment(estimate):
    if estimate is None:
        return "UNKNOWN"
    delta = feed.DELTA
    if estimate["mean"] >= delta and estimate["low"] > 0:
        return "ADVANTAGE"
    if estimate["mean"] <= -delta and estimate["high"] < 0:
        return "CONTROL_ADVANTAGE"
    if -delta < estimate["low"] and estimate["high"] < delta:
        return "CLOSE"
    return "INCONCLUSIVE"


def _overall(first, second):
    if first == second and first in ("ADVANTAGE", "CONTROL_ADVANTAGE", "CLOSE"):
        return first
    return "UNKNOWN" if "UNKNOWN" in (first, second) else "INCONCLUSIVE"


def _fmt(number):
    return f"{10_000 * number:+.3f}".replace(".", ",")


def _interval(bound):
    if bound is None:
        return "UNKNOWN"
    return f"от {_fmt(bound['low'])} до {_fmt(bound['high'])}"


def section(report):
    title = "# Чистый рост компромиссного распределения покупок"
    if report["status"] != "OK":
        return f"{title}\n\n**{report['status']}** - {report['reason']}\n"

    result, decomposition = (report[key] for key in ("result", "decomposition"))
    lines = [
        title,
        "",
        "На 270 месячных переходах США от декабря 1996 года до июня 2019 года "
        "компромисс C сопоставляется с пропорциональными покупками U и собственным "
        "оптимумом исторического прогноза XH. Входящая позиция M получена при комиссии "
        "3 б.п. на сторону. В базовой пробе комиссия составляет 10 б.п. на сторону, "
        "покупки оплачиваются только из свободных денег",
        "",
        "На каждой дате совпадают продажи, общий бюджет покупок, доля акций и прямые расходы. "
        "Состав покупок задается до закрытия. Оценка включает 65 денежных месяцев, одинаковые "
        "решения и случаи, где C остается диагностическим компромиссом при несовместимых требованиях",
        "",
        "| Контроль | C минус контроль, логарифмические б.п. в месяц | 95% интервал, блок 6 | Блок 3 | Блок 12 | Вывод, блок 6 |",
        "| --- | ---: | --- | --- | --- | --- |",
    ]
    for control, item in result.items():
        main = item["intervals"]["6"]
        center = "UNKNOWN" if main is None else _fmt(main["mean"])
        limits = " | ".join(_interval(item["intervals"][str(block)]) for block in BLOCKS)
        lines.append(f"| {control} | {center} | {limits} | {LABELS[_assessment(main)]} |")
    delta = f"{feed.DELTA * 10_000:.3f}".replace(".", ",")
    lines.extend([
        "",
        f"Ориентир δ равен {delta} логарифмического б.п. в месяц. Для преимущества C "
        "нужны среднее не ниже δ и нижняя граница выше нуля в обоих сравнениях. "
        "Практическое равенство требует строгого попадания обоих интервалов в (−δ, +δ). "
        "Основной блок - шесть месяцев, всего 10 000 общих круговых выборок по календарю",
        "",
        "| Контроль | Покупки изменились | Покупки совпали | Рост выше | Рост ниже | Рост равен |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for key, item in result.items():
        changed, signs = item["changed"], item["signs"]
        lines.append(f"| {key} | {changed} | {270 - changed} | {signs['positive']} | {signs['negative']} | {signs['zero']} |")
    lines.extend([
        "",
        "Прирост и изменения покупок сравниваются с численным допуском 10⁻¹⁰. Счет побед "
        "характеризует частоту, средний эффект учитывает размер выигрышей и проигрышей",
        "",
        "| Контроль | Вклад простого прироста, б.п. | Вклад −L, логарифмические б.п. |",
        "| --- | ---: | ---: |",
    ])
    for control, item in decomposition.items():
        simple, correction = ("UNKNOWN", "UNKNOWN") if item is None else (_fmt(item["simple"]), _fmt(item["correction"]))
        lines.append(f"| {control} | {simple} | {correction} |")
    lines.extend([
        "",
        "Пусть y - простой прирост на капитал после оплаты A, L(y) = y − ln(1 + y). "
        "Разность ln A равна нулю вследствие общей комиссии. Поэтому чистый эффект "
        "равен разности y плюс разность −L(y)",
        "",
    ])
    lines.extend(_findings(result, decomposition))
    lines.extend([
        "",
        "Вывод относится к отдельным решениям с дробными номиналами на данных разработки. "
        "Реальное исполнение, продолжение счета и годовой риск остаются UNKNOWN. "
        "UNKNOWN в таблице означает недостаточную опору величины или ее восстановимой разности",
    ])
    return "\n".join(lines) + "\n"


def _findings(result, decomposition):
    decisions = {block: _overall(*(_assessment(result[key]["intervals"][str(block)]) for key in CONTROLS))
                 for block in BLOCKS}
    message = {
        "ADVANTAGE": "Преимущество C подтверждено перед обоими контролями",
        "CONTROL_ADVANTAGE": "Оба контроля имеют подтвержденное преимущество",
        "CLOSE": "Практическое равенство роста подтверждено с обоими контролями",
        "INCONCLUSIVE": "Общий критерий преимущества или практического равенства не выполнен",
        "UNKNOWN": "Общий вывод по двум сравнениям остается UNKNOWN",
    }[decisions[6]]
    lines = [message]
    if decisions[3] == decisions[6] == decisions[12] != "UNKNOWN":
        lines.append("При блоках 3 и 12 общая классификация сохраняется")
    else:
        lines.append(f"При блоке 3 - {LABELS[decisions[3]]}, при блоке 12 - {LABELS[decisions[12]]}")
    u, xh = (result[key]["intervals"]["6"] for key in CONTROLS)
    if _assessment(xh) == "CLOSE" and u is not None and u["low"] <= -feed.DELTA and u["high"] >= 0:
        lines.extend([
            "",
            "Интервал против XH целиком в полосе практического равенства. Интервал против "
            "U включает ноль и выходит за нижнюю границу полосы. Поэтому для общего вывода "
            "сравнения с одним XH недостаточно",
        ])
    if all(item is not None and item["simple"] < item["correction"] < 0
           for item in decomposition.values()):
        lines.extend([
            "",
            "Отрицательные точечные разрывы в обоих сравнениях определяет меньший простой "
            "прирост C. Нелинейная поправка дополнительно уменьшает оценки, но ее вклад "
            "меньше по модулю",
        ])
    return lines


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    try:
        rows = feed.panel(data, with_close=True)
        result = summarize(rows)
    except FileNotFoundError:
        result = dict(status="UNKNOWN", result={}, reason="Недоступен закрепленный вход")
    except ValueError as exc:
        if isinstance(exc, UnknownClose) or str(exc) == "UNKNOWN исход":
            result = dict(status="UNKNOWN", result={}, reason="Нет оценки закрытия")
        else:
            result = dict(status="STOP", result={}, reason="Нарушена структура, оценка или календарь")
    except (ArithmeticError, KeyError, TypeError, StopIteration, RuntimeError):
        result = dict(status="STOP", result={}, reason="Нарушена структура, оценка или календарь")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
