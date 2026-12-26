"""Стоимостной пример с общей ценой на двух условных уровнях."""

from source import (
    CENT_MICRO, DATE, DEPTH_GRID, FEES, MODELS, SCOPE, STEP_GRID, VALUATION, book_nominal,
)


def shares_beyond(book, depth):
    return sum(max(quantity - depth, 0) for quantity in book.values())


def exit_amounts(nominal, beyond, fee, step):
    gross_mark_fee = fee * nominal
    discount = step * beyond
    price_loss = CENT_MICRO * discount
    fee_change = -fee * discount
    extra_loss = price_loss + fee_change
    loss = gross_mark_fee + extra_loss
    return {
        "mark_fee_micro": gross_mark_fee, "price_loss_micro": price_loss,
        "fee_change_micro": fee_change, "extra_loss_micro": extra_loss,
        "loss_micro": loss, "proceeds_micro": CENT_MICRO * nominal - loss,
    }


def depth_tables(books, marks, symbols, states):
    max_depth = max(max(book.values()) for book in books.values())
    depths = sorted({*DEPTH_GRID, max_depth})
    if max(STEP_GRID) > min(marks.values()):
        raise ValueError("Шаг сетки дает отрицательную цену выпуска")

    grid, issue_rows = [], []
    for model in MODELS:
        book = books[model]
        nominal = book_nominal(book, marks)
        for fee in FEES:
            state = states[model, fee]
            for depth in depths:
                beyond = shares_beyond(book, depth)
                for step in STEP_GRID:
                    amounts = exit_amounts(nominal, beyond, fee, step)
                    grid.append({
                        "scope": SCOPE, "model": model, "fee_bp": fee, "date": DATE,
                        "d": depth, "k": step, "beyond": beyond, **amounts,
                        "nav_exit_micro": state["nav_micro"] - amounts["loss_micro"],
                        "status": state["status"], "valuation": VALUATION,
                    })

        state = states[model, 10]
        for step in STEP_GRID:
            group = []
            for issue, qty in book.items():
                amounts = exit_amounts(qty * marks[issue], qty, 10, step)
                group.append({
                    "scope": SCOPE, "model": model, "fee_bp": 10, "date": DATE,
                    "security_id": issue, "symbol": symbols[issue], "shares": qty,
                    "price_cents": marks[issue], "d": 0, "k": step, **amounts,
                    "status": state["status"], "valuation": VALUATION,
                })
            group.sort(key=lambda row: (-row["loss_micro"], row["security_id"]))
            issue_rows.extend({**row, "rank_by_total_loss": rank} for rank, row in enumerate(group, 1))
    return {"depth.csv": grid, "no_first_level_by_issue.csv": issue_rows}


def chart_inputs(books, marks):
    largest = max(max(book.values()) for book in books.values())
    curves, thresholds = {}, {}
    for model in MODELS:
        book = books[model]
        nominal = book_nominal(book, marks)
        excess = []
        for depth in range(largest + 1):
            amounts = exit_amounts(nominal, shares_beyond(book, depth), 10, 50)
            excess.append(amounts["extra_loss_micro"] - amounts["mark_fee_micro"])
        curves[model] = excess
        thresholds[model] = next(depth for depth, delta in enumerate(excess) if delta <= 0)
    return curves, thresholds
