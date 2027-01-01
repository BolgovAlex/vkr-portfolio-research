"""Открытый выпуск проверки выбора доли по месяцам"""

import json
from pathlib import Path
import sys

import numpy as np


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CONTROLS, UnknownClose, _differences, feed, growth
from disclosure import MIN_MONTHS, OracleSupport, Release, fixed_repeats, traces


DIRECTIONS = dict(more="выше", less="ниже", same="равен")
ASSESSMENTS = {
    "ADVANTAGE": "преимущество joint",
    "CONTROL_ADVANTAGE": "преимущество контроля",
    "CLOSE": "практическое равенство",
    "INCONCLUSIVE": "вывод неопределенный",
    "UNKNOWN": "UNKNOWN",
}


def _prior_growth(rows, samples):
    # Следы сопоставимых уже выпущенных средних и границ R158 и R136
    def log_at(fractions):
        return np.log(a + np.asarray(fractions) * move)

    a = np.array([row["a"] for row in rows])
    move = np.array([row["b"] - row["a"] for row in rows])
    joint = np.array([row["net"]["joint"] for row in rows])
    full, half = log_at(1), log_at(.5)
    robust = log_at([feed.prior.line.choose(row["dh"], row["db"])["robust"] for row in rows])
    for vector in (joint - robust, joint - full, joint - half, robust - full, robust - half):
        yield vector
        for block, indices in samples.items():
            estimate = feed.interval(vector, block)
            if min(estimate["support"]) >= MIN_MONTHS:
                yield from traces(vector[indices], indices, estimate)


def _cost_references(rows):
    # Только вклады для проверки совместного выпуска границ переменных затрат
    slope = np.array([
        feed.execution(row, "joint").execution_slope - feed.execution(row, "fixed").execution_slope
        for row in rows
    ])
    ordered = np.argsort(slope, kind="stable")
    low = .0001 * slope
    high = low.copy()
    low[ordered[:27]] += .0009 * slope[ordered[:27]]
    high[ordered[-27:]] += .0009 * slope[ordered[-27:]]
    return low, high, high - low


def _public(rows, estimates, samples, release):
    vectors = {key: np.asarray(_differences(rows, key)) for key in CONTROLS}
    out = {control: {} for control in CONTROLS}
    for block, indices in samples.items():
        key = str(block)
        for control in CONTROLS:
            estimate = estimates[control][key]
            record = None
            if min(estimate["support"]) >= MIN_MONTHS:
                values = vectors[control]
                repeats = fixed_repeats(rows, indices) if control == "fixed" else values[indices]
                if release.allow(values, *traces(repeats, indices, estimate)):
                    record = {field: estimate[field] for field in ("mean", "low", "high")}
            out[control][key] = record
    return out


def summarize(rows):
    if (len(rows) != 270 or sum(1 for row in rows if row["ready"]) != 205
            or sum(1 for row in rows if row["d"] > 0) != 131
            or tuple((row["day"], row["end"]) for row in rows)
            != tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))):
        raise ValueError("Календарь проб")
    estimates = growth(rows)
    samples = {block: feed.block_indices(len(rows), block) for block in feed.BLOCKS}
    prior = (*_prior_growth(rows, samples), *_cost_references(rows))
    release = Release(len(rows), prior=prior, oracle=OracleSupport(rows))
    result = _public(rows, estimates, samples, release)
    result["signs"] = estimates["signs"]
    return dict(status="OK", result=result)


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


def _overall(fixed, past):
    if fixed == past and fixed in ("ADVANTAGE", "CONTROL_ADVANTAGE", "CLOSE"):
        return fixed
    if "UNKNOWN" in (fixed, past):
        return "UNKNOWN"
    return "INCONCLUSIVE"


def _fmt(number):
    return f"{10_000 * number:+.3f}".replace(".", ",")


def _interval(bound):
    if bound is None:
        return "UNKNOWN"
    return f"от {_fmt(bound['low'])} до {_fmt(bound['high'])}"


