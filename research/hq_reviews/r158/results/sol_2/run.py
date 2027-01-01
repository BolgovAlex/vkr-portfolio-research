"""Проверка фактического роста и публичный выпуск R158"""

from math import expm1
import json
from pathlib import Path
import sys

import numpy as np


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import BLOCKS, UnknownClose, _values, feed, growth
from disclosure import MIN_MONTHS, Release, traces
from r152.feed import block_indices


MAIN = ("robust", "half", "full")
NAMES = dict(robust="robust", half="половина перехода", full="полный переход", hist="порог только по H")


def _r136_reference(rows, samples):
    # Ранее опубликованные величины нужны только для проверки раскрытия разностей
    for control in ("full", "half", "history", "floor"):
        if control in ("full", "half"):
            other = tuple(row["net"][control] for row in rows)
        else:
            other = tuple(feed.mark(feed.package(row, control), row["actual"])["growth"] for row in rows)
        if any(value is None for value in other):
            continue
        vector = np.array([row["net"]["robust"] - value for row, value in zip(rows, other, strict=True)])
        yield vector
        for block, indices in samples.items():
            estimate = feed.interval(vector, block)
            if min(estimate["support"]) >= MIN_MONTHS:
                yield from traces(vector, indices, estimate)
    simple = np.array([expm1(row["net"]["robust"]) - expm1(row["net"]["full"]) for row in rows])
    fee = np.array([row["t"] * (row["turn"]["full"] - row["turn"]["robust"]) for row in rows])
    yield from (simple, fee, simple - fee)


def _public_effects(values, effects, samples, prior):
    release = Release(len(next(iter(values.values()))), prior=prior)
    public = {key: {} for key in feed.CONTROLS}
    for block, indices in samples.items():
        key = str(block)
        for control in feed.CONTROLS:
            estimate = effects[control][key]
            vector = np.asarray(values[control])
            released = None
            if min(estimate["support"]) >= MIN_MONTHS:
                if release.allow(vector, *traces(vector, indices, estimate)):
                    released = {name: estimate[name] for name in ("mean", "low", "high")}
            public[control][key] = released
    return public


def summarize(rows):
    if (len(rows) != 270 or sum(1 for row in rows if row["ready"]) != 205
            or tuple((row["day"], row["end"]) for row in rows)
            != tuple(zip(feed.DAYS[:-1], feed.DAYS[1:], strict=True))):
        raise ValueError("Календарь проб")
    report = growth(rows)
    samples = {block: block_indices(len(rows), block) for block in BLOCKS}
    effects = _public_effects(_values(rows), report["effects"], samples, _r136_reference(rows, samples))
    return dict(status="OK", result=dict(effects=effects, price=report["price"]))


def _fmt(value):
    return f"{value * 10_000:+.3f}".replace(".", ",")


def _interval(bound):
    if bound is None:
        return "UNKNOWN"
    return f"от {_fmt(bound['low'])} до {_fmt(bound['high'])}"


def _loss_test(estimate):
    if estimate is None:
        return "UNKNOWN"
    return "подтверждена" if estimate["low"] > -feed.DELTA else "не установлена"


def _gain_test(estimate):
    if estimate is None:
        return "UNKNOWN"
    return "подтверждено" if estimate["mean"] >= feed.DELTA and estimate["low"] > 0 else "не установлено"


def section(result):
    title = "# Чистый рост после сокращения оборота"
    if result["status"] != "OK":
        return f"{title}\n\n**{result['status']}** - {result['reason']}\n"

    effects, price = (result["result"][key] for key in ("effects", "price"))
    delta = f"{feed.DELTA * 10_000:.3f}".replace(".", ",")
    lines = [
        title,
        "",
        "На 270 месячных переходах США от декабря 1996 года до июня 2019 года правила "
        "начинают каждую пробу с одного сохраненного состояния исторического Келли H, "
        "полученного при комиссии 3 б.п. на сторону. Комиссия текущего пакета составляет "
        "10 б.п. на сторону. Правило joint берет "
        "минимальную долю перехода, при которой оба прогноза допускают потерю не больше δ "
        "относительно полного перехода. Правило hist использует то же условие только по H. "
        "Robust - прежнее двухпрогнозное правило R136",
        "",
        "Чистый лог-рост считается после комиссии и обязательных выходов. Все 270 проб "
        "входят в среднее и круговой блочный бутстрэп, в том числе 65 месяцев без допуска "
        "и случаи с одинаковыми пакетами. Пропущенная оценка положительной позиции "
        "делает общий результат UNKNOWN",
        "",
        "| Контроль | Чистый эффект joint минус контроль, б.п. | 95% интервал, блок 6 | Блок 3 | Блок 12 | Допустимость потери роста |",
        "| --- | ---: | --- | --- | --- | --- |",
    ]
    for control, item in effects.items():
        main = item["6"]
        center = "UNKNOWN" if main is None else _fmt(main["mean"])
        limits = " | ".join(_interval(item[str(block)]) for block in BLOCKS)
        loss = _loss_test(main) if control in MAIN else "контроль вклада B"
        lines.append(f"| {NAMES[control]} | {center} | {limits} | {loss} |")
    lines.extend([
        "",
        f"Ориентир S01 равен {delta} логарифмического б.п. в месяц. "
        "Потеря роста допустима по критерию опыта, если нижняя граница основного "
        "интервала строго выше −δ. Для вывода об экономии при этом допуске отдельно "
        "требуется отрицательная верхняя граница интервала оборота во всех трех сравнениях",
        "",
        "| Контроль | Ценовой выигрыш исчез после комиссии | Экономия покрыла ценовой проигрыш |",
        "| --- | ---: | ---: |",
    ])
    for control, item in price.items():
        lines.append(f"| {NAMES[control]} | {item['lost']} | {item['saved']} |")
    lines.extend([
        "",
        "Разность простых множителей складывается из ценового вклада и экономии комиссии "
        "на покупках и продажах. Для ее знака и знака ценового вклада разность по модулю "
        "не выше 10⁻¹⁰ считается нулем",
        "",
    ])
    lines.append(
        "Для вывода о вкладе B нужно подтвердить преимущество перед правилом с одним H "
        "и перед половиной перехода. В каждом сравнении требуются среднее не ниже δ "
        "и нижняя граница выше нуля"
    )
    lines.extend(_findings(effects))
    lines.extend([
        "",
        "Расчет описывает отдельные решения на прежних состояниях H при условном зачете "
        "выручки в пределах пробы. Доходность связанной стратегии, ее годовой риск "
        "и независимая проверка остаются UNKNOWN. В таблице UNKNOWN означает недостаточную "
        "опору самой оценки или ее восстанавливаемой разности",
    ])
    return "\n".join(lines) + "\n"


def _findings(effects):
    accepted = sum(_loss_test(effects[control]["6"]) == "подтверждена" for control in MAIN)
    lines = ["", f"Условие допустимой потери роста подтверждено в {accepted} из трех основных сравнений"]
    half = effects["half"]["6"]
    hist = effects["hist"]["6"]
    if half is not None and half["mean"] < feed.DELTA and half["low"] <= 0 <= half["high"]:
        lines.extend(["", "Против половины перехода среднее ниже δ, а основной интервал включает ноль"])
    lines.append(f"Практически значимое преимущество перед половиной перехода {_gain_test(half)}")
    if hist is None:
        lines.append("Сравнение с порогом только по H остается UNKNOWN по правилам опоры")
    else:
        lines.append(f"Практически значимое преимущество перед порогом только по H {_gain_test(hist)}")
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
            result = dict(status="UNKNOWN", result={}, reason="Нет оценки положительной позиции")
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
