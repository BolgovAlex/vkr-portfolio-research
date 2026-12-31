"""Сравнение денежной защиты на общем календаре США"""

from collections import Counter
import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from r145 import feed
from api import compare
from publication import MIN_SUPPORT, disclose


SIGNAL = ("book", "day", "end", "ready", "history", "D", "x", "c", "e", "raw", "guard", "flat")
USD_UNIT = 100000
SUPPORT_FLOOR = Fraction(1, 10 ** 10)
METRICS = {
    "shortfall": ("Недостающая касса статичного плана", "п.п.", "flat"),
    "shortfall_usd": ("Недостающая касса статичного плана", "USD", "flat"),
    "history_cut": ("Дополнительное сокращение по истории", "п.п.", "common"),
    "history_cut_usd": ("Дополнительное сокращение по истории", "USD", "common"),
    "upper": ("Верхняя граница вложения", "%", "guard"),
    "upper_gap": ("От защищенного плана до верхней границы", "п.п.", "guard"),
    "limited_gap": ("Запас при свободных пропорциях в исходном номинале", "п.п.", "common"),
    "difference": ("Сокращение по истории минус запас при свободных пропорциях", "п.п.", "common"),
}
COUNT_FIELDS = ("same", "false_full", "extra_cut", "impossible", "flat_full", "flat_cut",
                "flat_stop", "unsafe", "raw_false_admit", "both_cut", "both_cut_unsafe",
                "unsafe_with_guard_stop", "history_exceeds_room", "common")
REV = "2de585af9de5702a210b73c0ab98500e9912ad2c"


class StudyStop(ValueError):
    """Причина остановки для открытой сводки"""


def verify(ok, reason):
    if not ok:
        raise StudyStop(reason)


def measure(row):
    result = compare(row)
    flat = row["flat"]["plan"]
    guard = row["guard"]["plan"]
    sf, sg = row["flat"]["status"], row["guard"]["status"]
    shortfall = result["shortfall"]
    capital = row["history"][-1]
    verify(row["D"] >= feed.KEEP and capital > 0, "Некорректная граница или капитал")
    verify(all(status in ("FULL", "CUT", "STOP") and (status == "STOP") == (p is None)
               for status, p in ((sf, flat), (sg, guard))), "Несогласованный статус плана")
    verify(flat is None or flat["cash"] >= feed.KEEP, "Статичный план не выполняет свой порог")
    if guard is not None:
        verify(flat is not None and flat["scale"] >= guard["scale"] and guard["cash"] >= row["D"],
               "Нарушена вложенность допустимых планов")
        verify((result["extra_stock"] > 0) == result["unsafe"],
               "Расхождение сокращения и кассового нарушения")

    flags = Counter()
    if guard is None:
        flags["impossible"] += 1
    elif flat["scale"] == guard["scale"]:
        flags["same"] += 1
    else:
        flags["false_full" if sf == "FULL" else "extra_cut"] += 1
    flags[f"flat_{sf.lower()}"] += 1
    flags["unsafe"] += int(bool(result["unsafe"]))
    flags["raw_false_admit"] += int(sf == "FULL" and bool(result["unsafe"]))
    flags["both_cut"] += int(sf == sg == "CUT")
    flags["both_cut_unsafe"] += int(sf == sg == "CUT" and bool(result["unsafe"]))
    flags["unsafe_with_guard_stop"] += int(guard is None and bool(result["unsafe"]))

    extra, upper = result["extra_stock"], result["upper"]
    upper_gap = limited = difference = None
    if guard is not None:
        upper_gap = upper - guard["stock"]
        limited = min(upper, row["raw"]["stock"]) - guard["stock"]
        difference = extra - limited
        verify(0 <= limited <= upper_gap, "Некорректный запас свободных пропорций")
        flags["common"] += 1
        flags["history_exceeds_room"] += int(difference > 0)
    return flags, dict(
        shortfall=shortfall, shortfall_usd=shortfall * capital if shortfall is not None else None,
        history_cut=extra, history_cut_usd=extra * capital if extra is not None else None,
        upper=upper, upper_gap=upper_gap, limited_gap=limited, difference=difference,
    )


