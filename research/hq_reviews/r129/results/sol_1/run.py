"""Потоковый отчет о долях и цене пропусков на 300 сигналах"""

import csv
import json
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3])]

from api import FIELDS, STOCK_CAP, TICKER_CAP, ZERO, invested_fraction, key_known, missing_fields, weights

REV = "be3b54e991d77e6876cff22e77fade0d3c7e0a49"
CONTROL = Path("research/hq_reviews/r129/shared/signals.csv")
MODES = ("ALL", "CORE", "FULL")
PAIRS = tuple(combinations(MODES, 2))
BASE_USD = 100_000
MIN_ISSUES = int(STOCK_CAP / TICKER_CAP)
DATES = 300
KEY_GROUPS = ("permno_only", "cusip_only", "both_keys", "without_key")
MODE_FIELDS = (
    "day", "mode", "status", "members", "eligible", *KEY_GROUPS,
    "stock", "cash", "max_weight", "stock_slack", "ticker_slack",
)
COMPARE_FIELDS = (
    "day", "left", "right", "common", "left_only", "right_only",
    "redistributed", "cash_move",
)
GAPS = ("full_gap", "core_gap", "key_repair_gap", "label_only_gap")
CHANGES = ("omit_three", "additional_feature_repair", "all_feature_repair", "remaining_key_gap")
PROBLEM_FIELDS = (
    "day", "full_candidates", "core_candidates", "key_candidates", "full_label_candidates",
    *GAPS, *CHANGES, "full_missing_slots", "key_missing_slots", "min_cells_with_keys",
    "min_cells_for_eight_with_keys",
)


def _mode_row(signal, mode, state):
    members = signal["members"]
    active = {ticker for ticker, share in state["weights"].items() if share > 0}
    keys = Counter(
        (members[ticker].get("permno") is not None, members[ticker].get("cusip") is not None)
        for ticker in active
    )
    stock = 1 - state["cash"]
    largest = max(state["weights"].values(), default=ZERO)
    return {
        "day": state["day"],
        "mode": mode,
        "status": state["status"],
        "members": len(members),
        "eligible": len(active),
        "permno_only": keys[True, False],
        "cusip_only": keys[False, True],
        "both_keys": keys[True, True],
        "without_key": keys[False, False],
        "stock": stock,
        "cash": state["cash"],
        "max_weight": largest,
        "stock_slack": STOCK_CAP - stock,
        "ticker_slack": TICKER_CAP - largest,
    }


def _compare(left_mode, right_mode, left, right):
    if left["day"] != right["day"] or left["weights"].keys() != right["weights"].keys():
        raise ValueError("Сравнение требует одну дату и одинаковые исходные метки")
    lweights, rweights = left["weights"], right["weights"]
    common = left_only = right_only = 0
    stock_move = ZERO
    for ticker, first in lweights.items():
        second = rweights[ticker]
        common += first > 0 and second > 0
        left_only += first > 0 and second == 0
        right_only += first == 0 and second > 0
        stock_move += abs(first - second)
    cash_move = abs(left["cash"] - right["cash"])
    return {
        "day": left["day"], "left": left_mode, "right": right_mode, "common": common,
        "left_only": left_only, "right_only": right_only,
        "redistributed": (stock_move + cash_move) / 2,
        "cash_move": cash_move,
    }


def _problem(signal, count):
    keyed_costs = []
    complete_labels = 0
    for row in signal["members"].values():
        missing = len(missing_fields(row))
        complete_labels += missing == 0
        if key_known(row):
            keyed_costs.append(missing)
    full, core, keys = count["FULL"], count["CORE"], len(keyed_costs)
    full_gap, core_gap, key_gap, label_gap = (
        STOCK_CAP - invested_fraction(n) for n in (full, core, keys, complete_labels)
    )
    additional_rows = min(MIN_ISSUES, keys) - full
    missing_costs = sorted(cost for cost in keyed_costs if cost)
    repairs = sum(missing_costs[:additional_rows])
    return {
        "day": signal["day"],
        "full_candidates": full,
        "core_candidates": core,
        "key_candidates": keys,
        "full_label_candidates": complete_labels,
        "full_gap": full_gap,
        "core_gap": core_gap,
        "key_repair_gap": key_gap,
        "label_only_gap": label_gap,
        "omit_three": full_gap - core_gap,
        "additional_feature_repair": core_gap - key_gap,
        "all_feature_repair": full_gap - key_gap,
        "remaining_key_gap": key_gap,
        "full_missing_slots": MIN_ISSUES - full,
        "key_missing_slots": max(0, MIN_ISSUES - keys),
        "min_cells_with_keys": repairs,
        "min_cells_for_eight_with_keys": repairs if keys >= MIN_ISSUES else None,
    }


