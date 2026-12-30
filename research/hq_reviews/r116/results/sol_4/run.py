"""Выходы R116 Sol 4 по закрепленным ценовым наблюдениям S04."""

import argparse
import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

# Прямой запуск с -I исключает каталог сценария из sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import UNKNOWN
from audit import MODES, SCENARIOS, ablation_summary, analyze

CYCLE = Path("research/hq_reviews/r116")
BASE = "3da4708a987c42089328151168c909224444af7a"
CSV_NAMES = ("restored_rows", "source_effects", "cta_differences")


def _read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def _comparisons(rows):
    differences = [Fraction(row["cta_minus_old_usd_exact"]) for row in rows]
    return {
        "issue_dates": len({(row["issue"], row["date"]) for row in rows}),
        "path_comparisons": len(rows),
        "positive": sum(amount > 0 for amount in differences),
        "negative": sum(amount < 0 for amount in differences),
        "equal": sum(amount == 0 for amount in differences),
        "path_comparisons_above_cent": sum(row["abs_above_one_cent"] for row in rows),
        "path_comparisons_equal_cent": sum(row["abs_equal_one_cent"] for row in rows),
        "issue_dates_above_cent": len({
            (row["issue"], row["date"]) for row in rows if row["abs_above_one_cent"]
        }),
        "extremes": {
            unit: {
                "min": min(rows, key=lambda row: Fraction(row[field])),
                "max": max(rows, key=lambda row: Fraction(row[field])),
            }
            for unit, field in (("USD", "cta_minus_old_usd_exact"), ("bp", "cta_minus_old_bp_exact"))
        },
    }


def _restorations(rows):
    out = {}
    for code in ("BAR", "BASIS"):
        subset = [row for row in rows if row["old_quote"] == code]
        out[code] = {
            "path_rows": len(subset),
            "issue_dates": len({(row["issue"], row["date"]) for row in subset}),
            "basis_failure_flagged_here": sum(row["basis_failure_on_row"] == "1" for row in subset),
            "main_providers": dict(Counter(
                row["main_provider"] for row in subset if row["main"] != UNKNOWN
            )),
            "cta_first_providers": dict(Counter(
                row["cta_first_provider"] for row in subset if row["cta_first"] != UNKNOWN
            )),
            "old_position_value": UNKNOWN,
        }
    return out


def _redundant_sources(rows):
    lost_in_all = {
        (row["issue"], row["date"]) for row in rows
        if row["scenario"] == "NO_ALL" and row["main_effect"] == "DISAPPEARED"
    }
    lost_in_singles = {
        (row["issue"], row["date"]) for row in rows
        if row["scenario"] != "NO_ALL" and row["main_effect"] == "DISAPPEARED"
    }
    joint_only = lost_in_all - lost_in_singles
    return [
        {"issue": row["issue"], "date": row["date"], "price_usd": row["main_full"]}
        for row in rows
        if row["scenario"] == "NO_CTA" and row["main_effect"] == "UNCHANGED"
        and row["reason_full"] != row["reason_without"]
        and (row["issue"], row["date"]) in joint_only
    ]


def summarize(root, result):
    inputs = root / CYCLE / "shared"
    prepared = _read_json(inputs / "counts.json")
    scope = _read_json(inputs / "scope.json")
    if result["coverage"] != prepared["coverage"] or result["keys_by_rule"] != prepared["keys_by_rule"]:
        raise ValueError("STOP расхождение контрольных счетчиков")
    if (result["coverage"]["keys"], result["coverage"]["rows"]) != (scope["keys"], scope["daily"]):
        raise ValueError("STOP расхождение размера панели")

    return {
        "base_sha": BASE,
        "input_manifest": (CYCLE / "sol_4.sha256").as_posix(),
        "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "panel": "S04 development",
        "first_signal_month": "2010-07",
        "last_session": "2021-12-31",
        "scope": {"issues": scope["issues"], "paths": scope["paths"], "shared_keys": scope["shared"]},
        "full_coverage": result["coverage"],
        "full_reasons": result["keys_by_rule"],
        "restored_by_initial_quote": _restorations(result["restored_rows"]),
        "ablation": ablation_summary(result),
        "joint_only_price_losses": _redundant_sources(result["source_effects"]),
        "cta_comparisons": _comparisons(result["cta_differences"]),
        "historical_availability_of_cta_versions": UNKNOWN,
        "old_position_value_without_reconciled_quantity": UNKNOWN,
        "auction_execution": UNKNOWN,
        "execution_allowed": False,
        "wide_market_run": "STOP",
    }


