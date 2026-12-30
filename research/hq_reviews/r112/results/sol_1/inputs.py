"""Чтение трех разрешенных таблиц R112."""

import csv
import gzip
from collections import defaultdict
from datetime import UTC, date, datetime, time
from itertools import combinations
from math import isfinite
from zoneinfo import ZoneInfo


SIGNALS = range(425, 600)
GROUPS = ("FIRST", "LAST")
MODES = ("SYNC", "SHIFT", "SORT", "IND")
PAIRS = tuple(combinations(range(16), 2))
KNOWN_SOURCES = ("observed_archive_proxy", "observed_saved_snapshot_proxy")
STATES = ("KNOWN", "STATUS", "END", "TIME", "VALUE", "NO_ROW")
LEVELS = (3, 6, 12)


def csv_rows(path, fields):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != fields.split(","):
            raise ValueError(f"STOP: заголовок {path.name} расходится с контрактом")
        for raw in reader:
            if None in raw or any(v is None for v in raw.values()):
                raise ValueError(f"STOP: нарушена форма строки {reader.line_num} в {path.name}")
            yield raw


def _integer(raw, field):
    try:
        return int(raw[field])
    except ValueError as error:
        raise ValueError(f"STOP: неверное целое для {field}") from error


def _real(raw, field, context):
    try:
        value = float(raw[field])
    except ValueError as error:
        raise ValueError(f"STOP: неверное число {field}, {context}") from error
    if not isfinite(value):
        raise ValueError(f"STOP: неконечное число {field}, {context}")
    return value


def _date(value, context):
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"STOP: неверная дата, {context}") from error
    if parsed.isoformat() != value:
        raise ValueError(f"STOP: ожидается дата YYYY-MM-DD, {context}")
    return parsed


def _aware(value, context):
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"STOP: неверное время, {context}") from error
    if parsed.utcoffset() is None:
        raise ValueError(f"STOP: отсутствует часовой пояс, {context}")
    return parsed.astimezone(UTC)


def read_members(path):
    levels, signal, cutoff = defaultdict(dict), {}, {}
    for raw in csv_rows(path, "t,group,slot,key,signal,cutoff,k,threshold,hits"):
        t, slot, k = (_integer(raw, field) for field in ("t", "slot", "k"))
        group, key = raw["group"], raw["key"]
        if t not in SIGNALS or group not in GROUPS or not 0 <= slot < 16 or k not in LEVELS or not key.strip():
            raise ValueError(f"STOP: неверный ключ состава {t}/{group}/{slot}/{k}")
        frame_key = (t, group, slot)
        if k in levels[frame_key]:
            raise ValueError(f"STOP: повтор уровня {k} для {frame_key}")
        levels[frame_key][k] = key
        if t not in signal:
            signal[t] = _date(raw["signal"], f"сигнал {t}")
            cutoff[t] = _aware(raw["cutoff"], f"сигнал {t}")
            if cutoff[t].date() != signal[t]:
                raise ValueError(f"STOP: отсечка вне даты сигнала {t}")
        if raw["signal"] != signal[t].isoformat() or _aware(raw["cutoff"], f"сигнал {t}") != cutoff[t]:
            raise ValueError(f"STOP: конфликт дат сигнала {t}")

    members = {}
    for t in SIGNALS:
        for group in GROUPS:
            ordered = []
            for slot in range(16):
                by_level = levels[t, group, slot]
                if by_level.keys() != set(LEVELS):
                    raise ValueError(f"UNKNOWN: неполный состав {t}/{group}/{slot}")
                if len(set(by_level.values())) != 1:
                    raise ValueError(f"STOP: конфликт ключа {t}/{group}/{slot}")
                ordered.append(by_level[6])
            if len(set(ordered)) != 16:
                raise ValueError(f"STOP: повтор выпуска в {t}/{group}")
            members[t, group] = tuple(ordered)
    if any(signal[t] >= signal[t + 1] for t in range(SIGNALS.start, SIGNALS.stop - 1)):
        raise ValueError("STOP: нарушен порядок дат сигналов")
    return members, signal


def read_forecasts(path, members):
    forecasts = defaultdict(dict)
    for raw in csv_rows(path, "t,group,i,j,SYNC,SHIFT,SORT,IND"):
        t, i, j = (_integer(raw, field) for field in ("t", "i", "j"))
        group = raw["group"]
        index, pair = (t, group), (i, j)
        if index not in members or not 0 <= i < j < len(members[index]) or pair in forecasts[index]:
            raise ValueError(f"STOP: неверная или повторная пара прогнозов {t}/{group}/{i}/{j}")
        by_mode = {mode: _real(raw, mode, f"{t}/{group}/{i}/{j}") for mode in MODES}
        if any(value < 0 for value in by_mode.values()):
            raise ValueError(f"STOP: отрицательный прогноз {t}/{group}/{i}/{j}")
        forecasts[index][pair] = by_mode
    expected_pairs = set(PAIRS)
    ordered = {}
    for index in sorted(members):
        block = forecasts[index]
        if block.keys() != expected_pairs:
            raise ValueError(f"UNKNOWN: неполный блок прогнозов {index}")
        ordered[index] = {mode: [block[pair][mode] for pair in PAIRS] for mode in MODES}
    return ordered


def _known_value(raw, end, context, new_york):
    if raw["source"] not in KNOWN_SOURCES:
        raise ValueError(f"STOP: статус источника непригоден, {context}")
    if _date(raw["end"], context) != end:
        raise ValueError(f"STOP: известный исход завершился в другую дату, {context}")
    available = _aware(raw["available"], context)
    close = datetime.combine(end, time(16), new_york)
    if not close < available < datetime(2022, 1, 1, tzinfo=UTC):
        raise ValueError(f"STOP: известный исход вне границ доступности, {context}")
    return _real(raw, "value", context)


def read_outcomes(path, members, signals):
    expected = {(t, key) for (t, _), keys in members.items() for key in keys}
    by_end = {t: signals[t + 1] for t in range(SIGNALS.start, SIGNALS.stop - 1)}
    by_end[SIGNALS.stop - 1] = date(2021, 12, 31)
    new_york = ZoneInfo("America/New_York")
    outcomes = {}
    for raw in csv_rows(path, "t,key,end_expected,end,available,source,state,value"):
        t, key = _integer(raw, "t"), raw["key"]
        index, state = (t, key), raw["state"]
        if index not in expected or index in outcomes or state not in STATES:
            raise ValueError(f"STOP: неверный или повторный ключ исхода {index}")
        end = by_end[t]
        if _date(raw["end_expected"], index) != end:
            raise ValueError(f"STOP: неверная ожидаемая дата окончания для {index}")
        if state == "KNOWN":
            value = _known_value(raw, end, index, new_york)
        elif raw["value"]:
            raise ValueError(f"STOP: значение у неизвестного исхода {index}")
        else:
            value = None
        outcomes[index] = {"value": value, "state": state, "source": raw["source"]}
    if outcomes.keys() != expected:
        raise ValueError("UNKNOWN: отсутствуют строки статусов исходов")
    return outcomes, by_end
