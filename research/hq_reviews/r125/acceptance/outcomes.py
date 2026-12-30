"""История одной архивной метки, строго до закрытия решения"""

import argparse
import hashlib
import json
import sys
from collections import deque
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parent))
from r125 import pairs
from r125.results.astra.api import exact
from r125.results.sol_1.api import OUTSIDE, panel
from r125.results.sol_2.api import trail
from r125.results.sol_3.api import resolve
from r125.results.sol_4.api import change


def check_index(root):
    # Индекс закрепляет хеши блоков, нужное окно читается без будущих значений
    manifest = (HERE / "local.sha256").read_text().splitlines()
    (pin,) = (line.split()[0] for line in manifest if line.split()[-1] == "pairs.csv")
    if hashlib.sha256((root / "pairs.csv").read_bytes()).hexdigest() != pin:
        raise ValueError("Изменен индекс локальной ленты")


def evaluate(start, end, rows, events):
    by_key = {row["ticker"]: row for row in rows}
    if (
        not rows
        or len(by_key) != len(rows)
        or any(row["start"] != start or row["end"] != end for row in rows)
    ):
        raise ValueError(f"{start} - неверный состав пары")
    return {
        "start": start,
        "end": end,
        "rows": by_key,
        "queue": resolve(rows, events),
        "snapshot": {k: change(row) for k, row in by_key.items()},
        "s03": {k: exact(row) for k, row in by_key.items()},
    }


def windows(asof, root, *, each=False, check=None):
    """Каждая следующая пара сдвигает окно ровно на один месяц"""
    check_index(root)
    dates = pairs.tape.dates(asof)
    signals = dates[dates.index(pairs.FIRST) :] if each else [asof]
    history = deque(maxlen=60)
    blocks = pairs.blocks(asof, root, only_window=not each)
    for i, signal in enumerate(signals):
        for _ in range(60 if i == 0 else 1):
            try:
                s, e, rows, events = next(blocks)
            except StopIteration as exc:
                raise ValueError("Недостаточно пар") from exc
            item = evaluate(s, e, rows, events)
            if check is not None:
                check(item)
            history.append(item)
        days = dates[: dates.index(signal) + 1]
        starts = [item["start"] for item in history]
        ends = [item["end"] for item in history]
        if starts != days[-62:-2] or ends != days[-61:-1] or ends[-1] >= signal:
            raise ValueError(f"{signal} - нарушены границы окна")
        _, base, _ = next(pairs.tape.months([signal]))
        members = {r["ticker"] for r in base}
        if len(members) != len(base) or not members:
            raise ValueError("Поврежден состав на выбранном закрытии")
        by_start = {item["start"]: item["rows"] for item in history}
        yield days, tuple(history), panel(starts, by_start, members)


def read_history(days, items, matrix, ticker):
    """В программе запрос доступен и для ранее вышедшей метки"""
    rows = {item["start"]: item["rows"] for item in items}
    path = trail(days[-1], days, rows, ticker)
    lines = []
    states = {}
    for i, (pair, point) in enumerate(zip(items, path, strict=True)):
        row = point["row"]
        absent = point["status"] == OUTSIDE
        missing = {"value": None, "reason": OUTSIDE}
        a = pair["snapshot"].get(ticker, missing)
        b = pair["s03"].get(ticker, missing)
        if ticker in matrix and matrix[ticker][i] != (
            OUTSIDE if absent else a["value"]
        ):
            raise ValueError("История расходится с матрицей состава")
        q = pair["queue"].get(ticker)
        if q and q["event"]:
            event = q["event"]
            states[event["event_id"]] = event
        lines.append(
            {
                "start": point["start"],
                "end": point["end"],
                "status": point["status"],
                "end_status": None if absent else row["end_status"],
                "sessions": None if absent else row["sessions"],
                "snapshot": a,
                "s03": b,
                "exit_or_event": q,
            }
        )
    return {
        "asof": days[-1],
        "ticker": ticker,
        "members": sorted(matrix),
        "current": ticker in matrix,
        "history": lines,
        "last_states_in_window": states,
        "outside": sum(p["status"] == OUTSIDE for p in lines),
        "known": {
            field: sum(p[field]["value"] is not None for p in lines)
            for field in ("snapshot", "s03")
        },
        "observability": "UNKNOWN",
        "trading": "STOP",
    }


def query(asof, ticker, root):
    return read_history(*next(windows(asof, root)), ticker)


def explain(reason):
    if reason.startswith("PRICE_LEFT_"):
        start, end = reason.removeprefix("PRICE_LEFT_").split("_RIGHT_")
        labels = {
            "OK": "есть цена",
            "INVALID": "цена непригодна",
            "MISSING": "нет строки",
            "EXCLUDED": "источник вне допуска",
        }
        return f"в начале {labels[start]}, в конце {labels[end]}"
    return {
        "START_NO_CLOSE": "нет закрытия в начале",
        "END_NO_CLOSE": "нет закрытия в конце",
        "END_OUTSIDE": "метка вышла из состава",
        "CROSSING": "событие по старому выпуску",
        "EVENT_CROSSING": "событие по старому выпуску",
        "PROVIDER_MISMATCH": "на двух закрытиях разные поставщики",
        "NO_ENDPOINT": "нет показателя S03 на конечную дату",
        "NOT_21_SESSIONS": "интервал отличается от 21 сессии XNYS",
    }.get(reason, reason)


def describe(record):
    yield (
        f"{record['asof']}, {record['ticker']}. Меток в составе {len(record['members'])}, текущая метка "
        + ("есть" if record["current"] else "отсутствует")
    )
    path = record["history"]
    yield f"{path[0]['start']} - {path[-1]['end']}, {len(path)} интервалов, вне состава на старте {record['outside']}"
    yield f"Известны по снимку {record['known']['snapshot']}, отдельно по S03 {record['known']['s03']}"
    reasons = {}

    def fmt(entry):
        if entry["value"] is not None:
            return f"{entry['value']:.4%}"
        key = reasons.setdefault(entry["reason"], len(reasons) + 1)
        return f"UNKNOWN[{key}]"

    table = []
    for p in path:
        if p["status"] == OUTSIDE:
            table.append(f"{p['start']}   {p['end']}   OUTSIDE")
            continue
        queue = p["exit_or_event"]
        note = ""
        if queue:
            note = ("Выход " if queue["left_index"] else "") + queue["state"]
        table.append(
            f"{p['start']}   {p['end']}   {p['sessions']:<7} {fmt(p['snapshot']):14} {fmt(p['s03']):14} {note}".rstrip()
        )
    for reason, index in reasons.items():
        yield f"[{index}] {explain(reason)} ({reason})"
    yield "Начало       Конец        Сессий  Снимок         S03            Событие"
    yield from table
    yield "Две отдельные архивные оценки. Доступность на дату UNKNOWN. Торги STOP"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day")
    parser.add_argument("ticker")
    parser.add_argument("local", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        record = query(args.day, args.ticker, args.local)
    except OSError:
        parser.error("Нужны два подготовленных локальных файла по описи R125")
    except (ValueError, KeyError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(record, ensure_ascii=False, allow_nan=False))
    else:
        print(*describe(record), sep="\n")


if __name__ == "__main__":
    main()