def table(rows):
    columns, values, n, known = {}, {}, {}, []
    by_book = {book: tuple(row for row in rows if row["book"] == book) for book in feed.BOOKS}
    pairs = tuple((row["day"], row["end"], row["ready"]) for row in by_book["H"])
    verify(len(rows) == 810 and len(pairs) == 270 and len({d for d, _, _ in pairs}) == 270
           and sum(flag for _, _, flag in pairs) == 205, "Нарушена общая календарная поддержка")
    verify(all(tuple((r["day"], r["end"], r["ready"]) for r in group) == pairs
               for group in by_book.values()), "Календари трех счетов расходятся")

    by_date = Counter()
    counts = []
    for book, group in by_book.items():
        flags = Counter()
        details = []
        for i, row in enumerate(group):
            state, numbers = measure(row)
            flags.update(state)
            by_date[i] += state["unsafe"]
            details.append(numbers)
        verify(sum(flags[key] for key in ("same", "false_full", "extra_cut", "impossible")) == len(pairs)
               and flags["unsafe"] == flags["false_full"] + flags["extra_cut"] + flags["unsafe_with_guard_stop"],
               "Категории решений и ложные допуски расходятся")
        counts.append(dict(book=book, n=len(pairs), **{key: flags[key] for key in COUNT_FIELDS}))
        # Прежние сводки тех же счетов могли раскрыть исходный номинал или оборот
        known.append(tuple(r["raw"]["stock"] for r in group))
        known.append(tuple(r["raw"]["buys"] + r["raw"]["sells"] for r in group))
        known.append(tuple(r["history"][-1] / USD_UNIT for r in group))
        known.append(tuple(r["raw"]["stock"] * r["history"][-1] / USD_UNIT for r in group))
        for name, (_, unit, _) in METRICS.items():
            key = book, name
            observed = tuple(r[name] for r in details)
            n[key] = sum(v is not None for v in observed)
            values[key] = observed
            # Все средние представляем на одном календаре, включая разные знаменатели
            normalizer = USD_UNIT if unit == "USD" else 1
            scale = Fraction(len(pairs), n[key] * normalizer) if n[key] else Fraction(0)
            columns[key] = tuple(float(v * scale) if v is not None else 0.0 for v in observed)

    visible = disclose(columns, known, tuple(flag for _, _, flag in pairs))
    amounts = []
    for key, observed in values.items():
        book, name = key
        _, unit, sample = METRICS[name]
        multiplier = 1 if unit == "USD" else 100
        contributions = (
            tuple(v / r["history"][-1] if v is not None else None
                  for v, r in zip(observed, by_book[book], strict=True))
            if unit == "USD" else observed
        )
        positive = sum(v is not None and v > SUPPORT_FLOOR for v in contributions)
        nonzero = sum(v is not None and abs(v) > SUPPORT_FLOOR for v in contributions)
        eligible = n[key]
        if key in visible and nonzero >= MIN_SUPPORT:
            mean = sum((v for v in observed if v is not None), Fraction(0)) / eligible
            display = f"{float(multiplier * mean):.6f}"
        else:
            display = "UNKNOWN" if not eligible else "WITHHELD"
        amounts.append(dict(book=book, metric=name, sample=sample, n=eligible, unit=unit,
                            nonzero=nonzero, positive=positive, mean=display))
    date_counts = dict(dates=len(pairs), unsafe_any=sum(c > 0 for c in by_date.values()),
                       unsafe_all=sum(c == len(feed.BOOKS) for c in by_date.values()))
    return counts, amounts, date_counts


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def section(counts, amounts, date_counts):
    def ru(value):
        return "ограничено" if value in ("WITHHELD", "UNKNOWN") else value.replace(".", ",")

    counts_text, amounts_text = [], []
    for r in counts:
        cells = (r["book"], r["n"], r["same"], r["false_full"], r["extra_cut"], r["impossible"],
                 r["unsafe"], r["both_cut"], r["both_cut_unsafe"])
        counts_text.append("| " + " | ".join(map(str, cells)) + " |")
    sample_names = dict(flat="Есть статичный план", common="Есть оба плана", guard="Есть защита по истории")
    for r in amounts:
        name, _, _ = METRICS[r["metric"]]
        cells = (r["book"], name, sample_names[r["sample"]], r["n"], r["nonzero"], ru(r["mean"]), r["unit"])
        amounts_text.append("| " + " | ".join(map(str, cells)) + " |")
    feasible = ""
    if not any(r["impossible"] for r in counts) and all(r["unsafe"] == r["both_cut_unsafe"] for r in counts):
        feasible = (
            "Защищенный план существует на всех датах. Во всех случаях недофинансирования "
            "статичный вариант уже сокращал исходный пакет, требовалось сократить его сильнее"
        )
    nominal = ""
    summaries = {key: [r["mean"] for r in amounts if r["metric"] == key]
                 for key in ("limited_gap", "history_cut")}
    if all(x not in ("WITHHELD", "UNKNOWN") for group in summaries.values() for x in group):
        ranges = {key: (min(map(Decimal, values)), max(map(Decimal, values)))
                  for key, values in summaries.items()}
        room_min, room_max = ranges["limited_gap"]
        cut_min, cut_max = ranges["history_cut"]
        nominal = (
            f"По трем счетам средний запас при свободных пропорциях составляет от "
            f"{ru(f'{room_min:.4f}')} до {ru(f'{room_max:.4f}')} п.п. исходного капитала. "
            f"Среднее дополнительное сокращение по истории составляет от {ru(f'{cut_min:.2f}')} "
            f"до {ru(f'{cut_max:.2f}')} п.п"
        )
    if all(r["history_exceeds_room"] == r["unsafe"] for r in counts) and any(r["unsafe"] for r in counts):
        nominal += (". " if nominal else "") + (
            "Во всех недофинансированных случаях даже верхняя оценка свободного вложения "
            "при сохранении исходного общего номинала лежит ниже статичного вложения"
        )
    return f"""# Защита капитала с учетом незавершенных годовых окон

Фиксация денежной доли на уровне 75% дает недостаточный остаток хотя бы на одном счете в {date_counts['unsafe_any']} из {date_counts['dates']} общих дат. На всех трех счетах одновременно такой результат наблюдается в {date_counts['unsafe_all']} датах

Порог D равен 75% наибольшего капитала среди незавершенных годовых стартов, деленным на текущий капитал. На входе использованы только оценки до сделки и зафиксированные пакеты H, B и M. Комиссия составляет 3 б.п. на сторону, расчет продаж происходит в ту же сессию. Измененные цели в последующие месяцы не переносятся

## Когда хватает статичного резерва

Полное совпадение означает один и тот же допустимый план у обоих правил. Ложный полный допуск означает, что статичный порог сохраняет исходный пакет, а история требует сокращения. Большее сокращение означает разные допустимые планы с сокращением в обоих вариантах. Невозможность означает отказ по требованию истории даже после выхода в деньги

| Счет | Дат | Совпадение | Ложный полный допуск | Большее сокращение | Невозможность | Статика ниже D | Оба сокращают | Статика ниже D при обоих сокращениях |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
{chr(10).join(counts_text)}

{feasible}

Дефицит равен положительной части разности D и денег после статичного плана. Дополнительное сокращение измеряется как разность вложений статичного и защищенного планов на общих допустимых ключах. Величины в USD рассчитаны по капиталу каждого входящего счета и усреднены по указанному множеству. Нулевые вклады остаются в знаменателе, отказы выделены отдельно

## Граница при свободных пропорциях

Пусть C - стоимость старых связанных позиций, e - обязательный выход, S - целевая стоимость акций, f - комиссия. После вычета обязательного выхода разность покупок и продаж равна S − C, поэтому общие издержки не меньше f × (e + |S − C|). Необходимое условие защиты имеет вид S + f × |S − C| ≤ 1 − D − f × e. Левая часть возрастает с наклонами 1 − f и 1 + f по разные стороны C

Если Q = 1 − D − f × e не превышает C, верхняя оценка равна (Q − fC)/(1 − f). Иначе она равна (Q + fC)/(1 + f). Обе оценки ограничены 80% входящего капитала. Индивидуальные потолки могут дополнительно ограничить достижимое вложение. Максимум кассы достигается при S = 0. Если D выше 1 − f × (e + C), защиту невозможно обеспечить даже со свободными пропорциями

Для отделения эффекта пропорций дополнительно ограничиваем эту оценку исходным номиналом акций. Разность между такой границей и защищенным планом - запас на смену пропорций при том же максимальном номинале. Если дополнительное сокращение по истории превышает этот запас, смена пропорций не восстановит статичное вложение на том же входе

| Счет | Величина | Поддержка | Дат | Ненулевых | Среднее | Единица |
|---|---|---|---:|---:|---:|---|
{chr(10).join(amounts_text)}

{nominal}

На вымышленном счете с пиком 120 000 USD и текущим капиталом 100 000 USD история требует оставить 90 000 USD. Если статичный план оставляет 75 000 USD, его недофинансирование составляет 15 п.п. входящего капитала, или 15 000 USD. Это верно и тогда, когда для достижения 75% уже пришлось сократить исходный пакет

В R141 ни одно из 259 наблюдаемых окон H, B или M не дало годовой потери выше 25%. Здесь проверяется резерв на случай полного обесценения акций. Для оценки вероятности убытка, годового VaR и результата нового связанного счета нужны отдельные проверки

[Счетчики](counts.csv), [агрегаты](amounts.csv), [годовые окна R141](https://github.com/BolgovAlex/vkr-portfolio-research/blob/{REV}/research/hq_reviews/r141/acceptance/CHAPTER.md)
"""


