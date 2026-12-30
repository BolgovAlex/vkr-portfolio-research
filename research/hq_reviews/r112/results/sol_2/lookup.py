"""Просмотр закрепленных оценок для пары на один сигнал R112."""

import argparse
import csv
from datetime import date, datetime, time, timezone
import gzip
import json
from math import isfinite
from pathlib import Path
from typing import NamedTuple, NotRequired, TypedDict
from zoneinfo import ZoneInfo


TASK = Path("research/hq_reviews/r112")
FIRST_T, LAST_T = 425, 599
GROUPS = ("FIRST", "LAST")
LEVELS = (3, 6, 12)
MODES = ("SYNC", "SHIFT", "SORT", "IND")
WIDTH = 16
DENOMINATOR = 3600
END_LIMIT = datetime(2022, 1, 1, tzinfo=timezone.utc)
KNOWN_SOURCES = ("observed_archive_proxy", "observed_saved_snapshot_proxy")
MISSING_STATES = ("STATUS", "END", "TIME", "VALUE", "NO_ROW")

THRESHOLDS = ("t", "group", "slot", "key", "signal", "cutoff", "k", "threshold", "hits")
PAIRS = ("t", "group", "k", "i", "j", *MODES)
SPREAD = ("t", "group", "i", "j", *MODES)
OUTCOMES = ("t", "key", "end_expected", "end", "available", "source", "state", "value")


class Threshold(NamedTuple):
    key: str
    signal: str
    cutoff: str
    value: float
    hits: int


class Frame(NamedTuple):
    thresholds: dict[tuple[int, str, int, int], Threshold]
    pairs: dict[tuple[int, str, int, int, int], dict[str, int]]
    spreads: dict[tuple[int, str, int, int], dict[str, float]]


class Outcome(NamedTuple):
    value: float | None
    state: str


class Evaluation(TypedDict):
    value_i: float | None
    value_j: float | None
    bit_i: int | None
    bit_j: int | None
    pair: int | None
    absolute: float | None
    reason: str


class Forecast(TypedDict):
    t: int
    group: str
    k: int
    i: int
    j: int
    signal: str
    cutoff: str
    key_i: str
    key_j: str
    threshold_i: float
    threshold_j: float
    prob: dict[str, float]
    spread: dict[str, float]
    result: NotRequired[Evaluation]


def _check_query(t, group, k, i, j):
    if type(t) is not int:
        raise ValueError("STOP t должен быть целым")
    if t not in range(FIRST_T, LAST_T + 1):
        raise ValueError(f"UNKNOWN сигнал t={t} вне {FIRST_T}..{LAST_T}")
    if group not in GROUPS:
        raise ValueError("STOP group должен быть FIRST или LAST")
    if type(k) is not int or k not in LEVELS:
        raise ValueError("STOP k должен быть одним из 3, 6, 12")
    if type(i) is not int or type(j) is not int or not 0 <= i < j < WIDTH:
        raise ValueError("STOP требуются столбцы 0 <= i < j <= 15")


def _rows(path, fields, selectors):
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rt", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if tuple(reader.fieldnames or ()) != fields:
                raise ValueError(f"STOP {path.name}/fields")
            for row in reader:
                if any(row[field] != value for field, value in selectors.items()):
                    continue
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(f"STOP {path.name}/{reader.line_num}/fields")
                yield row, f"{path.name}/{reader.line_num}"
    except FileNotFoundError as error:
        raise ValueError(f"UNKNOWN нет файла {path.name}") from error
    except (OSError, EOFError) as error:
        raise ValueError(f"STOP ошибка чтения {path.name}") from error


def _integer(raw, where):
    if not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"STOP {where}/int")
    return int(raw)


def _number(raw, where):
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"STOP {where}/number") from error
    if not isfinite(value):
        raise ValueError(f"STOP {where}/nonfinite")
    return value


def _date(raw, where):
    try:
        return date.fromisoformat(raw)
    except ValueError as error:
        raise ValueError(f"STOP {where}/date") from error


