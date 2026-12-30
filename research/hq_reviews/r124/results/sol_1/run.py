"""Архивная очередь смены состава по 300 сигналам R124"""

import csv
import json
import sys
from importlib.util import module_from_spec, spec_from_file_location
from itertools import pairwise
from pathlib import Path

BASE_SHA = "114dcdf53a891c2d0795091e985fd3c07a99e99f"
R124_DIR = Path("research/hq_reviews/r124")
FIRST_SIGNAL = "1996-12-31"
LAST_SIGNAL = "2021-11-30"
TRANSITION_COUNT = 300

ROSTER_GROUPS = ("members", "entered", "exited", "retained", "no_close", "incomplete")
TRANSITION_COLUMNS = (
    "previous_day", "day", *ROSTER_GROUPS, "entered_no_close", "entered_incomplete",
)
FIELD_COLUMNS = ("observed", "known_fields", "missing_fields")
QUEUE_COLUMNS = ("previous_day", "day", "action", "ticker", "fields_day", *FIELD_COLUMNS)
ENTRY_COLUMNS = ("day", "ticker", "membership", *FIELD_COLUMNS)
RETURN_COLUMNS = ("day", "ticker", "membership", "position")


def load_module(name, path):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _signal_days(tape):
    calendar = tape.dates(LAST_SIGNAL)
    try:
        first = calendar.index(FIRST_SIGNAL)
    except ValueError as exc:
        raise ValueError("Календарь R124 не содержит первый сигнал") from exc
    if first < 1:
        raise ValueError("Календарь R124 не содержит предыдущее закрытие")
    days = calendar[first - 1:]
    if days[-1] != LAST_SIGNAL or len(days) != TRANSITION_COUNT + 1:
        raise ValueError("Для R124 нужны 300 переходов от первого до последнего сигнала")
    return days


def _frames(tape, days):
    for expected, (day, rows, _) in zip(days, tape.months(days), strict=True):
        if day != expected:
            raise ValueError(f"{expected}: не совпадает дата среза")
        yield day, rows


def _field_report(row, fields):
    missing = [field for field in fields if row["values"][field] is None]
    return {
        "observed": "TRUE" if row["observed"] else "FALSE",
        "known_fields": len(fields) - len(missing),
        "missing_fields": "|".join(missing),
    }


def _return_path(reentry, days):
    ticker = reentry["ticker"]
    prior = days.index(reentry["last_present_day"])
    exit_index = prior + 1
    end = days.index(reentry["return_day"])
    statuses = {prior: "PRESENT", exit_index: "EXITED", end: "RETURNED"}
    return [
        {
            "day": days[index],
            "ticker": ticker,
            "membership": statuses.get(index, "ABSENT"),
            "position": "UNKNOWN",
        }
        for index in range(prior, end + 1)
    ]


