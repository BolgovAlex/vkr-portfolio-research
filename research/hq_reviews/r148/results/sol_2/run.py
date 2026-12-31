"""Открытые сводки R148 по завершенным месячным переходам"""

from collections import Counter
from copy import deepcopy
import csv
from math import fsum
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import EPS, ZERO, _case, _close, _log_gap
from release import MIN_MONTHS, Release


BOOKS = ("H", "B", "M")
WINDOWS = ("ALL", "READY")
MODES = (0, 50)
CORE = ("log_gap_bp", "downside_gap_bp")
DECOMPOSITION = ("simple_gap_bp", "exposure_bp", "composition_bp", "costs_bp")
FIELDS = CORE + DECOMPOSITION


def _prior(row):
    # Опоры ранее раскрытых эффектов R147 при полном расчете и номиналов после ограничения кассой
    if row["clip"] is None or row["ray"] is None or row.get("r") is None:
        return None
    clip, ray = (_close(row[key], row["r"]) for key in ("clip", "ray"))
    if clip is None or ray is None:
        return None
    middle = clip.stock * ray.movement / ray.stock if ray.stock else ZERO
    result = dict(
        ray_stock=ray.stock, stock_gap=clip.stock - ray.stock, cost_gap=ray.cost - clip.cost,
        log_gap=_log_gap(clip.factor, ray.factor),
        downside_gap=max(ZERO, 1 - clip.factor) - max(ZERO, 1 - ray.factor),
        exposure=middle - ray.movement, composition=clip.movement - middle,
    )
    for pct in MODES:
        p = row["plans"][pct]
        funded = p["clip"]["stock"] - p["ray"]["stock"] if p else ZERO
        result[f"funding_{pct}"] = funded - result["stock_gap"]
    return result


def _measure_mode(row, pct, growth):
    case = _case(row, pct)
    record = dict(status=case.status, winner=case.winner, volume=None, simple=None,
                  same_volume_changed_q=False, empty_control=False, values=None)
    if case.status != "OK":
        return record
    p = row["plans"][pct]
    for close, plan in ((case.best, p["best"]), (case.control, p[case.winner])):
        if abs(float(close.factor) - growth(plan, row)) > float(EPS):
            raise ValueError("Сверка с общим закрытием")
    volume = case.best.stock - case.control.stock
    difference = case.best.factor - case.control.factor
    record.update(
        volume=volume, simple=difference, same_volume_changed_q=volume == 0 and case.changed_q,
        empty_control=case.control.stock == 0 and case.best.stock > 0,
        values=dict(
            log_gap_bp=_log_gap(case.best.factor, case.control.factor),
            downside_gap_bp=max(ZERO, 1 - case.best.factor) - max(ZERO, 1 - case.control.factor),
            simple_gap_bp=difference, exposure_bp=case.exposure,
            composition_bp=case.composition, costs_bp=case.costs,
        ),
    )
    return record


def measure(row, growth):
    return dict(day=row["day"], end=row["end"], ready=row["ready"], prior=_prior(row),
                modes={pct: _measure_mode(row, pct, growth) for pct in MODES})


def _prior_vectors(books):
    keys = ("ray_stock", "stock_gap", "cost_gap", "log_gap",
            "downside_gap", "exposure", "composition", "funding_0", "funding_50")
    yield [1] * len(books["H"])
    for rows in books.values():
        for key in keys:
            yield [row["prior"][key] if row["prior"] else ZERO for row in rows]


