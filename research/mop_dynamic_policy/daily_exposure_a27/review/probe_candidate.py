"""Проверки границ и частичной наблюдаемости публичных функций A27."""
from decimal import Decimal as D
from pathlib import Path
from sys import argv, path
from types import SimpleNamespace

path.insert(0, str(Path(argv[1]).resolve(strict=True)))
from audit_a27 import audit_day, flows_for_day, zero_issue
from episodes import EXCESS, OK, UNKNOWN, episodes, sign, union_status
from ledger_a27 import AccountDay, audit_account
from report_a27 import episode_report


def need(condition, description):
    if not condition:
        raise AssertionError(description)
    print(f"PASS {description}")


def points(*amounts):
    return [(None if v is None else D(v), D(100)) for v in amounts]


def state(holdings, cash):
    z = D(0)
    return AccountDay(holdings, frozenset(), D(cash), z, z, 0, z, z, z, z, z, z, {}, ())


def saved(stocks, cash, n, nav=100):
    return {"nav_usd": D(nav), "marked_positions_usd": D(stocks), "settled_cash_usd": D(cash),
            "unsettled_sales_usd": D(0), "dividend_receivables_usd": D(0),
            "position_count": n, "receivable_count": 0}


def quote(price, date):
    return {"price": D(price), "source": "daily_marks", "anchor": date, "reason": ""}


def session(date):
    return {"close_at_utc": date + "T21:00:00+00:00", "daily_bar_available_at_utc": date + "T21:01:00+00:00"}