def _number(number):
    return f"{number:,}".replace(",", " ")


def _display(raw):
    return raw.rstrip("0").rstrip(".").replace(".", ",") if "." in raw else raw


def section(summary, result):
    coverage = summary["full_coverage"]
    restored = summary["restored_by_initial_quote"]
    rules = summary["full_reasons"]
    ablation = summary["ablation"]
    cta = summary["cta_comparisons"]
    bar = next(row for row in result["restored_rows"] if row["old_quote"] == "BAR")
    unresolved = next(
        row for row in result["restored_rows"]
        if row["old_quote"] == "BASIS" and row["basis_failure_on_row"] == "0"
    )
    labels = {"NO_CTA": "CTA", "NO_ANCHOR": "Отметка на сигнале", "NO_EXTRA": "Дополнительные оценки", "NO_ALL": "Все три класса"}
    lines = [
        "# Какая цена появляется после устранения пропуска",
        "",
        "В панели разработки S04 от июля 2010 по 31.12.2021 число уникальных пар выпуска и сессии "
        f"равно {_number(coverage['keys'])}, число исходных строк путей равно {_number(coverage['rows'])}. "
        f"Из {_number(coverage['old_missing'])} пар без исходной цены в {coverage['new_marks']} появилась "
        f"условная оценка одной акции. CTA дала {rules['CTA_GAP']} таких пар, дополнительные оценки "
        f"дали {rules['VALUATION']}. Из {coverage['old_ambiguous']} пар с двумя разными исходными ценами "
        f"единая CTA принята в {coverage['resolved_overlap']} случаях. "
        f"Число нерешенных пар равно {_number(coverage['main_missing'])} в основном варианте "
        f"и {_number(coverage['cta_first_missing'])} при приоритете CTA",
        "",
        "## Что меняется при удалении источника",
        "",
        "Единица счета в таблице - пара выпуска и даты, знаменатель для каждой проверки равен размеру панели. "
        "Направление изменения считается от полной версии к версии без указанного класса. "
        "База для сдвига в б.п. в таблице эффектов - положительная цена полной версии на том же ключе",
        "",
        "| Удален класс | Основной, исчезло / появилось | Приоритет CTA, исчезло / выросло / снизилось | Дат с исчезновением цены | Новых конфликтов | Изменилось предупреждение |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for scenario in SCENARIOS:
        row = ablation[scenario]
        main, first = (row[mode]["price_effects"] for mode in MODES)
        lines.append(
            f"| {labels[scenario]} | {main['DISAPPEARED']} / {main['APPEARED']} "
            f"| {first['DISAPPEARED']} / {first['INCREASED']} / {first['DECREASED']} "
            f"| {row['main']['calendar_dates_with_price_disappearing']} | {row['conflicts_created']} | {row['warning_changed']} |"
        )

    redundancy = " и ".join(
        f"выпуск {row['issue']} на {row['date']} с ценой {_display(row['price_usd'])} USD"
        for row in summary["joint_only_price_losses"]
    )
    no_cta = ablation["NO_CTA"]
    no_all = ablation["NO_ALL"]
    lines.extend([
        "",
        f"Без CTA снова возникают {no_cta['conflicts_created']} конфликтов двух путей и теряются еще "
        f"{no_cta['main']['price_effects']['DISAPPEARED'] - no_cta['conflicts_created']} цены там, где исходных "
        f"цен не было. Одновременно {no_cta['conflicts_cleared']} конфликтов CTA с единственной оценкой S04 "
        "исчезают, и основной вариант снова выдает S04. При переходе от приоритета CTA к S04 цена снижается "
        f"на {no_cta['cta_first']['price_effects']['DECREASED']} ключах и растет "
        f"на {no_cta['cta_first']['price_effects']['INCREASED']}. "
        f"На {no_cta['cta_first']['calendar_dates_requiring_class_for_full_price']} календарных датах CTA нужна "
        "хотя бы одному выпуску для сохранения точного значения в варианте с ее приоритетом",
        "",
        f"Удаление отметки на сигнале меняет {ablation['NO_ANCHOR']['warning_changed']} предупреждений "
        "о расхождении источников. Цены в обеих версиях сохраняются. "
        f"Отдельное удаление дополнительных оценок лишает цены {ablation['NO_EXTRA']['main']['price_effects']['DISAPPEARED']} пар. "
        f"При совместном удалении теряются {no_all['main']['price_effects']['DISAPPEARED']} цен. "
        f"CTA и дополнительная оценка взаимозаменяемы по числу в {len(summary['joint_only_price_losses'])} "
        f"случаях. Это {redundancy}. "
        "Цена этих пар исчезает только при совместном удалении. Совпадение чисел оставляет независимость свидетельств UNKNOWN",
        "",
        "## Точные расхождения и единица акции",
        "",
        f"На {cta['issue_dates']} спорных парах есть {cta['path_comparisons']} сопоставлений CTA со старой ценой "
        f"отдельного пути. CTA выше S04 в {cta['positive']} случае, ниже в {cta['negative']}, совпадает в "
        f"{cta['equal']}. Абсолютная разность превышает 0,01 USD в "
        f"{cta['path_comparisons_above_cent']} строках на {cta['issue_dates_above_cent']} парах, еще "
        f"в {cta['path_comparisons_equal_cent']} случаях разность ровно один цент. Все точные расхождения "
        "по общему правилу сохранены. Порог в один цент служит отдельной диагностикой",
        "",
        f"Диапазон CTA минус S04 составляет от {_display(cta['extremes']['USD']['min']['cta_minus_old_usd'])} "
        f"до {_display(cta['extremes']['USD']['max']['cta_minus_old_usd'])} USD на акцию и от "
        f"{_display(cta['extremes']['bp']['min']['cta_minus_old_bp'])} до "
        f"{_display(cta['extremes']['bp']['max']['cta_minus_old_bp'])} б.п. Базисные пункты равны "
        "10 000 × (CTA - S04) / S04, на уровне каждой строки берется ее прежняя положительная цена",
        "",
        f"Из {_number(coverage['old_missing_rows'])} пустых исходных строк новые отметки получены в "
        f"{len(result['restored_rows'])}. В {restored['BASIS']['path_rows']} строках BASIS на "
        f"{restored['BASIS']['issue_dates']} парах известна цена одной действующей акции, "
        f"а единица старого остатка UNKNOWN. Только {restored['BASIS']['basis_failure_flagged_here']} "
        "из этих строк имеют новый флаг ошибки базы. Например, выпуск "
        f"{unresolved['issue']} на {unresolved['date']} получил оценку "
        f"{_display(unresolved['main'])} USD при сохраняющемся статусе BASIS. "
        f"Единственная восстановленная строка BAR относится к выпуску {bar['issue']} на {bar['date']}. "
        f"CTA дает {_display(bar['main'])} USD, оценка старого остатка требует подтвержденного количества "
        f"в согласованной единице. У {coverage['previously_priced_rows_now_pending']} прежде оцененных "
        "строк основной вариант оставляет цену спорной",
        "",
        "Сводка CTA - консолидированная оценка сессии. Цена исполнения, подтверждение аукциона, "
        "доступность исторической версии и стоимость старого остатка с неустановленной базой остаются UNKNOWN. "
        "Расчет счета широкого рынка STOP. Результат ограничен панелью S04, для широкой истории нужна "
        "проверенная датированная связь выпусков и событий",
        "",
        "[Восстановленные строки](restored_rows.csv), [исключение источников](source_effects.csv), [точные расхождения CTA](cta_differences.csv)",
    ])
    return "\n".join(lines) + "\n"


def run(root, out):
    result = analyze(root / CYCLE / "shared")
    summary = summarize(root, result)
    out.mkdir(parents=True, exist_ok=False)
    for name in CSV_NAMES:
        rows = result[name]
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary, result), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