def run(data, output):
    output.mkdir()
    scope, reason = {}, None
    status = "OK"
    try:
        rows = tuple({key: row[key] for key in SIGNAL} for row in feed.walk(data))
        scope = feed.scope(rows)
        counts, amounts, dates = table(rows)
    except StudyStop as error:
        status, reason = "STOP", str(error)
    except (FileNotFoundError, KeyError):
        status, reason = "UNKNOWN", "Отсутствует обязательный файл или поле разрешенного потока"
    except (ValueError, StopIteration, ArithmeticError, RuntimeError, OSError):
        status, reason = "STOP", "Ошибка календаря, входа или точных границ"
    summary = dict(scope=scope, status=status)
    if status == "OK":
        write_csv(output / "counts.csv", counts)
        write_csv(output / "amounts.csv", amounts)
        summary.update(calendar=dates, counts=counts)
        chapter = section(counts, amounts, dates)
    else:
        summary["reason"] = reason
        chapter = f"# Защита капитала\n\n{status} - {reason}\n"
    (output / "section.md").write_text(chapter, encoding="utf-8")
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8",
    )
    return status


if __name__ == "__main__":
    repo, destination, data = map(Path, sys.argv[1:])
    if not (repo / "research/hq_reviews/r145/CONTRACT.md").is_file():
        raise SystemExit("Нужен корень копии R145")
    print(run(data, destination))
