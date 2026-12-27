"""Оценка сохраненных квантилей на парных наблюдениях США"""

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction as F
from pathlib import Path
from typing import Any, NamedTuple


BP = 10_000
LEVELS = (F(1, 20), F(1, 2), F(19, 20))
QUANTILES = ("05", "50", "95")
METHODS = ("history", "boosted_market")
OBSERVATION_FIELDS = {
    "signal", "security_id", "ordinal", "entry", "exit", "end", "entry_usd", "exit_usd",
    "known_rights_usd", "missing", "status",
}
FORECAST_FIELDS = {"signal", "method", "ordinal", "security_id", "q05", "q50", "q95", "last_train_exit", "status"}
ABSENT = {"", "UNKNOWN", None}


class Defect(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason):
    if not condition:
        raise Defect(key, reason)


def iso_day(value, key):
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise Defect(key, "ожидается дата YYYY-MM-DD")


def number(value, key):
    try:
        parsed = Decimal(value)
        if parsed.is_finite():
            return F(parsed)
    except (InvalidOperation, TypeError, ValueError):
        pass
    raise Defect(key, "ожидается конечное десятичное число")


def ordinal(value, key):
    need(isinstance(value, str) and value in {str(n) for n in range(1, 17)}, key, "ожидается ранг от 1 до 16")
    return int(value)


def read_rows(path, columns):
    try:
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream, strict=True)
            fields = reader.fieldnames or []
            need(len(set(fields)) == len(fields) and columns <= set(fields), path.name, "неполный или повторный заголовок")
            for row in reader:
                need(None not in row and None not in row.values(), f"{path.name}/{reader.line_num}", "нарушено число полей")
                yield row
    except FileNotFoundError:
        raise Defect(path.name, "нет закрепленной таблицы") from None
    except (UnicodeError, csv.Error):
        raise Defect(path.name, "некорректный CSV") from None


class Observation(NamedTuple):
    signal: str
    sid: str
    ordinal: int
    entry: str
    exit: str | None
    end: str
    status: str
    missing: str
    entry_price: F | None
    exit_price: F | None
    y: F | None


def price(value, key, required):
    if not required and value in ABSENT:
        return None
    result = number(value, key)
    need(result > 0, key, "цена должна быть положительной")
    return result


def read_panel(folder):
    panel = {}
    groups = defaultdict(list)
    for row in read_rows(folder / "panel.csv", OBSERVATION_FIELDS):
        signal = iso_day(row["signal"], "panel.csv/signal")
        sid = row["security_id"]
        key = f"panel.csv/{signal}/{sid}"
        pair = signal, sid
        need(sid and pair not in panel, key, "пустой или повторный ключ наблюдения")
        rank = ordinal(row["ordinal"], f"{key}/ordinal")
        status = row["status"]
        need(status in ("CONDITIONAL", "UNKNOWN", "INCOMPLETE"), key, "неизвестный статус исхода")
        entry = iso_day(row["entry"], f"{key}/entry")
        end = iso_day(row["end"], f"{key}/end")
        need(signal < entry <= end, key, "несогласованы сигнал, вход и конец окна")
        exit_day = None
        if status == "INCOMPLETE":
            need(row["exit"] in ABSENT and row["exit_usd"] in ABSENT, key, "у незавершенного окна есть выход")
        else:
            exit_day = iso_day(row["exit"], f"{key}/exit")
            need(end < exit_day, key, "выход внутри исходного окна")
        conditional = status == "CONDITIONAL"
        entry_price = price(row["entry_usd"], f"{key}/entry_usd", conditional)
        exit_price = price(row["exit_usd"], f"{key}/exit_usd", conditional)
        y = None
        if conditional:
            need(row["missing"] == "NONE", key, "условный исход помечен пропуском")
            rights = number(row["known_rights_usd"], f"{key}/known_rights_usd")
            need(rights >= 0, key, "отрицательная сумма прав")
            assert entry_price is not None and exit_price is not None
            y = (exit_price - entry_price + rights) / entry_price
        item = Observation(signal, sid, rank, entry, exit_day, end, status, row["missing"], entry_price, exit_price, y)
        panel[pair] = item
        groups[signal].append(item)
    need(bool(panel), "panel.csv", "нет наблюдений")
    verify_windows(groups)
    return panel


def verify_windows(groups):
    signals = sorted(groups)
    for signal, rows in groups.items():
        stamps = {(row.entry, row.exit, row.end) for row in rows}
        need(len(stamps) == 1, f"panel.csv/{signal}", "несогласованы границы одной даты")
        need(sorted(row.ordinal for row in rows) == list(range(1, len(rows) + 1)),
             f"panel.csv/{signal}/ordinal", "разрыв или повтор ранга")
        need(rows[0].exit is not None or signal == signals[-1], f"panel.csv/{signal}/exit",
             "незавершенное окно находится перед следующим сигналом")
    for left, right in zip(signals, signals[1:], strict=False):
        following = {row.sid: row for row in groups[right]}
        need(groups[left][0].exit == groups[right][0].entry, f"panel.csv/{left}/exit", "выход не совпадает со следующим входом")
        for prior in groups[left]:
            current = following.get(prior.sid)
            if current is not None and prior.exit_price is not None and current.entry_price is not None:
                need(prior.exit_price == current.entry_price, f"panel.csv/{left}/{prior.sid}/exit_usd",
                     "конфликт цен одного закрытия на стыке окон")


