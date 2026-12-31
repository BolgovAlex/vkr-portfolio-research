"""Опубликовать необратимые сводки R130"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130.results.sol_2.query import request
from r130.results.sol_2.study import (
    CAPITALS, MODES, REFERENCE_CAPITAL, budget_rows, calculate, decimal_text, feed,
)


TASK = Path("research/hq_reviews/r130")
BASE = "ae882462a7a5e5ad1d3265aaddb505b2a3477b06"


def _cell(value):
    if isinstance(value, Fraction):
        return decimal_text(value)
    return "UNKNOWN" if value is None else value


def _json(value):
    if isinstance(value, Fraction):
        return decimal_text(value)
    raise TypeError("Неизвестный тип для JSON")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: _cell(value) for key, value in row.items()} for row in rows)


def continuity(rows, key, *, detail=True):
    """Серия по исходной сетке и годы по правому краю"""
    first, first_failure, first_break, best = None, None, None, []
    current = []
    years = Counter()
    for row in rows:
        if row[key]:
            first = row if first is None else first
            years[row["end"][:4]] += 1
            current.append(row)
            if len(current) > len(best):
                best = current.copy()
        else:
            first_failure = row if first_failure is None else first_failure
            if first is not None and first_break is None:
                first_break = row
            current.clear()

    def point(row):
        if row is None:
            return None
        fields = ("day", "end", "selected", "priced", "positive", "zero", "unpriced_count", "reason") if detail else ("day", "end")
        return {key: row.get(key) for key in fields}

    return {
        "denominator": len(rows),
        "eligible": sum(years.values()),
        "first_ready": point(first),
        "first_failure": point(first_failure),
        "first_break_after_ready": point(first_break),
        "longest": {
            "months": len(best), "first": best[0]["day"] if best else None,
            "last": best[-1]["day"] if best else None, "last_end": best[-1]["end"] if best else None,
        },
        "twelve_month_years": sorted(year for year, count in years.items() if count == 12),
    }


def baseline(repo, rows):
    """Сравнить самостоятельный результат с опубликованными строками R129"""
    path = repo / "research/hq_reviews/r129/results/sol_2/output/dates.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        old = {row["day"]: row for row in csv.DictReader(stream)}
    reference_rows = [r for r in rows if r["mode"] == "CORE" and r["capital"] == REFERENCE_CAPITAL]
    matched, missing, different = 0, 0, 0
    fields = {
        "cash": "cash_weight", "unpriced": "missing_price_weight",
        "rounding": "rounding_weight", "whole": "whole_quantity_weight",
    }
    for row in reference_rows:
        prior = old.get(row["day"])
        if prior is None or row["cash"] is None or row["reason"] in ("ACCOUNT_UNAVAILABLE", "INVALID_ACCOUNT_FRAME"):
            missing += 1
            continue
        agrees = all(decimal_text(row[key]) == prior[value] for key, value in fields.items())
        counts = (row["selected"], row["priced"], row["zero"])
        expected = tuple(int(prior[key]) for key in ("core", "priced", "zero_by_rounding"))
        if agrees and counts == expected:
            matched += 1
        else:
            different += 1
    return {"matched": matched, "unknown": missing, "different": different,
            "status": "STOP" if different else "UNKNOWN" if missing else "OK"}


def scope_check(root, rows):
    points = [feed.FIRST, feed.LAST]
    first = next((r["day"] for r in rows if r["s04"] is True), None)
    if first is not None:
        points.insert(1, first)
    checked = 0
    for day in points:
        expected = [r for r in rows if r["day"] == day]
        if all(r["selected"] is None for r in expected):
            continue
        early = request(root, day)
        late = request(root, day, after=True)
        if "after" in early or early["decision"] != late["decision"]:
            raise ValueError(f"Использован более поздний состав {day}")
        if list(budget_rows(late["after"])) != expected:
            raise ValueError(f"Ограниченный запрос расходится с потоком {day}")
        checked += 1
    return {"dates_checked": checked, "status": "OK" if checked == len(points) else "UNKNOWN"}


def grouped_budget(rows):
    groups = []
    limits = {}
    ranges = {}
    for mode in MODES:
        ranges[mode] = {}
        for capital in CAPITALS:
            sample = [r for r in rows if r["mode"] == mode and r["capital"] == capital]
            covered = [r for r in sample if r["s04"] is True]
            known = [r for r in covered if r["cash"] is not None and r["reason"] not in (
                "INVALID_ACCOUNT_FRAME", "ACCOUNT_UNAVAILABLE", "SIGNAL_UNAVAILABLE",
            )]
            groups.append({
                "mode": mode, "capital": capital, "s04_dates": len(covered), "account_dates_used": len(known),
                "all_prices": sum(r["all_prices"] for r in covered),
                "all_positive": sum(r["all_positive"] for r in covered),
                "positive_lots": sum(r["positive"] or 0 for r in covered),
                "zero_lots_known_price": sum(r["zero"] or 0 for r in covered),
                **{
                    "mean_" + key: sum((r[key] for r in known), Fraction(0)) / len(known) if len(known) >= 2 else None
                    for key in ("cash", "unpriced", "rounding", "whole")
                },
            })
            if capital == CAPITALS[0]:
                ranges[mode]["price"] = continuity(sample, "all_prices")
            ranges[mode][str(capital)] = continuity(sample, "all_positive")
        sample = [r for r in rows if r["mode"] == mode and r["capital"] == REFERENCE_CAPITAL]
        limits[mode] = {
            "scope": len(sample),
            "exact": sum(r["threshold_status"] == "EXACT" for r in sample),
            "lower_bound_only": sum(r["threshold_status"] == "LOWER_BOUND" for r in sample),
            "unknown": sum(r["threshold_status"] == "UNKNOWN" for r in sample),
            "empty": sum(r["threshold_status"] == "EMPTY" for r in sample),
            "known_lower_bound_above_capital": {
                str(capital): sum(r["lower_bound_exceeds_capital"] is True for r in rows
                                  if r["mode"] == mode and r["capital"] == capital)
                for capital in CAPITALS
            },
        }
    return groups, limits, ranges


def summarize_carry(rows, reasons):
    result = {}
    keys = ("positive", "old_units", "old_mark", "full_old_price_path", "quantity_transfer", "common_value",
            "value_agrees", "value_conflict", "no_new_entry", "next_not_selected_or_unmatched",
            "old_units_outside_next", "common_value_outside_next", "calendar_gap")
    for mode in ("V16", "C16"):
        held = [row for row in rows if row["mode"] == mode]
        ordinary = [row for row in held if not row["right_censored"]]
        result[mode] = {
            "all": {key: sum(row[key] for row in held) for key in keys},
            "ordinary": {key: sum(row[key] for row in ordinary) for key in keys},
            "censored": held[-1],
            "reasons": {reason: count for (label, reason), count in reasons.items() if label == mode},
            "old_quantity_runs": continuity([
                r | {"ready": r["positive"] > 0 and r["old_units"] == r["positive"]} for r in held
            ], "ready", detail=False),
            "shared_value_runs": continuity([
                r | {"ready": r["positive"] > 0 and r["value_agrees"] == r["positive"]} for r in ordinary
            ], "ready", detail=False),
        }
    return result


def percent(value):
    return "UNKNOWN" if value is None else decimal_text(100 * value, 2).replace(".", ",") + "%"


def grouped_digits(number):
    return format(number, ",").replace(",", " ")


def section(report):
    groups = report["budgets"]
    rows = "\n".join(
        f'| {r["mode"]} | {grouped_digits(r["capital"])} | {r["all_prices"]} | {r["all_positive"]} | '
        f'{percent(r["mean_unpriced"])} | {percent(r["mean_rounding"])} | {percent(r["mean_whole"])} |'
        for r in groups
    )
    ranges = report["continuity"]["V16"]
    p, q = ranges["price"], ranges[str(CAPITALS[0])]
    start = p["first_ready"]["day"] if p["first_ready"] else "UNKNOWN"
    first_break = p["first_break_after_ready"]
    q_break = q["first_break_after_ready"]
    r129 = report["baseline_r129"]
    limits = report["thresholds"]
    c = report["carry"]["V16"]
    old, censored = c["ordinary"], c["censored"]
    old_run = c["old_quantity_runs"]["longest"]
    value_run = c["shared_value_runs"]["longest"]
    q_10, q_100, q_1000 = [next(r for r in groups if r["mode"] == "V16" and r["capital"] == capital) for capital in CAPITALS]
    return f"""# Капитал, целое количество и старый держатель

