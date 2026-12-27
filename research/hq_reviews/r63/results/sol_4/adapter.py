"""Условная стоимость исполнений на подтвержденном общем участке США"""

from collections import defaultdict
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
R62_ADAPTER = "research/hq_reviews/r62/results/sol_4/adapter.py"


def local_module(name, path):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(str(path))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


panel = local_module("r63_fixed_panel_r62", REPO / R62_ADAPTER)
slippage = local_module("r63_sol4_slippage", HERE / "slippage.py")

MODELS = panel.MODELS
POSITION_FIELDS = {"model", "date", "security_id", "shares", "cents"}
EVENT_FIELDS = {"model", "date", "security_id", "origin", "action", "amount_micro"}
FILES = (
    ("daily", panel.DAILY_FIELDS), ("orders", panel.ORDER_FIELDS),
    ("positions", POSITION_FIELDS), ("events", EVENT_FIELDS),
)
NAV_FIELDS = ("cash", "rights", "pending", "equity", "nav", "price", "earned", "fee")


def orders_at_close(daily, orders, day, previous):
    rows = []
    for model, signal, session, issue, side, size, close, limit, filled, fee in panel.checked_day(daily, orders, day, previous):
        direction = 1 if side == "buy" else -1
        row = {"model": model, "signal": signal, "date": session, "security_id": issue,
               "order": direction * size, "limit_cents": limit, "close_cents": close, "fill": direction * filled,
               "fee_micro": fee}
        panel.require(filled or slippage.limit_margin(row) < 0, f"orders/{day}/{model}/{issue}",
                      "ZERO_FILL_CAUSE_UNKNOWN", "UNKNOWN")
        rows.append(row)
    return rows


def holdings_at_close(rows, day):
    indexed = panel.unique_rows(rows, ("model", "security_id"), "positions", day)
    books = defaultdict(dict)
    for (model, security), row in indexed.items():
        key = f"positions/{day}/{model}/{security}"
        shares = panel.integer(row, "shares", key)
        cents = panel.integer(row, "cents", key)
        panel.require(shares > 0 and cents > 0, key, "NONPOSITIVE_POSITION_OR_PRICE")
        books[model][security] = (shares, cents)
    return books


def reconcile_stock(day, model, prior, marked, trades):
    equity = price = 0
    for security in sorted(prior.keys() | marked.keys() | trades.keys()):
        key = f"positions/{day}/{model}/{security}"
        old_shares, old_mark = prior.get(security, (0, 0))
        new_shares, new_mark = marked.get(security, (0, 0))
        order = trades.get(security)
        fill = order["fill"] if order else 0
        expected = old_shares + fill
        panel.require(expected <= 0 or new_shares > 0, key, "MISSING_HELD_POSITION", "UNKNOWN")
        panel.require(new_shares == expected, key, "POSITION_CHANGE_MISMATCH")
        closing = new_mark
        if fill and order is not None:
            closing = order["close_cents"]
            panel.require(not new_shares or new_mark == closing, key, "FILL_AND_MARK_PRICE_CONFLICT")
        price += old_shares * (closing - old_mark) * 10_000
        equity += new_shares * new_mark * 10_000
    return equity, price


def reconcile_rights(day, model, prior_stock, previous, events):
    active = previous.copy()
    earned = unknown_without_holding = 0
    for row in sorted(events, key=lambda row: row["action"]):
        security, origin, action = (row[field] for field in ("security_id", "origin", "action"))
        key = f"events/{day}/{model}/{security}/{origin}/{action}"
        origin = panel.date_text(origin, key)
        right = security, origin
        panel.require(origin <= day, key, "EVENT_ORIGIN_AFTER_RECORD")
        if action == "NO_HOLDING_UNKNOWN_TERMS":
            panel.require(origin == day and row["amount_micro"] == "UNKNOWN", key, "INVALID_UNKNOWN_TERMS_ROW")
            panel.require(security not in prior_stock, key, "UNKNOWN_TERMS_WITH_HOLDING", "UNKNOWN")
            unknown_without_holding += 1
        elif action == "EARN":
            amount = panel.integer(row, "amount_micro", key)
            panel.require(origin == day and amount >= 0 and right not in active, key, "INVALID_OR_DUPLICATE_RIGHT")
            panel.require(amount == 0 or security in prior_stock, key, "POSITIVE_RIGHT_WITHOUT_HOLDING")
            active[right] = amount
            earned += amount
        elif action == "PAY_AFTER_TRADE":
            panel.require(right in active, key, "MISSING_EARN_FOR_PAYMENT", "UNKNOWN")
            panel.require(panel.integer(row, "amount_micro", key) == active.pop(right), key, "PAYMENT_AMOUNT_CONFLICT")
        else:
            raise panel.PanelIssue("STOP", key, "UNKNOWN_EVENT_ACTION")
    return active, earned, unknown_without_holding


