"""Сравнение целых целей, подач и исполнений на общем учебном префиксе R97"""

from r97_sol1_evidence import Book, Refusal, header, read_book, require


FIELDS = ("held", "target", "desired", "submitted", "filled", "mark_cents", "nav_micro", "capital", "forced")
QUANTITIES = ("held", "target", "desired", "submitted", "filled")


def event(order: dict | None, field: str) -> int | None:
    if order is None or order[field] == 0:
        return None
    return order[field]


def comparison_row(key: tuple, base: Book, changed: Book) -> dict:
    signal, day, sid = key
    left, right = base.lots.get(key), changed.lots.get(key)
    left_order, right_order = base.orders.get(key), changed.orders.get(key)
    item = f"{signal}/{day}/{sid}"
    if left is not None and right is not None:
        require(left["mark_cents"] == right["mark_cents"], item, "сигнальная отметка различается между режимами")
    if left_order is not None and right_order is not None:
        require(left_order["close_cents"] == right_order["close_cents"], item, "отметка закрытия C различается между режимами")
    state = "COMMON" if left is not None and right is not None else "ADDED_KEY" if left is None else "REMOVED_KEY"
    row = dict(signal=signal, date=day, security_id=sid, key_state=state,
               target_changed=left is None or right is None or left["target"] != right["target"],
               submission_changed=event(left_order, "order_change") != event(right_order, "order_change"),
               fill_changed=event(left_order, "filled") != event(right_order, "filled"))
    for label, src, order in (("base", left, left_order), ("changed", right, right_order)):
        row.update({f"{label}_{name}": src[name] if src is not None else None for name in FIELDS})
        row[f"{label}_cash_cut"] = src["desired"] - src["submitted"] if src is not None else None
        row[f"{label}_unfilled"] = src["submitted"] - src["filled"] if src is not None else None
        for field in ("limit_cents", "close_cents", "price_cents", "fee_micro"):
            row[f"{label}_{field}"] = order[field] if order is not None else None
    if left is not None and right is not None:
        row.update({f"delta_{name}": right[name] - left[name] for name in QUANTITIES})
        row["delta_cash_cut"] = row["changed_cash_cut"] - row["base_cash_cut"]
        row["delta_unfilled"] = row["changed_unfilled"] - row["base_unfilled"]
    else:
        row.update({f"delta_{name}": None for name in (*QUANTITIES, "cash_cut", "unfilled")})
    return row


def minimum_buy_slack(book: Book) -> int | None:
    return min((packet.buy_slack for packet in book.packets.values() if packet.buy_reserve > 0), default=None)


def analyze(base, changed) -> dict:
    """Вернуть разности R97 минус R93 по ключам signal, date, security_id"""
    try:
        left_meta, right_meta = header(base, "base"), header(changed, "changed")
        require(left_meta == right_meta, "prefix", "год, модель или последняя подтвержденная дата различаются")
        left = read_book(base, label="base", changed=False)
        right = read_book(changed, label="changed", changed=True)
        require(tuple(left.days) == tuple(right.days), "prefix/daily", "наборы подтвержденных закрытий различаются")
        require(all(left.days[day]["signal"] == right.days[day]["signal"] for day in left.days),
                "prefix/signals", "календарь решений различается")
        rows = [comparison_row(key, left, right) for key in sorted(left.lots.keys() | right.lots.keys())]
        totals = dict(
            changed_targets=sum(row["target_changed"] for row in rows),
            changed_submissions=sum(row["submission_changed"] for row in rows),
            changed_fills=sum(row["fill_changed"] for row in rows),
            first_target_signal=min((row["signal"] for row in rows if row["target_changed"]), default=None),
            first_submission_signal=min((row["signal"] for row in rows if row["submission_changed"]), default=None),
            first_fill_date=min((row["date"] for row in rows if row["fill_changed"]), default=None),
            min_buy_slack_micro=minimum_buy_slack(right), base_min_buy_slack_micro=minimum_buy_slack(left),
            added_lot_keys=sum(row["key_state"] == "ADDED_KEY" for row in rows),
            removed_lot_keys=sum(row["key_state"] == "REMOVED_KEY" for row in rows),
            changed_numeric_common_targets=sum(row["key_state"] == "COMMON" and row["target_changed"] for row in rows),
            day_count=len(left.days),
        )
        return dict(status="OK", year=left_meta.year, model=left_meta.model, through=left_meta.through, totals=totals, rows=rows)
    except Refusal as error:
        return dict(status=error.status, issues=[error.issue])
