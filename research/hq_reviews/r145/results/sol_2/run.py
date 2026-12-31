"""Открытые сводки R145 по одному проходу общего входа"""

import csv
from collections import Counter
from copy import deepcopy
from fractions import Fraction
import json
from math import fsum, log
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import TOL, ZERO, _evaluate
from release import Release


BOOKS = ("H", "B", "M")
GROUPS = ("ALL", "READY")
STATES = ("FULL", "CUT", "STOP")
FEE = Fraction(3, 10_000)
UNITS = {
    "log_change_bp": 10_000,
    "stock_reduction_pp": 100,
    "downside_change_bp": 10_000,
    "guard_downside_bp": 10_000,
    "turnover_change_pp": 100,
    "cost_change_bp": 10_000,
    "guard_turnover_pct": 100,
    "equity_term_log_bp": 10_000,
    "cost_term_log_bp": 10_000,
}
BASELINE = ("base_log", "base_turn", "base_stock", "base_downside")


def measure(row, growth):
    raw = row["raw"]
    report, base = _evaluate(row)
    status = row["guard"]["status"]
    original = {
        "ready": row["ready"],
        "year": str(row["end"])[:4],
        "status": status,
        "base_log": log(row["g"]),
        "base_turn": raw["buys"] + raw["sells"],
        "base_stock": raw["stock"],
        "base_downside": max(0.0, 1 - row["g"]),
        "flat_extra_stock": ZERO,
        "paired": None,
        "cut_and_cost_up": False,
        "cut_and_sales_up": False,
    }
    if base is None:
        return original

    plan = row["guard"]["plan"]
    flat = row["flat"]["plan"]
    original["flat_extra_stock"] = flat["stock"] - plan["stock"] if flat is not None else ZERO
    trade = plan["buys"] + plan["sells"]
    turn_gap = trade - original["base_turn"]
    cost_gap = plan["cost"] - raw["cost"]
    reduction = raw["stock"] - plan["stock"]
    if plan["cash"] < row["D"] or reduction < 0 or cost_gap != FEE * turn_gap:
        raise ValueError("Предел защиты или связь оборота с комиссией")
    if (reduction > 0) != (status == "CUT"):
        raise ValueError("Статус сокращения")
    sales_up = plan["sells"] > raw["sells"]
    if plan["buys"] > raw["buys"] or plan["sells"] < raw["sells"] or (cost_gap > 0 and not sales_up):
        raise ValueError("Связь сокращения с покупками и продажами")

    downside = max(ZERO, 1 - report["factor"])
    observed = log(growth(plan, row)) - original["base_log"]
    if abs(observed - report["log_change"]) > TOL:
        raise ValueError("Сверка разового эффекта с общим закрытием")
    original.update(
        cut_and_cost_up=reduction > 0 and cost_gap > 0,
        cut_and_sales_up=reduction > 0 and sales_up,
        paired={
            "log_change_bp": report["log_change"],
            "stock_reduction_pp": reduction,
            "downside_change_bp": downside - max(ZERO, 1 - base),
            "guard_downside_bp": downside,
            "turnover_change_pp": turn_gap,
            "cost_change_bp": cost_gap,
            "guard_turnover_pct": trade,
            "equity_term_log_bp": report["equity_term"],
            "cost_term_log_bp": report["cost_term"],
        },
    )
    return original


def prior_vectors(books):
    # Ранее опубликованы показатели исходных счетов и годовые темпы
    yield [1] * len(books[BOOKS[0]])
    for rows in books.values():
        for key in BASELINE:
            yield [row[key] for row in rows]
            yield [row[key] if row["ready"] else ZERO for row in rows]
        for year in dict.fromkeys(row["year"] for row in rows):
            yield [row["base_log"] if row["year"] == year else 0.0 for row in rows]
        # Sol 1 сравнивает со статическим резервом на той же допустимой области
        yield [row["flat_extra_stock"] for row in rows]


def partition(rows, group):
    mask = [group == "ALL" or row["ready"] for row in rows]
    selected = [row for row, keep in zip(rows, mask, strict=True) if keep]
    counts = Counter(row["status"] for row in selected)
    admitted = counts["FULL"] + counts["CUT"]
    measured = sum(row["paired"] is not None for row in selected)
    cut_cost_up = sum(row["cut_and_cost_up"] for row in selected)
    stats = dict(
        months=len(selected), full=counts["FULL"], cut=counts["CUT"], stop=counts["STOP"],
        admitted=admitted, measured=measured, unknown_closed=admitted - measured,
        cut_pct_of_months=round(100 * counts["CUT"] / len(selected), 6) if selected else None,
        cut_cost_up=cut_cost_up,
        cut_cost_up_pct_of_admitted=round(100 * cut_cost_up / admitted, 6)
        if measured == admitted and admitted else None,
        cut_sales_up=sum(row["cut_and_sales_up"] for row in selected),
        cut_cost_up_and_sales_up=sum(row["cut_and_cost_up"] and row["cut_and_sales_up"] for row in selected),
    )
    # Нули служат только для общей календарной опоры при проверке выпуска
    vectors = {
        key: [row["paired"][key] if keep and row["paired"] is not None else ZERO
              for row, keep in zip(rows, mask, strict=True)]
        for key in UNITS
    }
    if measured and abs(fsum(vectors["log_change_bp"]) - fsum((
        fsum(vectors["equity_term_log_bp"]), fsum(vectors["cost_term_log_bp"])
    ))) > TOL * measured:
        raise ValueError("Сверка суммы вкладов")
    return stats, vectors