def read_forecasts(path, panel):
    result = {}
    for row in read_rows(path, FORECAST_FIELDS):
        signal = iso_day(row["signal"], "forecasts.csv/signal")
        sid, method = row["security_id"], row["method"]
        key = f"forecasts.csv/{signal}/{sid}/{method}"
        pair = signal, sid
        need(pair in panel and method in METHODS, key, "прогноз вне парного состава")
        index = signal, sid, method
        need(index not in result, key, "повтор прогноза")
        need(ordinal(row["ordinal"], f"{key}/ordinal") == panel[pair].ordinal, key, "ранг прогноза и исхода различается")
        need(row["status"] == "PASS", key, "нет допуска исходного прогноза")
        last = iso_day(row["last_train_exit"], f"{key}/last_train_exit")
        need(last < signal, key, "последний обучающий выход не предшествует сигналу")
        quantiles = tuple(number(row[f"q{level}"], f"{key}/q{level}") for level in QUANTILES)
        need(quantiles[0] <= quantiles[1] <= quantiles[2], key, "квантили пересекаются")
        result[index] = quantiles
    for signal, sid in panel:
        for method in METHODS:
            need((signal, sid, method) in result, f"forecasts.csv/{signal}/{sid}/{method}", "нет парного прогноза")
    return result


def pinball(y, q, level):
    error = y - q
    return (level - int(error < 0)) * error


def level_losses(y, quantiles):
    return tuple(BP * pinball(y, q, level) for q, level in zip(quantiles, LEVELS, strict=True))


def interval_bucket(y, lo, hi):
    if y < lo:
        return "BELOW"
    if y > hi:
        return "ABOVE"
    if y == lo == hi:
        return "BOTH_BOUNDARIES"
    if y == lo:
        return "LOWER_BOUNDARY"
    if y == hi:
        return "UPPER_BOUNDARY"
    return "INSIDE"


def hits(bucket):
    return bucket not in {"BELOW", "ABOVE", "UNKNOWN"}


def same_width_hit(y, lo, hi, width):
    center = (lo + hi) / 2
    return center - width / 2 <= y <= center + width / 2


def row_metrics(observation, h, b) -> dict[str, Any]:
    y = observation.y
    levels: dict[str, str] = dict.fromkeys(("h_bp", "b_bp", "delta_bp", "d05_bp", "d50_bp", "d95_bp"), "UNKNOWN")
    if y is not None:
        loss_h, loss_b = level_losses(y, h), level_losses(y, b)
        diff = tuple(bb - hh for hh, bb in zip(loss_h, loss_b, strict=True))
        levels.update(h_bp=str(sum(loss_h) / 3), b_bp=str(sum(loss_b) / 3), delta_bp=str(sum(diff) / 3))
        levels.update({f"d{level}_bp": str(value) for level, value in zip(QUANTILES, diff, strict=True)})
    row = dict(signal=observation.signal, security_id=observation.sid, status=observation.status,
               y=str(y) if y is not None else "UNKNOWN", **levels)
    row.update(ordinal=observation.ordinal, entry=observation.entry, exit=observation.exit or "UNKNOWN", missing=observation.missing)
    width = min(h[2] - h[0], b[2] - b[0])
    for name, forecast in (("h", h), ("b", b)):
        lo, _, hi = forecast
        row.update({f"{name}_q{level}": str(q) for level, q in zip(QUANTILES, forecast, strict=True)})
        row[f"{name}_width_bp"] = str(BP * (hi - lo))
        row[f"{name}_bucket"] = interval_bucket(y, lo, hi) if y is not None else "UNKNOWN"
        row[f"{name}_common_width_hit"] = same_width_hit(y, lo, hi, width) if y is not None else "UNKNOWN"
        if y is not None:
            row[f"{name}_interval_score_bp"] = str(BP * (hi - lo + 20 * (max(F(0), lo - y) + max(F(0), y - hi))))
        else:
            row[f"{name}_interval_score_bp"] = "UNKNOWN"
    return row


def analyze(observations: Path, forecasts: Path, matrices: Path) -> dict[str, Any]:
    """Сопоставить парные прогнозы и условные исходы с точными десятичными входами"""
    try:
        panel = read_panel(observations)
        predictions = read_forecasts(forecasts, panel)
        rows = [row_metrics(obs, *(predictions[obs.signal, obs.sid, method] for method in METHODS))
                for obs in sorted(panel.values(), key=lambda row: (row.signal, row.ordinal))]
    except Defect as error:
        return dict(status="STOP", rows=[], issues=[error.issue])
    return dict(status="OK", rows=rows, issues=[])