def analyze(tape, build_roster):
    days = _signal_days(tape)
    transitions = []
    queue = []
    incomplete_entry_history = []
    first_incomplete_ticker = None
    first_return = None
    first_transition = None
    last_exit = {}
    incomplete_tickers = set()

    for (previous_day, previous), (day, current) in pairwise(_frames(tape, days)):
        result = build_roster(previous, current)
        if result["day"] != day or previous[0]["day"] != previous_day:
            raise ValueError(f"{day}: дата строк расходится с календарем")
        entered, exited = result["entered"], result["exited"]
        missing = set(result["incomplete"])
        entries_missing = [ticker for ticker in entered if ticker in missing]
        incomplete_tickers.update(entries_missing)
        counts = {
            "previous_day": previous_day,
            "day": day,
            **{group: len(result[group]) for group in ROSTER_GROUPS},
            "entered_no_close": len(set(entered).intersection(result["no_close"])),
            "entered_incomplete": len(entries_missing),
        }
        transitions.append(counts)

        if first_transition is None:
            first_transition = {
                **counts,
                "entered_tickers": entered,
                "exited_tickers": exited,
                "incomplete_entered_tickers": entries_missing,
            }
        if first_incomplete_ticker is None and entries_missing:
            first_incomplete_ticker = entries_missing[0]

        before = {row["ticker"]: row for row in previous}
        after = {row["ticker"]: row for row in current}
        for action, keys, fields_day, source in (
            ("ENTER", entered, day, after),
            ("EXIT", exited, previous_day, before),
        ):
            for ticker in keys:
                queue.append({
                    "previous_day": previous_day,
                    "day": day,
                    "action": action,
                    "ticker": ticker,
                    "fields_day": fields_day,
                    **_field_report(source[ticker], tape.FIELDS),
                })
        if first_incomplete_ticker in after:
            incomplete_entry_history.append({
                "day": day,
                "ticker": first_incomplete_ticker,
                "membership": "ENTERED" if first_incomplete_ticker in entered else "RETAINED",
                **_field_report(after[first_incomplete_ticker], tape.FIELDS),
            })

        if first_return is None:
            returned = next((ticker for ticker in entered if ticker in last_exit), None)
            if returned is not None:
                last_present, exit_day = last_exit[returned]
                first_return = {
                    "ticker": returned,
                    "last_present_day": last_present,
                    "exit_day": exit_day,
                    "return_day": day,
                    "position": "UNKNOWN",
                }
        for ticker in exited:
            last_exit[ticker] = (previous_day, day)

    if not incomplete_entry_history or first_return is None:
        raise ValueError("В закрепленной панели отсутствует один из примеров R124")
    return_history = _return_path(first_return, days)
    first_return["absent_months"] = len(return_history) - 2
    first_incomplete_entry = incomplete_entry_history[0]
    known_counts = [row["known_fields"] for row in incomplete_entry_history]
    always_missing = set(first_incomplete_entry["missing_fields"].split("|"))
    for row in incomplete_entry_history[1:]:
        always_missing.intersection_update(row["missing_fields"].split("|"))
    totals = {
        group: sum(row[group] for row in transitions)
        for group in ("entered", "exited", "entered_no_close", "entered_incomplete")
    }
    totals["unique_entered_tickers"] = len({row["ticker"] for row in queue if row["action"] == "ENTER"})
    totals["unique_incomplete_entered_tickers"] = len(incomplete_tickers)
    summary = {
        "base_sha": BASE_SHA,
        "scope": "S03_BASE",
        "status": "OK",
        "historical_availability": "UNKNOWN",
        "execution_price": "UNKNOWN",
        "position": "UNKNOWN",
        "submission": "STOP",
        "transitions": len(transitions),
        "first_signal": days[1],
        "last_signal": days[-1],
        "totals": totals,
        "first_transition": first_transition,
        "first_incomplete_entry": {
            "ticker": first_incomplete_ticker,
            "entry_day": first_incomplete_entry["day"],
            "observed_at_entry": first_incomplete_entry["observed"] == "TRUE",
            "known_at_entry": first_incomplete_entry["known_fields"],
            "missing_at_entry": first_incomplete_entry["missing_fields"].split("|"),
            "available_slices": len(incomplete_entry_history),
            "known_fields_range": [min(known_counts), max(known_counts)],
            "always_missing_fields": [field for field in tape.FIELDS if field in always_missing],
            "last_present_day": incomplete_entry_history[-1]["day"],
            "first_complete_day": next(
                (row["day"] for row in incomplete_entry_history if not row["missing_fields"]),
                "UNKNOWN",
            ),
        },
        "first_return_after_recorded_exit": first_return,
    }
    return summary, transitions, queue, incomplete_entry_history, return_history


