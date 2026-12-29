"""Датированная сетка и сверка проекций R86 без восстановления источников"""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path

from imputation import Prior, estimate_prior


REVIEW = Path("research/hq_reviews")
ROUND = REVIEW / "r86"
R80 = REVIEW / "r80"
R82 = REVIEW / "r82"
YEARS = ("2019", "2021")
MANIFEST_HASH = "94219c995d63673caefc66c346b599115cc64c1a6b02a07a683a927445271fd1"
KEY_NAMES = ("year", "signal", "date", "security_id")
JOINED_PATHS = (R82 / "shared/calendar.csv", R82 / "shared/schedule.csv", R82 / "shared/marks.csv",
                R80 / "panel/closes_2019.csv", R80 / "panel/closes_2021.csv",
                ROUND / "baseline/masked.csv", ROUND / "baseline/errors.csv")
type Key = tuple[str, str, str, str]
type Session = tuple[str, str, str]


class InputError(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.issue = {"key": "/".join(key) if isinstance(key, tuple) else str(key), "reason": reason}


def require(condition, key, reason):
    if not condition:
        raise InputError(key, reason)


@dataclass(frozen=True)
class Sample:
    key: Key
    ordinal: int | None
    status: str
    source_reason: str
    event_rows: int
    truth_cents: int | None
    prior: Prior
    focus: int


def read_input_bytes(root: Path, relative: Path) -> bytes:
    try:
        return (root / relative).read_bytes()
    except OSError as error:
        raise InputError(str(relative), "файл входа недоступен") from error


def verified_inputs(root: Path) -> dict[str, str]:
    manifest = read_input_bytes(root, ROUND / "sol_1.sha256")
    require(sha256(manifest).hexdigest() == MANIFEST_HASH, "sol_1.sha256", "не совпала опись роли")
    expected = {}
    for line in manifest.decode().splitlines():
        digest, raw_path = line.split(maxsplit=1)
        path = Path(raw_path)
        require(path not in expected, raw_path, "повтор в описи")
        expected[path] = digest
    for path in JOINED_PATHS:
        require(path in expected and sha256(read_input_bytes(root, path)).hexdigest() == expected[path],
                str(path), "не совпал SHA-256 входа")
    return {str(path): expected[path] for path in JOINED_PATHS}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source, strict=True)
        require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
                path.name, "неверный заголовок")
        rows = list(reader)
        require(all(None not in row and None not in row.values() for row in rows), path.name, "неверное число полей")
        return rows


def indexed(rows, key_fn, source):
    output = {}
    for row in rows:
        key = key_fn(row)
        require(key not in output, key, f"повтор ключа в {source}")
        output[key] = row
    return output


def iso(value: str, key) -> str:
    try:
        require(date.fromisoformat(value).isoformat() == value, key, "нужна дата ISO")
    except ValueError as error:
        raise InputError(key, "нужна дата ISO") from error
    return value


def nonnegative(value: str, key, minimum=0) -> int:
    require(isinstance(value, str) and value.isascii() and value.isdecimal() and int(value) >= minimum,
            key, f"нужно целое число от {minimum}")
    return int(value)


def optional_positive(value: str, key) -> int | None:
    return nonnegative(value, key, 1) if value else None


def key_of(row) -> Key:
    return row["year"], row["signal"], row["date"], row["security_id"]


def mark_key(row) -> Key:
    return row["year"], row["signal"], row["signal"], row["security_id"]


def conditional_price(row, key) -> int | None:
    price = optional_positive(row["cents"], key)
    require(row["status"] in ("CONDITIONAL", "UNKNOWN")
            and (row["status"] == "CONDITIONAL") == (price is not None),
            key, "противоречие статуса и цены")
    if row["status"] == "CONDITIONAL":
        require(row["reason"] == "OK" and row["rows"] == "1", key, "не подтверждена уникальность условной цены")
    return price


