"""Закрепленные прогнозы и независимое присоединение известных исходов"""

from collections import Counter
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from io import StringIO
from itertools import combinations
from pathlib import Path

from order import DENOMINATOR, HALF_NUMERATOR, LABEL, SIGN, DayKey, Forecast, ForecastDay, PairKey, sign


REVISION = "ba8a4c46742b74d2368c71a3e1b87d855b869bc3"
ROUND = Path("research/hq_reviews/r89")
MANIFEST = ROUND / "sol_1.sha256"
MANIFEST_HASH = "9ae7e260f70f1172aae13564a6af1b12252a14c2f1f2e05a1624bfbef8fc1f5e"
FORECASTS = ROUND / "shared/forecasts.csv"
OUTCOMES = ROUND / "shared/outcomes.csv"
PAIR = ("year", "signal", "i", "j", "security_i", "security_j")
DAY = PAIR[:2]
YEARS = ("2019", "2020", "2021")
ISSUES_PER_DATE = 16


class InputError(ValueError):
    def __init__(self, source: str, reason: str) -> None:
        super().__init__(f"{source} - {reason}")
        self.source = source
        self.reason = reason


def read_pinned(root: Path, path: Path) -> bytes:
    try:
        return (root / path).read_bytes()
    except OSError as error:
        raise InputError(str(path), "вход недоступен") from error


def load_manifest(root: Path) -> dict[str, str]:
    raw = read_pinned(root, MANIFEST)
    if sha256(raw).hexdigest() != MANIFEST_HASH:
        raise InputError(str(MANIFEST), "не совпал SHA-256 описи")
    return {path: digest for digest, path in (line.split() for line in raw.decode().splitlines())}


def read_csv(root: Path, path: Path, expected: dict[str, str], columns: tuple[str, ...]):
    raw = read_pinned(root, path)
    digest = sha256(raw).hexdigest()
    if digest != expected.get(str(path)):
        raise InputError(str(path), "не совпал SHA-256 входа")
    try:
        reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
        if reader.fieldnames != list(columns):
            raise InputError(str(path), "не совпали поля и их порядок")
        rows = {}
        for row in reader:
            if None in row or None in row.values():
                raise InputError(str(path), f"число полей в строке {reader.line_num}")
            y, signal, i, j, si, sj = (row[field] for field in PAIR)
            first, second = int(i), int(j)
            if (y not in YEARS or date.fromisoformat(signal).isoformat() != signal
                    or not 1 <= first < second <= ISSUES_PER_DATE or not si or not sj or si == sj):
                raise InputError(str(path), f"неверный ключ в строке {reader.line_num}")
            key = (y, signal, first, second, si, sj)
            if key in rows:
                raise InputError(str(path), f"повтор ключа в строке {reader.line_num}")
            rows[key] = row
        return rows, digest
    except InputError:
        raise
    except (UnicodeError, ValueError, csv.Error) as error:
        raise InputError(str(path), "неверная кодировка, дата или структура CSV") from error


def forecast_pair(key: PairKey, row: dict[str, str]) -> Forecast:
    try:
        h, ht, hn = (int(row[f"h_{field}"]) for field in ("wins", "ties", "numerator"))
        b, bt, bn = (int(row[f"b_{field}"]) for field in ("wins", "ties", "numerator"))
        mh, mb = Fraction(row["h_mean_gap"]), Fraction(row["b_mean_gap"])
    except (ValueError, ZeroDivisionError) as error:
        raise InputError(str(key), "неверная вероятность или средняя") from error
    for wins, ties, n in ((h, ht, hn), (b, bt, bn)):
        if wins < 0 or ties < 0 or wins + ties > HALF_NUMERATOR or 2 * wins + ties != n or not 0 <= n <= DENOMINATOR:
            raise InputError(str(key), "вероятность не соответствует 60 строкам")
    return Forecast(key, (hn, bn), (mh, mb), (ht, bt))


def load_forecasts(root: Path, manifest: dict[str, str]) -> tuple[list[ForecastDay], str]:
    columns = (*PAIR, "h_wins", "h_ties", "h_numerator", "h_mean_gap", "b_wins", "b_ties", "b_numerator", "b_mean_gap")
    rows, digest = read_csv(root, FORECASTS, manifest, columns)
    grouped: dict[DayKey, list[Forecast]] = {}
    for key, row in sorted(rows.items()):
        grouped.setdefault((key[0], key[1]), []).append(forecast_pair(key, row))
    if Counter(key[0] for key in grouped) != {year: 12 for year in YEARS}:
        raise InputError(str(FORECASTS), "ожидались 12 сигналов каждого года")
    expected_pairs = set(combinations(range(1, ISSUES_PER_DATE + 1), 2))
    days = []
    for key, pairs in grouped.items():
        ids = {}
        if len(pairs) != len(expected_pairs) or {pair.key[2:4] for pair in pairs} != expected_pairs:
            raise InputError(key[1], "ожидались все 120 пар текущего состава")
        for pair in pairs:
            for ordinal, sid in ((pair.key[2], pair.key[4]), (pair.key[3], pair.key[5])):
                if ids.setdefault(ordinal, sid) != sid:
                    raise InputError(key[1], "конфликт выпуска в одном столбце")
        if len(set(ids.values())) != ISSUES_PER_DATE:
            raise InputError(key[1], "выпуск повторен в двух столбцах")
        days.append(ForecastDay(key, tuple(ids[i] for i in sorted(ids)), tuple(pairs)))
    return days, digest


