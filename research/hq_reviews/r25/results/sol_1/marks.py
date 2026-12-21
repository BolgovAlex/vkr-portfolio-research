"""Подготовка условных сигнальных цен по готовым ключам R25"""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


HQ = Path("research/hq_reviews/r25")
MARK_SOURCE = "research/stage_close/s04_causal/nominal_signal_marks.parquet"
FORECAST = "research/mop_dynamic_policy/nominal_forecast_tape/result.json"
RANK = "research/mop_dynamic_policy/monthly_rank_tape/result.json"
FIRST = "2019-12-31"
LAST = "2020-11-30"
END = "2020-12-30"
MARK_COLUMNS = (
    "signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd",
    "ordinal", "last_active_signal", "possible_prior_holding", "reentered",
    "universe_status", "admission", "strict_status", "source_next_session",
    "nominal_mark_admitted", "mark_status", "execution_status", "source_symbol",
    "v1_security_id", "membership_accession", "ticker_accession", "anchor_count",
    "anchor_accessions", "latest_anchor_session", "latest_anchor_published_at_utc",
    "last_provider_basis_event", "provider_to_nominal_scale", "max_relative_anchor_error",
)
EXIT_COLUMNS = (
    "signal", "security_id", "last_active_signal", "exit_from_prior_active",
    "possible_prior_holding", "mark_usd", "admission", "universe_status",
)
ISSUE_COLUMNS = ("signal", "security_id", "model", "source", "status", "reason")
PARQUET_COLUMNS = (
    "signal_date", "security_id", "signal_at_utc", "next_scheduled_session",
    "close_nominal_candidate_usd", "nominal_mark_admitted", "mark_status",
    "execution_status", "source_symbol", "v1_security_id", "membership_accession",
    "ticker_accession", "anchor_count", "anchor_accessions", "latest_anchor_session",
    "latest_anchor_published_at_utc", "last_provider_basis_event",
    "provider_to_nominal_scale", "max_relative_anchor_error",
)


class Failure(ValueError):
    def __init__(self, reason, status="STOP"):
        self.status = status
        super().__init__(reason)


@dataclass(frozen=True)
class Window:
    signal: str
    execution: str
    keys: tuple[dict, ...]


def require(condition, reason, status="STOP"):
    if not condition:
        raise Failure(reason, status)


def issue(source, error, signal="", security_id="", model=""):
    return dict(signal=signal, security_id=security_id, model=model, source=str(source),
                status=error.status, reason=str(error))


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, strict=True)
        header = reader.fieldnames or []
        require(header and len(header) == len(set(header)), "пустой заголовок или повтор поля")
        for row in reader:
            require(None not in row and None not in row.values(), f"неполная строка {reader.line_num}")
            yield row


def index(rows, *columns):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in columns)
        require(all(key) and key not in result, f"пустой или повторный ключ {key}")
        result[key] = row
    return result


def load_grid(root):
    source = root / HQ / "inputs"
    windows = list(index(read_csv(source / "windows.csv"), "signal").values())
    sessions = index(read_csv(source / "sessions.csv"), "signal", "date")
    universe = index(read_csv(source / "universe.csv"), "signal", "security_id")
    require(len(windows) == 12 and len(sessions) == 252 and len(universe) == 490,
            "размер сетки отличается от 12 / 252 / 490")
    calendar, keys = defaultdict(list), defaultdict(list)
    for signal, day in sessions:
        calendar[signal].append(day)
    for (signal, _), row in universe.items():
        keys[signal].append(row)
    dates = [row["signal"] for row in windows]
    require(dates == sorted(dates) and dates[0] == FIRST and dates[-1] == LAST, "границы сигналов")
    require(set(dates) == set(calendar) == set(keys), "сигналы трех таблиц не совпадают")
    require(len({day for _, day in sessions}) == 252, "сессия повторяется между окнами")
    for window, end in zip(windows, dates[1:] + [END], strict=True):
        signal, execution = window["signal"], window["execution"]
        days = sorted(calendar[signal])
        require(signal < days[0] == execution <= days[-1] == window["end"] == end,
                f"{signal}: границы окна или первая сессия")
        require(int(window["active"]) == 16 and len(days) == int(window["sessions"])
                and len(keys[signal]) == int(window["known"])
                and len(days) * len(keys[signal]) == int(window["daily_keys"]),
                f"{signal}: число сессий или ключей")
        yield Window(signal, execution, tuple(keys[signal]))


def track_membership(windows):
    """Проверяет накопленный список, пользуясь только текущим и прошлыми сигналами"""
    last_active, previous = {}, set()
    for window in windows:
        active = {row["security_id"] for row in window.keys if row["active"] == "1"}
        known = {row["security_id"] for row in window.keys}
        ordinals = []
        for row in window.keys:
            flag, ordinal = row["active"], row["ordinal"]
            require(flag in ("0", "1") and bool(ordinal) == (flag == "1"),
                    f"{window.signal}/{row['security_id']}: признак или порядковый номер")
            if ordinal:
                ordinals.append(int(ordinal))
        require(sorted(ordinals) == list(range(1, 17)), f"{window.signal}: порядок 16 активных")
        require(known == last_active.keys() | active, f"{window.signal}: накопленный список")
        result = []
        for key in sorted(window.keys, key=lambda row: row["security_id"]):
            sid = key["security_id"]
            is_active = sid in active
            result.append({
                **key,
                "last_active_signal": window.signal if is_active else last_active[sid],
                "possible_prior_holding": int(sid in last_active),
                "exit_from_prior_active": int(not is_active and sid in previous),
                "reentered": int(is_active and sid in last_active and sid not in previous),
            })
        last_active.update(dict.fromkeys(active, window.signal))
        previous = active
        yield window, result


