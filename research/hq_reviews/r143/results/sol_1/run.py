"""Основное сравнение направлений на одном календаре"""

from collections import Counter
import csv
import json
from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from r143 import feed
from api import PAIRS, block_indices, bounds, contrast, log_returns
from publication import EPS, MIN_SUPPORT, disclose, support


BLOCKS = (6, 3, 12)
REV = "758f68eccc1d1aaad0a07a5b2ac903feba03ef24"


class StudyStop(ValueError):
    """Причина остановки для открытой сводки"""


def verify(ok, reason):
    if not ok:
        raise StudyStop(reason)


def movement(row, prefix):
    return fsum(row["groups"][f"{prefix}{side}"]["moved"] for side in ("buy", "sell"))


def census(rows):
    scope = dict(months=len(rows), ready=sum(r["ready"] for r in rows), matched=0, material=0)
    stats = {"matched": Counter(), "dust": Counter()}
    for row in rows:
        for prefix, label in (("", "matched"), ("dust_", "dust")):
            h, e = (row["goals"][f"{prefix}{name}"] for name in ("hist", "equal"))
            difference = fsum(abs(a - b) for a, b in zip(h, e, strict=True)) / 2
            moved = movement(row, prefix)
            d = stats[label]
            d.update(dict(
                transferred=int(moved > 0),
                transferred_material=int(moved > EPS),
                distinct=int(difference > 0),
                distinct_material=int(difference > EPS),
                same_despite_transfer=int(moved > 0 and difference == 0),
                not_distinct_material_with_transfer=int(moved > EPS and difference <= EPS),
                different_growth=int(row["g"][f"{prefix}hist"] != row["g"][f"{prefix}equal"]),
            ))
            verify(difference != 0 or row["g"][f"{prefix}hist"] == row["g"][f"{prefix}equal"],
                   "Одинаковые цели имеют разные исходы")
            verify(difference <= 0 or moved > 0, "Разные цели без общего переноса")
    scope["matched"] = stats["matched"]["transferred"]
    scope["material"] = stats["matched"]["transferred_material"]
    verify(scope["months"] == 270 and scope["ready"] == 205, "Нарушена общая календарная поддержка")
    return scope, {key: dict(value) for key, value in stats.items()}


def criterion(mean, low, high):
    if mean >= feed.DELTA and low > 0:
        return "PASS"
    if high < feed.DELTA:
        return "BELOW_THRESHOLD"
    return "UNKNOWN"


def joint(states):
    if all(state == "PASS" for state in states):
        return "PASS"
    if "BELOW_THRESHOLD" in states:
        return "BELOW_THRESHOLD"
    return "UNKNOWN"