def _partition(rows, scope, pct):
    keep = [scope == "ALL" or item["ready"] for item in rows]
    observations = [item["modes"][pct] for item in rows]
    selected = [item for use, item in zip(keep, observations, strict=True) if use]
    counts = Counter(item["status"] for item in selected)
    priced = [item for item in selected if item["status"] == "OK"]
    gained = [item for item in priced if item["volume"] > EPS]
    wins = sum(item["simple"] > 0 for item in gained)
    losses = sum(item["simple"] < 0 for item in gained)
    stats = dict(
        months=len(selected), paired=len(priced), stop=counts["STOP"], unknown_close=counts["UNKNOWN"],
        winner_clip=sum(item["winner"] == "clip" for item in priced),
        winner_ray=sum(item["winner"] == "ray" for item in priced),
        positive=sum(item["simple"] > 0 for item in priced),
        negative=sum(item["simple"] < 0 for item in priced),
        zero=sum(item["simple"] == 0 for item in priced),
        volume_up=sum(item["volume"] > 0 for item in priced),
        material_volume_up=len(gained), volume_growth_win=wins, volume_growth_loss=losses,
        volume_growth_zero=len(gained) - wins - losses,
        volume_win_pct=round(100 * wins / len(gained), 6)
        if min(wins, len(gained) - wins) >= MIN_MONTHS else None,
        same_volume_changed_q=sum(item["same_volume_changed_q"] for item in priced),
        zero_control_positive_best=sum(item["empty_control"] for item in priced),
    )
    vectors = {
        key: [item["values"][key] if use and item["status"] == "OK" else ZERO
              for use, item in zip(keep, observations, strict=True)]
        for key in FIELDS
    }
    if abs(fsum(vectors["simple_gap_bp"]) - fsum(fsum(vectors[key]) for key in DECOMPOSITION[1:])) > float(EPS):
        raise ValueError("Сверка средних вкладов")
    return stats, vectors


def _sensitivity(rows, release):
    pairs = [(row["modes"][0], row["modes"][50]) for row in rows]
    common = [a["status"] == b["status"] == "OK" for a, b in pairs]
    refusals = sum("STOP" in (a["status"], b["status"]) for a, b in pairs)
    n = sum(common)
    unknown = len(rows) - refusals - n
    values = dict.fromkeys(CORE)
    if not unknown:
        for key in CORE:
            vector = [b["values"][key] - a["values"][key] if keep else ZERO
                      for keep, (a, b) in zip(common, pairs, strict=True)]
            values[key] = release.mean(vector, n)
    return dict(months=len(rows), paired=n, stop_either=refusals, unknown_close=unknown,
                status="OK" if values["log_gap_bp"] is not None else "UNKNOWN", means=values)


def _b_same_volume(rows, release):
    cases = [row["modes"][0] for row in rows]
    keep = [item["same_volume_changed_q"] for item in cases]
    selected = [item for item, use in zip(cases, keep, strict=True) if use]
    keys = ("log_gap_bp", "composition_bp")
    unknown = sum(item["status"] == "UNKNOWN" for item in cases)
    values = dict.fromkeys(keys)
    if not unknown:
        for key in keys:
            vector = [item["values"][key] if use else ZERO for item, use in zip(cases, keep, strict=True)]
            values[key] = release.mean(vector, len(selected))
    return dict(pct=0, book="B", months=len(cases), paired=len(selected), unknown_close=unknown,
                positive=sum(item["simple"] > 0 for item in selected),
                negative=sum(item["simple"] < 0 for item in selected),
                zero=sum(item["simple"] == 0 for item in selected),
                status="OK" if values["composition_bp"] is not None else "UNKNOWN", means=values)


def publish(books):
    active = [i for i, row in enumerate(books["H"]) if row["ready"]]
    release = Release(len(books["H"]), _prior_vectors(books), active)
    cells = {(book, pct, scope): _partition(books[book], scope, pct)
             for pct in MODES for book in BOOKS for scope in WINDOWS}
    outputs = {book: {str(pct): {} for pct in MODES} for book in BOOKS}
    for (book, pct, scope), (counts, series) in cells.items():
        means = dict.fromkeys(FIELDS)
        if not counts["unknown_close"]:
            for key in CORE:
                means[key] = release.mean(series[key], counts["paired"])
        outputs[book][str(pct)][scope] = dict(
            **counts, means=means, status="OK" if means["log_gap_bp"] is not None else "UNKNOWN"
        )
    for (book, pct, scope), (counts, series) in cells.items():
        if counts["unknown_close"]:
            continue
        trial = deepcopy(release)
        numbers = {key: trial.mean(series[key], counts["paired"]) for key in DECOMPOSITION}
        if all(value is not None for value in numbers.values()):
            outputs[book][str(pct)][scope]["means"].update(numbers)
            release = trial
    sensitivity = {book: _sensitivity(rows, release) for book, rows in books.items()}
    return outputs, sensitivity, _b_same_volume(books["B"], release)