На 300 датах CORE использует пригодные восемь полей и кандидат ключа. V16 берет до 16 строк по установленному порядку волатильности, C16 ограничивает этот список однозначным CUSIP до ранжирования. Доли вычислены до чтения последующей оценки. Из 300 сигналов поставка S04 есть на {report["s04_dates"]}. Составы V16 и C16 совпали на {report["selection"]["equal_s04_selections"]} датах с S04

| Отбор | Капитал USD | Все цены | Все количества положительны | Вес без цены | Остаток округления | Стоимость целого количества |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{rows}

Числа дат и средние доли берутся по {report["s04_dates"]} сигналам с S04. Доли выражены от всего капитала на дату. Сверка CORE при 100 000 USD с опубликованной базой R129 дала {r129["matched"]} совпадений, {r129["different"]} расхождений и {r129["unknown"]} дат без сопоставления. У CORE средний остаток округления снижается с {percent(groups[0]["mean_rounding"])} до {percent(groups[2]["mean_rounding"])} при росте капитала с 10 000 до 1 000 000 USD. Вес без цены при этом остается {percent(groups[0]["mean_unpriced"])}. Даже при 1 000 000 USD на {limits["CORE"]["known_lower_bound_above_capital"][str(CAPITALS[2])]} датах CORE хотя бы одна известная цена доказывает нехватку выделенного бюджета

