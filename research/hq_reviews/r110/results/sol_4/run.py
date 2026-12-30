"""Публичный повтор R110 Sol 4 по закрепленным агрегатам и TEST."""

import argparse
import csv
import gzip
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis import HORIZONS, SIZES, SERIES_COUNTS, TAPE_COUNTS, analyze_quotes, analyze_series

R110 = Path("research/hq_reviews/r110")
BASE = "d9972a13ce8cf3ef0d4a2895d3c919af515b03db"


def read_rows(path, counters):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as file:
        for record in csv.DictReader(file):
            result = {}
            for field, cell in record.items():
                if cell in ("", None):
                    result[field] = None
                elif field in counters:
                    try:
                        result[field] = int(cell)
                    except (ValueError, TypeError) as error:
                        raise ValueError(f"STOP недопустимое целое поле {field}") from error
                else:
                    result[field] = cell
            yield result


def write_csv(out, name, rows):
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _integer(value):
    return f"{value:,}".replace(",", " ") if value is not None else "UNKNOWN"


def _row(*values):
    return "| " + " | ".join(str(value) for value in values) + " |"


def summarize(tables, root):
    manifest = R110 / "sol_4.sha256"
    archive = tables["archive"]
    by_signal = tables["bounds_by_signal"]
    counterexample = next((
        row for row in by_signal if row["c"] == 2000 and row["scenario"] == "FREE"
        and row["status"] == "OK" and row["wrong_positive_upper"] < row["c"] == row["positive_upper"]
    ), None)
    return {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13", "archive_evidence": "COUNTS_ONLY",
        "archive_next_at_final_signal": "UNKNOWN", "archive_firm_identity_and_actual_group": "UNKNOWN",
        "archive_amount_unit": "PERMNO_SIGNAL_PAIR", "synthetic_quotes_unit": "CENT",
        "synthetic_evidence": "SYNTHETIC_ONLY", "archive": archive,
        "windows": tables["windows"], "positive_vs_k_example": counterexample,
        "quote_audit": tables["quote_audit"],
        "combined_quote_scenarios": [row for row in tables["quote_scenarios"] if row["asof_lag"] == "ALL"],
        "real_execution_and_total_return": "UNKNOWN", "market_run": "STOP", "training_run": "STOP",
        "market_years_completed": 0,
    }


