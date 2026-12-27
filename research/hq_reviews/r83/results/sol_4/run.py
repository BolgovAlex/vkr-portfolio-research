"""Готовит датированные снимки R83 и отдельные искусственные опыты Sol 4"""

import argparse
import csv
import hashlib
import json
import sys
import tempfile
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from feed import select


BASE_SHA = "3ef03c929f25bba6b6d9b71f33d5ae7b8db5fbd5"
MANIFEST_SHA = "52f997d53f70a8f4f72031e11091c9de6a93fef27edf5bb3a6672034f530c807"
HUB = Path("research/hq_reviews")
YEARS = ("2019", "2021")
CORRECTION = "2021-08-31"


@dataclass(frozen=True)
class PriceYear:
    year: str
    calendar: list[dict[str, str]]
    schedule: list[dict[str, str]]
    marks: list[dict[str, str]]
    closes: list[dict[str, str]]


def require(match, message):
    if not match:
        raise ValueError(message)


def verify_inputs(root):
    payload = (root / HUB / "r83/sol_4.sha256").read_bytes()
    require(hashlib.sha256(payload).hexdigest() == MANIFEST_SHA, "Изменилась закрепленная опись Sol 4")
    for line in payload.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        require(hashlib.sha256((root / relative).read_bytes()).hexdigest() == digest, f"Изменился вход {relative}")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, rows, fields=None):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys() if fields is None else fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def digest(value):
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_year(root, year):
    hub = root / HUB
    shared = hub / "r82/shared"
    close = read_csv(hub / "r80/panel" / f"closes_{year}.csv")
    require(all(row["year"] == year for row in close), f"Чужой год в closes_{year}")
    calendar, schedule, marks = ([row for row in read_csv(shared / f"{name}.csv") if row["year"] == year]
                                 for name in ("calendar", "schedule", "marks"))
    return PriceYear(year, calendar, schedule, marks, close)


def by_date(rows, field):
    result = defaultdict(list)
    for row in rows:
        result[row[field]].append(row)
    return result


def build_queries(source, through=None, include_mark=True):
    windows = {row["signal"]: row for row in source.schedule}
    signals = [row["date"] for row in source.calendar if row["signal"] == "1"]
    trading = [row["date"] for row in source.calendar if row["trading"] == "1"]
    require(list(windows) == signals and len(signals) == len(source.schedule) == 12, f"Границы сигналов {source.year}")
    require(len(trading) == 253 and trading == sorted(set(trading)) and source.calendar[0]["date"] == trading[0],
            f"Не совпала сетка торговых дат {source.year}")
    cutoff = through or trading[-1]
    signal_days = [day for day in signals if day < cutoff or include_mark and day == cutoff]
    close_days = [day for day in trading[1:] if day <= cutoff]
    marks = by_date(source.marks, "signal")
    closes = by_date(source.closes, "date")
    require(set(marks) == set(signal_days) and set(closes) == set(close_days), f"Пропущенная или лишняя дата {source.year} {cutoff}")
    active, cumulative = {}, {}
    previously_active = set()
    for ordinal, signal in enumerate(signals, 1):
        allowed_first = trading[bisect_left(trading, signal) + 1]
        allowed_end = signals[ordinal] if ordinal < len(signals) else trading[-1]
        window = windows[signal]
        require((window["slot"], window["next_session"], window["end"]) == (str(ordinal), allowed_first, allowed_end),
                f"Границы окна {signal}")
        if signal not in marks:
            continue
        active[signal] = [row["security_id"] for row in sorted(marks[signal], key=lambda row: int(row["ordinal"] or 0))
                          if row["ordinal"]]
        previously_active.update(active[signal])
        cumulative[signal] = frozenset(previously_active)

    def query(phase, signal, day, rows):
        require({row["security_id"] for row in rows} == cumulative[signal], f"Неполный накопительный состав {phase} {day}")
        return {"year": source.year, "signal": signal, "date": day, "active": active[signal],
                "phase": phase, "schedule": windows[signal], "rows": rows}

    for day in trading:
        if day in closes:
            signal = signals[bisect_left(signals, day) - 1]
            yield query("close", signal, day, closes[day])
        if day in marks:
            yield query("mark", day, day, marks[day])


def accepted(query):
    response = select(query)
    require(response["status"] == "OK", f"Срез {query['phase']} {query['date']} отклонен {response.get('issues')}")
    return response


def query_key(query):
    return query["date"], query["phase"]