@dataclass(frozen=True)
class Pair:
    forecast: Forecast
    status: str
    returns: tuple[Fraction | None, Fraction | None]
    actual: int | None

    @property
    def reason(self) -> str:
        if self.status == "NO_HORIZON":
            return "NO_COMPLETE_HORIZON"
        if self.status == "UNKNOWN":
            return "|".join(f"{side}_RETURN_MISSING" for side, value in zip(("I", "J"), self.returns, strict=True)
                            if value is None)
        return ""


@dataclass(frozen=True)
class ObservedDay:
    forecast: ForecastDay
    entry: str
    exit: str
    sessions: str
    returns: tuple[Fraction | None, ...]
    pairs: tuple[Pair, ...]

    @property
    def complete_horizon(self) -> bool:
        return bool(self.exit)


def pair_result(forecast: Forecast, row: dict[str, str]) -> Pair:
    state, winner = row["status"], row["winner"]
    try:
        a = Fraction(row["y_i"]) if row["y_i"] else None
        b = Fraction(row["y_j"]) if row["y_j"] else None
    except (ValueError, ZeroDivisionError) as error:
        raise InputError(str(forecast.key), "неверная доходность выпуска") from error
    if (a is not None and a < -1) or (b is not None and b < -1):
        raise InputError(str(forecast.key), "доходность вне допустимой области")
    if state == "CONDITIONAL" and a is not None and b is not None and winner == LABEL[sign(a - b)]:
        return Pair(forecast, state, (a, b), SIGN[winner])
    if not winner and ((state == "UNKNOWN" and (a is None or b is None))
                       or (state == "NO_HORIZON" and a is None and b is None)):
        return Pair(forecast, state, (a, b), None)
    raise InputError(str(forecast.key), "исход противоречит статусу или доходностям")


def load_outcomes(root: Path, manifest: dict[str, str], forecasts: list[ForecastDay]) -> tuple[list[ObservedDay], str]:
    columns = (*PAIR, "entry", "exit", "sessions", "y_i", "y_j", "status", "winner")
    rows, digest = read_csv(root, OUTCOMES, manifest, columns)
    if set(rows) != {pair.key for day in forecasts for pair in day.pairs}:
        raise InputError(str(OUTCOMES), "ключи исходов расходятся с прогнозом")
    dates = []
    for day in forecasts:
        pieces = [rows[pair.key] for pair in day.pairs]
        keys = {(row["entry"], row["exit"], row["sessions"]) for row in pieces}
        if len(keys) != 1:
            raise InputError(day.key[1], "горизонты пары различаются внутри даты")
        entry, exit_, sessions = keys.pop()
        try:
            valid = (date.fromisoformat(entry).isoformat() == entry and date.fromisoformat(exit_).isoformat() == exit_
                     and day.key[1] < entry < exit_ and entry[:4] == exit_[:4] == day.key[0] and int(sessions) > 0
                     if entry and exit_ and sessions else not (entry or exit_ or sessions))
        except ValueError:
            valid = False
        if not valid:
            raise InputError(day.key[1], "неверный горизонт")
        observations = tuple(pair_result(pair, row) for pair, row in zip(day.pairs, pieces, strict=True))
        by_issue: dict[int, Fraction | None] = {}
        for pair in observations:
            if bool(exit_) == (pair.status == "NO_HORIZON"):
                raise InputError(day.key[1], "статус расходится с горизонтом")
            for i, value in zip(pair.forecast.key[2:4], pair.returns, strict=True):
                if by_issue.setdefault(i, value) != value:
                    raise InputError(day.key[1], "у выпуска разные исходы в разных парах")
        dates.append(ObservedDay(day, entry, exit_, sessions, tuple(by_issue[i] for i in sorted(by_issue)), observations))
    totals = Counter(pair.status for day in dates for pair in day.pairs)
    if totals != {"CONDITIONAL": 3752, "UNKNOWN": 208, "NO_HORIZON": 360}:
        raise InputError(str(OUTCOMES), "не совпали 3752 известных, 208 неизвестных и 360 незавершенных пар")
    for year in YEARS:
        states = [day.complete_horizon for day in dates if day.forecast.key[0] == year]
        if states != [True] * 11 + [False]:
            raise InputError(str(OUTCOMES), f"неверная последовательность горизонтов за {year} год")
    return dates, digest