def active_order(keys):
    return [row["security_id"] for row in sorted(
        (row for row in keys if row["active"] == "1"), key=lambda row: int(row["ordinal"]))]


def check_order(window, keys, tape):
    record = tape.get(window.signal)
    require(record is not None, "нет списка выпусков на сигнале", "UNKNOWN")
    require(isinstance(record, dict), "неверный список выпусков")
    require(record.get("ids") == active_order(keys), "состав или порядок активных отличается от сетки")


def parquet_rows(root, window):
    import pyarrow.parquet as pq

    return pq.read_table(
        root / MARK_SOURCE,
        columns=list(PARQUET_COLUMNS),
        filters=[
            ("signal_date", "=", datetime.fromisoformat(window.signal)),
            ("security_id", "in", [row["security_id"] for row in window.keys]),
        ],
    ).to_pylist()


def as_date(value):
    return value.date().isoformat() if value is not None else ""


def as_stamp(value):
    return value.isoformat() if value is not None else ""


def as_decimal(value, name):
    require(value is not None and value != "", f"нет {name}", "UNKNOWN")
    try:
        result = Decimal(str(value))
    except InvalidOperation as err:
        raise Failure(f"неверная десятичная запись {name}") from err
    require(result.is_finite(), f"неконечное {name}")
    return result


def validated_price(raw, window):
    require(as_date(raw["signal_date"]) == window.signal, "дата цены отличается от сигнала")
    require(raw["nominal_mark_admitted"] is True, "источник не допустил номинальную отметку", "UNKNOWN")
    require(raw["mark_status"] == "conditional_nominal_close",
            f"иной статус отметки {raw['mark_status']}", "UNKNOWN")
    when = raw["signal_at_utc"]
    require(when is not None, "нет времени решения", "UNKNOWN")
    signal = date.fromisoformat(window.signal)
    expected = datetime.combine(signal, time(23), tzinfo=timezone.utc)
    require(when == expected and when.utcoffset() == expected.utcoffset(), "время решения вне отсечки 23:00 UTC")
    require(raw["next_scheduled_session"] is not None, "нет следующей сессии источника", "UNKNOWN")
    require(as_date(raw["next_scheduled_session"]) == window.execution, "следующая сессия отличается от сетки")
    anchor, publication = raw["latest_anchor_session"], raw["latest_anchor_published_at_utc"]
    require(anchor is not None and publication is not None, "нет даты якоря или публикации", "UNKNOWN")
    require(publication.utcoffset() == expected.utcoffset()
            and anchor.date() <= publication.date() and publication <= when,
            "якорь или его публикация недоступны на момент решения")
    require(0 <= (signal - anchor.date()).days <= 440, "возраст последнего якоря вне диапазона")
    basis = raw["last_provider_basis_event"]
    require(basis is None or basis.date() <= anchor.date(), "якорь предшествует известной смене базы")
    accessions = raw["anchor_accessions"]
    require(accessions and raw["anchor_count"] is not None, "нет описи якорей", "UNKNOWN")
    anchors = accessions.split("|")
    require(all(anchors) and len(anchors) == len(set(anchors)) == raw["anchor_count"]
            and len(anchors) in (2, 3), "число якорей расходится с описью")
    price = as_decimal(raw["close_nominal_candidate_usd"], "номинальной цены")
    scale = as_decimal(raw["provider_to_nominal_scale"], "масштаба")
    error = as_decimal(raw["max_relative_anchor_error"], "отклонения якорей")
    require(price > 0 and scale > 0 and Decimal(0) <= error <= Decimal("0.0005"),
            "цена, масштаб или отклонение якорей вне допустимого диапазона")
    return format(price, "f")


def source_fields(raw):
    fields = ("mark_status", "execution_status", "source_symbol", "v1_security_id",
              "membership_accession", "ticker_accession", "anchor_accessions", "anchor_count",
              "provider_to_nominal_scale", "max_relative_anchor_error")
    admitted = raw["nominal_mark_admitted"]
    return {
        **{field: raw[field] for field in fields},
        "nominal_mark_admitted": "" if admitted is None else int(admitted),
        "signal_at_utc": as_stamp(raw["signal_at_utc"]),
        "source_next_session": as_date(raw["next_scheduled_session"]),
        "latest_anchor_session": as_date(raw["latest_anchor_session"]),
        "latest_anchor_published_at_utc": as_stamp(raw["latest_anchor_published_at_utc"]),
        "last_provider_basis_event": as_date(raw["last_provider_basis_event"]),
    }


def mark_rows(window, keys, sources, universe_status, source_status="PASS"):
    by_id = defaultdict(list)
    for raw in sources:
        by_id[raw["security_id"]].append(raw)
    marks, exits, issues = [], [], []
    for key in keys:
        sid = key["security_id"]
        mark = {
            **key, "next_session": window.execution, "mark_usd": "", "strict_status": "UNKNOWN",
            "universe_status": universe_status, "admission": source_status,
        }
        if source_status == "PASS":
            try:
                candidates = by_id[sid]
                require(candidates, "нет сигнальной отметки", "UNKNOWN")
                require(len(candidates) == 1, "повтор сигнальной отметки")
                raw = candidates[0]
                mark.update(source_fields(raw))
                mark["mark_usd"] = validated_price(raw, window)
                mark["admission"] = "CONDITIONAL"
            except Failure as err:
                mark["admission"] = err.status
                issues.append(issue(MARK_SOURCE, err, window.signal, sid))
        marks.append({field: mark.get(field, "") for field in MARK_COLUMNS})
        if key["active"] == "0":
            exits.append({field: mark[field] for field in EXIT_COLUMNS})
    return marks, exits, issues