def publish(books):
    size = len(books[BOOKS[0]])
    # Свидетельство опоры строится на месяцах, где решение могло измениться
    eligible = [i for i in range(size) if any(rows[i]["status"] == "CUT" for rows in books.values())]
    release = Release(size, prior_vectors(books), eligible_indices=eligible)
    partitions = {(book, group): partition(books[book], group) for book in BOOKS for group in GROUPS}
    results = {book: {} for book in BOOKS}
    for (book, group), (counts, vectors) in partitions.items():
        n = counts["measured"] if not counts["unknown_closed"] else 0
        means = dict.fromkeys(UNITS)
        if n:
            means["log_change_bp"] = release.mean(vectors["log_change_bp"], n, 10_000)
        results[book][group] = dict(**counts, means=means)
    for (book, group), (counts, vectors) in partitions.items():
        target = results[book][group]
        means = target["means"]
        n = counts["measured"] if not counts["unknown_closed"] else 0
        if n:
            for field in ("stock_reduction_pp", "downside_change_bp"):
                means[field] = release.mean(vectors[field], n, UNITS[field])
            groups = [("turnover_change_pp", "cost_change_bp")]
            if means["log_change_bp"] is not None:
                groups.append(("equity_term_log_bp", "cost_term_log_bp"))
            for fields in groups:
                trial = deepcopy(release)
                values = {key: trial.mean(vectors[key], n, UNITS[key]) for key in fields}
                if all(value is not None for value in values.values()):
                    means.update(values)
                    release = trial
            for field, difference in (("guard_turnover_pct", "turnover_change_pp"),
                                      ("guard_downside_bp", "downside_change_bp")):
                if means[difference] is not None:
                    means[field] = release.mean(vectors[field], n, UNITS[field])
        target["status"] = "OK" if means["log_change_bp"] is not None else "UNKNOWN"
    return results


def summarize(rows, scope, growth):
    books = {book: [] for book in BOOKS}
    calendars = {book: [] for book in BOOKS}
    for row in rows:
        book = row["book"]
        calendars[book].append((row["day"], row["end"], row["ready"]))
        books[book].append(measure(row, growth))
    if any(calendar != calendars["H"] for calendar in calendars.values()):
        raise ValueError("Несопоставимые календари")
    if len(calendars["H"]) != 270 or sum(ready for _, _, ready in calendars["H"]) != 205:
        raise ValueError("Границы строгой выборки")
    if len({day for day, _, _ in calendars["H"]}) != 270:
        raise ValueError("Повтор месяца")
    return dict(status="OK", annual_var="UNKNOWN", scope=scope, books=publish(books))


def number(value, signed=False, digits=3):
    if value is None:
        return "UNKNOWN"
    rounded = round(value, digits) or 0
    return (f"{rounded:+.{digits}f}" if signed else f"{rounded:.{digits}f}").replace(".", ",")