def _aware(raw, where):
    try:
        value = datetime.fromisoformat(raw)
    except ValueError as error:
        raise ValueError(f"STOP {where}/timestamp") from error
    if value.utcoffset() is None:
        raise ValueError(f"STOP {where}/timezone")
    return value.astimezone(timezone.utc)


def _add(index, key, value, where):
    if key in index:
        raise ValueError(f"STOP {where}/duplicate {key}")
    index[key] = value


def _day_group(row, where):
    t = _integer(row["t"], where + "/t")
    group = row["group"]
    if not FIRST_T <= t <= LAST_T or group not in GROUPS:
        raise ValueError(f"STOP {where}/t/group")
    return t, group


def _level(row, where):
    k = _integer(row["k"], where + "/k")
    if k not in LEVELS:
        raise ValueError(f"STOP {where}/k")
    return k


def _pair(row, where):
    i = _integer(row["i"], where + "/i")
    j = _integer(row["j"], where + "/j")
    if not 0 <= i < j < WIDTH:
        raise ValueError(f"STOP {where}/slots")
    return i, j


def read_frame(root, *, t=None, group=None, k=None):
    """Разобрать только прогнозы и пороги, при запросе ограничить срез."""
    frame = root / TASK / "frame"
    filters = {name: str(value) for name, value in (("t", t), ("group", group)) if value is not None}
    levels = filters if k is None else filters | {"k": str(k)}

    thresholds = {}
    for row, where in _rows(frame / "thresholds.csv.gz", THRESHOLDS, levels):
        t_key, cut = _day_group(row, where)
        level = _level(row, where)
        slot = _integer(row["slot"], where + "/slot")
        hits = _integer(row["hits"], where + "/hits")
        if not 0 <= slot < WIDTH or not level <= hits <= 60 or not row["key"]:
            raise ValueError(f"STOP {where}/threshold key or count")
        _date(row["signal"], where + "/signal")
        _aware(row["cutoff"], where + "/cutoff")
        point = Threshold(row["key"], row["signal"], row["cutoff"], _number(row["threshold"], where), hits)
        _add(thresholds, (t_key, cut, level, slot), point, where)

    pairs = {}
    for row, where in _rows(frame / "pairs.csv.gz", PAIRS, levels):
        key = (*_day_group(row, where), _level(row, where), *_pair(row, where))
        values = {mode: _integer(row[mode], f"{where}/{mode}") for mode in MODES}
        if any(value > DENOMINATOR for value in values.values()) or any(values[m] % 60 for m in MODES[:3]):
            raise ValueError(f"STOP {where}/probability count")
        _add(pairs, key, values, where)

    spreads = {}
    for row, where in _rows(frame / "spread.csv.gz", SPREAD, filters):
        key = (*_day_group(row, where), *_pair(row, where))
        values = {mode: _number(row[mode], f"{where}/{mode}") for mode in MODES}
        if min(values.values()) < 0:
            raise ValueError(f"STOP {where}/negative spread")
        _add(spreads, key, values, where)
    return Frame(thresholds, pairs, spreads)


def forecast(frame: Frame, t: int, group: str, k: int, i: int, j: int) -> Forecast:
    """Собрать один ответ по разобранным данным без обращения к файлам."""
    location = f"t={t}/{group}/k={k}/{i},{j}"
    try:
        left = frame.thresholds[t, group, k, i]
        right = frame.thresholds[t, group, k, j]
        counts = frame.pairs[t, group, k, i, j]
        spreads = frame.spreads[t, group, i, j]
    except KeyError as error:
        raise ValueError(f"UNKNOWN неполный прогноз {location}, нет строки {error.args[0]}") from error
    if left.key == right.key or (left.signal, left.cutoff) != (right.signal, right.cutoff):
        raise ValueError(f"STOP {location}/несовместимые пороги")
    if counts["IND"] != left.hits * right.hits:
        raise ValueError(f"STOP {location}/IND не совпадает с произведением частот")
    return Forecast(
        t=t, group=group, k=k, i=i, j=j, signal=left.signal, cutoff=left.cutoff,
        key_i=left.key, key_j=right.key, threshold_i=left.value, threshold_j=right.value,
        prob={mode: counts[mode] / DENOMINATOR for mode in MODES}, spread=dict(spreads),
    )