def section(report):
    title = "# Чистый рост при выборе месяца для сделки"
    if report["status"] != "OK":
        return f"{title}\n\n**{report['status']}** - {report['reason']}\n"

    result = report["result"]
    lines = [
        title,
        "",
        "На 270 месячных переходах США от декабря 1996 года до июня 2019 года правила "
        "начинают каждую пробу с одного сохраненного состояния исторического Келли. "
        "Исходный счет получен при комиссии 3 б.п. на сторону, текущий пакет оплачивается "
        "по 10 б.п. на сторону. На 131 дате переменная часть сделки положительна. Остальные "
        "месяцы входят в среднее с общим для правил результатом",
        "",
        "Fixed использует одну долю, которая уравнивает суммарный оборот с joint. "
        "Для ее расчета нужны заявки по всему календарю, включая более поздние сигналы. "
        "Реализованные закрытия на эту долю не влияют. Поэтому fixed проверяет выбор месяца "
        "при одной сумме нормированного оборота и комиссии. Past рассчитывает долю "
        "только по более ранним сигналам, и его суммарный оборот может отличаться",
        "",
        "В каждой пробе сначала интерполируется множитель капитала после комиссии, "
        "затем берется логарифм. В вымышленном примере при множителях 1 и 2 полудоля "
        "дает ln(1,5), тогда как среднее двух логарифмов равно ln(√2)",
        "",
        "| Контроль | Joint минус контроль, логарифмические б.п. в месяц | 95% интервал, блок 6 | Блок 3 | Блок 12 | Вывод, блок 6 |",
        "| --- | ---: | --- | --- | --- | --- |",
    ]
    for control in CONTROLS:
        intervals = result[control]
        primary = intervals["6"]
        center = "UNKNOWN" if primary is None else _fmt(primary["mean"])
        limits = " | ".join(_interval(intervals[str(block)]) for block in feed.BLOCKS)
        lines.append(f"| {control} | {center} | {limits} | {ASSESSMENTS[_assessment(primary)]} |")
    delta = f"{feed.DELTA * 10_000:.3f}".replace(".", ",")
    lines.extend([
        "",
        f"Порог δ равен {delta} логарифмического б.п. в месяц. Преимущество joint требует "
        "среднего не ниже δ и нижней границы выше нуля в обоих сравнениях. Практическое "
        "равенство требует, чтобы оба интервала целиком лежали внутри (−δ, +δ)",
        "",
        "Для fixed постоянная доля рассчитывается заново в каждом из 10 000 круговых "
        "повторов с учетом кратности отобранных месяцев. Для past повторяются готовые "
        "пары. Основной блок - шесть месяцев, блоки 3 и 12 проверяют чувствительность",
        "",
        "Например, для двух вымышленных месяцев с переменной частью 1 и 3 п.п. капитала "
        "и долями joint 0 и 1 постоянная доля равна 3/4. В повторе из одних копий первого месяца "
        "она равна нулю. Заморозка 3/4 добавила бы оборот в этом повторе",
        "",
        "| Оборот joint относительно fixed | Рост выше | Рост ниже | Рост равен |",
        "| --- | ---: | ---: | ---: |",
    ])
    for key, counts in result["signs"].items():
        lines.append(f"| {DIRECTIONS[key]} | {counts['better']} | {counts['worse']} | {counts['equal']} |")
    lines.extend([
        "",
        "Таблица включает все 270 проб. Направления обоих изменений считаются по порогу 10⁻¹⁰",
        "",
    ])
    lines.extend(_findings(result))
    lines.extend([
        "",
        "Вывод относится к разовым решениям с условным зачетом выручки на данных разработки. "
        "Равенство оборота относится к сумме долей входящего капитала. "
        "Годовой риск, реальное исполнение и перенос на независимый период остаются UNKNOWN. "
        "В таблице интервалов UNKNOWN означает недостаточную опору самой оценки или ее восстановимой разности",
    ])
    return "\n".join(lines) + "\n"


def _findings(result):
    by_block = {block: _overall(*(_assessment(result[key][str(block)]) for key in CONTROLS))
                for block in feed.BLOCKS}
    main = {
        "ADVANTAGE": "Преимущество joint подтверждено против обоих контролей",
        "CONTROL_ADVANTAGE": "Оба контроля имеют подтвержденное преимущество",
        "CLOSE": "По чистому росту подтверждено практическое равенство с обоими контролями",
        "INCONCLUSIVE": "Общий вывод о преимуществе или практическом равенстве не установлен",
        "UNKNOWN": "Общий вывод по росту остается UNKNOWN",
    }[by_block[6]]
    lines = [main]
    if by_block[3] == by_block[6] == by_block[12] != "UNKNOWN":
        lines.append("При блоках 3 и 12 итоговая классификация сохраняется")
    else:
        lines.append(f"При блоке 3 - {ASSESSMENTS[by_block[3]]}, при блоке 12 - {ASSESSMENTS[by_block[12]]}")
    more, less = (result["signs"][key] for key in ("more", "less"))
    if (more["better"] > more["worse"] > 0 and less["worse"] > less["better"] > 0):
        lines.extend([
            "",
            "При большем обороте joint выигрыш встречается немного чаще ухудшения, "
            "при меньшем обороте соотношение обратное. Частоты описывают знак по месяцам, "
            "а парный интервал учитывает и величину результата",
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
            result = dict(status="UNKNOWN", result={}, reason="Нет оценки положительной позиции или конца отрезка")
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