def session_history(root: Path) -> dict[Session, tuple[str, ...]]:
    calendar = read_csv(root / R82 / "shared/calendar.csv")
    calendar_keys = indexed(calendar, lambda row: (row["year"], row["date"]), "календаре")
    require(set(row["year"] for row in calendar) == set(YEARS), "calendar", "ожидаются два старта")
    for key, row in calendar_keys.items():
        iso(row["date"], key)
        require(row["trading"] in ("0", "1") and row["signal"] in ("0", "1"),
                key, "неверные календарные флаги")

    schedule = read_csv(root / R82 / "shared/schedule.csv")
    require(Counter(row["year"] for row in schedule) == dict.fromkeys(YEARS, 12),
            "schedule", "ожидаются по 12 окон")
    result = {}
    for year in YEARS:
        trading = sorted(row["date"] for row in calendar if row["year"] == year and row["trading"] == "1")
        signals = sorted(row["date"] for row in calendar if row["year"] == year and row["signal"] == "1")
        windows = sorted((row for row in schedule if row["year"] == year), key=lambda row: row["signal"])
        start, end = f"{int(year) - 1}-12-31", f"{year}-12-31"
        require(len(trading) == 253 and trading[0] == start and trading[-1] == end and set(signals) <= set(trading),
                year, "неполный календарь торговых закрытий")
        require([row["signal"] for row in windows] == signals and signals[0] == start,
                year, "даты сигналов расходятся с календарем")
        for slot, (window, last) in enumerate(zip(windows, signals[1:] + [end], strict=True), 1):
            signal = window["signal"]
            sessions = [day for day in trading if signal < day <= last]
            require(sessions and (window["slot"], window["next_session"], window["end"])
                    == (str(slot), sessions[0], last), (year, signal), "не совпали границы окна")
            days = [signal, *sessions]
            for i, current in enumerate(days[1:], start=1):
                result[year, signal, current] = tuple(days[max(0, i - 5):i])
    require(len(result) == 504, "schedule", "неполная сетка из 504 дневных закрытий")
    return result


def prior_prices(key: Key, earlier: tuple[str, ...], mark_prices: dict[Key, int | None],
                 close_prices: dict[Key, int | None]) -> tuple[int | None, ...]:
    year, signal, _, security_id = key
    return tuple((mark_prices if past == signal else close_prices).get((year, signal, past, security_id))
                 for past in earlier)


def read_samples(root: Path) -> list[Sample]:
    grid = session_history(root)
    mark_rows = indexed(read_csv(root / R82 / "shared/marks.csv"), mark_key, "отметках")
    close_rows = indexed((row for year in YEARS for row in read_csv(root / R80 / "panel" / f"closes_{year}.csv")),
                         key_of, "закрытиях")
    baseline = indexed(read_csv(root / ROUND / "baseline/masked.csv"), key_of, "масках штаба")
    require(close_rows.keys() == baseline.keys() and len(close_rows) == 18_085,
            "CLOSE", "ключи масок и закрытий не составляют один набор из 18085 строк")

    mark_prices = {key: conditional_price(row, key) for key, row in mark_rows.items()}
    active_marks = defaultdict(dict)
    for (year, signal, _, sid), row in mark_rows.items():
        if row["ordinal"]:
            active_marks[year, signal][sid] = nonnegative(row["ordinal"], (year, signal, sid), 1)
    window_keys = {(year, signal) for year, signal, _ in grid}
    require(active_marks.keys() == window_keys
            and all(sorted(codes.values()) == list(range(1, 17)) for codes in active_marks.values()),
            "MARK", "не совпал набор 16 активных выпусков на каждом сигнале")

    close_prices = {key: conditional_price(row, key) for key, row in close_rows.items()}
    active_close = defaultdict(dict)
    samples = []
    for key, row in sorted(close_rows.items()):
        session = key[:3]
        require(session in grid and key in baseline, key, "закрытие вне окна или без маски")
        ordinal = optional_positive(row["ordinal"], key)
        if ordinal is not None:
            active_close[session][key[3]] = ordinal

        base = baseline[key]
        truth = close_prices[key]
        event_rows = nonnegative(row["event_rows"], key)
        require((base["original"], base["event_rows"], optional_positive(base["close_cents"], key))
                == (row["status"], row["event_rows"], truth), key, "истина или признак события расходится с маской")
        prior = estimate_prior(prior_prices(key, grid[session], mark_prices, close_prices))
        require((prior.previous, prior.sum_five)
                == (optional_positive(base["prev_cents"], key), optional_positive(base["sum5_cents"], key)),
                key, "восстановленные PREV или сумма MEAN5 расходятся с контрольной таблицей")
        require(base["focus"] in ("0", "1", "") and (truth is None or base["focus"] == ""),
                key, "флаг приоритета вне очереди пропусков")
        samples.append(Sample(key, ordinal, row["status"], row["reason"], event_rows, truth, prior,
                              int(base["focus"] == "1")))
    require(active_close.keys() == grid.keys()
            and all(codes == active_marks[session[:2]] for session, codes in active_close.items()),
            "CLOSE", "активный состав закрытия расходится с отметками его окна")
    require(sum(s.truth_cents is not None for s in samples) == 17_677, "CLOSE", "неполный набор известных масок")
    return samples
