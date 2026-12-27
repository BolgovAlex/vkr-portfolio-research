"""Статическая сверка подач двух версий на общих датах 2020 года"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction


YEAR = 2020
START = "2019-12-31"
END = "2020-12-30"
ARCHIVE_END = "2020-12-31"
MODELS = ("B", "H", "M")
SIDES = ("BUY", "SELL")


@dataclass(frozen=True)
class Order:
    model: str
    signal: str
    execution: str
    security_id: str
    sent: int
    filled: int | None
    limit_usd: Fraction | None
    model_price_usd: Fraction | None

    @property
    def side(self):
        return "BUY" if self.sent > 0 else "SELL"

    @property
    def key(self):
        return self.model, self.execution, self.security_id, self.side

    @property
    def outcome(self):
        if self.filled is None:
            return "UNKNOWN"
        if self.filled == 0:
            return "REFUSED"
        return "FILLED" if self.filled == self.sent else "PARTIAL"

    @property
    def price_role(self):
        if self.model_price_usd is None:
            return "UNKNOWN"
        return "MODEL_FILL_PRICE" if self.filled else "MODEL_LIMIT_CHECK_PRICE"

    @property
    def limit_check(self):
        if self.limit_usd is None or self.model_price_usd is None:
            return "UNKNOWN"
        inside = (
            self.model_price_usd <= self.limit_usd
            if self.side == "BUY"
            else self.model_price_usd >= self.limit_usd
        )
        return "WITHIN_LIMIT" if inside else "OUTSIDE_LIMIT"


def _common_calendar(old_calendars, new_accounts):
    observed = {model: set() for model in MODELS}
    for row in new_accounts:
        model, day = row["model"], row["date"]
        if model not in observed or day in observed[model]:
            raise ValueError(f"Недопустимый ключ оценки новой версии {model}/{day}")
        observed[model].add(day)
    days = tuple(sorted(observed[MODELS[0]]))
    if not days or days[0] != START or days[-1] != END:
        raise ValueError("Новая версия вне утвержденных границ сравнения")
    for model in MODELS:
        old = tuple(old_calendars.get((YEAR, model), ()))
        if old != (*days, ARCHIVE_END) or observed[model] != set(days):
            raise ValueError(f"Календари версий расходятся {model}")
    return days


def _store_order(orders, order):
    if order.key in orders or not order.security_id or order.sent == 0:
        raise ValueError(f"Повтор или недопустимый ключ заявки {order.key}")
    if order.filled is not None and (
        order.filled * order.sent < 0 or abs(order.filled) > abs(order.sent)
    ):
        raise ValueError(f"Несогласованное количество исполнения {order.key}")
    if any(value is not None and value <= 0 for value in (order.limit_usd, order.model_price_usd)):
        raise ValueError(f"Недопустимая цена заявки {order.key}")
    if order.filled and order.limit_check == "OUTSIDE_LIMIT":
        raise ValueError(f"Цена исполнения за сохраненным лимитом {order.key}")
    orders[order.key] = order


def _archive_orders(rows, days):
    successors = dict(zip(days, (*days[1:], ARCHIVE_END)))
    orders = {}
    outside = 0
    for row in rows:
        if row["year"] != YEAR:
            continue
        order = Order(*(row[name] for name in (
            "model", "signal", "execution", "security_id", "sent", "filled", "limit_usd", "model_price_usd",
        )))
        if order.model not in MODELS or successors.get(order.signal) != order.execution:
            raise ValueError(f"Архивная заявка без подходящей сессии {order.key}")
        if order.side != row["side"] or order.outcome != row["outcome"]:
            raise ValueError(f"Архивный исход или сторона расходится с количеством {order.key}")
        if (order.filled is None) != (order.model_price_usd is None):
            raise ValueError(f"В архиве цена исполнения требует строки исполнения {order.key}")
        if order.execution == ARCHIVE_END:
            outside += 1
            continue
        _store_order(orders, order)
    return orders, outside


def _nullable_cents(value):
    return Fraction(int(value), 100) if value != "" else None


def _current_orders(rows, batches, days):
    successors = dict(zip(days, days[1:]))
    batch_sizes = {}
    for row in batches:
        model, signal, execution = row["model"], row["signal"], row["execution"]
        key = (model, signal, execution)
        size = int(row["lines"])
        if model not in MODELS or successors.get(signal) != execution or key in batch_sizes or size < 0:
            raise ValueError(f"Недопустимый ключ пакета новой версии {key}")
        batch_sizes[key] = size
    orders = {}
    seen_sizes = Counter()
    for row in rows:
        key = (row["model"], row["signal"], row["execution"])
        if key not in batch_sizes:
            raise ValueError(f"Новая заявка без сохраненного пакета {key}")
        order = Order(*key, row["security_id"], int(row["sent"]), int(row["filled"]),
                      _nullable_cents(row["limit_cents"]), _nullable_cents(row["close_cents"]))
        _store_order(orders, order)
        seen_sizes[key] += 1
    if any(seen_sizes[key] != size for key, size in batch_sizes.items()):
        raise ValueError("Число строк новой версии расходится с размерами пакетов")
    return orders


def _compare_value(old_value, new_value, paired, *, numeric=True):
    if not paired:
        return "UNPAIRED", None
    if old_value in (None, "UNKNOWN") or new_value in (None, "UNKNOWN"):
        return "UNKNOWN", None
    status = "SAME" if old_value == new_value else "CHANGED"
    return status, new_value - old_value if numeric else None


def _row(key, old, new):
    model, execution, security, side = key
    paired = old is not None and new is not None
    presence = "COMMON" if paired else "OLD_ONLY" if old is not None else "NEW_ONLY"
    result = {
        "year": YEAR, "model": model, "execution": execution, "security_id": security,
        "side": side, "presence": presence,
    }
    for field in ("signal", "sent", "filled", "limit_usd", "model_price_usd", "price_role",
                  "limit_check", "outcome"):
        result[f"old_{field}"] = getattr(old, field) if old is not None else None
        result[f"new_{field}"] = getattr(new, field) if new is not None else None
        if field in ("sent", "filled", "limit_usd", "model_price_usd", "outcome"):
            comparison, difference = _compare_value(
                result[f"old_{field}"], result[f"new_{field}"], paired, numeric=field != "outcome"
            )
            result[f"{field}_comparison"] = comparison
            if field != "outcome":
                result[f"{field}_new_minus_old"] = difference
    return result


def _summary_row(rows, model, side):
    presence = Counter(row["presence"] for row in rows)
    result = {
        "model": model, "side": side, "union_keys": len(rows),
        "old_keys": presence["COMMON"] + presence["OLD_ONLY"],
        "new_keys": presence["COMMON"] + presence["NEW_ONLY"],
        "common_keys": presence["COMMON"], "old_only_keys": presence["OLD_ONLY"],
        "new_only_keys": presence["NEW_ONLY"],
    }
    for field in ("sent", "filled", "limit_usd", "model_price_usd", "outcome"):
        statuses = Counter(row[f"{field}_comparison"] for row in rows)
        result[f"{field}_comparable_keys"] = statuses["SAME"] + statuses["CHANGED"]
        result[f"{field}_changed_keys"] = statuses["CHANGED"]
        result[f"{field}_unknown_common_keys"] = statuses["UNKNOWN"]
    result["old_unknown_new_refused_keys"] = sum(
        row["old_outcome"] == "UNKNOWN" and row["new_outcome"] == "REFUSED" for row in rows
    )
    result["common_keys_with_two_fill_prices"] = sum(
        row["old_price_role"] == row["new_price_role"] == "MODEL_FILL_PRICE" for row in rows
    )
    return result


def compare_versions(archive_rows, archive_calendars, new_orders, new_batches, new_accounts):
    """Сопоставляет заявки по счету, дате исполнения, выпуску и стороне"""
    days = _common_calendar(archive_calendars, new_accounts)
    older, outside = _archive_orders(archive_rows, days)
    current = _current_orders(new_orders, new_batches, days)
    rows = [_row(key, older.get(key), current.get(key)) for key in sorted(older.keys() | current.keys())]
    overall = _summary_row(rows, "ALL", "ALL")
    by_model = {}
    summaries = [overall]
    for model in MODELS:
        book = [row for row in rows if row["model"] == model]
        by_model[model] = _summary_row(book, model, "ALL")
        summaries.append(by_model[model])
        for side in SIDES:
            summaries.append(_summary_row([row for row in book if row["side"] == side], model, side))
    return {
        "summary": {
            "first_common_date": days[0], "last_common_date": days[-1],
            "common_date_count": len(days), "archive_end": ARCHIVE_END,
            "archive_order_keys_after_common_end": outside,
            "market_execution_status": "UNKNOWN", "order_book_status": "UNKNOWN",
            "overall": overall, "by_model": by_model,
        },
        "rows": {"versions.csv": rows, "version_summary.csv": summaries},
    }