def section(result):
    if result["status"] != "OK":
        return f"# Цена годовой защиты на следующем закрытии\n\n**{result['status']}** - {result['reason']}\n"
    text = [
        "# Цена годовой защиты на следующем закрытии",
        "",
        "На 270 месячных переходах США по каждой из книг H, B и M защищенный пакет сравнивается "
        "с исходным пакетом той же книги на том же сигнале. Сигналы начинаются в декабре 1996 года, "
        "последняя оценка относится к июню 2019 года. В срезе ALL учтены все переходы, в READY - "
        "205 месяцев с допуском выбора бумаг. Для среднего берутся только пары с допустимым "
        "защищенным планом и известным закрытием. STOP означает, что даже полный выход "
        "в деньги при заданных условиях не обеспечивает требуемую защиту",
        "",
        "| Книга | Срез | Сигналы | Полных | Сокращений | STOP | Пар в среднем | Сокращений, % сигналов | Дороже при сокращении, число (% допустимых) | Продаж больше при сокращении |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, parts in result["books"].items():
        for group, row in parts.items():
            text.append(f"| {book} | {group} | {row['months']} | {row['full']} | {row['cut']} | {row['stop']} | "
                        f"{row['measured']} | {number(row['cut_pct_of_months'], digits=2)} | "
                        f"{row['cut_cost_up']} ({number(row['cut_cost_up_pct_of_admitted'], digits=2)}%) | "
                        f"{row['cut_sales_up']} |")
    text.extend([
        "",
        "| Книга | Срез | Чистый лог-разрыв, б.п. | Вклад позиций, лог. б.п. | Вклад затрат, лог. б.п. | Сокращение акций, п.п. | Изменение оборота, п.п. | Изменение затрат, б.п. | Потеря после защиты, б.п. | Изменение потери, б.п. |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    ordered = (
        "log_change_bp", "equity_term_log_bp", "cost_term_log_bp", "stock_reduction_pp",
        "turnover_change_pp", "cost_change_bp", "guard_downside_bp", "downside_change_bp",
    )
    for book, parts in result["books"].items():
        for group, row in parts.items():
            cells = " | ".join(number(row["means"][key], signed=key not in (
                "stock_reduction_pp", "guard_downside_bp")) for key in ordered)
            text.append(f"| {book} | {group} | {cells} |")
    main = result["books"]["H"]["ALL"]["means"]
    active = result["books"]["H"]["READY"]["means"]
    if all(main[key] is not None for key in ("log_change_bp", "stock_reduction_pp", "downside_change_bp")):
        text.extend([
            "",
            f"У H доля акций сократилась в среднем на {number(main['stock_reduction_pp'])} п.п. "
            f"Лог-рост следующего месяца изменился на {number(main['log_change_bp'], signed=True)} "
            f"логарифмического б.п., средняя потеря - на {number(main['downside_change_bp'], signed=True)} "
            "простого б.п. от входящего капитала",
        ])
        if main["equity_term_log_bp"] is not None and main["cost_term_log_bp"] is not None:
            text[-1] += (f". Вклад позиций в лог-разрыв составил {number(main['equity_term_log_bp'], signed=True)} "
                         f"логарифмического б.п., вклад затрат "
                         f"{number(main['cost_term_log_bp'], signed=True)} логарифмического б.п.")
        if active["log_change_bp"] is not None:
            text[-1] += (f". В месяцах с допуском выбора акций разрыв составляет "
                         f"{number(active['log_change_bp'], signed=True)} логарифмического б.п.")
            text[-1] = text[-1].removesuffix(".")
    if all(group["ALL"]["means"]["log_change_bp"] is not None and
           group["ALL"]["means"]["log_change_bp"] < 0 for group in result["books"].values()):
        text.extend([
            "",
            "По всем трем книгам защита уменьшила средний лог-рост на следующем закрытии. "
            "Правило выбирает наибольшую долю исходного пакета, при которой хватает денег "
            "для покрытия годовой границы даже при полной потере акций в заданной модели",
        ])
    text.extend([
        "",
        "Все разности идут в направлении защищенный план минус исходный, а сокращение акций "
        "показано как величина уменьшения. Оборот включает покупки и продажи. Оборот, расходы и "
        "положительная часть потери max(0, 1 − G) имеют общий знаменатель в деньгах - входящий "
        "капитал. В таблице приведены средние по сопоставимым месяцам",
        "",
        "Если G₀ и G₁ - множители исходного и защищенного пакетов, то G₁ − G₀ равно изменению "
        "вклада акций за вычетом изменения расходов. Оба слагаемых умножаются на "
        "(ln G₁ − ln G₀)/(G₁ − G₀). При равных множителях коэффициент равен 1/G₀, поэтому "
        "вклады могут компенсировать друг друга даже при нулевом чистом разрыве. "
        "Комиссия 3 б.п. уже входит в оба множителя",
        "",
        "При сокращении целей покупки не растут. Затраты при этом растут, если прирост продаж "
        "превышает сокращение покупок. В доле таких случаев знаменатель - число допустимых "
        "планов соответствующего среза",
        "",
        "Условный пример смещения. Два допустимых перехода дали −30 и −10 логарифмических "
        "б.п., третий закончился STOP. Среднее по двум парам равно −20 б.п. Подстановка нуля "
        "в третью строку дала бы −13,333 б.п. и занизила бы потерю роста у допустимых переходов",
        "",
        "UNKNOWN в открытых средних означает недостаточную опору или риск раскрытия через "
        "разности. Счетчики сохраняются. Результат относится к разовым пробам на исходных "
        "состояниях. Годовой VaR адаптивной политики в этом опыте остается UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    records = []
    for book, parts in result["books"].items():
        for group, details in parts.items():
            record = {"book": book, "scope": group, **details}
            record.update(record.pop("means"))
            records.append({k: "UNKNOWN" if v is None else v for k, v in record.items()})
    with (out / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def main(root, out, data):
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    scope = {book: dict.fromkeys(STATES) for book in BOOKS}
    try:
        from r145 import feed

        rows = tuple(feed.walk(data))
        scope = feed.scope(rows)
        report = summarize(rows, scope, feed.growth)
    except FileNotFoundError:
        report = dict(status="UNKNOWN", scope=scope, reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        report = dict(status="STOP", scope=scope, reason="Нарушена структура или сверка закрепленного входа")
    write(out, report)
    print(report["status"])
    return int(report["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