def truncate_sources(source, date, scratch, *, include_mark=True):
    """Временно сохранить только наблюдения до нужной фазы, затем прочитать копии"""
    marks = [row for row in source.marks if row["signal"] < date or (include_mark and row["signal"] == date)]
    closes = [row for row in source.closes if row["date"] <= date]
    write_csv(scratch / "marks.csv", marks, source.marks[0].keys())
    write_csv(scratch / "closes.csv", closes, source.closes[0].keys())
    return replace(source, marks=read_csv(scratch / "marks.csv"), closes=read_csv(scratch / "closes.csv"))


def check_prefixes(source, baseline, scratch, *, at_correction=False):
    boundaries = sorted({row[name] for row in source.schedule for name in ("signal", "next_session", "end")})
    checks = []
    scenarios = [(day, True) for day in boundaries]
    if at_correction:
        scenarios.append((CORRECTION, False))
    for date, include_mark in scenarios:
        truncated = truncate_sources(source, date, scratch, include_mark=include_mark)
        observed = {query_key(query): accepted(query) for query in build_queries(truncated, date, include_mark)}
        expected = {key: value for key, value in baseline.items() if key[0] < date or
                    (key[0] == date and (include_mark or key[1] == "close"))}
        require(observed == expected, f"Срез изменился после отсечения {date}")
        checks.append(check_record(source.year, date, "truncate_through_signal" if include_mark else "truncate_through_close",
                                   "OK", "IDENTICAL_PREFIX", len(observed)))
    return checks


def check_record(year, date, case, status, reason, responses):
    return {"year": year, "date": date, "case": case, "status": status, "reason": reason, "matched_responses": responses}


def rejection_check(query, variant, expected_reason):
    response = select(query)
    require(set(response) == {"status", "issues"} and response["status"] == "STOP"
            and response["issues"][0]["reason"] == expected_reason, f"Не отклонена подмена {variant} {query['date']}")
    return check_record(query["year"], query["date"], variant, "STOP", response["issues"][0]["reason"], 0)


def gap_rows(query, response):
    lookup = {row["security_id"]: row for row in query["rows"]}
    close = query["phase"] == "close"
    for code, reason in response["payload"]["missing"].items():
        active = code in query["active"]
        first = query["date"] == query["schedule"]["next_session"]
        decision = "" if close else ("ACTIVE_IN_DECISION" if active else "POSITIVE_INCOMING_POSITION")
        yield {"year": query["year"], "signal": query["signal"], "date": query["date"], "stream": query["phase"],
               "security_id": code, "active": int(active), "source_status": lookup[code]["status"], "reason": reason,
               "decision_mark_when": decision, "trade_price_when": "SUBMITTED_ORDER" if close and first else "",
               "revaluation_when": "POSITIVE_INCOMING_POSITION" if close else "",
               "end_mark_when": "POSITIVE_REMAINING_POSITION" if close else ""}