def main():
    dates = ["2019-12-31", "2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08"]
    equality = episodes(dates[:3], points(1, -1, 0))[0]
    need(sign(D(0)) == OK and equality["recovery_exact"] == dates[2], "равенство входит в допустимую область")
    need(union_status([OK, UNKNOWN]) == UNKNOWN and union_status([EXCESS, UNKNOWN]) == EXCESS,
         "частичное покрытие не затирает установленное превышение")
    unknown = episodes(dates, points(0, -1, None, -2, 0, 0))
    need(len(unknown) == 2 and [x["lower_sessions"] for x in unknown] == [1, 1]
         and [x["upper_sessions_within_window"] for x in unknown] == [3, 3]
         and unknown[0]["recovery_exact"] is None and unknown[0]["earliest_possible_recovery"] == dates[2]
         and unknown[0]["latest_possible_recovery"] == dates[4] and not unknown[1]["start_exact"]
         and unknown[1]["recovery_exact"] == dates[4], "UNKNOWN разрывает наблюдаемый эпизод и расширяет интервал")
    final = episodes(["2019-12-31", "2020-01-02", "2020-12-30", "2020-12-31"], points(-1, -2, 0, -3))
    need(len(final) == 2 and final[0]["left_censored"] and final[0]["lower_sessions"] == 1
         and final[1]["right_censored"] and final[1]["recovery_exact"] is None
         and final[1]["first_observed_ok"] is None and final[1]["upper_sessions_within_window"] == 1,
         "начальный Close вынесен из знаменателя, 31.12 дает правую цензуру")
    nav_denominator = episodes(dates[:4], [(D(0), D(100)), (D(-4), D(200)), (D(-3), D(50)), (D(-5), None)])[0]
    need(nav_denominator["min_slack_usd_date"] == dates[3] and nav_denominator["min_slack_fraction_date"] == dates[2]
         and nav_denominator["fraction_sessions"] == 2 and nav_denominator["min_slack_fraction"] == D("-0.06"),
         "USD и долю NAV минимизируют отдельно, неизвестный знаменатель не равен нулю")

    day, next_day = dates[1:3]
    s = state({"a": D(1), "b": D(1)}, 80)
    book = SimpleNamespace(name="H", daily={day: saved(20, 80, 2)}, fills={})
    dayrow, issues = audit_day(book, day, session(day), s, None, {(day, "a"): quote(9, day)}, False, False)
    need(dayrow["stock_status"] == OK and dayrow["name_status"] == UNKNOWN and dayrow["proof"] == UNKNOWN
         and dayrow["minimum_known_name_slack_usd"] == D(1) and issues["b"]["name_slack_usd"] is None,
         "одна отсутствующая цена сохраняет архивный агрегат и известный выпуск")
    entirely_missing, _ = audit_day(book, day, session(day), s, None, {}, False, False)
    need(entirely_missing["name_status"] == UNKNOWN and not entirely_missing["worst_known_issue"]
         and entirely_missing["minimum_known_name_slack_usd"] is None,
         "без единой подтвержденной цены нет положительного минимума по живым выпускам")
    dayrow, _ = audit_day(book, day, session(day), s, None, {(day, "a"): quote(11, day)}, False, False)
    need(dayrow["stock_status"] == OK and dayrow["name_status"] == EXCESS and dayrow["proof"] == UNKNOWN,
         "доказанный отрицательный выпуск сохраняется при неизвестном втором")

    a, b = [0, -3, -1, 1, 1], [1, 1, -2, -3, 0]
    a_run, = episodes(dates[:5], points(*a))
    b_run, = episodes(dates[:5], points(*b))
    joint, = episodes(dates[:5], points(*map(min, zip(a, b))))
    need(a_run["start"] == dates[1] and a_run["recovery_exact"] == dates[3]
         and b_run["start"] == dates[2] and b_run["recovery_exact"] == dates[4]
         and joint["lower_sessions"] == 3, "смена худшего выпуска не переопределяет идентификаторы эпизодов")

    previous, current = state({"a": D(1)}, 89), state({}, 100)
    sale = SimpleNamespace(sid="a", qty=D(-1), price=D(11), fee=D(0))
    book = SimpleNamespace(name="H", daily={day: saved(11, 89, 1), next_day: saved(0, 100, 0)},
                           fills={next_day: [sale]})
    prior, prior_issues = audit_day(book, day, session(day), previous, None, {(day, "a"): quote(11, day)}, False, False)
    current_row, current_issues = audit_day(book, next_day, session(next_day), current, previous, {}, False, True)
    bridge, issue_flow = flows_for_day(book, prior, current_row, prior_issues, current_issues, current)
    need(current_issues["a"] == zero_issue("H", next_day, "a", D(100))
         and current_issues["a"]["name_slack_usd"] == D(10) and bridge["status"] == "exact"
         and issue_flow["a"]["equity_quantity_effect_usd"] == D(-11),
         "продажа всей позиции дает ноль без подстановки цены и закрывает превышение")

    report_dates = [*dates, "2020-01-09", "2020-01-10", "2020-01-13"]
    executions = {dates[0]: dates[1], report_dates[6]: report_dates[7]}
    target = [0, None, 1, -1, 0, 0, -1, 0, -1]
    snapshots, positions = {}, {}
    for model in ("H", "B", "M"):
        for date, inventory in zip(report_dates, target):
            value = inventory if model == "H" else 0
            gap = None if value is None else D(value)
            status = sign(gap)
            snapshots[model, date] = {"date": date, "stock_status": status, "name_status": OK,
                "either_status": union_status((status, OK)), "archive_nav_usd": D(100), "stock_slack_usd": gap,
                "signal": date in executions, "execution_session": date in executions.values(), "actual_fill_rows": 0}
            positions[model, date] = {}
    _, growth, _, counts = episode_report(report_dates, snapshots, positions, executions)
    stock = {r["date"]: r for r in growth if r["constraint"] == "stocks_80pct"}
    need(stock[dates[3]]["strictly_between_packages"] and stock[dates[3]]["previous_first_close_status"] == UNKNOWN
         and not stock[dates[3]]["between_after_ok_package"] and stock[report_dates[6]]["signal_date"]
         and not stock[report_dates[6]]["between_after_ok_package"] and stock[report_dates[8]]["between_after_ok_package"],
         "межпакетный счетчик различает UNKNOWN Close, дату сигнала и допустимый прошлый пакет")
    tally = {(r["book"], r["constraint"]): r for r in counts}
    need(tally["all_book_sessions", "stocks_80pct"]["sessions"] == 24
         and tally["union_of_dates", "stocks_80pct"]["sessions"] == 8
         and tally["union_of_dates", "stocks_80pct"]["unknown_days"] == 1,
         "дни трех книг и объединение дат делят на разные знаменатели")

    cash_dates = ["2019-12-31", "2020-01-02", "2020-01-03", "2020-12-31"]
    buy = SimpleNamespace(sid="a", qty=D(1), price=D(9), fee=D(0))
    cash_book = SimpleNamespace(name="H", daily={d: {} for d in cash_dates}, fills={cash_dates[1]: [buy]})
    gap_event = {"kind": "UNKNOWN", "ratio": None, "pay": "", "amount": None, "source": "events",
                 "reason": "unconfirmed_cash_terms"}
    gap_accounts, _ = audit_account(cash_book, cash_dates, {}, {(cash_dates[2], "a"): gap_event})
    unresolved = gap_accounts[cash_dates[2]]
    mark_book = SimpleNamespace(name="H", daily={cash_dates[2]: saved(11, 89, 1)}, fills={})
    preserved, proof_by_issue = audit_day(mark_book, cash_dates[2], session(cash_dates[2]), unresolved,
                                         gap_accounts[cash_dates[1]], {(cash_dates[2], "a"): quote(11, cash_dates[2])},
                                         False, False)
    need(unresolved.holdings == {"a": D(1)} and unresolved.rights is None and unresolved.settled is None
         and preserved["proof"] == UNKNOWN and proof_by_issue["a"]["status"] == EXCESS,
         "неизвестные реквизиты доказанного дивиденда сохраняют подтвержденное количество")
    zero = {"kind": "dividends", "ratio": D(1), "pay": "", "amount": D(0), "source": "events", "reason": ""}
    zero_accounts, movements = audit_account(cash_book, cash_dates, {}, {(cash_dates[2], "a"): zero})
    z = zero_accounts[cash_dates[2]]
    need(z.holdings == {"a": D(1)} and z.rights == D(0) and z.accrued == D(0) and z.settled == D(99991)
         and not movements, "подтвержденный нулевой дивиденд сохраняет известную кассу без даты выплаты")
    split = {"kind": "splits", "ratio": D(2), "pay": "", "amount": D(0), "source": "events", "reason": ""}
    split_accounts, actions = audit_account(cash_book, cash_dates, {}, {(cash_dates[2], "a"): split})
    split_book = SimpleNamespace(name="H", daily={d: saved(9, 99991, 1, nav=100000) for d in cash_dates[1:3]}, fills={})
    old_day, new_day = cash_dates[1:3]
    old, old_issue = audit_day(split_book, old_day, session(old_day), split_accounts[old_day], None,
                               {(old_day, "a"): quote(9, old_day)}, False, False)
    new, new_issue = audit_day(split_book, new_day, session(new_day), split_accounts[new_day], split_accounts[old_day],
                               {(new_day, "a"): quote("4.5", new_day)}, False, False)
    split_bridge, split_issue = flows_for_day(split_book, old, new, old_issue, new_issue, split_accounts[new_day])
    need(len(actions) == 1 and actions[0]["type"] == "share_basis" and new_issue["a"]["quantity"] == D(2)
         and split_bridge["status"] == "exact" and split_issue["a"]["retained_price_effect_usd"] == D(0)
         and split_issue["a"]["equity_quantity_effect_usd"] == D(0),
         "смена основы 1 × 9 → 2 × 4.5 сохраняет стоимость без нового денежного потока")


if __name__ == "__main__":
    main()
