"""Повтор Sol 4 по опубликованным группам пропусков R114."""

import argparse
import csv
import hashlib
import json
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import SCOPES, WINDOWS, analyze
from api import HORIZONS

R114 = Path("research/hq_reviews/r114")
BASE = "99eb514a275b962153243f241e2fde3c9a30f5d4"
CSV_NAMES = ("returns", "increments", "month_context", "routes", "route_totals", "monthly")


def _number(value):
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else float(value)
    return value


def _machine(value):
    if isinstance(value, dict):
        return {key: _machine(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_machine(item) for item in value]
    return _number(value)


def write_csv(out, name, rows):
    fields = list(rows[0])
    ratios = [field for field in fields if any(isinstance(row[field], Fraction) for row in rows)]
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=(*fields, *(f"{name}_exact" for name in ratios)), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            values = {field: _number(value) for field, value in row.items()}
            values.update({f"{field}_exact": str(row[field]) if row[field] is not None else None for field in ratios})
            writer.writerow(values)


def build(root):
    with (root / R114 / "shared/gaps.csv").open("r", encoding="utf-8", newline="") as file:
        return analyze(csv.DictReader(file))


def summarize(tables, root):
    manifest = R114 / "sol_4.sha256"
    return {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "archive_last_session": "2021-12-31",
        "unit": "PERMNO_SIGNAL_PAIR", "months_with_gaps": tables["months_with_gaps"],
        "horizons_sessions": list(HORIZONS),
        "returns": [row for row in tables["returns"] if row["price"] == "all" or row["horizon_sessions"] == 21],
        "increments": [row for row in tables["increments"] if row["price"] == "all"],
        "month_context": [row for row in tables["month_context"] if row["price"] == "all"],
        "route_totals": tables["route_totals"], "history_flag_unknown": tables["history_flag_unknown"],
        "price_at_missing_closing": "UNKNOWN", "reason_for_cessation": "UNKNOWN",
        "execution_and_holder_proceeds": "UNKNOWN", "historical_publication_time": "UNKNOWN",
        "market_years_completed": 0, "market_run": "STOP",
    }


def _int(value):
    return f"{value:,}".replace(",", " ")


def _pct(value):
    if value is None:
        return "UNKNOWN"
    f = Fraction(value) * 100
    return f"{Decimal(f.numerator) / Decimal(f.denominator):.4f}".replace(".", ",")


def _row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def _rate_range(row):
    return f"{_pct(row['lower_rate'])} до {_pct(row['upper_rate'])}"


def render_section(summary, tables):
    follow = {(row["window"], row["cohort"], row["price"], row["horizon_sessions"]): row for row in tables["returns"]}
    context = {(r["window"], r["cohort"], r["price"]): r for r in tables["month_context"]}
    route = {(r["window"], r["cohort"]): r for r in summary["route_totals"]}
    old, december, full = WINDOWS
    period_names = {old: "Январь 1997 - ноябрь 2021", december: "Декабрь 2021", full: "Январь 1997 - декабрь 2021"}
    subtype = {"absent": "Нет строки", "blank": "Пустая цена", "quote": "Котировочная оценка", "zero": "Нулевая цена"}
    combined_rows, price_rows = [], []
    for period in WINDOWS:
        for scope in SCOPES:
            r = follow[period, scope, "all", 21]
            before = context[period, scope, "all"]
            combined_rows.append(_row(period_names[period], scope, _int(r["pairs"]),
                                      *(_int(follow[period, scope, "all", h]["returned"]) for h in HORIZONS),
                                      _int(r["censored"]), _rate_range(r),
                                      _int(before["no_positive_in_month"]), _int(before["positive_in_month"])))
    for price, label in subtype.items():
        r = follow[full, "all", price, 21]
        price_rows.append(_row(label, _int(r["pairs"]), *(_int(follow[full, "all", price, h]["returned"]) for h in HORIZONS),
                               _int(r["not_seen"]), _int(r["censored"]), _rate_range(r)))
    old_case, new_case, total = (follow[period, "all", "all", 21] for period in WINDOWS)
    old_first = follow[old, "all", "all", 1]["returned"]
    old_next = follow[old, "all", "all", 5]["returned"]
    quote_days = [follow[old, "all", "quote", horizon]["returned"] for horizon in HORIZONS]
    blank_days = [follow[old, "all", "blank", horizon]["returned"] for horizon in HORIZONS]
    path = route[full, "all"]
    uncertain = follow[full, "all", "absent", 21]
    old_absent = follow[old, "all", "absent", 21]
    persistent_no_price = context[old, "all", "absent"]["zero_inside_not_seen_21"]
    codes_out = sum(r["pairs"] for r in tables["routes"] if r["window"] == full and r["cohort"] == "all"
                    and r["reason"] == "OUTSIDE_CODES")
    quoted_returns = follow[old, "all", "quote", 21]
    tab = "\n".join(combined_rows)
    prices = "\n".join(price_rows)

    return f"""# Сроки возврата положительной отметки после пропуска в США

Единица анализа - пара выпуска и сигнала, у которой на следующем закрытии end отсутствует строго положительная цена. Первые 299 месяцев с января 1997 по ноябрь 2021 дают {_int(old_case['pairs'])} пар, декабрь 2021 добавляет {_int(new_case['pairs'])}. В p60 и q60 входят пары, для которых на сигнале известны соответственно строгая и расширенная истории 60 месяцев. Группа p60 входит в q60. Числа описывают пропуски в архивной версии разработки

## Что измеряет возврат

Если первая известная положительная отметка приходится на сессию от 1 до d после end, исход RETURNED. Возврат позже d дает NOT_SEEN для срока d. При отсутствии возврата и наблюдении всех d сессий исход тоже NOT_SEEN, при неполном сроке CENSORED. revisit применяют ретроспективно с уже наблюденным follow. Для вывода об отсутствии отметки должны истечь все d сессий. Положительное наблюдение до истечения срока уже устанавливает возврат. На закрытии end значение follow равно нулю, поэтому все три срока для этого решения еще цензурированы

При R подтвержденных возвратах, A установленных отсутствиях и C цензурированных случаях из N = R + A + C доля лежит от R/N до (R + C)/N. Края достигаются при отсутствии возвратов в ненаблюдаемой части всех C случаев либо при возврате всех C в оставшиеся сессии. Доля R/(R + A) использует только случаи с известным вердиктом. В расчетах есть также доля среди пар с полностью наблюдавшимся сроком. Пустая доля означает нулевой знаменатель. Эти доли приведены отдельно в [разложении по срокам](returns.csv)

| Месяцы | Группа | Все пары N | Возврат к 1 | К 5 | К 21 | Цензурировано к 21 | Полные границы к 21, % | Без положительной отметки внутри месяца | С положительной отметкой внутри |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{tab}

В исходных {_int(old_case['pairs'])} случаях срок 21 сессия наблюдался полностью. Возврат за одну сессию наблюдался у {_int(old_first)} из {_int(old_case['returned'])} возвратов, известных к 21-й сессии. Между 1-й и 5-й добавилось {_int(old_next - old_first)} пар, или {_pct(Fraction(old_next - old_first, old_case['pairs']))} процентного пункта от общей доли. Между 5-й и 21-й прибавилось еще {_int(old_case['returned'] - old_next)} пар, или {_pct(Fraction(old_case['returned'] - old_next, old_case['pairs']))} процентного пункта

Декабрьские {_int(new_case['pairs'])} случаев имеют follow = 0. На каждом сроке возможны от 0 до {_int(new_case['pairs'])} возвратов, доля среди классифицированных случаев UNKNOWN. По всем 300 месяцам к 21-й сессии число подтвержденных возвратов составляет {_int(total['returned'])} при {_int(total['known_verdicts'])} известных вердиктах. Полная доля находится между {_int(total['returned'])}/{_int(total['pairs'])} и {_int(total['upper_returned_count'])}/{_int(total['pairs'])}

Приращение между сроками a и b считает первые возвраты после a и не позднее b. Для полной группы к подтвержденному приращению может добавиться от нуля до C на сроке b. Каждый такой случай может вернуться после max(a, follow) и до b либо остаться без возврата. Верхние границы соседних приращений могут использовать одни и те же цензурированные пары. [Приращения по каждому типу](increments.csv), [контроль по месяцам](monthly.csv)

## Куда направить первичную проверку

| Тип на end, все 300 месяцев | Все пары N | Возврат к 1 | К 5 | К 21 | Отсутствие за 21 | Цензурировано к 21 | Полные границы к 21, % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{prices}

Для поиска по торгам приоритет получают {_int(path['TRADES'])} пар. В них на end сохранена строка с допущенными кодами либо после временного отсутствия строки наблюдается возврат. Первичная проверка ищет цену на самом end. У котировочных оценок подтверждено {quote_days[0]}, {quote_days[1]} и {quote_days[2]} возвратов на сроках 1, 5 и 21. К 21-й сессии это {_pct(quoted_returns['lower_rate'])}% из {_int(quoted_returns['pairs'])} пар. Для пустой цены счетчики равны {blank_days[0]}, {blank_days[1]} и {blank_days[2]}. Поэтому первая сессия дает основной ориентир для котировочных оценок, а для пустых цен существенная часть подтвержденных возвратов появляется с 6-й по 21-ю сессию

Число пар для проверки изменений выпуска и кодов составляет {_int(path['ISSUE_REVIEW'])}. Это {_int(old_absent['not_seen'])} случаев без строки на end и без положительной отметки за полностью наблюдаемые 21 сессию, плюс {_int(codes_out)} строк с кодами вне допуска. Среди первых {_int(persistent_no_price)} не имели положительной отметки и внутри исходного месяца. Здесь отдельно нужно подтвердить идентичность выпуска, статус обращения и возможные корпоративные события. Еще {_int(path['UNKNOWN'])} пар без строки остаются с маршрутом UNKNOWN по правой границе. Для всех {_int(uncertain['pairs'])} пар без строки верхняя граница доли возврата за 21 сессию составляет {_pct(uncertain['upper_rate'])}%. [Разложение маршрутов](routes.csv), [наблюдения внутри месяца](month_context.csv)

Следующая положительная отметка помогает выбрать направление поиска. Для закрытия пропуска нужна датированная цена на end и отдельная проверка версии. Причина отсутствия записи, делистинг, цена исполнения и расчет по позиции остаются UNKNOWN. Пройденных программой рыночных лет здесь 0, рыночный расчет STOP
"""


def run(root, out):
    tables = build(root)
    summary = summarize(tables, root)
    out.mkdir(parents=True, exist_ok=False)
    for name in CSV_NAMES:
        write_csv(out, name, tables[name])
    (out / "summary.json").write_text(json.dumps(_machine(summary), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, tables), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