def process_static(source, scratch):
    queries = list(build_queries(source))
    baseline = {query_key(query): accepted(query) for query in queries}
    require(len(baseline) == 264, f"Ожидалось 264 среза {source.year}")
    reverse = {query_key(query): accepted(query) for query in reversed(queries)}
    require(reverse == baseline, f"Изменение результата при перестановке {source.year}")
    records = [check_record(source.year, "", "reverse_calls", "OK", "IDENTICAL_SLICES", len(reverse))]
    records.extend(check_prefixes(source, baseline, scratch, at_correction=source.year == "2021"))
    wrong = next(query for query in queries if query["phase"] == "close")
    wrong_rows = [dict(row) for row in wrong["rows"]]
    wrong_rows[0]["date"] = wrong["signal"]
    records.append(rejection_check(wrong | {"rows": wrong_rows}, "row_date_substitution", "ROW_KEY_MISMATCH"))
    correction, correction_rows = None, []
    if source.year == "2021":
        old, new = baseline[(CORRECTION, "close")], baseline[(CORRECTION, "mark")]
        new_first = next(query["schedule"]["next_session"] for query in queries if query_key(query) == (CORRECTION, "mark"))
        following = baseline[(new_first, "close")]
        require(new["active"] == following["active"] and old["active"] != new["active"], "Перепутана фаза корректировки")
        swapped = next(query for query in queries if query_key(query) == (CORRECTION, "close")) | {"active": new["active"]}
        records.append(rejection_check(swapped, "new_rank_on_old_close", "ORDINAL_MISMATCH"))
        correction = {"date": CORRECTION, "close_signal": old["signal"], "mark_signal": CORRECTION,
                      "next_close": new_first, "removed": sorted(set(old["active"]) - set(new["active"])),
                      "added": sorted(set(new["active"]) - set(old["active"])),
                      "close_codes": len(old["payload"]["ids"]), "mark_codes": len(new["payload"]["ids"]),
                      "close_gaps": len(old["payload"]["missing"]), "mark_gaps": len(new["payload"]["missing"])}
        for stream, reply in (("close", old), ("mark", new), ("close", following)):
            for rank, code in enumerate(reply["active"], 1):
                correction_rows.append({"year": source.year, "date": reply["date"], "stream": stream,
                                        "signal": reply["signal"], "ordinal": rank, "security_id": code,
                                        "missing_reason": reply["payload"]["missing"].get(code, "")})

    digests, gaps = [], []
    for query in queries:
        reply = baseline[query_key(query)]
        digests.append({"year": reply["year"], "signal": reply["signal"], "date": reply["date"], "stream": query["phase"],
                        "active_sha256": digest(reply["active"]), "payload_sha256": digest(reply["payload"])})
        gaps.extend(gap_rows(query, reply))
    counts = {
        "slices": dict(Counter(row["stream"] for row in digests)),
        "gaps": dict(Counter(row["stream"] for row in gaps)),
        "active_gaps": {stream: sum(row["active"] for row in gaps if row["stream"] == stream) for stream in ("mark", "close")},
        "source_statuses": dict(Counter(row["source_status"] for row in gaps)),
        "prefix_checks": sum(row["case"].startswith("truncate") for row in records),
    }
    return digests, gaps, records, correction, correction_rows, counts


def write_section(output, report, rows):
    static = report["static"]
    correction = report["correction"]
    examples = [row for row in rows if row["model"] == "H" and row["year"] == "2019"]
    table_rows = []
    for quote in examples:
        if quote["condition"] != "last_allowed":
            continue
        first_refused = next(row for row in examples if row["condition"] == "first_refused"
                             and row["side"] == quote["side"] and row["reference_cents"] == quote["reference_cents"])
        side = "покупка" if quote["side"] == "buy" else "продажа"
        percent = f'{100 * Decimal(quote["incremental_cost_fraction_of_capital"]):.8f}'
        table_rows.append(f'| {quote["reference_cents"] / 100:.2f} | {side} | {quote["price_cents"]} / {first_refused["price_cents"]} '
                          f'| {quote["adverse_bp"]} / {first_refused["adverse_bp"]} | {quote["gross_price_deterioration_usd"]} '
                          f'| {quote["charged_fee_usd"]} | {quote["incremental_cost_usd"]} | {percent} |')
    table = "\n".join(table_rows)
    text = f"""# Когда пропущенная цена останавливает отдельную книгу

**Область проверки.** Для двух стартов США подготовлены 24 среза сигнальных отметок и 504 среза дневных закрытий. На 31.08.2021 закрытие еще относится к сигналу {correction['close_signal']}. Размер перечня закрытия - {correction['close_codes']}, пробелов - {correction['close_gaps']}. В отдельном срезе сигнала 31.08 длина перечня - {correction['mark_codes']}, пробелов - {correction['mark_gaps']}. В активном наборе сменилось {len(correction['removed'])} из 16 выпусков. Новый состав впервые используется для закрытия {correction['next_close']}. Подмена состава в прежнем закрытии дает `STOP`

В 2019 выявлено {static['2019']['gaps']['mark']} сигнальных и {static['2019']['gaps']['close']} дневных пробелов, в 2021 соответственно {static['2021']['gaps']['mark']} и {static['2021']['gaps']['close']}. Среди 4 032 дневных ключей активных выпусков на старт не подтверждены {static['2019']['active_gaps']['close']} и {static['2021']['active_gaps']['close']}. Сигнальная отметка нужна для текущих 16 выпусков и положительного остатка вне текущего состава. Для сделки нужна цена по поданной заявке, для переоценки - цена положительной позиции. Эти условия указаны по каждому пропуску. В срезах сохранены исходные причины, в операции неизвестная необходимая цена возвращает `UNKNOWN`

**Критерий остановки.** Пусть P - коды с ненулевой входящей позицией, O - коды поданных заявок, U - коды с неизвестной ценой. `close` читает цены только на объединении P и O. Поэтому ценовой пропуск влияет на закрытие тогда и только тогда, когда U пересекает это объединение, при корректных остальных входах. В копиях одного вымышленного случая закрытие проходит при нулевом остатке без заявки. Удержание, покупка с нулевого остатка и продажа удерживаемой бумаги останавливают закрытие на поле цены. Известная цена за лимитом дает нулевое исполнение. При обязательном выходе акции остаются в книге. Следующая дневная переоценка еще возможна по доступной цене. Непогашенный обязательный выход препятствует следующему решению. Остальные книги проверяются по собственным позициям и заявкам

**Граница на тиках.** Для вымышленных цен C = 1 000 и 3 725 центов задан лимит от исходного Close в 5% с округлением внутрь до целого цента. В центах обозначим k = floor(0,05 × C). Покупка проходит по цене до C + k включительно, продажа - от C − k включительно. У обеих сторон последний допустимый сдвиг составляет k центов, первый недопустимый - k + 1. Неблагоприятное движение измеряется как 10 000 × |P − C| / C в б.п. от заранее заданного Close. При ухудшении цены на Δ USD за акцию и количестве q дополнительная стоимость принятой покупки равна q × Δ × (1 + 0,0003), принятой продажи - q × Δ × (1 − 0,0003). Ставка 3 б.п. применяется к обороту, поэтому комиссия при ухудшении цены покупки растет, а при ухудшении цены продажи снижается

| Close, USD | Сторона | Последний проход / первый отказ, центы | Смещения, б.п. | Ухудшение цены, USD | Комиссия на лимите, USD | Доп. стоимость к Close, USD | Доля капитала, % |
|---:|---|---:|---:|---:|---:|---:|---:|
{table}

Например, покупка при Close 37,25 USD проходит на 39,11 USD. В сравнении с исполнением по Close движение стоит 148,80 USD, комиссия увеличивается с 0,89400 до 0,93864 USD, дополнительная стоимость 148,84464 USD. Знаменатель доли - 100 000 USD начального капитала. На следующем тике 39,12 USD исполнение и комиссия нулевые. Изменение состава тогда равно пропущенным 80 акциям. Предусмотренная при исходном Close оплата покупки 2 980,89400 USD не возникает. Это пропуск сделки, результат которого зависит от того, что произошло бы с удерживаемыми или купленными акциями после этого дня

**Граница вывода.** Допуск к рыночному расчету `NOT_GRANTED`. Эти проверки показывают зависимость от цены, состояние отказа и чувствительность в искусственной модели. Фактическое исполнение, глубина и проскальзывание по одному Close остаются `UNKNOWN`
"""
    (output / "section.md").write_text(text, encoding="utf-8")


