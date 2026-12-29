"""Только изолированные примеры на начало операции. В общую цепочку не передаются"""


def isolated_account(model, signal, previous_active, marks_cents):
    """На первом сигнале previous_active пуст, далее только активные коды прежнего сигнала"""
    stock = {sid: 40 + 7 * int(sid[-7:]) for sid in previous_active}
    marks = {sid: marks_cents[sid] for sid in stock}
    nav = 100_000_000_000
    equity = sum(stock[sid] * marks[sid] * 10_000 for sid in stock)
    return dict(
        model=model,
        date=signal,
        stock=stock,
        marks_cents=marks,
        nav_micro=nav,
        cash_micro=nav - equity,
        rights=[],
        unsettled=[],
    )