def _known_outcome(row, where, new_york):
    value = _number(row["value"], where + "/value")
    end = _date(row["end"], where + "/end")
    expected = _date(row["end_expected"], where + "/end_expected")
    available = _aware(row["available"], where + "/available")
    close = datetime.combine(expected, time(16), new_york).astimezone(timezone.utc)
    if row["source"] not in KNOWN_SOURCES or end != expected or not close < available < END_LIMIT:
        raise ValueError(f"STOP {where}/несогласованный KNOWN")
    return Outcome(value, "KNOWN")


def read_outcomes(root, *, t=None, keys=None):
    """Разобрать только явно запрошенные факты оценки."""
    where_file = root / TASK / "shared/outcomes.csv"
    filters = {} if t is None else {"t": str(t)}
    result = {}
    new_york = ZoneInfo("America/New_York")
    for row, where in _rows(where_file, OUTCOMES, filters):
        key = row["key"]
        if keys is not None and key not in keys:
            continue
        period = _integer(row["t"], where + "/t")
        state = row["state"]
        if not key or not FIRST_T <= period <= LAST_T:
            raise ValueError(f"STOP {where}/outcome key")
        if state == "KNOWN":
            record = _known_outcome(row, where, new_york)
        elif state in MISSING_STATES and row["value"] == "":
            record = Outcome(None, state)
        else:
            raise ValueError(f"STOP {where}/outcome state or value")
        _add(result, (period, key), record, where)
    return result


def evaluated(answer: Forecast, outcomes: dict[tuple[int, str], Outcome]) -> Evaluation:
    """Приложить факт по тем же двум ключам, сохраняя известную сторону."""
    t = answer["t"]
    left = outcomes.get((t, answer["key_i"]), Outcome(None, "NO_ROW"))
    right = outcomes.get((t, answer["key_j"]), Outcome(None, "NO_ROW"))
    a, b = left.value, right.value
    bit_i = int(a <= answer["threshold_i"]) if a is not None else None
    bit_j = int(b <= answer["threshold_j"]) if b is not None else None
    reason = ", ".join(f"{side}={item.state}" for side, item in (("i", left), ("j", right)) if item.value is None)
    if a is None or b is None:
        pair = absolute = None
    else:
        pair = int(bit_i == bit_j == 1)
        absolute = abs(a - b)
    return Evaluation(value_i=a, value_j=b, bit_i=bit_i, bit_j=bit_j, pair=pair, absolute=absolute, reason=reason)


def lookup(root: Path, t: int, group: str, k: int, i: int, j: int, *, evaluate: bool = False) -> Forecast:
    """Вернуть прогноз, а при явном запросе отдельно приложить известный исход."""
    _check_query(t, group, k, i, j)
    if not isinstance(root, Path) or type(evaluate) is not bool:
        raise ValueError("STOP root должен быть Path, evaluate должен быть bool")
    frame = read_frame(root, t=t, group=group, k=k)
    answer = forecast(frame, t, group, k, i, j)
    if evaluate:
        outcomes = read_outcomes(root, t=t, keys={answer["key_i"], answer["key_j"]})
        answer["result"] = evaluated(answer, outcomes)
    return answer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--t", required=True, type=int)
    parser.add_argument("--group", required=True, choices=GROUPS)
    parser.add_argument("--k", required=True, type=int, choices=LEVELS)
    parser.add_argument("--i", required=True, type=int)
    parser.add_argument("--j", required=True, type=int)
    parser.add_argument("--evaluate", action="store_true", help="приложить ретроспективный исход")
    args = parser.parse_args()
    try:
        answer = lookup(Path.cwd(), args.t, args.group, args.k, args.i, args.j, evaluate=args.evaluate)
    except ValueError as error:
        reason = str(error)
        status = "UNKNOWN" if reason.startswith("UNKNOWN ") else "STOP"
        print(json.dumps({"status": status, "reason": reason}, ensure_ascii=False))
        return 2
    print(json.dumps(answer, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
