"""Последнее закрытие R177 и независимая денежная сверка"""

from itertools import product

from r177 import feed


prev = feed.prev
_SETTLED = ["sale_A", "sale_B", "sale_C", "div_A", "div_I"]
_SALE_LIMIT = 50
_RESULT_FIELDS = {"state", "sold", "repriced", "final"}


def finish(paid):
    """Переоценить полностью рассчитанный счет и подтвердить продажу M"""
    feed.require(
        isinstance(paid, dict) and paid.get("due") == {} and paid.get("paid") == _SETTLED,
        "Платежи перед последней оценкой",
    )
    prices = prev.old.marks(3)
    repriced = prev.limits(paid, prices)
    order = prev.old.order("M", -_SALE_LIMIT, prices["M"])
    size = prev.submit(paid, order)
    fill = prev.execute(order, size, {"price": prices["M"], "size": _SALE_LIMIT})
    state = prev.book(paid, fill)
    final = prev.limits(state, prices)
    feed.require(repriced["nav"] - final["nav"] == fill["fee"], "Баланс последней продажи")
    return dict(state=state, sold=-fill["qty"], repriced=repriced, final=final)


def reconcile(snapshot, bp, filled, result):
    """Сверить проводки и разложить NAV от первого закрытия"""
    feed.encode(snapshot)
    feed.grouped(filled)
    feed.require(type(bp) is int and bp in (0, 100), "Наценка R177")
    feed.require(
        isinstance(result, dict) and result.keys() == _RESULT_FIELDS
        and all(isinstance(result[key], dict) for key in ("repriced", "final")),
        "Результат закрытия",
    )
    first = snapshot["state"]
    marks_first, marks_second, marks_last = snapshot["prices"], prev.old.marks(2), prev.old.marks(3)
    start = prev.nav(first, marks_first)
    m = filled[-1]
    sold = result["sold"]
    feed.require(type(sold) is int and sold == min(_SALE_LIMIT, m), "Количество последней продажи")

    purchased = sum(filled)
    buy_gross = purchased * (feed.MARK + bp * feed.CENT)
    sale_gross = sold * marks_last["M"] * feed.CENT
    buy_fee, sale_fee = buy_gross // 1_000, sale_gross // 1_000
    fees = buy_fee + sale_fee
    markup = purchased * bp * feed.CENT

    k = first["qty"]["I"]
    dividend_i = k * (marks_first["I"] - marks_second["I"]) * feed.CENT
    change_i = k * (marks_last["I"] - marks_second["I"]) * feed.CENT
    change_m = m * (marks_last["M"] - marks_second["M"]) * feed.CENT
    value = start + change_i + change_m - fees - markup

    positions = first["qty"].copy()
    for name, count in zip(feed.NAMES, filled, strict=True):
        positions[name] += count
    positions["M"] -= sold
    final_state = result["state"]
    final_nav = prev.nav(final_state, marks_last)
    feed.require(
        final_state == {
            "cash": first["cash"] + sum(first["due"].values()) + dividend_i - buy_gross - buy_fee,
            "qty": positions,
            "due": {"sale_M": sale_gross - sale_fee} if sold else {},
            "paid": _SETTLED,
            "fees": first["fees"] + fees,
        },
        "Сверка кассы, позиций, требований и комиссии",
    )
    feed.require(
        final_nav == value == result["final"].get("nav")
        and result["repriced"].get("nav") == value + sale_fee,
        "Сверка оценки последнего закрытия",
    )
    return dict(start=start, markup=markup, fees=fees, change_I=change_i, change_M=change_m, nav=value)


def _carry(snapshot, state, prices, bp, early, qty):
    """Провести уже заданный вектор через подтверждения и платежи R176"""
    seen = []
    for order, size in zip(prev.buys(bp), qty, strict=True):
        if size:
            state, seen = feed.confirm(state, order, size, prev.report(order, size), seen)

    before_payments = prev.nav(state, prices)
    second = feed.settle(state, "after", early)
    paid = feed.settle(second, "third", early)
    second_marks = prev.old.marks(2)
    feed.require(
        prev.nav(second, second_marks) == prev.nav(paid, second_marks) == before_payments,
        "Баланс выплат и начисления I",
    )
    result = finish(paid)
    return result["sold"], reconcile(snapshot, bp, qty, result)


def study():
    changed_sales = changed_nav = max_abs_nav_delta = 0
    primary_control = primary_split = None
    for k, early, bp in product((40, 80), (True, False), (0, 100)):
        snapshot = prev.first(k)
        state, prices = feed.opening(snapshot, early)
        ctx = feed.context(state, prices, bp, feed.PRIMARY[3])
        control = feed.control(ctx)
        balanced = feed.split(ctx, feed.grouped(control))
        sold_control, nav_control = _carry(snapshot, state, prices, bp, early, control)
        sold_split, nav_split = _carry(snapshot, state, prices, bp, early, balanced)
        delta = nav_split["nav"] - nav_control["nav"]
        changed_sales += int(sold_control != sold_split)
        changed_nav += int(delta != 0)
        max_abs_nav_delta = max(max_abs_nav_delta, abs(delta))
        if (k, early, bp) == feed.PRIMARY[:3]:
            primary_control, primary_split = nav_control, nav_split

    feed.require(primary_control is not None and primary_split is not None, "Основной пример")
    return dict(
        changed_sales=changed_sales, changed_nav=changed_nav, max_abs_nav_delta=max_abs_nav_delta,
        primary_control=primary_control, primary_split=primary_split,
    )
