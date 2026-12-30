"""Потоковый повтор матрицы истории для 300 исторических сигналов"""

import csv
import json
import sys
from collections import deque
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import OUTSIDE, WINDOW, panel

SOURCE_SHA = "08b65564c930d092ecaf4208ed66d5c1c1986124"
R125_DIR = Path("research/hq_reviews/r125")
SIGNAL_COUNT = 300

COUNT_COLUMNS = (
    "members", "always_inside", "complete_rows", "rows_lost_if_complete",
    "known_cells", "inside_unknown_cells", "outside_cells", "cells",
)
COVERAGE_COLUMNS = ("signal", "first_start", "last_start", "last_end", *COUNT_COLUMNS)
CASE_COLUMNS = (
    "ticker", "first_start_state", "known", "inside_unknown", "outside",
    "last_start_before_exit", "first_outside_start", "return_start", "return_state",
)


def _load_pairs(repo):
    spec = spec_from_file_location("r125_pairs", repo / R125_DIR / "pairs.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _index(rows, day, date_key):
    indexed = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{day}: нужна строка в виде словаря")
        ticker = row.get("ticker")
        if row.get(date_key) != day:
            raise ValueError(f"{day}: дата строки расходится с датой блока")
        if not isinstance(ticker, str) or not ticker.strip() or ticker in indexed:
            raise ValueError(f"{day}: повтор или недопустимая метка")
        indexed[ticker] = row
    return indexed


def decision_panels(calendar, signals, blocks, snapshots):
    """На первом сигнале взять 60 блоков, затем читать по одному"""
    positions = {day: index for index, day in enumerate(calendar)}
    history = deque(maxlen=WINDOW)
    blocks = iter(blocks)
    snapshots = iter(snapshots)
    for signal in signals:
        signal_index = positions.get(signal, -1)
        if signal_index < WINDOW + 1:
            raise ValueError(f"{signal}: недостаточно завершенных интервалов")
        days = calendar[signal_index - WINDOW - 1:signal_index]
        starts = days[:-1]
        first_new = WINDOW - 1 if history else 0
        for expected_start, expected_end in zip(starts[first_new:], days[first_new + 1:], strict=True):
            block = next(blocks, None)
            if block is None or block[:2] != (expected_start, expected_end):
                raise ValueError(f"{signal}: нарушена ожидаемая пара месячных дат")
            start, end, rows, _ = block
            history.append((start, _index(rows, start, "start")))
        by_start = dict(history)
        if list(by_start) != starts:
            raise ValueError(f"{signal}: история должна покрывать 60 предыдущих стартов")

        snapshot = next(snapshots, None)
        if snapshot is None or snapshot[0] != signal:
            raise ValueError(f"{signal}: не совпадает дата текущего состава")
        members = set(_index(snapshot[1], signal, "day"))
        yield signal, starts, days[-1], panel(starts, by_start, members)


def _counts(matrix):
    always_inside = complete = outside_cells = inside_unknown = 0
    for history in matrix.values():
        outside = history.count(OUTSIDE)
        unknown = history.count(None)
        outside_cells += outside
        inside_unknown += unknown
        always_inside += outside == 0
        complete += outside == 0 and unknown == 0
    members = len(matrix)
    cells = members * WINDOW
    return {
        "members": members,
        "always_inside": always_inside,
        "complete_rows": complete,
        "rows_lost_if_complete": members - complete,
        "known_cells": cells - outside_cells - inside_unknown,
        "inside_unknown_cells": inside_unknown,
        "outside_cells": outside_cells,
        "cells": cells,
    }


def _return_indices(history):
    last_inside, absent_since = None, None
    for index, value in enumerate(history):
        if value == OUTSIDE:
            if last_inside is not None and absent_since is None:
                absent_since = index
        elif absent_since is not None:
            return last_inside, absent_since, index
        else:
            last_inside = index
    return None


def _state(value):
    if value == OUTSIDE:
        return OUTSIDE
    if value is None:
        return "UNKNOWN"
    return "KNOWN"


def _first_cases(starts, matrix):
    examples = [("AAPL", None), ("TEN-202211", None)]
    for ticker, history in matrix.items():
        edges = _return_indices(history)
        if edges is not None:
            examples.append((ticker, edges))
            break
    if len(examples) != 3 or any(ticker not in matrix for ticker, _ in examples):
        raise ValueError("В первом окне отсутствует требуемый пример R125")

    cases = []
    for ticker, edges in examples:
        history = matrix[ticker]
        outside, unknown = history.count(OUTSIDE), history.count(None)
        case = {
            "ticker": ticker,
            "first_start_state": _state(history[0]),
            "known": WINDOW - outside - unknown,
            "inside_unknown": unknown,
            "outside": outside,
        }
        if edges is not None:
            last, gone, returned = edges
            case.update({
                "last_start_before_exit": starts[last],
                "first_outside_start": starts[gone],
                "return_start": starts[returned],
                "return_state": _state(history[returned]),
            })
        cases.append(case)
    return cases


def analyze(pairs, root):
    signals = pairs.signals()
    if len(signals) != SIGNAL_COUNT or signals[0] != pairs.FIRST or signals[-1] != pairs.LAST:
        raise ValueError("Нужны 300 закрепленных дат R125")
    calendar = pairs.tape.dates(pairs.LAST)
    frames = decision_panels(
        calendar, signals, pairs.blocks(pairs.LAST, root), pairs.tape.months(signals),
    )

    coverage = []
    cases = None
    first_complete = None
    for signal, starts, last_end, matrix in frames:
        record = {"signal": signal, "first_start": starts[0], "last_start": starts[-1], "last_end": last_end}
        record.update(_counts(matrix))
        coverage.append(record)
        if cases is None:
            cases = _first_cases(starts, matrix)
        if first_complete is None and record["complete_rows"]:
            first_complete = record

    total = {field: sum(row[field] for row in coverage) for field in COUNT_COLUMNS}
    summary = {
        "source_sha": SOURCE_SHA,
        "scope": "NEW_SNAPSHOT_WITH_S03_MEMBERSHIP",
        "status": "OK",
        "historical_availability": "UNKNOWN",
        "total_shareholder_return": "UNKNOWN",
        "submission": "STOP",
        "signal_count": len(coverage),
        "window_months": WINDOW,
        "unique_intervals_read": WINDOW + len(coverage) - 1,
        "first_signal": coverage[0],
        "last_signal": coverage[-1]["signal"],
        "first_complete_signal": first_complete if first_complete is not None else "UNKNOWN",
        "signals_with_complete_rows": sum(row["complete_rows"] > 0 for row in coverage),
        "total": total,
    }
    return summary, coverage, cases


def _section(summary, cases):
    first = summary["first_signal"]
    complete = summary["first_complete_signal"]
    total = summary["total"]
    lost_pct = f"{100 * total['rows_lost_if_complete'] / total['members']:.2f}".replace(".", ",")
    case_rows = "\n".join(
        f"| {row['ticker']} | {row['known']} | {row['inside_unknown']} | "
        f"{row['outside']} | {row['first_start_state']} |"
        for row in cases
    )
    returned = cases[-1]
    if complete == "UNKNOWN":
        complete_text = "Во всех проверенных окнах число полных строк равно нулю"
    else:
        complete_text = (
            f"Первая полная история появилась на сигнале {complete['signal']}. "
            f"На этой дате все 60 значений имели {complete['complete_rows']} меток "
            f"из {complete['always_inside']}, присутствовавших во всех начальных срезах. "
            f"Фильтр сократил бы вход с {complete['members']} × {WINDOW} "
            f"до {complete['complete_rows']} × {WINDOW}"
        )
    return f"""# История месячных изменений на текущем составе

Для каждого из {summary['signal_count']} сигналов вход содержит одну строку на архивную метку текущего состава и {WINDOW} столбцов завершенных месячных интервалов. Начала от t−61 до t−2, последний конец на t−1. Если метки нет в составе на начало интервала, ячейка получает OUTSIDE. Если метка есть и допустимого коэффициента нет, записывается UNKNOWN. В остальных ячейках хранится отношение скорректированных цен новой поставки минус единица. Единичное отношение дает известный ноль

На {first['signal']} матрица имеет размер {first['members']} × {WINDOW}. Первое начало {first['first_start']}, последнее начало {first['last_start']}, последний конец {first['last_end']}. Во всех начальных составах были {first['always_inside']} текущих меток. Полная история есть у {first['complete_rows']} меток. Внутри состава пропущено {first['inside_unknown_cells']} ячеек, вне состава {first['outside_cells']}, известны {first['known_cells']}. Отбор по полноте дал бы {first['complete_rows']} × {WINDOW}

| Метка | Известно | UNKNOWN внутри состава | OUTSIDE | Состояние первого старта |
| --- | ---: | ---: | ---: | --- |
{case_rows}

У AAPL отсутствие оценки возникает внутри исторического состава. У TEN-202211 все 60 стартов имеют статус OUTSIDE. TEN-199612 имеет собственный архивный ключ. У {returned['ticker']} последний старт перед выходом {returned['last_start_before_exit']}, первый старт вне состава {returned['first_outside_start']}, возврат {returned['return_start']}. При возврате состояние {returned['return_state']}

{complete_text}

За 300 сигналов состав дает {total['members']} строк с учетом повторов по датам. Фильтр полноты оставил бы {total['complete_rows']} строк и исключил {total['rows_lost_if_complete']} ({lost_pct}%). Прямоугольный вход сохраняет все строки и переносит решение о работе с неполной историей на следующий этап. Для всех окон прочитаны {summary['unique_intervals_read']} разных месячных блоков, каждый единожды

Состав взят из архивного индекса S03. Численное покрытие относится к новой поставке и ее маске пригодности. Историческая доступность версии и полная доходность держателя имеют статус UNKNOWN. Допуск к заявке имеет статус STOP
"""


def _write_rows(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(repo, output, root):
    pairs = _load_pairs(repo)
    try:
        summary, coverage, cases = analyze(pairs, root)
    except OSError:
        raise SystemExit("Не удалось прочитать подготовленную проекцию R125") from None
    manuscript = _section(summary, cases)
    output.mkdir(parents=True, exist_ok=False)
    _write_rows(output / "coverage.csv", COVERAGE_COLUMNS, coverage)
    _write_rows(output / "first_window_cases.csv", CASE_COLUMNS, cases)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO OUTPUT R125_PAIRS")
    main(*(Path(argument).resolve() for argument in sys.argv[1:]))