def run(root, output):
    verify_inputs(root)
    output.mkdir(parents=True, exist_ok=False)
    digests, gaps, checks, correction_rows = [], [], [], []
    summary = {"base_sha": BASE_SHA, "input_manifest_sha256": MANIFEST_SHA, "role": "sol_4",
               "market_admission": "NOT_GRANTED", "static": {}}
    calendars = []
    with tempfile.TemporaryDirectory() as work:
        for year in YEARS:
            source = load_year(root, year)
            outputs = process_static(source, Path(work))
            slices, missing, diagnostics, correction, selected, stats = outputs
            digests.extend(slices)
            gaps.extend(missing)
            checks.extend(diagnostics)
            correction_rows.extend(selected)
            summary["static"][year] = stats
            if correction is not None:
                summary["correction"] = correction
            calendars.append(source.calendar)
    write_csv(output / "slices.csv", digests)
    write_csv(output / "gaps.csv", gaps)
    write_csv(output / "feed_checks.csv", checks)
    write_csv(output / "composition.csv", correction_rows)

    from experiment import experiments

    tick_rows, bounds = [], []
    for calendar in calendars:
        tick, boundary_rows = experiments(calendar)
        tick_rows.extend(tick)
        bounds.extend(boundary_rows)
    write_csv(output / "execution.csv", tick_rows)
    write_csv(output / "boundaries.csv", bounds)
    summary["synthetic"] = {"scope": "SYNTHETIC_ONLY", "boundaries": len(bounds),
                            "statuses": dict(Counter(row["status"] for row in bounds)), "tick_rows": len(tick_rows)}
    summary["static"]["structural_probes"] = dict(Counter(row["status"] for row in checks))
    (output / "summary.json").write_text(json.dumps(summary, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                                         encoding="utf-8")
    write_section(output, summary, tick_rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
