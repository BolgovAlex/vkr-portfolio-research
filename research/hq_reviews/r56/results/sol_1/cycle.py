"""Разложение полного цикла по закрытым и удержанным акциям"""

from dataclasses import dataclass
from fractions import Fraction

from .inputs import CENT, EXECUTIONS, MODELS, Trade, check


@dataclass(frozen=True)
class Cycle:
    sid: str
    symbol: str | None
    terminal_cents: int | None
    entry: Trade | None
    second: Trade | None
    remaining: int

    @property
    def entry_shares(self):
        return self.entry.shares if self.entry else 0

    @property
    def added(self):
        return max(self.second.shares, 0) if self.second else 0

    @property
    def closed(self):
        return max(-self.second.shares, 0) if self.second else 0

    @property
    def closure(self):
        if self.closed == 0:
            return "NONE"
        return "PARTIAL" if self.remaining else "FULL"


def build_cycles(trades, terminal, marks):
    results = {}
    for model in MODELS:
        entry, second = (trades[model, date] for date in EXECUTIONS)
        final = terminal[model]
        cycles = []
        for sid in sorted(entry.keys() | second.keys() | final.keys()):
            symbol, price = marks.get(sid, (None, None))
            cycle = Cycle(sid, symbol, price, entry.get(sid), second.get(sid),
                          final[sid].shares if sid in final else 0)
            check(cycle.entry_shares + cycle.added == cycle.closed + cycle.remaining,
                  f"не сходится полный цикл по количеству {model} {sid}")
            check(price is not None or not cycle.remaining, f"отсутствует конечная отметка {model} {sid}")
            cycles.append(cycle)
        results[model] = cycles
    return results


def decompose(cycle, before_first, before_second, nav_mark):
    initial_price = CENT * cycle.entry.cents if cycle.entry else 0
    second_price = CENT * cycle.second.cents if cycle.second else 0
    entry = initial_price * cycle.entry_shares
    added = second_price * cycle.added
    sold = second_price * cycle.closed
    marked = CENT * cycle.terminal_cents if cycle.terminal_cents is not None else None
    exit_value = cycle.remaining * marked if marked is not None else 0
    retained_twice = 2 * exit_value
    closed_at_mark = 2 * cycle.closed * marked if marked is not None else 0
    no_mark_buy = entry + added if marked is None else 0
    no_mark_sell = sold if marked is None else 0
    reprice_buys = entry + added - (cycle.entry_shares + cycle.added) * marked if marked is not None else None
    reprice_sales = sold - cycle.closed * marked if marked is not None else None
    total = entry + added + sold + exit_value
    check(total == retained_twice + closed_at_mark + no_mark_buy + no_mark_sell + (reprice_buys or 0) + (reprice_sales or 0),
          f"не сходится разложение полного номинала {cycle.sid}")

    closed_entry = cycle.closed * initial_price
    retained_turn = (Fraction(entry - closed_entry, before_first) + Fraction(added, before_second)
                     + Fraction(exit_value, nav_mark))
    closed_turn = Fraction(closed_entry, before_first) + Fraction(sold, before_second)
    return dict(
        security_id=cycle.sid, symbol=cycle.symbol, closure=cycle.closure, terminal_cents=cycle.terminal_cents,
        entry_shares=cycle.entry_shares, added_shares=cycle.added, closed_shares=cycle.closed,
        remaining_shares=cycle.remaining, total_bought_shares=cycle.entry_shares + cycle.added,
        total_sold_in_cycle_shares=cycle.closed + cycle.remaining,
        entry_micro=entry, added_micro=added, previous_sales_micro=sold, exit_micro=exit_value, cycle_micro=total,
        retained_twice_micro=retained_twice, closed_at_mark_micro=closed_at_mark,
        closed_without_mark_buy_micro=no_mark_buy, closed_without_mark_sell_micro=no_mark_sell,
        reprice_buys_micro=reprice_buys, reprice_sales_micro=reprice_sales,
        retained_turnover=retained_turn, already_closed_turnover=closed_turn,
    )


def summarize(detailed, complete_turnover):
    total = sum(row["cycle_micro"] for row in detailed)
    retained = sum(row["retained_twice_micro"] for row in detailed)
    full = [row for row in detailed if row["closure"] == "FULL"]
    partial = [row for row in detailed if row["closure"] == "PARTIAL"]
    full_mark = sum(row["closed_at_mark_micro"] for row in full)
    partial_mark = sum(row["closed_at_mark_micro"] for row in partial)
    unmarked_buy = sum(row["closed_without_mark_buy_micro"] for row in full)
    unmarked_sell = sum(row["closed_without_mark_sell_micro"] for row in full)
    repricing = sum((row["reprice_buys_micro"] or 0) + (row["reprice_sales_micro"] or 0) for row in detailed)
    retained_turnover = sum(row["retained_turnover"] for row in detailed)
    full_turnover = sum(row["already_closed_turnover"] for row in full)
    partial_turnover = sum(row["already_closed_turnover"] for row in partial)
    check(total == retained + full_mark + partial_mark + unmarked_buy + unmarked_sell + repricing
          and complete_turnover == retained_turnover + full_turnover + partial_turnover,
          "не сходятся группы полного оборота")
    return dict(
        cycle_micro=total, retained_twice_micro=retained, full_sales_at_mark_micro=full_mark,
        partial_sales_at_mark_micro=partial_mark, unmarked_closed_buy_micro=unmarked_buy,
        unmarked_closed_sell_micro=unmarked_sell, reprice_past_trades_micro=repricing,
        retained_share_of_nominal=Fraction(retained, total),
        retained_turnover=retained_turnover, full_sales_turnover=full_turnover, partial_sales_turnover=partial_turnover,
        retained_share_of_turnover=Fraction(retained_turnover, complete_turnover),
        full_closures=len(full), partial_closures=len(partial),
    )