def section(summary, queue):
    totals = summary["totals"]
    first = summary["first_transition"]
    incomplete = summary["first_incomplete_entry"]
    returned = summary["first_return_after_recorded_exit"]
    lost_share = f"{100 * totals['entered_incomplete'] / totals['entered']:.2f}".replace(".", ",")
    first_rows = [row for row in queue if row["day"] == first["day"]]
    action = {"ENTER": "Вход", "EXIT": "Выход"}
    table = "\n".join(
        f"| {row['ticker']} | {action[row['action']]} | {row['fields_day']} | {row['known_fields']}/11 |"
        for row in first_rows
    )
    low, high = incomplete["known_fields_range"]
    known_span = str(low) if low == high else f"{low}-{high}"
    always_missing = ", ".join(incomplete["always_missing_fields"])
    return f"""# Смена архивного состава на историческом входе программы

На 300 месячных сигналах с {summary['first_signal']} по {summary['last_signal']} переход состава определен разностью множеств точных меток S03 на соседних закрытиях. Каждая строка входа и выхода содержит дату предыдущего среза и дату обнаружения изменения. Модуль roster сохраняет метку при любом числе известных признаков. Полнота полей и наличие архивного закрытия доступны отдельными признаками

На первом переходе с {first['previous_day']} на {first['day']} состав насчитывал {first['members']} меток, {first['retained']} из них сохранились. Пропуски есть у {first['incomplete']} меток. TEN-199612 стоит в очереди выхода вместе с BLY-199612 и CNW-201510, а TEN-202211 поступает отдельной строкой входа. Суффиксы используются как часть архивного ключа. Для преемственности выпусков и поставки акций требуется отдельное свидетельство

| Метка | Изменение | Дата сведений о полях | Известно полей |
| --- | --- | --- | ---: |
{table}

В очереди {totals['entered']} эпизодов входа и {totals['exited']} выходов. Требование 11 известных полей исключило бы {totals['entered_incomplete']} из {totals['entered']} эпизодов входа ({lost_share}%). Это {totals['unique_incomplete_entered_tickers']} различных меток из {totals['unique_entered_tickers']} входивших хотя бы раз. Признак архивного закрытия установлен у всех {totals['entered']} входов, включая неполные строки. Само наличие этого признака совместимо с пропуском в рыночных полях

Первый неполный вход при порядке по дате и метке - {incomplete['ticker']} на {incomplete['entry_day']}. Для метки доступны {incomplete['available_slices']} срезов по {incomplete['last_present_day']}, в них известно {known_span} из 11 полей. На всех этих датах отсутствуют {always_missing}. Очередь на {incomplete['entry_day']} использует только сведения к этому закрытию, последующие срезы служат ретроспективной проверкой

Первый возврат после выхода, зарегистрированного в одной из 300 пар, относится к {returned['ticker']}. Метка присутствует {returned['last_present_day']}, выходит {returned['exit_day']} и после {returned['absent_months']} месячных срезов отсутствия входит {returned['return_day']}. Повтор метки дает новый вход в состав. Количество акций для счета - UNKNOWN

Панель описывает состав архивного индекса S03. Для исторической доступности этой версии данных, цены исполнения и количества на счете установлен UNKNOWN. Допуск к заявке - STOP. Число обработанных сигналов характеризует охват входа программы
"""


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(repo, output):
    api = load_module("r124_sol1_api", Path(__file__).with_name("api.py"))
    tape = load_module("r124_tape", repo / R124_DIR / "tape.py")
    if api.FIELDS != tape.FIELDS:
        raise ValueError("Перечень полей R124 расходится с tape.FIELDS")

    summary, transitions, queue, entry_history, return_history = analyze(tape, api.roster)
    manuscript = section(summary, queue)
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "transitions.csv", TRANSITION_COLUMNS, transitions)
    write_csv(output / "queue.csv", QUEUE_COLUMNS, queue)
    write_csv(output / "first_incomplete_entry.csv", ENTRY_COLUMNS, entry_history)
    write_csv(output / "first_return.csv", RETURN_COLUMNS, return_history)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py REPO OUTPUT")
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
