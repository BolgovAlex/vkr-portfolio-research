"""Целая подача по доступной кассе, долям и переданному риску"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r176 import feed


def plan(state, prices, order, ceiling):
    """Вернуть отдельные потолки покупки и их минимум"""
    try:
        name, requested, limit = (order[key] for key in ("name", "qty", "limit"))
    except (KeyError, TypeError):
        raise ValueError("Неполное намерение") from None
    feed.require(
        type(requested) is int and requested >= 0
        and type(ceiling) is int and 0 <= ceiling <= requested,
        "Количество покупки и переданный потолок",
    )

    cash = feed.submit(state, order)
    capital = feed.nav(state, prices)
    current = prices.get(name)
    feed.require(type(current) is int and current >= 0 and capital > 0, "Отметка и капитал")
    mark = current * feed.CENT
    cost = limit * (feed.CENT + 10)
    nav_loss = cost - mark

    equity = capital - state["cash"] - sum(state["due"].values())
    own = mark * state["qty"][name]
    largest_other = max(
        (prices[code] * feed.CENT * count for code, count in state["qty"].items()
         if code != name and count),
        default=0,
    )
    stock_room = 4 * capital - 5 * equity
    issue_room = capital - 10 * own
    other_room = capital - 10 * largest_other
    feed.require(min(stock_room, issue_room, other_room) >= 0, "Исходное нарушение долей")

    positive_nav = (capital - 1) // nav_loss if nav_loss > 0 else requested
    stock = min(requested, positive_nav, stock_room // (mark + 4 * cost))
    issue = min(requested, positive_nav, issue_room // (9 * mark + cost))
    if nav_loss > 0:
        issue = min(issue, other_room // nav_loss)

    return dict(size=min(cash, stock, issue, ceiling), cash=cash, stock=stock, issue=issue, risk=ceiling)


def _shares_ok_after(state, prices, order, quantity):
    """Сверить границу долей через подтверждение и проводку R175"""
    quote = dict(price=order["limit"], size=quantity)
    after = feed.book(state, feed.execute(order, quantity, quote))
    capital = feed.nav(after, prices)
    equity = [prices[code] * feed.CENT * held for code, held in after["qty"].items() if held]
    return capital > 0 and 5 * sum(equity) <= 4 * capital and 10 * max(equity, default=0) <= capital


def study():
    """Проверить только вклад долей на общей сетке перед покупкой M"""
    sizes = {}
    cuts = dict.fromkeys(feed.BPS, 0)
    largest_cut = 0
    for case in feed.cases():
        _, _, bp = case
        state, prices, order = feed.before_m(*case)
        decision = plan(state, prices, order, order["qty"])
        size = decision["size"]
        sizes[case] = size
        removed = decision["cash"] - size
        if removed:
            cuts[bp] += 1
            largest_cut = max(largest_cut, removed)
            feed.require(
                _shares_ok_after(state, prices, order, size)
                and not _shares_ok_after(state, prices, order, size + 1),
                "Сверка соседних целых количеств",
            )
    return dict(
        primary_size=[sizes[case] for case in feed.PRIMARY],
        cuts_by_bp=[cuts[bp] for bp in feed.BPS],
        max_removed=largest_cut,
        k80_early=[sizes[(80, True, bp)] for bp in feed.BPS],
    )