При положительном весе w и известной цене p первая целая акция появляется при капитале не ниже p/w. Для всего набора точный порог равен наибольшему p/w при полном покрытии. При пропуске цены максимум по видимым ценам задает только нижнюю границу. У каждого из V16 и C16 точный порог определен на {q_100["all_prices"]} датах, еще на {limits["V16"]["lower_bound_only"]} есть нижняя граница. На {q_10["all_positive"]} датах с полным покрытием он не превышает 10 000 USD. При 100 000 и 1 000 000 USD хотя бы одна акция на каждую выбранную бумагу получается на {q_100["all_positive"]} и {q_1000["all_positive"]} датах соответственно. Точные значения порогов рассчитываются в локальном запросе

Первая дата полного покрытия V16 и C16 - {start}. Первый разрыв цены после нее - {first_break["day"] if first_break else "UNKNOWN"}, на нем цены есть у {first_break["priced"] if first_break else "UNKNOWN"} из {first_break["selected"] if first_break else "UNKNOWN"} выбранных. Для положительного количества при 10 000 USD первый разрыв - {q_break["day"] if q_break else "UNKNOWN"}, положительны {q_break["positive"] if q_break else "UNKNOWN"} количеств. Максимальная серия полного покрытия по числу месяцев - {p["longest"]["months"]} с {p["longest"]["first"]} по {p["longest"]["last"]} по датам сигналов. Максимум для положительных количеств при 10 000 USD - {q["longest"]["months"]} по числу месяцев. Критерии применены ко всем {report["signals"]} датам, включая ранние и пустые. Число лет с 12 пригодными месяцами по правому краю - {len(p["twelve_month_years"])} по ценам и {len(q["twelve_month_years"])} по положительным количествам при 10 000 USD

На обычных правых краях при 100 000 USD по каждому из V16 и C16 есть {old["positive"]} положительных арифметических количеств. Старая единица известна у {old["old_units"]}, перенос количества и численное сравнение в общей базе доступны у {old["quantity_transfer"]} и {old["common_value"]} соответственно. Среди сравнимых оценок {old["value_conflict"]} различаются. Даже вне следующего выбранного списка или при отсутствии датированной связи с его составом старая единица известна для {old["old_units_outside_next"]} из {old["next_not_selected_or_unmatched"]} позиций. На {old["no_new_entry"]} обычных стыках нового назначения нет. На 31.12.2021 отдельно сохранены {censored["old_units"]} старых количеств при правом цензурировании. На общей сессии сохраняется старая оценка

Если требовать известной единицы только у положительных целых остатков, самая длинная серия охватывает {old_run["months"]} месяцев. При дополнительном требовании совпадения оценок всех таких остатков на общей сессии самая длинная серия составляет {value_run["months"]} по числу месяцев. В обоих случаях критерий относится только к видимой части выбранного состава

На каждой дате капитал задан заново. Историческая доступность версии, поставка и зачисление денег остаются UNKNOWN. Применение к рыночному счету имеет статус STOP
"""


def main(repo, output, private_root):
    rows, carry_table, reasons, selection = calculate(private_root)
    base = baseline(repo, rows)
    checks = scope_check(private_root, rows)
    groups, limits, ranges = grouped_budget(rows)
    report = {
        "base": BASE, "manifest_sha256": sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest(),
        "signals": len(feed.DAYS), "s04_dates": len({r["day"] for r in rows if r["s04"] is True}),
        "selection": selection, "budgets": groups, "thresholds": limits, "continuity": ranges,
        "carry": summarize_carry(carry_table, reasons), "baseline_r129": base, "bounded_queries": checks,
        "historical_availability": "UNKNOWN", "delivery": "UNKNOWN", "market_use": "STOP",
    }
    # Денежные остатки отдельных наборов остаются в локальном запросе
    dates = [{key: value for key, value in row.items() if key not in ("rounding", "whole")} for row in rows]
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "dates.csv", dates)
    write_csv(output / "coverage.csv", groups)
    write_csv(output / "carry.csv", carry_table)
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=_json) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(report), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование python3 -I -B run.py REPO OUTPUT R130_DATA")
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
    except OSError:
        raise SystemExit("STOP - нет доступа к файлам задачи или каталогу результата") from None
    except ValueError as error:
        raise SystemExit(f"STOP - {error}") from None
