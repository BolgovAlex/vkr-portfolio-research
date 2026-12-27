"""Сравнение фиксированных заявок на общем искусственном стакане"""

from collections import defaultdict
import csv
from datetime import date
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


spec = spec_from_file_location("r62_sol4_ladder", Path(__file__).with_name("ladder.py"))
if spec is None or spec.loader is None:
    raise ImportError("Путь к ladder.py недоступен")
ladder = module_from_spec(spec)
spec.loader.exec_module(ladder)

MODELS = ("B", "H", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
DEPTHS = (5, 25, 100)
START = "2019-12-31"
MAX_END = "2020-12-30"
CALENDAR = "research/hq_reviews/r25/inputs/sessions.csv"
CALENDAR_SHA256 = "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b"
DAILY_FIELDS = {"model", "date", "cash", "rights", "pending", "equity", "nav", "price", "earned", "fee", "buy", "sell"}
ORDER_FIELDS = {"model", "signal", "date", "security_id", "order", "limit_cents", "close_cents", "fill", "fee_micro"}
TOTAL_FIELDS = (
    "submitted_shares", "recorded_fill_shares", "filled", "unfilled",
    "close_limit_unfilled", "first_level_limit_unfilled", "deeper_limit_unfilled", "depth_unfilled",
    "first_level_filled", "deeper_filled", "notional_cents", "close_loss_cents", "best_loss_cents",
    "first_level_cents", "fee_micro", "recorded_fee_micro", "close_fee_on_filled_micro",
    "all_in_cost_micro", "incremental_cost_same_fill_micro",
)
PAIR_FIELDS = ("submitted_shares", "filled", "unfilled", "close_loss_cents", "best_loss_cents",
               "fee_micro", "all_in_cost_micro", "incremental_cost_same_fill_micro")


class PanelIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}: {reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise PanelIssue(status, key, reason)


def date_text(value, key):
    require(value not in (None, "", "UNKNOWN"), key, "MISSING_DATE", "UNKNOWN")
    try:
        normalized = date.fromisoformat(value).isoformat()
    except (TypeError, ValueError) as error:
        raise PanelIssue("STOP", key, "INVALID_DATE") from error
    require(value == normalized, key, "INVALID_DATE")
    return normalized


def integer(row, name, key):
    raw = row.get(name)
    if raw in (None, "", "UNKNOWN"):
        raise PanelIssue("UNKNOWN", f"{key}/{name}", "MISSING_VALUE")
    try:
        return int(raw)
    except ValueError as error:
        raise PanelIssue("STOP", f"{key}/{name}", "EXPECTED_INTEGER") from error


def calendar_dates():
    root = Path(__file__).resolve().parents[5]
    try:
        payload = (root / CALENDAR).read_bytes()
    except FileNotFoundError as error:
        raise PanelIssue("UNKNOWN", CALENDAR, "MISSING_FILE") from error
    except OSError as error:
        raise PanelIssue("STOP", CALENDAR, "UNREADABLE_CSV") from error
    require(sha256(payload).hexdigest() == CALENDAR_SHA256, CALENDAR, "PINNED_HASH_MISMATCH")
    sessions = csv.DictReader(payload.decode("utf-8").splitlines())
    return (START, *(row["date"] for row in sessions))


def dated_rows(folder, filename, fields, end):
    grouped = defaultdict(list)
    try:
        with (folder / filename).open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            headings = reader.fieldnames or []
            require(len(set(headings)) == len(headings), filename, "DUPLICATE_COLUMN")
            require(fields.issubset(headings), filename, "MISSING_COLUMNS", "UNKNOWN")
            for row in reader:
                day = date_text(row["date"], f"{filename}/{reader.line_num}/date")
                if day <= end:
                    grouped[day].append(row)
    except FileNotFoundError as error:
        raise PanelIssue("UNKNOWN", filename, "MISSING_FILE") from error
    except (OSError, UnicodeError, csv.Error) as error:
        raise PanelIssue("STOP", filename, "UNREADABLE_CSV") from error
    return grouped


def unique_rows(rows, fields, table, day):
    indexed = {}
    for row in rows:
        key = tuple(row[name] or "" for name in fields)
        label = f"{table}/{day}/{'/'.join(key)}"
        require(None not in row, label, "EXTRA_FIELDS")
        require(all(key), label, "MISSING_KEY", "UNKNOWN")
        require(key[0] in MODELS, label, "UNKNOWN_MODEL")
        require(key not in indexed, label, "DUPLICATE_KEY")
        indexed[key] = row
    return indexed


def checked_day(daily, orders, day, previous):
    accounts = unique_rows(daily, ("model",), "daily", day)
    missing = [model for model in MODELS if (model,) not in accounts]
    require(not missing, f"daily/{day}/{','.join(missing)}", "MISSING_COMMON_ACCOUNT", "UNKNOWN")
    indexed = unique_rows(orders, ("model", "security_id"), "orders", day)
    totals = {model: {"buy": 0, "sell": 0, "fee": 0} for model in MODELS}
    marks = {}
    submissions = []
    for (model, security), row in sorted(indexed.items()):
        key = f"orders/{day}/{model}/{security}"
        signal = date_text(row["signal"], f"{key}/signal")
        require(signal == previous, key, "ORDER_NOT_ON_SESSION_AFTER_SIGNAL")
        signed = integer(row, "order", key)
        fill = integer(row, "fill", key)
        limit = integer(row, "limit_cents", key)
        close = integer(row, "close_cents", key)
        fee = integer(row, "fee_micro", key)
        require(signed != 0 and close > 0 and limit > 0, key, "NONPOSITIVE_SIZE_OR_PRICE")
        direction = 1 if signed > 0 else -1
        side = "buy" if signed > 0 else "sell"
        size, recorded_fill = abs(signed), abs(fill)
        require(0 <= direction * fill <= size, key, "INVALID_RECORDED_FILL")
        require(not fill or direction * (close - limit) <= 0, key, "RECORDED_FILL_OUTSIDE_LIMIT")
        require(fee == recorded_fill * close * 3, key, "RECORDED_FEE_MISMATCH")
        require(marks.setdefault(security, close) == close, key, "CLOSE_NOT_COMMON_ACROSS_BOOKS")
        totals[model][side] += recorded_fill * close * 10_000
        totals[model]["fee"] += fee
        submissions.append((model, signal, day, security, side, size, close, limit, recorded_fill, fee))
    for model in MODELS:
        for field, amount in totals[model].items():
            key = f"daily/{day}/{model}"
            require(integer(accounts[model,], field, key) == amount, f"{key}/{field}", "ORDER_TOTAL_MISMATCH")
    return submissions


def exact(value):
    """JSON хранит дробный показатель в виде числителя и знаменателя"""
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    return value


def conditional_orders(submissions):
    rows, levels = [], []
    for model, signal, day, security, side, size, close, limit, recorded_fill, recorded_fee in submissions:
        for depth in DEPTHS:
            result = ladder.walk(side, size, close, limit, depth)
            inverse = ladder.minimum_first_depth(side, size, close, limit, depth)
            filled = result["filled"]
            remaining = result["unfilled"]
            close_block = size if not result["baseline_within_limit"] else 0
            first_block = size if result["baseline_within_limit"] and not result["eligible_levels"] else 0
            depth_block = max(size - 15 * depth, 0) if result["eligible_levels"] else 0
            deeper_block = remaining - close_block - first_block - depth_block
            first_filled = result["levels"][0]["filled"]
            close_fee = filled * close * 3
            all_in = result["close_loss_cents"] * 10_000 + result["fee_micro"]
            key = {"model": model, "signal": signal, "date": day, "security_id": security, "side": side,
                   "first_level_base_shares": depth}
            rows.append({
                **key, "order_status": result["status"], "reason": result["reason"],
                "submitted_shares": size, "recorded_fill_shares": recorded_fill, "recorded_fee_micro": recorded_fee,
                "close_cents": close, "limit_cents": limit, "best_cents": result["levels"][0]["price_cents"],
                "eligible_capacity": result["eligible_capacity"],
                "filled": filled, "unfilled": remaining, "fill_ratio": exact(Fraction(filled, size)),
                "close_limit_unfilled": close_block, "first_level_limit_unfilled": first_block,
                "deeper_limit_unfilled": deeper_block, "depth_unfilled": depth_block,
                "first_level_filled": first_filled, "deeper_filled": filled - first_filled,
                "vwap_cents": exact(result["vwap_cents"]), "notional_cents": result["notional_cents"],
                "close_loss_cents": result["close_loss_cents"], "best_loss_cents": result["best_loss_cents"],
                "first_level_cents": result["first_level_cents"],
                "fee_micro": result["fee_micro"], "close_fee_on_filled_micro": close_fee,
                "all_in_cost_micro": all_in, "incremental_cost_same_fill_micro": all_in - close_fee,
                "inverse_status": inverse["status"], "inverse_reason": inverse["reason"],
                "minimum_first_level_shares_for_full_le_2c": inverse["first_depth"],
                "minimum_depth_vwap_cents": exact(inverse["vwap_cents"]),
                "minimum_depth_loss_cents_per_share": exact(inverse["loss_cents_per_share"]),
                "one_share_less_filled": inverse["previous_filled"],
                "one_share_less_mean_loss_cents": exact(inverse["previous_loss_cents_per_share"]),
            })
            levels.extend({**key, **level} for level in result["levels"])
    return rows, levels


def book_totals(rows):
    grouped = defaultdict(list)
    for row in rows:
        model, side, depth = (row[field] for field in ("model", "side", "first_level_base_shares"))
        grouped["SESSION", row["date"], model, side, depth].append(row)
        grouped["PERIOD", "", model, side, depth].append(row)
    output = []
    for (scope, day, model, side, depth), group in sorted(grouped.items()):
        sums = {field: sum(row[field] for row in group) for field in TOTAL_FIELDS}
        filled, size = sums["filled"], sums["submitted_shares"]
        output.append({
            "scope": scope, "date": day, "model": model, "side": side,
            "first_level_base_shares": depth, "orders": len(group),
            "full_orders": sum(row["unfilled"] == 0 for row in group),
            "partial_orders": sum(row["filled"] > 0 and row["unfilled"] > 0 for row in group),
            "zero_fill_orders": sum(row["filled"] == 0 for row in group),
            **sums, "fill_ratio": exact(Fraction(filled, size)),
            "mean_close_loss_cents_per_filled_share": exact(Fraction(sums["close_loss_cents"], filled)) if filled else None,
            "mean_best_loss_cents_per_filled_share": exact(Fraction(sums["best_loss_cents"], filled)) if filled else None,
        })
    return output


def pair_tables(rows, totals):
    changed = ("signal", "date", "security_id", "side", "first_level_base_shares")
    by_key = defaultdict(dict)
    for row in rows:
        by_key[tuple(row[field] for field in changed)][row["model"]] = row
    paired = []
    for key, group in sorted(by_key.items()):
        for left, right in PAIRS:
            if left not in group and right not in group:
                continue
            left_row, right_row = group.get(left), group.get(right)
            differences = {
                f"delta_{field}": (left_row[field] if left_row else 0) - (right_row[field] if right_row else 0)
                for field in PAIR_FIELDS
            }
            paired.append({
                **dict(zip(changed, key)), "pair": f"{left}-{right}", "reference_close_cents": next(iter(group.values()))["close_cents"],
                "left_submitted_shares": left_row["submitted_shares"] if left_row else 0,
                "right_submitted_shares": right_row["submitted_shares"] if right_row else 0, **differences,
            })
    total_groups = defaultdict(list)
    group_fields = ("date", "pair", "side", "first_level_base_shares")
    for row in paired:
        key = tuple(row[field] for field in group_fields)
        total_groups[("SESSION", *key)].append(row)
        total_groups[("PERIOD", "", *key[1:])].append(row)
    books = {(row["scope"], row["date"], row["model"], row["side"], row["first_level_base_shares"]): row for row in totals}
    paired_totals = []
    for key, group in sorted(total_groups.items()):
        scope, day, pair, side, depth = key
        left, right = pair.split("-")
        left_book = books.get((scope, day, left, side, depth), {})
        right_book = books.get((scope, day, right, side, depth), {})
        differences = {f"delta_{field}": sum(row[f"delta_{field}"] for row in group) for field in PAIR_FIELDS}
        for field in PAIR_FIELDS:
            require(differences[f"delta_{field}"] == left_book.get(field, 0) - right_book.get(field, 0),
                    f"pairs/{scope}/{day}/{pair}/{side}/{depth}", "PAIR_TOTAL_MISMATCH")
        paired_totals.append({"scope": scope, **dict(zip(group_fields, key[1:])), "keys_with_submission": len(group), **differences})
    return paired, paired_totals


def analyze(folder, end):
    """Проверяет общий непрерывный участок по закрепленному календарю США"""
    return _analyze_panel(folder, end)


def _analyze_panel(folder, end, sessions=None):
    requested = end if isinstance(end, str) else None
    last = None
    status, issues = "OK", []
    submissions = []
    session_count = 0
    try:
        end = date_text(end, "end")
        require(START <= end, "end", "BEFORE_EXPERIMENT_ANCHOR")
        require(end <= MAX_END, "end", "AFTER_EXPERIMENT_HORIZON")
        expected = {day for day in (calendar_dates() if sessions is None else sessions) if day <= end}
        folder = Path(folder)
        daily = dated_rows(folder, "daily.csv", DAILY_FIELDS, end)
        orders = dated_rows(folder, "orders.csv", ORDER_FIELDS, end)
        for day in sorted(expected | daily.keys() | orders.keys()):
            if day not in expected:
                source = "daily" if day in daily else "orders"
                raise PanelIssue("STOP", f"{source}/{day}", "NON_SESSION_DATE")
            submissions.extend(checked_day(daily[day], orders[day], day, last))
            last = day
            session_count += 1
    except PanelIssue as error:
        status = error.status
        issues.append({"key": error.key, "reason": error.reason})

    rows, levels = conditional_orders(submissions)
    totals = book_totals(rows)
    paired, paired_totals = pair_tables(rows, totals)
    return {
        "status": status, "end": last, "issues": issues,
        "summary": {
            "scope": "SYNTHETIC_ONLY", "actual_depth": "UNKNOWN", "real_execution": "UNKNOWN",
            "requested_end": requested, "common_dates": session_count,
            "decision_dates": sorted({submission[1] for submission in submissions}),
            "submitted_orders": len(submissions), "fixed_depths": list(DEPTHS),
            "archived_zero_fill_orders": sum(submission[-2] == 0 for submission in submissions),
        },
        "rows": {"order_book.csv": rows, "order_levels.csv": levels, "book_totals.csv": totals,
                 "pair_by_key.csv": paired, "pair_totals.csv": paired_totals},
    }
