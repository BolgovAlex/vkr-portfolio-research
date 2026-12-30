"""Проверка денежного модуля на открытых дневных проекциях."""

from collections import Counter, defaultdict
import csv

from api import MODELS, YEARS, account, exact, indexed


H_STARTS = (("2019", "H", "2019-01-02"), ("2021", "H", "2021-01-04"))


def key(row):
    return row["year"], row["model"], row["date"]


def group_by_book(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["year"], row["model"]].append(row)
    return groups


def read(shared, name):
    with (shared / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def fixture_values(shared):
    with (shared / "controls.csv").open(encoding="utf-8", newline="") as stream:
        return [dict(year=row["year"], model=row["model"], date=row["date"],
                     stocks=exact(row["marked_positions_usd"], "controls.marked_positions_usd"))
                for row in csv.DictReader(stream)]


def nav_controls(results, controls):
    stored = indexed(controls, ("year", "model", "date"), "controls")
    calculated = indexed(results, ("year", "model", "date"), "account result")
    if set(stored) != set(calculated):
        raise ValueError("controls: даты не совпали с календарем расчета")
    rows = []
    for identity, state in sorted(calculated.items()):
        expected = exact(stored[identity]["nav_usd"], "controls.nav_usd")
        nav = state["nav"]
        if expected is None:
            status = "REFERENCE_UNKNOWN"
        elif nav is None:
            status = "ACCOUNT_UNKNOWN"
        else:
            status = "MATCH" if nav == expected else "MISMATCH"
        rows.append(dict(year=state["year"], model=state["model"], date=state["date"], nav=nav,
                         reported_nav=expected, difference=nav - expected if nav is not None and expected is not None else None,
                         stocks_fixture=state["stocks"], status=status))
    return rows


def monetary_transitions(results):
    rows = []
    for row in results:
        changed = any(row[name] is not None and row[name] != 0 for name in ("delta_cash", "delta_pending", "delta_rights"))
        if row["sale_count"]:
            transition = "WITH_SALE"
        elif not row["fill_count"] and changed:
            transition = "WITHOUT_FILL"
        else:
            continue
        rows.append(dict(row, transition=transition))
    return rows


def select_largest(entries, field):
    candidates = [row for row in entries if row[field] is not None]
    return max(candidates, key=lambda row: abs(row[field])) if candidates else None


def focused_examples(results):
    groups = group_by_book(results)
    lookup = {key(row): row for row in results}
    selected = [dict(lookup[k], example="H_FIRST_PACKAGE") for k in H_STARTS]
    for year in YEARS:
        largest = select_largest((row for row in results if row["year"] == year), "cash_overstatement")
        if largest is not None:
            selected.append(dict(largest, example="YEAR_CASH_OVERSTATEMENT"))
    for book in sorted(groups):
        largest = select_largest(groups[book], "other")
        if largest is not None:
            selected.append(dict(largest, example="BOOK_LARGEST_OTHER"))
    b_sale = lookup.get(("2020", "B", "2020-12-01"))
    if b_sale is not None:
        selected.append(dict(b_sale, example="SALE_WITH_PENDING"))
    b_release = lookup.get(("2020", "B", "2020-12-04"))
    if b_release is not None:
        selected.append(dict(b_release, example="PENDING_DECLINE_WITHOUT_FILL"))
    return selected


def slice_book(tapes, book, through):
    return tuple([row for row in table.get(book, []) if row["date"] <= through] for table in tapes)


def prefix_checks(tapes, books):
    checkpoints = ("2018-12-31", "2019-12-31", "2020-12-31")
    sample = [(y, "H", d) for y, d in zip(YEARS, checkpoints)]
    sample.extend((y, "H", d) for y, d in (("2019", "2019-09-06"), ("2020", "2020-10-06"), ("2021", "2021-08-05")))
    rows = []
    for year, model, through in sample:
        book = year, model
        calendar, money, fills, valuation = slice_book(tapes, book, through)
        actual = account(calendar, money, fills, valuation)
        expected = [row for row in books[book] if row["date"] <= through]
        rows.append(dict(year=year, model=model, through=through, dates=len(actual),
                         fills=len(fills), last_fill=max((row["date"] for row in fills), default=""),
                         withheld_fills=sum(row["date"] > through for row in tapes[2][book]),
                         status="MATCH" if actual == expected else "MISMATCH"))
    return rows


def valuation_gap(tapes, books):
    year, model = "2019", "H"
    missing_on, next_close = "2019-01-02", "2019-01-03"
    book = year, model
    calendar, money, fills, valuation = slice_book(tapes, book, next_close)
    missing_issue = next(row["issue"] for row in fills if row["date"] == missing_on and int(row["qty"]) > 0)
    masked = [dict(row, stocks=None, values={missing_issue: None}) if row["date"] == missing_on else row
              for row in valuation]
    result = account(calendar, money, fills, masked)
    original = {row["date"]: row for row in books[book]}
    return [dict(year=year, model=model, date=row["date"], masked_issue=missing_issue if row["date"] == missing_on else "",
                 cash=row["cash"], pending=row["pending"], rights=row["rights"], trade_net=row["trade_net"],
                 other=row["other"], stocks=row["stocks"], nav=row["nav"],
                 reference_stocks=original[row["date"]]["stocks"], reference_nav=original[row["date"]]["nav"],
                 nav_status=row["nav_status"], scenario="ARTIFICIAL_VALUATION_GAP")
            for row in result]


def calculate(shared):
    calendar, money, fills = (read(shared, name) for name in ("calendar", "accounts", "fills"))
    valuation = fixture_values(shared)
    tapes = tuple(group_by_book(table) for table in (calendar, money, fills, valuation))
    books = {}
    for year in YEARS:
        for model in MODELS:
            book = year, model
            books[book] = account(*(table[book] for table in tapes))
    states = [dict(row, stocks_source="R70_CONTROL_FIXTURE") if row["stocks_source"] == "VALUATIONS" else row
              for book in books.values() for row in book]

    # До этой точки из контроля прочитана только тестовая стоимость акций
    checks = nav_controls(states, read(shared, "controls"))
    transitions = monetary_transitions(states)
    examples = focused_examples(states)
    gaps = valuation_gap(tapes, books)
    prefixes = prefix_checks(tapes, books)

    status = Counter(row["status"] for row in checks)
    summary = dict(
        dates=len(states), fills=len(fills), nav_control=dict(status),
        bridge_check=dict(Counter("UNKNOWN" if row["bridge_error"] is None else
                                 "MATCH" if row["bridge_error"] == 0 else "MISMATCH" for row in states)),
        transitions=dict(Counter(row["transition"] for row in transitions)),
        nonzero_other=sum(row["other"] not in (0, None) for row in states),
        largest_other_all=select_largest(states, "other"),
        largest_other_h=select_largest((row for row in states if row["model"] == "H"), "other"),
        examples=examples, valuation_gap=gaps, prefix=dict(Counter(row["status"] for row in prefixes)),
        close_by_book=[dict(year=y, model=m, date=series[-1]["date"], cash=series[-1]["cash"],
                            pending=series[-1]["pending"], rights=series[-1]["rights"], nav=series[-1]["nav"],
                            cumulative_trade_net=series[-1]["cumulative_trade_net"],
                            cumulative_other=series[-1]["cumulative_other"])
                       for (y, m), series in books.items()],
        restrictions=dict(individual_basis_of_other="UNKNOWN", actual_broker_cash="UNKNOWN",
                          strict_R70_daily_holdings="UNKNOWN", terminal_wide_market="UNKNOWN", new_trading="STOP",
                          study_stocks="R70_CONTROL_FIXTURE", integrated_stocks="VALUE"),
    )
    return dict(daily=states, nav_checks=checks, transitions=transitions, examples=examples,
                valuation_gap=gaps, prefix_checks=prefixes), summary