def render_section(summary, tables):
    archive = summary["archive"]
    first = archive[0]
    ext = summary["positive_vs_k_example"]
    audit = summary["quote_audit"]
    by_case = {(r["years"], r["c"], r["scenario"]): r for r in summary["windows"]}
    archival_rows = [
        _row(r["years"], r["signals"], r["interior_pairs"], _integer(r["positive_outside_k_observed"]),
             _integer(r["exit_positive_observed"]), _integer(r["other_positive_observed"]))
        for r in archive
    ]
    sensitivity = []
    for years in HORIZONS:
        for c in SIZES:
            free, low, high = (by_case[years, c, mode] for mode in ("FREE", "MIN", "MAX"))
            sensitivity.append(_row(years, _integer(c), free["known_pairs"], free["short_width_pairs"],
                                    _integer(free["max_missing_observed"]), low["certain_loss_dates"],
                                    high["possible_loss_dates"]))
    scenario_labels = {
        "STRICT": "Только положительная цена выбранной версии",
        "ABS_NEGATIVE_TEST": "Модуль отрицательной котировки",
        "PRIOR_POSITIVE_TEST": "Перенос прежней положительной отметки",
        "DROP_OUTSIDE_TEST": "Удаление цены вне списка",
    }
    scenarios = [
        _row(scenario_labels[row["scenario"]], *map(_integer, (
            row["checks"], row["p0_known"], row["p1_known"], row["both_known"],
            row["added_endpoints"], row["removed_endpoints"],
        )))
        for row in summary["combined_quote_scenarios"]
    ]
    both_known = {row["scenario"]: row["both_known"] for row in summary["combined_quote_scenarios"]}
    carried_gain = both_known["PRIOR_POSITIVE_TEST"] - both_known["STRICT"]
    dropped_loss = both_known["STRICT"] - both_known["DROP_OUTSIDE_TEST"]
    example_text = ""
    if ext is not None:
        example_text = (
            f"На сигнале {ext['signal']} f = {_integer(ext['f'])}, k = {_integer(ext['k'])}, "
            f"p = {_integer(ext['positive'])}. Группа из {_integer(ext['c'])} выпусков может иметь "
            f"от {_integer(ext['positive_lower'])} до {_integer(ext['positive_upper'])} положительных цен. "
            f"Подмена P на K дала бы максимум {_integer(ext['wrong_positive_upper'])} "
            "и ошибочно исключила бы возможность полного набора цен. "
        )
    states = {name: sum(row["count"] for row in tables["quote_status"] if row["asof_lag"] == "ALL"
                        and row["state"] == name) for name in ("ABSENT", "BLANK", "ZERO", "NEGATIVE", "POSITIVE_OUTSIDE")}
    examples = {row["example"]: row for row in tables["examples"]}
    outside, negative, longest = (examples[name] for name in ("POSITIVE_OUTSIDE", "NEGATIVE", "LONGEST_CARRY"))
    d = audit["initial_to_latest"]
    archive_table = "\n".join(archival_rows)
    windows_table = "\n".join(sensitivity)
    quotes_table = "\n".join(scenarios)

    return f"""# Наличие следующей цены у членов исторического списка США

На сигнале F содержит f выпусков с допущенными кодами типа и площадки и 253 положительными PRC подряд. P содержит исходные выпуски с положительным PRC на следующем сигнале, в том числе вне следующего списка. K содержит выпуски, сохранившие полный отрезок и допуск на следующем сигнале. По определению K входит в P, а P входит в F. Обозначим p = f − no_next, k = |K|

## Достижимые границы

Группа C размера c выбирается из F, ее пересечение с K имеет размер j. Внутри K все j цен положительны. В F вне K имеется p − k положительных цен и no_next пропусков. Среди c − j остальных членов C число положительных лежит от max(0, c − j − no_next) до min(c − j, p − k). Итого число положительных лежит от **max(j, c − no_next)** до **min(c, j + p − k)**

Оба края и каждое целое между ними достигаются. Для требуемого числа положительных вне K выбирается столько ключей из P вне K и оставшаяся часть из F вне P. Допустимые j лежат от max(0, c + k − f) до min(c, k). При увеличении j на единицу границы целочисленного интервала двигаются максимум на единицу. Соседние интервалы пересекаются или примыкают. Их полное объединение дает от **max(0, c − no_next)** до **min(c, p)**. Для числа выпусков без цены оба края вычитаются из c в обратном порядке

| Окно, лет | Сигналы | Внутренние пары | Положительные цены вне K | Из них вне следующего списка | Из них в списке с неполной историей |
| ---: | ---: | ---: | ---: | ---: | ---: |
{archive_table}

В 25-летнем окне из {_integer(first['positive_outside_k_observed'])} положительных цен вне K только {_integer(first['exit_positive_observed'])} относятся к выходу из списка. Последний сигнал каждого окна относится к ноябрю 2021, его следующий исход UNKNOWN. Таблица [support.csv](support.csv) хранит его f и пустые переходные поля

| Окно, лет | c | Пригодные пары | Пар с f < c | Максимум без цены при свободном j | Дат с неизбежным пропуском при минимальном j | Дат с возможным пропуском при максимальном j |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{windows_table}

{example_text}Во всех трех сценариях состав C остается произвольным. Минимальный и максимальный j задают условия сравнения, их нельзя выбирать по еще неизвестной цене. Суммы помесячных границ описывают пределы для численностей на отдельных датах. Совместная достижимость одной траекторией требует дополнительных связей по выпускам. [Расчет по датам](bounds_by_signal.csv), [итоги окон](windows.csv)

## Версии цен на отдельном TEST

По данным versions выбраны ревизии для обоих концов интервала. Проверено {_integer(audit['normalized_prices_checked'])} значений p0 и p1 на {_integer(audit['snapshots_checked'])} срезах доступности без расхождений с normalized. Число отдельных интервалов равно {_integer(audit['unique_key_intervals'])}. На закрытии интервала обе цены известны у {_integer(d['initial_both'])}, при последнем доступном срезе у {_integer(d['latest_both'])}. У {_integer(d['gained_both'])} интервалов пара цен стала полной позже, и у {_integer(d['valued_pair_revised'])} интервалов с двумя уже известными ценами хотя бы одна цена изменилась. Поздняя публикация не меняет признаки на прежнем сигнале

Из запросов двух цен {_integer(states['ABSENT'])} не имели наблюдаемой записи Q, {_integer(states['BLANK'])} имели пустую цену, {_integer(states['ZERO'])} нулевую, {_integer(states['NEGATIVE'])} отрицательную котировку. Положительная цена вне списка встретилась в {_integer(states['POSITIVE_OUTSIDE'])} запросах. Наблюдение оценивается по постоянному ключу и допустимой версии, независимо от флага eligible

| Правило | Срезы | Известных p0 | Известных p1 | Известны обе | Добавлено цен | Удалено цен |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{quotes_table}

У {outside['key']} на шаге {outside['month']} опубликована положительная цена {outside['raw_price']} центов при eligible = 0. Эта отметка доступна для оценки остатка на данном учебном закрытии. У {negative['key']} на шаге {negative['month']} значение {negative['raw_price']} центов дает UNKNOWN. Его модуль увеличивает только диагностический счетчик. Перенос прежнего наблюдения берет последнюю положительную отметку более раннего месяца в версии, опубликованной к asof. Крайний пример {longest['key']} на шаге {longest['month']} использует цену шага {longest['carry_month']} с давностью {longest['carry_age']} шагов. Перенос добавил {_integer(carried_gain)} срезов с двумя ценами. Исключение вышедших выпусков удалило {_integer(dropped_loss)} срезов с полными ценами. Эти изменения описывают диагностические подстановки. [Причины и примеры](examples.csv), [разрез срезов](quote_scenarios.csv)

Архивные границы относятся к наличию следующего положительного PRC. Реальная доходность с правами, дата доступности версии поставщика и исполнение остаются UNKNOWN. Учебная лента имеет собственные шаги и допустимые публикации. Рыночный расчет и обучение STOP
"""


def run(root, out):
    base = root / R110 / "shared"
    series = list(read_rows(base / "series.csv", ("t", *SERIES_COUNTS)))
    tables = analyze_series(series)
    tables.update(analyze_quotes(
        read_rows(base / "tape.csv.gz", TAPE_COUNTS),
        read_rows(base / "versions.csv.gz", ("end", "asof", "left", "right")),
        read_rows(base / "normalized.csv.gz", ("end", "asof", "p0", "p1")),
    ))
    if (tables["quote_audit"]["distinct_keys"], tables["quote_audit"]["snapshots_checked"]) != (24, 43_056):
        raise ValueError("UNKNOWN неполная сетка учебных ключей и срезов")
    summary = summarize(tables, root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if isinstance(rows, list):
            write_csv(out, name, rows)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, tables), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