def analyze(feed, root):
    if len(feed.DAYS) != DATES or tuple(feed.FIELDS) != FIELDS:
        raise ValueError("Не совпадают календарь или порядок полей R129")
    monthly = []
    comparisons = []
    problems = []
    for day, signal in zip(feed.DAYS, feed.signals(root), strict=True):
        if signal["day"] != day:
            raise ValueError(f"{day}: сдвиг сигнала от календаря")
        states = {mode: weights(signal, mode) for mode in MODES}
        per_mode = {mode: _mode_row(signal, mode, state) for mode, state in states.items()}
        monthly.extend(per_mode.values())
        for left, right in PAIRS:
            comparisons.append(_compare(left, right, states[left], states[right]))
        if per_mode["FULL"]["stock_slack"]:
            counts = {mode: row["eligible"] for mode, row in per_mode.items()}
            problems.append(_problem(signal, counts))
    return monthly, comparisons, problems


def _control(path, monthly):
    rows = {mode: [row for row in monthly if row["mode"] == mode] for mode in MODES}
    with path.open(encoding="utf-8", newline="") as stream:
        tape = csv.DictReader(stream)
        for baseline, all_row, core, full in zip(tape, *(rows[mode] for mode in MODES), strict=True):
            control = (baseline["day"], int(baseline["members"]), int(baseline["core"]), int(baseline["full_id"]))
            actual = (all_row["day"], all_row["eligible"], core["eligible"], full["eligible"])
            if control != actual:
                raise ValueError(f"{all_row['day']}: расхождение с опубликованным контролем сигнала")
    return len(rows["ALL"])


def _mode_summary(rows):
    return {
        "rows": sum(row["eligible"] for row in rows),
        **{key: sum(row[key] for row in rows) for key in KEY_GROUPS},
        "dates_at_stock_cap": sum(row["stock_slack"] == 0 for row in rows),
        "dates_under_stock_cap": sum(row["stock_slack"] > 0 for row in rows),
        "empty_dates": sum(row["status"] == "EMPTY" for row in rows),
        "first": rows[0],
        "last": rows[-1],
    }


def _comparison_summary(comparisons):
    stats = {}
    for pair in PAIRS:
        rows = [row for row in comparisons if (row["left"], row["right"]) == pair]
        peak = max(rows, key=lambda row: row["redistributed"])
        stats[f"{pair[0]}_to_{pair[1]}"] = {
            "mean": sum(row["redistributed"] for row in rows) / len(rows),
            "max": peak["redistributed"],
            "max_day": peak["day"],
            "dates_with_changed_support": sum(bool(row["left_only"] or row["right_only"]) for row in rows),
            "total_removed": sum(row["left_only"] for row in rows),
            "total_added": sum(row["right_only"] for row in rows),
        }
    return stats


def _problem_summary(rows):
    sums = {field: sum(row[field] for row in rows) for field in (*GAPS, *CHANGES)}
    full = sums["full_gap"]
    return {
        "dates": len(rows),
        "first": rows[0]["day"],
        "last": rows[-1]["day"],
        "deficit_sums": sums,
        "equivalent_usd_sums": {field: int(value * BASE_USD) for field, value in sums.items()},
        "shares_of_full_gap": {field: sums[field] / full for field in CHANGES},
        "core_restores_eight_dates": sum(row["core_gap"] == 0 for row in rows),
        "feature_repair_can_restore_eight_dates": sum(row["key_repair_gap"] == 0 for row in rows),
        "label_only_can_restore_eight_dates": sum(row["label_only_gap"] == 0 for row in rows),
        "r130": {
            "dates_requiring_new_key_proof": sum(row["key_missing_slots"] > 0 for row in rows),
            "min_new_key_slots_after_feature_repair": sum(row["key_missing_slots"] for row in rows),
            "min_feature_cells_for_maximum_with_current_keys": sum(row["min_cells_with_keys"] for row in rows),
            "feature_only": [
                {"day": row["day"], "min_cells": row["min_cells_for_eight_with_keys"]}
                for row in rows if row["min_cells_for_eight_with_keys"] is not None
            ],
        },
    }


def summary(monthly, comparisons, problems, verified):
    return {
        "source_sha": REV,
        "status": "OK",
        "scope": "CONDITIONAL_SIGNAL_WEIGHTS",
        "historical_availability": "UNKNOWN",
        "trading_status": "UNKNOWN",
        "wide_universe": "STOP",
        "submission": "STOP",
        "fill": {"status": "UNKNOWN", "reason": "ASTRA_MASK_NOT_USED_IN_ROLE_RUN"},
        "dates": verified,
        "stock_cap": STOCK_CAP,
        "ticker_cap": TICKER_CAP,
        "minimum_issues_for_stock_cap": MIN_ISSUES,
        "illustrative_base_usd_each_signal": BASE_USD,
        "control_dates_verified": verified,
        "modes": {mode: _mode_summary([row for row in monthly if row["mode"] == mode]) for mode in MODES},
        "comparisons": _comparison_summary(comparisons),
        "problems": _problem_summary(problems),
    }


def _n(value):
    return f"{value:,}".replace(",", " ")


def _pct(value):
    return f"{value * 100:.2f}".replace(".", ",") + "%"