def confirm_close(day, previous, inputs, prior_stock, prior_rights, prior_nav):
    orders = orders_at_close(inputs["daily"], inputs["orders"], day, previous)
    marked = holdings_at_close(inputs["positions"], day)
    indexed_events = panel.unique_rows(inputs["events"], ("model", "security_id", "origin", "action"), "events", day)
    events = defaultdict(list)
    for (model, _, _, _), row in indexed_events.items():
        events[model].append(row)
    by_model = defaultdict(dict)
    for order in orders:
        by_model[order["model"]][order["security_id"]] = order
    accounts = {row["model"]: row for row in inputs["daily"]}
    rights, nav = {}, {}
    irrelevant_unknown = 0
    for model in MODELS:
        key = f"daily/{day}/{model}"
        cash, claim, pending, equity, value, price, earned, fee = (
            panel.integer(accounts[model], field, key) for field in NAV_FIELDS
        )
        equity_check, price_check = reconcile_stock(day, model, prior_stock.get(model, {}), marked[model], by_model[model])
        rights[model], earned_check, unknown = reconcile_rights(
            day, model, prior_stock.get(model, {}), prior_rights.get(model, {}), events[model],
        )
        irrelevant_unknown += unknown
        panel.require(equity == equity_check, f"{key}/equity", "EQUITY_VALUE_MISMATCH")
        panel.require(price == price_check, f"{key}/price", "POSITION_PRICE_PNL_MISMATCH")
        panel.require(earned == earned_check, f"{key}/earned", "EVENT_INCOME_MISMATCH")
        panel.require(claim == sum(rights[model].values()), f"{key}/rights", "OPEN_RIGHTS_MISMATCH")
        panel.require(value > 0 and value == cash + claim + pending + equity, f"{key}/nav", "NAV_COMPONENT_MISMATCH")
        if previous is not None:
            panel.require(value - prior_nav[model] == price + earned - fee, f"{key}/nav", "DAILY_NAV_CHANGE_MISMATCH")
        nav[model] = value
    return orders, marked, rights, nav, irrelevant_unknown


def fixed_prefix(folder, end):
    last, nav = None, {}
    stock, rights = {}, {}
    accepted = []
    status, issues = "OK", []
    counts = {name: 0 for name, _ in FILES}
    unknown_without_holding = 0
    try:
        end = panel.date_text(end, "end")
        sessions = panel.calendar_dates()
        panel.require(end in sessions, f"calendar/{end}", "END_NOT_TRADING_DATE")
        expected = {day for day in sessions if day <= end}
        grouped = {name: panel.dated_rows(Path(folder), f"{name}.csv", fields, end) for name, fields in FILES}
        provided = set().union(*(rows.keys() for rows in grouped.values()))
        for day in sorted(expected | provided):
            if day not in expected:
                source = next(name for name, rows in grouped.items() if day in rows)
                raise panel.PanelIssue("STOP", f"{source}/{day}", "NON_SESSION_DATE")
            slices = {name: rows[day] for name, rows in grouped.items()}
            orders, stock, rights, nav, unknown = confirm_close(day, last, slices, stock, rights, nav)
            last = day
            accepted.extend(orders)
            unknown_without_holding += unknown
            for name in counts:
                counts[name] += len(slices[name])
    except panel.PanelIssue as error:
        status = error.status
        issues.append({"key": error.key, "reason": error.reason})
    return status, last, issues, accepted, nav, counts, unknown_without_holding


def analyze(folder, end):
    """Проверяет четыре входа и оценивает только последние общие подтвержденные состояния"""
    status, last, issues, orders, nav, counts, unknown = fixed_prefix(folder, end)
    summary = {
        "scope": "FIXED_ORDERS_CONDITIONAL", "requested_end": end if isinstance(end, str) else None,
        "common_dates": counts["daily"] // len(MODELS), "input_rows_confirmed": counts, "nav_micro": nav,
        "decision_dates": sorted({row["signal"] for row in orders}),
        "recorded_filled_orders": sum(row["fill"] != 0 for row in orders),
        "recorded_refusals": sum(row["fill"] == 0 for row in orders),
        "unknown_terms_without_holding": unknown, "observed_order_book": "UNKNOWN",
    }
    rows = {}
    if last is not None:
        stress = local_module("r63_sol4_pair_stress", HERE / "pair_stress.py").pair_stress(orders, nav, last)
        depth = local_module("r63_sol4_depth", HERE / "depth.py").depth_analysis(orders)
        summary.update({"pair_stress": stress["summary"], "depth": depth["summary"]})
        rows = {**slippage.slippage_bounds(orders), **stress["rows"], **depth["rows"]}
        if status == "OK" and depth["status"] in ("UNKNOWN", "STOP"):
            status = depth["status"]
            issues.extend(depth["issues"])
    return {"status": status, "end": last, "issues": issues, "summary": summary, "rows": rows}