def summarize(rows, scope, growth):
    books = {book: [] for book in BOOKS}
    for row in rows:
        books[row["book"]].append(measure(row, growth))
    calendar = [(row["day"], row["end"], row["ready"]) for row in books["H"]]
    for book, data in books.items():
        if [(row["day"], row["end"], row["ready"]) for row in data] != calendar:
            raise ValueError("Несопоставимые календари")
        for pct in MODES:
            if sum(row["modes"][pct]["status"] != "STOP" for row in data) != scope[book][str(pct)]:
                raise ValueError("Счетчики допуска")
    if len(calendar) != 270 or len({day for day, _, _ in calendar}) != 270 or sum(
        ready for _, _, ready in calendar
    ) != 205:
        raise ValueError("Границы строгой выборки")
    columns, sensitivity, subgroup = publish(books)
    return dict(status="OK", annual_var="UNKNOWN", scope=scope, books=columns,
                sensitivity=sensitivity, b_same_volume=subgroup)


def figure(value, digits=3, signed=False):
    if value is None:
        return "UNKNOWN"
    rounded = round(value, digits) or 0
    return (f"{rounded:+.{digits}f}" if signed else f"{rounded:.{digits}f}").replace(".", ",")


def section(result):
    if result["status"] != "OK":
        return f"# Совместный выбор до зачисления выручки\n\n**{result['status']}** - {result['reason']}\n"

    text = [
        "# Совместный выбор до зачисления выручки",
        "",
        "На 270 месячных переходах по каждой из книг США H, B и M с конца декабря 1996 года "
        "до июня 2019 года сравниваются совместный план и лучший по вложениям из двух "
        "готовых контролей при той же доступности выручки. "
        "Выбор контроля закреплен до наблюдения закрытия. При равном номинале выбирается "
        "план с меньшими расходами, затем пропорциональный план. Основной режим - 0% "
        "чистой выручки доступно для покупки, дополнительный - 50%. В срезе READY "
        "остаются 205 сигналов с выбором акций, в ALL входят и 65 денежных месяцев",
        "",
        "| Книга | Выручка | Срез | Пар | STOP | Лог-рост, б.п. | Потеря, б.п. | Простая доходность, б.п. | Вклад суммы, б.п. | Вклад состава, б.п. | Вклад расходов, б.п. |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for pct in MODES:
        for book, modes in result["books"].items():
            for scope, item in modes[str(pct)].items():
                amounts = " | ".join(figure(item["means"][metric], signed=True) for metric in FIELDS)
                text.append(f"| {book} | {pct}% | {scope} | {item['paired']} | {item['stop']} | {amounts} |")
    main = {book: modes["0"]["ALL"]["means"] for book, modes in result["books"].items()}
    if all(main[book]["log_gap_bp"] is not None and main[book]["downside_gap_bp"] is not None
           for book in BOOKS):
        gains = ", ".join(figure(main[book]["log_gap_bp"], signed=True) for book in BOOKS)
        losses = ", ".join(figure(main[book]["downside_gap_bp"], signed=True) for book in BOOKS)
        text.extend([
            "",
            f"До зачисления выручки средний лог-разрыв у H, B и M составил {gains} "
            f"логарифмического б.п. в месяц соответственно. Изменение средней потери "
            f"составило {losses} простого б.п. в том же порядке",
        ])
    b_main = main["B"]
    if b_main["simple_gap_bp"] is not None:
        text.extend([
            "",
            f"У B относительно собственного контроля разрыв простой доходности составил "
            f"{figure(b_main['simple_gap_bp'], signed=True)} б.п. Вклад суммы равен "
            f"{figure(b_main['exposure_bp'], signed=True)} б.п., состава - "
            f"{figure(b_main['composition_bp'], signed=True)} б.п., текущих расходов - "
            f"{figure(b_main['costs_bp'], signed=True)} б.п.",
        ])
        text[-1] = text[-1].removesuffix(".")
    text.extend([
        "",
        "Знак разности соответствует направлению совместный план минус выбранный контроль. "
        "Потеря равна max(0, 1 − G). Для вклада суммы структуру контроля приводят к "
        "номиналу совместного пакета. Остаток переоценки при равной сумме относится "
        "к составу. При пустом контроле всю переоценку акций совместного пакета относят "
        "к вкладу суммы. Вклад расходов равен экономии текущих расходов",
        "",
        "| Книга | Выручка | Рост выше | Рост ниже | Равенство | Номинал выше порога | Из них рост выше | Доля, % | Смена состава при равной сумме | Пустой контроль и положительный best |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for pct in MODES:
        for book, modes in result["books"].items():
            item = modes[str(pct)]["ALL"]
            text.append(f"| {book} | {pct}% | {item['positive']} | {item['negative']} | {item['zero']} | "
                        f"{item['material_volume_up']} | {item['volume_growth_win']} | "
                        f"{figure(item['volume_win_pct'], 2)} | {item['same_volume_changed_q']} | "
                        f"{item['zero_control_positive_best']} |")
    text.extend([
        "",
        "Порог прибавки номинала равен 10⁻¹⁰ входящего капитала. Доля показывает, "
        "в скольких случаях выше этого порога вырос и месячный множитель. Остальные "
        "знаки в таблице считаются по всем допустимым парам до округления",
        "",
        "| Книга | Общих пар | STOP хотя бы в одном режиме | Изменение лог-разрыва при переходе к 50%, б.п. | Изменение разрыва потерь, б.п. |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for book, item in result["sensitivity"].items():
        text.append(f"| {book} | {item['paired']} | {item['stop_either']} | "
                    f"{figure(item['means']['log_gap_bp'], signed=True)} | "
                    f"{figure(item['means']['downside_gap_bp'], signed=True)} |")
    h_half = result["books"]["H"]["50"]["ALL"]["means"]["log_gap_bp"]
    b_half = result["books"]["B"]["50"]["ALL"]["means"]["log_gap_bp"]
    if h_half is not None and b_half is not None:
        text.extend([
            "",
            f"При половинном зачислении лог-разрыв у H составил {figure(h_half, signed=True)}, "
            f"у B - {figure(b_half, signed=True)} логарифмического б.п. в месяц. Сравнение "
            "учитывает выбранный контроль каждого режима",
        ])

    b = result["b_same_volume"]
    text.extend([
        "",
        f"У B при нулевой доступности выручки зафиксировано {b['paired']} переходов "
        "с равным номиналом и разным составом. В этом срезе рост выше в "
        f"{b['positive']} случаях, ниже в {b['negative']}, равен в {b['zero']}",
    ])
    if b["means"]["composition_bp"] is None:
        text[-1] += ". Оценка вклада состава в этом срезе имеет статус UNKNOWN"
    else:
        text[-1] += (f". Средний вклад состава равен "
                     f"{figure(b['means']['composition_bp'], signed=True)} простого б.п.")
        text[-1] = text[-1].removesuffix(".")
    text.extend([
        "",
        "Пример для равного номинала. Замена позиции в первой бумаге на равную позицию "
        "во второй при росте первой на 2% и падении второй на 1% дает изменение простой "
        "доходности −15 б.п. при вложенных 5% капитала и одинаковых расходах. Вклад суммы "
        "равен нулю, весь эффект относится к составу",
        "",
        "UNKNOWN отмечает отсутствующую или подавленную оценку. Разовые пробы отражают "
        "одно закрытие из сохраненных состояний при комиссии 10 б.п. на сторону, "
        "заданном стрессе первого месяца и возможном последующем выходе. Годовой VaR остается UNKNOWN",
    ])
    return "\n".join(text) + "\n"


def _csv(path, records):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: "UNKNOWN" if v is None else v for k, v in record.items()} for record in records)


def _flat(item, **labels):
    return dict(**labels, **{k: v for k, v in item.items() if k != "means"}, **item["means"])


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")
    if result["status"] != "OK":
        return
    _csv(out / "comparison.csv", [_flat(item, book=book, pct=pct, scope=scope)
                                   for book, modes in result["books"].items()
                                   for pct, windows in modes.items() for scope, item in windows.items()])
    _csv(out / "sensitivity.csv", [_flat(item, book=book) for book, item in result["sensitivity"].items()])


def main(root, out, data):
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    scope = {book: dict.fromkeys(("0", "50", "100")) for book in BOOKS}
    try:
        from r148 import feed

        rows = tuple(feed.walk(data, outcomes=True))
        scope = feed.scope(rows)
        report = summarize(rows, scope, feed.growth)
    except FileNotFoundError:
        report = dict(status="UNKNOWN", scope=scope, reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        report = dict(status="STOP", scope=scope,
                      reason="Нарушена структура, оценка закрытия или допустимость плана")
    write(out, report)
    print(report["status"])
    return int(report["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