def table(rows):
    logs = log_returns(rows, feed.ARMS)
    series = {pair: contrast(logs, *pair) for pair in PAIRS}
    means = {pair: fsum(values) / len(values) for pair, values in series.items()}
    groups = {(pair, "mean"): (values,) for pair, values in series.items()}
    intervals, states = {}, {}
    for length in BLOCKS:
        indices = block_indices(len(rows), length)
        for pair, values in series.items():
            endpoints, witnesses = bounds(values, indices)
            verify(all(abs(fsum(v) / len(rows) - end) <= 1e-14
                       for v, end in zip(witnesses, endpoints, strict=True)),
                   "Граница не сходится с блоками")
            intervals[pair, length] = endpoints
            groups[pair, length] = witnesses
            states[pair, length] = criterion(means[pair], *endpoints)

    visible = disclose(groups, [row["ready"] for row in rows])
    summary = {}
    output = []
    for arm, control in PAIRS:
        pair = arm, control
        series_sign = "positive" if means[pair] > 0 else "negative" if means[pair] < 0 else "zero"
        mean = f"{10000 * means[pair]:.6f}" if (pair, "mean") in visible else "WITHHELD"
        for length in BLOCKS:
            low, high = intervals[pair, length]
            support_low, support_high = (
                sum(abs(d) > EPS and abs(v) > EPS for d, v in zip(series[pair], witness, strict=True))
                for witness in groups[pair, length]
            )
            interval_visible = (pair, length) in visible and min(support_low, support_high) >= MIN_SUPPORT
            row = dict(
                arm=arm, control=control, block=length, n=len(rows), mean_bp=mean, mean_sign=series_sign,
                low_bp=f"{10000 * low:.6f}" if interval_visible else "WITHHELD",
                high_bp=f"{10000 * high:.6f}" if interval_visible else "WITHHELD",
                nonzero_months=support(series[pair]), low_support=support_low, high_support=support_high,
                material_sign_positive=sum(d > EPS for d in series[pair]),
                material_sign_negative=sum(d < -EPS for d in series[pair]),
                criterion=states[pair, length],
            )
            output.append(row)
    for length in BLOCKS:
        summary[str(length)] = dict(
            main=joint([states[("hist", c), length] for c in ("equal", "base")]),
            dust=joint([states[("dust_hist", c), length] for c in ("dust_equal", "base")]),
            full=states[("full", "base"), length],
        )
    return output, summary


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(scope, opportunity, rows, decisions):
    def ru(value):
        return "ограничено" if value == "WITHHELD" else value.replace(".", ",")

    def interval(r):
        if r["low_bp"] == "WITHHELD":
            return "ограничено"
        return f"от {ru(r['low_bp'])} до {ru(r['high_bp'])}"

    def description(state):
        return {"PASS": "критерий выполнен", "BELOW_THRESHOLD": "интервал ниже порога",
                "UNKNOWN": "подтверждения нет"}[state]

    indexed = {(r["arm"], r["control"], r["block"]): r for r in rows}
    lines = []
    for a, b in PAIRS:
        source = indexed[a, b, 6]
        cells = (f"{a} − {b}", ru(source["mean_bp"]), *(interval(indexed[a, b, size]) for size in (3, 6, 12)),
                 source["nonzero_months"], description(source["criterion"]))
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    equal, base = indexed["hist", "equal", 6], indexed["hist", "base", 6]
    dust = indexed["dust_hist", "dust_equal", 6]
    main_state, dust_state = (decisions["6"][key] for key in ("main", "dust"))
    if main_state == "PASS":
        answer = "Направление к историческим пропорциям проходит предварительный критерий на обоих контролях"
    else:
        answer = "Направление к историческим пропорциям осталось на этапе локальной диагностики"
    head = ""
    if equal["mean_bp"] != "WITHHELD" and base["mean_bp"] != "WITHHELD":
        head = (f"Оценка hist относительно equal составляет {ru(equal['mean_bp'])} логарифмического б.п., "
                f"относительно исходного пакета B - {ru(base['mean_bp'])} б.п")
    if all(indexed["hist", "equal", size]["high_bp"] != "WITHHELD" for size in BLOCKS) and all(
        indexed["hist", "equal", size]["criterion"] == "BELOW_THRESHOLD" for size in BLOCKS
    ):
        upper = max(float(indexed["hist", "equal", size]["high_bp"]) for size in BLOCKS)
        head += (". " if head else "") + (
            f"Наибольшая верхняя граница среди трех длин блока равна {ru(f'{upper:.3f}')} б.п. "
            f"и лежит ниже практического порога"
        )
    d, q = opportunity["matched"], opportunity["dust"]
    required = ""
    if d["distinct"] >= MIN_SUPPORT:
        need = f"{10000 * feed.DELTA * scope['months'] / d['distinct']:.3f}"
        required = (
            f"Для достижения календарного порога при нулевом эффекте одинаковых целей средний "
            f"эффект на {d['distinct']} датах с разными целями должен составить не менее "
            f"{ru(need)} б.п."
        ).rstrip(".")
    if equal["mean_sign"] == dust["mean_sign"]:
        dust_sign = "Знак среднего hist против equal сохраняется после отсечки"
    else:
        dust_sign = "Отсечка меняет знак среднего hist против equal"
    if main_state == dust_state:
        dust_decision = "решение по двум контролям сохраняется"
    else:
        dust_decision = "решение по двум контролям меняется"
    dust_interpretation = ""
    n = scope["months"]
    k = int(dust["nonzero_months"])
    if k >= MIN_SUPPORT and dust["mean_bp"] != "WITHHELD" and dust["low_bp"] != "WITHHELD":
        need = 10000 * (n * feed.DELTA - (n - k) * EPS) / k
        dust_interpretation = (
            f"У dust_hist против dust_equal интервал при блоке шесть месяцев {interval(dust)} б.п. "
            f"Число месяцев с вкладом выше допуска равно {k}. Для достижения календарного порога "
            f"средний вклад этих месяцев должен быть не ниже {ru(f'{need:.3f}')} б.п., "
            f"даже если остальные дают максимальный вклад в пределах допуска"
        )
    full = indexed["full", "base", 6]
    full_interpretation = ""
    if full["mean_bp"] != "WITHHELD" and full["low_bp"] != "WITHHELD":
        full_interpretation = (
            f"Средний эффект full против base равен {ru(full['mean_bp'])} б.п. "
            f"с интервалом {interval(full)} б.п."
        ).rstrip(".")
    threshold = ru(f"{10000 * feed.DELTA:.3f}")
    return f"""# Перераспределение сделок при неизменном обороте

{answer}

{head}

В расчете {scope['months']} разовых проб до закрытия в июне 2019 года, включая {scope['months'] - scope['ready']} денежных месяцев. Каждая проба начинается с прежнего состояния счета B. В основном сравнении hist и equal перемещают одинаковый номинал отдельно внутри покупок и продаж, сохраняя общее вложение и прямую комиссию. Hist берет пропорции исторического Келли, equal - равные веса внутри той же группы. Base сохраняет исходный пакет B

## Парные эффекты и интервалы

В каждом месяце измеряется ln(Gₐ) − ln(Gᵦ). Знаменатель средней - все {scope['months']} переходов, включая нулевые. Для 95% интервалов использованы 10 000 круговых блочных выборок. Длина основного блока шесть месяцев, длины три и двенадцать заданы для проверки чувствительности. На каждой длине все пары используют общие начальные индексы. Порог практической важности равен {threshold} логарифмического б.п. в месяц. Для вывода в пользу hist нужны среднее не ниже порога и нижняя граница выше нуля в сравнении с каждым из двух контролей

| Сравнение | Среднее, б.п. | Блок 3, б.п. | Блок 6, б.п. | Блок 12, б.п. | Месяцев ненулевого вклада | Итог, блок 6 |
|---|---:|---|---|---|---:|---|
{chr(10).join(lines)}

## Когда направления можно различить

Строго положительный объем общего переноса есть в {scope['matched']} пробах, объем выше 10⁻¹⁰ входящего капитала - в {scope['material']}. У {d['same_despite_transfer']} проб с положительным переносом цели hist и equal совпадают точно. Различны {d['distinct']} целей по датам, в том числе {d['distinct_material']} выше допуска по половине суммы модулей разностей долей. В {d['not_distinct_material_with_transfer']} пробах с переносом выше допуска разность целей остается в пределах этого допуска. Численный остаток не устанавливает возможность поставить отдельную заявку

Одинаковые цели и расходы дают ровно один исход. {required}

На вымышленной дате B планирует доли 6,25% и 3,125%, а ориентир H меняет их местами. У равномерного ориентира обе доли по 4,6875%. При исходной доле 1,5625% в каждой бумаге обе заявки относятся к покупкам. Общий перенос 1,5625% капитала в обоих вариантах приводит к одной цели 4,6875% на бумагу, хотя пропорции ориентиров различны

## Отсечка малых долей и максимальный перенос

Dust учитывает в переносе только общие бумаги, у которых обе доли достигают 1 б.п. капитала, и пересчитывает оба направления. Перенос выше допуска остается в {q['transferred_material']} пробах, различие целей выше допуска - в {q['distinct_material']}. {dust_sign}, {dust_decision}

{dust_interpretation}

Full переносит максимальный доступный объем к историческим пропорциям. Сравнение full с base отражает одновременно выбор пропорций и иной размер переноса. {full_interpretation}

Три длины блока показывают чувствительность на одном календаре. Разовые эффекты относятся к прежним состояниям B. Достижимость исполнения, причинный эффект прогноза и результат самостоятельного счета требуют отдельной проверки

[Интервалы и поддержка](contrasts.csv), [порог S01](https://github.com/BolgovAlex/vkr-portfolio-research/blob/{REV}/research/stage_close/s01/README.md?plain=1#L13)
"""


def run(data, output):
    output.mkdir()
    scope, reason = {}, None
    status = "OK"
    try:
        rows = tuple(feed.walk(data))
        scope, opportunity = census(rows)
        estimates, decisions = table(rows)
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенного потока"
    except (ValueError, StopIteration, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка календаря, множителей или численной оценки"
    summary = dict(scope=scope, status=status)
    if status == "OK":
        write_csv(output / "contrasts.csv", estimates)
        summary.update(opportunity=opportunity, decisions=decisions, threshold_log_bp=10000 * feed.DELTA)
        chapter = section(scope, opportunity, estimates, decisions)
    else:
        summary["reason"] = reason
        chapter = f"# Перераспределение сделок\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r143/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R143")
    print(run(data, destination))
