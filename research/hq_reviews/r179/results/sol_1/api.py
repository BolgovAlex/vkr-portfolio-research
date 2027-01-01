"""Экран зафиксированного решения R67 на отметках сигнала"""

from fractions import Fraction

from r179 import feed


def _reserve(position):
    if position.sent > 0:
        return position.sent * position.limit * (1 + feed.FEE)
    return Fraction(0)


def _removed_buy(position):
    return max(0, position.raw - max(0, position.sent))


def plan(snap):
    feed.require(isinstance(snap, feed.Snapshot), "Нужен снимок сигнала")
    cash, nav = snap.opening.cash, snap.opening.nav
    feed.require(snap.opening.date == snap.signal and nav > 0, "Счет на сигнал")

    rows = []
    target_values = {}
    after_set = set()
    reserve = removed_mark = Fraction(0)
    for position in snap.positions:
        security = position.security
        retained = position.held + min(0, position.sent)
        after_sent = position.held + position.sent
        feed.require(retained >= 0, "Подача сверх позиции")
        if position.target > 0:
            target_values[security] = position.target * position.mark
        if after_sent > 0:
            after_set.add(security)

        row_reserve = _reserve(position)
        removed = _removed_buy(position)
        row_removed_mark = removed * position.mark
        reserve += row_reserve
        removed_mark += row_removed_mark
        rows.append(
            {
                "security": security,
                "rule": position.rule,
                "held": position.held,
                "target": position.target,
                "raw": position.raw,
                "sent": position.sent,
                "retained": retained,
                "after_sent": after_sent,
                "unsent": position.raw - position.sent,
                "removed_buy": removed,
                "mark_usd": feed.fmt(position.mark),
                "limit_usd": feed.fmt(position.limit),
                "reserve_usd": feed.fmt(row_reserve),
                "removed_buy_mark_usd": feed.fmt(row_removed_mark),
            }
        )

    top = min(target_values, key=lambda x: (-target_values[x], x), default=None)
    largest = None
    if top is not None:
        largest = {
            "security": top,
            "weight_bp": feed.fmt(target_values[top] * 10000 / nav, digits=8),
        }
    return {
        "phase": feed.phase(snap.signal),
        "cash_usd": feed.fmt(cash),
        "nav_usd": feed.fmt(nav),
        "reserve_usd": feed.fmt(reserve),
        "slack_usd": feed.fmt(cash - reserve),
        "submitted": sum(row["sent"] != 0 for row in rows),
        "removed_buy_mark_usd": feed.fmt(removed_mark),
        "target_weight_bp": feed.fmt(sum(target_values.values()) * 10000 / nav, digits=8),
        "largest_target": largest,
        "composition_diff": {
            "target_only": sorted(target_values.keys() - after_set),
            "after_sent_only": sorted(after_set - target_values.keys()),
        },
        "rows": rows,
    }


def _annual(path):
    lowest, packet = min(
        path,
        key=lambda item: (
            item[0].opening.cash - sum(_reserve(p) for p in item[0].positions),
            item[0].signal,
        ),
    )
    removed_by_signal = [
        sum(_removed_buy(position) * position.mark for position in snap.positions)
        for snap, _ in path
    ]
    return {
        "signals": len(path),
        "submitted": sum(result["submitted"] for _, result in path),
        "reduced_buy_signals": sum(value > 0 for value in removed_by_signal),
        "removed_buy_mark_usd": feed.fmt(sum(removed_by_signal)),
        "min_slack": {
            "signal": lowest.signal,
            "cash_usd": packet["cash_usd"],
            "reserve_usd": packet["reserve_usd"],
            "slack_usd": packet["slack_usd"],
        },
        "composition_changes": [
            {"signal": snap.signal, **result["composition_diff"]}
            for snap, result in path
            if any(result["composition_diff"].values())
        ],
    }


def study():
    cases = []
    books = {book: [] for book in feed.BOOKS}
    for signal in feed.SIGNALS:
        for book in feed.BOOKS:
            snap = feed.snapshot(book, signal)
            result = plan(snap)
            cases.append({"book": book, "signal": signal, "result": result})
            books[book].append((snap, result))
    return {
        "cases": cases,
        "annual": {book: _annual(path) for book, path in books.items()},
    }