def _section(result, problem_rows):
    modes = result["modes"]
    problems = result["problems"]
    amounts = problems["equivalent_usd_sums"]
    shares = problems["shares_of_full_gap"]
    r130 = problems["r130"]
    mode_rows = "\n".join(
        f"| {mode} | {_n(item['rows'])} | {item['dates_at_stock_cap']} | {item['dates_under_stock_cap']} |"
        for mode, item in modes.items()
    )
    compare_rows = "\n".join(
        f"| {pair.replace('_to_', ' → ')} | {row['dates_with_changed_support']} | "
        f"{_pct(row['mean'])} | {_pct(row['max'])} | {row['max_day']} |"
        for pair, row in result["comparisons"].items()
    )
    repairs = "\n".join(f"| {row['day']} | {row['min_cells']} |" for row in r130["feature_only"])
    may = problem_rows[-1]
    return f"""# Условные доли и источники недоразмещения

На каждом из {result['dates']} сигналов вес одной подходящей метки равен min(10%, 80% / N), где N - число кандидатов. Касса дополняет доли акций до 100%. При отсутствии кандидатов вся сумма остается в деньгах. Численность от восьми меток позволяет достичь 80% в этой схеме. ALL задает арифметический контроль по всем меткам, CORE требует первые восемь полей и кандидат ключа, FULL - все 11 полей и ключ

| Режим | Подходящих строк по всем датам | Дат с 80% в акциях | Дат с долей ниже 80% |
| --- | ---: | ---: | ---: |
{mode_rows}

Для каждой пары режимов на одной дате измеряется половина суммы абсолютных разностей долей по меткам и кассе. Значение равно доле капитала, которую пришлось бы перераспределить между этими двумя наборами долей. Среднее рассчитано с равным весом каждой из {result['dates']} дат

| Смена режима | Дат со сменой состава | Средняя доля перераспределения | Максимум | Дата максимума |
| --- | ---: | ---: | ---: | --- |
{compare_rows}

На {problems['dates']} проблемных сигналах от {problems['first']} по {problems['last']} суммарное недоразмещение FULL составляет {_n(amounts['full_gap'])} USD в расчете с отдельной базой {_n(BASE_USD)} USD на каждый сигнал. Исключение трех вспомогательных полей снимает {_n(amounts['omit_three'])} USD ({_pct(shares['omit_three'])} дефицита). Условное восстановление остальных пропущенных признаков у имеющихся кандидатов ключа снимает еще {_n(amounts['additional_feature_repair'])} USD ({_pct(shares['additional_feature_repair'])}). Полное восстановление признаков при тех же ключах снимает {_n(amounts['all_feature_repair'])} USD ({_pct(shares['all_feature_repair'])}), остаток по ключам - {_n(amounts['remaining_key_gap'])} USD ({_pct(shares['remaining_key_gap'])})

В альтернативе с 11 известными полями и условным допуском по точной метке порог достигается на {problems['label_only_can_restore_eight_dates']} из {problems['dates']} дат. Это предел для диагностики требования ключа. Для рассчитанных CORE и FULL действует прежний допуск по PERMNO или CUSIP

Если сохранять доступные на сигнале ключи, для наибольшего восстановления доли нужно минимум {r130['min_feature_cells_for_maximum_with_current_keys']} ячеек признаков. Суммируются меньшие числа пропусков среди неполных кандидатов до достижения восьми либо исчерпания известных ключей. На {r130['dates_requiring_new_key_proof']} датах даже после такой проверки останется {r130['min_new_key_slots_after_feature_repair']} недостающих мест выпуска с учетом повторения по датам

| Сигнал, где признаки могут закрыть весь дефицит FULL | Минимум ячеек |
| --- | ---: |
{repairs}

На {may['day']} число кандидатов равно {may['full_candidates']} в FULL, {may['core_candidates']} в CORE и {may['key_candidates']} при одном требовании ключа. Восстановление {may['min_cells_with_keys']} ячеек у кандидата с ключом позволяет поднять условную долю акций с {_pct(STOCK_CAP - may['full_gap'])} до {_pct(STOCK_CAP - may['key_repair_gap'])}

Расчет относится к условным долям архивного индекса на отдельную дату. Касса здесь представляет остаток расчетной доли. FILL в историческом отчете имеет статус UNKNOWN до подачи маски Astra. Историческая доступность версии и торговый статус UNKNOWN, подача и широкий рынок STOP
"""


def _write_rows(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {key: value if value is not None else "UNKNOWN" for key, value in row.items()}
            for row in rows
        )


def main(repo, output, root):
    sys.path.insert(0, str(repo / "research/hq_reviews"))
    from r129 import feed

    try:
        monthly, comparisons, problems = analyze(feed, root)
        result = summary(monthly, comparisons, problems, _control(repo / CONTROL, monthly))
    except OSError:
        raise SystemExit("Не удалось прочитать разрешенные входы R129") from None
    manuscript = _section(result, problems)
    output.mkdir(parents=True, exist_ok=False)
    _write_rows(output / "months.csv", MODE_FIELDS, monthly)
    _write_rows(output / "comparisons.csv", COMPARE_FIELDS, comparisons)
    _write_rows(output / "problems.csv", PROBLEM_FIELDS, problems)
    (output / "summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO OUTPUT R129_DATA")
    main(*(Path(argument).resolve() for argument in sys.argv[1:]))
