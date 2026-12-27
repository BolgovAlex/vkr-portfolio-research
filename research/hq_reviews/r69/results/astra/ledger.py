"""Статическая сверка уже зафиксированных потоков, без моделирования сделок"""

from collections import defaultdict
from itertools import pairwise

from growth import SOURCES, ZERO, allocate, bp, check_log, factors, total

BOOKS = ("B", "H", "M")
PAIRS = ("B-M", "B-H", "H-M")


def index_flows(lots, dividends, orders):
    """Знак расходов отрицательный, для выплаты повторного дохода нет"""
    cells = defaultdict(lambda: defaultdict(lambda: [0, 0, 0]))
    seen = set()

    def register(row, column, source, amount):
        key = (row["model"], row[column])
        issue = row["security_id"]
        full = (*key, issue, source)
        if full in seen or not issue:
            raise ValueError(f"STOP SOURCE_KEY {full}")
        seen.add(full)
        cells[key][issue][source] = amount

    for r in lots:
        prior = int(r["prior"])
        value = 0
        if prior:
            if not r["prior_cents"] or not r["close_cents"]:
                raise ValueError("STOP MISSING_PRICE " + r["date"] + " " + r["security_id"])
            value = prior * (int(r["close_cents"]) - int(r["prior_cents"])) * 10_000
        register(r, "date", 0, value)
    for r in dividends:
        if r["kind"] == "paid":
            continue
        if r["kind"] != "earned" or r["date"] != r["origin"]:
            raise ValueError("STOP RIGHT_ORIGIN " + r["date"])
        register(r, "date", 1, int(r["amount_micro"]))
    for r in orders:
        register(r, "execution", 2, -int(r["fee_micro"]))
    return cells


def calendars(accounts, batches):
    nav = {m: {} for m in BOOKS}
    for r in accounts:
        book, d = nav[r["model"]], r["date"]
        if d in book or not r["nav_micro"] or int(r["nav_micro"]) <= 0:
            raise ValueError("STOP NAV " + d)
        book[d] = int(r["nav_micro"])
    dates = sorted(nav["B"])
    if (len(dates) != 253 or dates[0] != "2019-12-31" or dates[-1] != "2020-12-30"
            or any(sorted(v) != dates or v[dates[0]] != 10**11 for v in nav.values())):
        raise ValueError("STOP ACCOUNT_GRID")
    month_end = list({d[:7]: d for d in dates}.values())
    executions = [dates[dates.index(d) + 1] for d in month_end[:-1]]
    if len(executions) != 12:
        raise ValueError("STOP MONTH_GRID")
    for m in BOOKS:
        actual = sorted((r["signal"], r["execution"]) for r in batches if r["model"] == m)
        if actual != list(zip(month_end[:-1], executions)):
            raise ValueError("STOP EXECUTION_GRID " + m)
    return nav, dates, executions, month_end


def reconcile(row, before, amounts):
    """По каждому источнику и в сумме сверяем целые деньги до расчета логарифмов"""
    key = row["model"], row["date"]
    after = int(row["nav_micro"])
    expected = (int(row["price_micro"]), int(row["earned_micro"]), -int(row["cost_micro"]))
    actual = tuple(sum(v[j] for v in amounts.values()) for j in range(3))
    if actual != expected or sum(actual) != after - before:
        raise ArithmeticError(f"STOP MONEY {key} {actual} {expected} {after - before}")
    k, simple = factors(before, after)
    result = {issue: tuple(allocate(v, k, simple) for v in amounts[issue])
              for issue in sorted(amounts)}
    all_in = total(x for triple in result.values() for x in triple)
    check_log(all_in, before, after)
    audit = dict(model=key[0], date=key[1], start_micro=before, end_micro=after,
                 change_micro=after - before, price_micro=actual[0], earned_micro=actual[1],
                 fee_micro=actual[2], price_diff_micro=actual[0] - expected[0],
                 earned_diff_micro=actual[1] - expected[1], fee_diff_micro=actual[2] - expected[2],
                 nav_diff_micro=all_in.micro - (after - before),
                 factor_ticks=k, simple_ticks=simple, log_bp=bp(all_in.log),
                 simple_bp=bp(all_in.simple), error_ticks=all_in.error)
    return result, audit


def accounts_by_date(inputs):
    nav, dates, executions, month_end = calendars(inputs["accounts"], inputs["batches"])
    cash = index_flows(inputs["lots"], inputs["dividends"], inputs["orders"])
    rows = {(r["model"], r["date"]): r for r in inputs["accounts"]}
    if cash.keys() != {(m, d) for m in BOOKS for d in dates[1:]}:
        raise ValueError("STOP SOURCE_GRID")
    audit, components, books = [], [], {}
    for model in BOOKS:
        for start, end in pairwise(dates):
            key = model, end
            parts, check = reconcile(rows[key], nav[model][start], cash[key])
            books[key] = parts
            audit.append(dict(previous=start, **check))
            for issue, triple in parts.items():
                components.append(dict(model=model, date=end, security_id=issue,
                                       **{s + "_micro": v.micro for s, v in zip(SOURCES, triple)},
                                       **{s + "_bp": bp(v.log) for s, v in zip(SOURCES, triple)}))
    issues = sorted({r["security_id"] for r in components})
    return books, issues, nav, dates, executions, month_end, audit, components


def paired(books, pair, dates):
    x, y = pair.split("-")
    result = {}
    for d in dates[1:]:
        a, b = books[x, d], books[y, d]
        result[d] = {(issue, source): vx.minus(vy)
                     for issue in sorted(a.keys() | b.keys())
                     for source, vx, vy in zip(SOURCES, a.get(issue, (ZERO,) * 3),
                                               b.get(issue, (ZERO,) * 3))}
    return result


def group(items):
    grouped = defaultdict(list)
    for mapping in items:
        for key, flow in mapping.items():
            grouped[key].append(flow)
    return {key: total(flows) for key, flows in grouped.items()}


def split_sources(mapping) -> dict:
    by_source = {s: total(v for (_, source), v in mapping.items() if s == source)
                 for s in SOURCES}
    fields = total(by_source.values()).fields()
    for s, flow in by_source.items():
        fields[s + "_micro"] = flow.micro
        fields[s + "_bp"] = bp(flow.log)
        fields[s + "_simple_bp"] = bp(flow.simple)
    return fields


def periods(dates, executions, month_end):
    yield "year", 0, dates[0], dates[-1]
    yield "completed_sum", 0, executions[0], executions[-1]
    for i, (start, end) in enumerate(pairwise(month_end), 1):
        yield "month", i, start, end
    for i, (start, end) in enumerate(pairwise(executions), 1):
        yield "completed", i, start, end
    yield "edge", 1, dates[0], executions[0]
    yield "edge", 2, executions[-1], dates[-1]
