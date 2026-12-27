"""Прием только выданных прогнозных срезов R79"""

import csv
import hashlib
import io
import math
import struct
from collections import defaultdict
from dataclasses import dataclass
from datetime import date


YEARS = ("2019", "2020", "2021")
METHODS = ("history", "boosted_market")
MODES = ("once", "separate")
COLUMNS = tuple(f"r{i:02d}" for i in range(1, 17))
SCENARIOS = tuple(range(1, 61))


class SourceIssue(ValueError):
    def __init__(self, status, key, reason, scope):
        super().__init__(reason)
        self.details = dict(status=status, key=key, reason=reason, scope=scope)


def require(condition, key, reason, scope, status="STOP"):
    if not condition:
        raise SourceIssue(status, key, reason, scope)


@dataclass(frozen=True)
class Matrix:
    rows: tuple[tuple[float, ...], ...]
    sha256: str


@dataclass(frozen=True)
class SignalInput:
    ids: tuple[str, ...]
    replaced: bool
    matrices: dict[tuple[str, str], Matrix]
    issues: tuple[dict, ...]


def csv_rows(data, columns, key):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    require(reader.fieldnames is not None, key, "Файл без заголовка", "input", "UNKNOWN")
    require(reader.fieldnames == list(columns), key, "Поля или порядок столбцов расходятся с описью", "input")
    for row in reader:
        require(None not in row, key, "В строке есть поля вне описи", "input")
        yield row


def calendar(data):
    result = []
    for row in csv_rows(data, ("year", "signal"), "decision_dates.csv"):
        key = row["year"], row["signal"]
        year, signal = key
        try:
            parsed = date.fromisoformat(signal)
        except (ValueError, TypeError) as error:
            raise SourceIssue("STOP", str(key), "Неверная дата сигнала", "calendar") from error
        require(year in YEARS and parsed.isoformat() == signal
                and (signal.startswith(year) or signal == f"{int(year) - 1}-12-31"),
                str(key), "Сигнал вне календаря старта", "calendar")
        require(not result or result[-1] < key, str(key), "Повтор или перестановка сигналов", "calendar")
        result.append(key)
    for year in YEARS:
        dates = [signal for y, signal in result if y == year]
        require(len(dates) >= 12, year, "Неполный календарь старта", "calendar", "UNKNOWN")
        require(len(dates) == 12 and dates[0] == f"{int(year) - 1}-12-31",
                year, "Разметка старта расходится с 12 сигналами", "calendar")
    return result


def active_for(rows, key):
    try:
        numbers = tuple(int(row["ordinal"]) for row in rows)
    except (ValueError, TypeError) as error:
        raise SourceIssue("STOP", key, "Неверный номер столбца", "signal") from error
    ids = tuple(row["security_id"] for row in rows)
    flags = {row["replaced"] for row in rows}
    require(len(numbers) == len(set(numbers)) and tuple(sorted(numbers)) == numbers
            and all(1 <= i <= 16 for i in numbers), key, "Повтор или перестановка столбцов", "signal")
    require(len(ids) == len(set(ids)) and all(isinstance(sid, str) and sid and sid == sid.strip() for sid in ids),
            key, "Пустой или повторный идентификатор выпуска", "signal")
    require(len(ids) == 16, key, "Неполный состав корзины", "signal", "UNKNOWN")
    require(flags in ({"0"}, {"1"}), key, "Разный признак замены состава на одном сигнале", "signal")
    return ids, flags == {"1"}


def digest_matrix(rows):
    values = tuple(value for row in rows for value in row)
    return hashlib.sha256(struct.pack("<960d", *values)).hexdigest()


def prepare_matrix(rows, fingerprints, key):
    require(len(fingerprints) <= 1, key, "Повтор отпечатка матрицы", "matrix")
    numbers, decoded = [], []
    for row in rows:
        try:
            index = int(row["scenario"])
        except (ValueError, TypeError) as error:
            raise SourceIssue("STOP", key, "Неверный номер сценария", "matrix") from error
        require(index in SCENARIOS and (not numbers or index > numbers[-1]),
                key, "Повтор или перестановка сценариев", "matrix")
        numbers.append(index)
        require(all(row[column] not in (None, "") for column in COLUMNS), f"{key}/{index}",
                "Пропущена доходность", "matrix", "UNKNOWN")
        try:
            values = tuple(float(row[column]) for column in COLUMNS)
        except (ValueError, TypeError) as error:
            raise SourceIssue("STOP", f"{key}/{index}", "Нечисловая доходность", "matrix") from error
        require(all(math.isfinite(value) and value >= -1 for value in values),
                f"{key}/{index}", "Нечисло или доходность ниже -1", "matrix")
        decoded.append(values)
    require(tuple(numbers) == SCENARIOS, key, "Неполная сетка сценариев", "matrix", "UNKNOWN")
    require(bool(fingerprints), key, "Нет выданного отпечатка", "matrix", "UNKNOWN")
    observed = digest_matrix(decoded)
    require(observed == fingerprints[0], key, "Отпечаток binary64 не совпал", "matrix")
    return Matrix(tuple(decoded), observed)


def read_panel(calendar_data, active_data, index_data, returns_data):
    keys = calendar(calendar_data)
    known = frozenset(keys)
    active, digests, raw = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in csv_rows(active_data, ("year", "signal", "ordinal", "security_id", "replaced"), "active.csv"):
        key = row["year"], row["signal"]
        require(key in known, str(key), "Состав вне выданного календаря", "active")
        active[key].append(row)
    for row in csv_rows(index_data, ("year", "signal", "method", "mode", "sha256"), "matrices.csv"):
        key = row["year"], row["signal"]
        require(key in known and row["method"] in METHODS and row["mode"] in MODES,
                str(key), "Отпечаток вне выданных ключей", "matrix_index")
        digests[(*key, row["method"], row["mode"])].append(row["sha256"])
    for year, data in returns_data.items():
        for row in csv_rows(data, ("signal", "method", "mode", "scenario", *COLUMNS), f"returns_{year}.csv"):
            key = year, row["signal"]
            require(key in known and row["method"] in METHODS and row["mode"] in MODES,
                    str(key), "Сценарий вне выданных ключей", f"returns_{year}")
            raw[(*key, row["method"], row["mode"])].append(row)

    panel = {}
    for year, signal in keys:
        loc = f"{year}/{signal}"
        try:
            ids, replaced = active_for(active[year, signal], loc)
        except SourceIssue as error:
            panel[year, signal] = SignalInput((), False, {}, (error.details,))
            continue
        matrices, issues = {}, []
        for mode in MODES:
            for method in METHODS:
                try:
                    key = year, signal, method, mode
                    matrices[method, mode] = prepare_matrix(raw[key], digests[key], f"{loc}/{method}/{mode}")
                except SourceIssue as error:
                    issues.append(error.details)
        panel[year, signal] = SignalInput(ids, replaced, matrices, tuple(issues))
    return panel
