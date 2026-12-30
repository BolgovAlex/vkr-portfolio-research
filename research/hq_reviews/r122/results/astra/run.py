"""Изолированное применение на опубликованной проекции R122"""

import csv
import hashlib
import importlib.util
import json
import sys
from collections import defaultdict
from collections.abc import Iterator
from decimal import Decimal
from fractions import Fraction as F
from pathlib import Path


def local(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    if not spec or not spec.loader:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = local("api")
total = api.total
delta = api.difference
ZERO = F(0)
BASE = "452dc2f89e6f83aee1b94ae9b983a656895ef1be"
FOLDER = "research/hq_reviews/r122"
MANIFEST = "6bddcff4906f06797f1ae5aaa74b3f46a7ef1ff17db691148a051b09d083b09d"
COMPONENTS = ("buys", "sales", "turnover", "repricing", "costs", "other", "residual", "gain")
MODELS = "BHM"


def inputs(root):
    manifest = (root / FOLDER / "astra.sha256").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST:
        raise ValueError("astra.sha256")
    hashes = {path: h for h, path in (line.split() for line in manifest.decode().splitlines())}
    tables = {}
    for name in ("calendar", "accounts", "controls", "fills", "fixture", "marks"):
        path = f"{FOLDER}/shared/{name}.csv"
        data = (root / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != hashes[path]:
            raise ValueError(path)
        tables[name] = list(csv.DictReader(data.decode().splitlines()))
    return tables


def index(rows, name, *fields):
    result = {}
    for row in rows:
        key = tuple(row[f] for f in fields)
        if key in result:
            raise ValueError(f"{name}: duplicate {key}")
        result[key] = row
    return result


def amount(text):
    return None if text in ("", "UNKNOWN") else F(text)


def groups(tables):
    marks = index(tables["marks"], "marks", "date", "issue")
    books = defaultdict(lambda: defaultdict(list))
    for name, rows in tables.items():
        if name != "marks":
            for row in rows:
                books[row["year"], row["model"]][name].append(row)
    for book, data in books.items():
        dates = {row["date"] for row in data["calendar"]}
        for name in ("accounts", "controls"):
            if dates != {r["date"] for r in data[name]}:
                raise ValueError(name)
        if any(r["date"] not in dates for r in data["fixture"]):
            raise ValueError("fixture")
        yield book, data, marks


def prepare(data, marks):
    """Только для изолированного примера по CONTRACT, без смены единицы"""
    calendar = data["calendar"]
    accounts = index(data["accounts"], "accounts", "date")
    controls = index(data["controls"], "controls", "date")
    holdings = index(data["fixture"], "fixture", "date", "issue")
    executions = index(data["fills"], "fills", "date", "issue")
    positions = defaultdict(dict)
    for (day, issue), row in holdings.items():
        qty = int(row["closing"])
        if qty:
            price = amount(marks.get((day, issue), {}).get("main", "UNKNOWN"))
            positions[day][issue] = None if price is None else qty * price
    flows = defaultdict(list)
    for (day, _), row in executions.items():
        price = amount(row["price"])
        fee = amount(row["fee"])
        flows[day].append(None if price is None or fee is None
                          else -int(row["qty"]) * price - fee)

    valuations, states = [], []
    previous_money = ZERO
    for key in calendar:
        day = key["date"]
        cash, pending, rights = (amount(accounts[day,][name]) for name in (
            "settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd"))
        money = total((cash, pending, rights))
        trade_net = total(flows[day])
        other = delta(delta(money, previous_money), trade_net) if states else ZERO
        nav = amount(controls[day,]["nav_usd"])
        values = positions[day]
        stocks = total(values.values())
        valuations.append(dict(key, values=values, stocks=stocks))
        states.append(dict(key, cash=cash, pending=pending, rights=rights,
                           stocks=stocks, nav=nav, trade_net=trade_net, other=other))
        previous_money = money
    return valuations, states, holdings, executions


def position_rows(key, previous, current, report, holdings, executions, prior_day, marks) -> Iterator[dict]:
    day = key["date"]
    for issue, contribution in report["repricing"].items():
        row = holdings[day, issue]
        trade = executions.get((day, issue))
        qty = int(trade["qty"]) if trade else 0
        price = amount(trade["price"]) if trade else ZERO
        fee = amount(trade["fee"]) if trade else ZERO
        nominal = None if price is None else qty * price
        start = previous.get(issue, ZERO)
        end = current.get(issue, ZERO)
        before = int(row["prior"])
        closing = int(row["closing"])
        yield dict(key, issue=issue, prior_qty=before, closing_qty=closing,
                   prior_mark=amount(marks.get((prior_day, issue), {}).get("main", "UNKNOWN")) if before else "",
                   mark=amount(marks.get((day, issue), {}).get("main", "UNKNOWN")) if closing else "",
                   prior_value=start, value=end, qty=qty, price=price if trade else "",
                   signed_nominal=nominal, costs=fee, repricing=contribution,
                   after_costs=delta(contribution, fee), weight=report["weights"].get(issue, ""))


def balance_status(*checks):
    if any(v is not None and v != ZERO for v in checks):
        return "MISMATCH"
    return "UNKNOWN" if None in checks else "MATCH"


def book_rows(data, marks):
    valuations, states, holdings, executions = prepare(data, marks)
    calendar = data["calendar"]
    reports = api.explain(calendar, valuations, states, data["fills"])
    prior = {}
    prior_day = ""
    previous = states[0]
    cumulative = dict.fromkeys(COMPONENTS, ZERO)
    for key, marked, state, report in zip(calendar, valuations, states, reports, strict=True):
        current = marked["values"]
        parts = list(position_rows(key, prior, current, report, holdings, executions, prior_day, marks))
        buys = total(r["signed_nominal"] for r in parts if r["qty"] > 0)
        sales = delta(ZERO, total(r["signed_nominal"] for r in parts if r["qty"] < 0))
        money = total(state[f] for f in ("cash", "pending", "rights"))
        money_before = total(previous[f] for f in ("cash", "pending", "rights"))
        nav_gap = delta(state["nav"], total((money, marked["stocks"])))
        daily = dict(state, previous=prior_day, stocks_change=delta(marked["stocks"], previous["stocks"]),
                     money_change=delta(money, money_before), buys=buys, sales=sales,
                     turnover=total((buys, sales)), signed_nominal=delta(buys, sales),
                     repricing=total(report["repricing"].values()), costs=report["costs"],
                     residual=report["residual"], gain=report["gain"], nav_gap=nav_gap,
                     status=balance_status(nav_gap, report["residual"]))
        for field in COMPONENTS:
            cumulative[field] = total((cumulative[field], daily[field]))
            daily["cum_" + field] = cumulative[field]
        daily["from_start"] = delta(state["nav"], states[0]["nav"])
        yield daily, parts
        previous, prior, prior_day = state, current, key["date"]


def number(value):
    """Для сумм из таблиц десятичная запись точна, для долей нужна дробь"""
    if value is None:
        return "UNKNOWN"
    if not isinstance(value, F):
        return value
    decimal = Decimal(value.numerator) / Decimal(value.denominator)
    return format(decimal, "f") if F(decimal) == value else str(value)


def table(out, name, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: str(v) if k == "weight" and isinstance(v, F) else number(v)
                             for k, v in row.items()})


def comparisons(daily, positions):
    """Три парные разности на каждой сессии, кроме общего нулевого старта"""
    dates = defaultdict(dict)
    for row in daily:
        if row["previous"]:
            dates[row["year"], row["date"]][row["model"]] = row
    pairs, candidates = [], defaultdict(list)
    for (year, day), models in sorted(dates.items()):
        if models.keys() != set(MODELS) or len({r["previous"] for r in models.values()}) != 1:
            raise ValueError(f"unpaired sessions: {year} {day}")
        for left, right in ("BH", "MH", "BM"):
            a, b = models[left], models[right]
            spread = dict(year=year, date=day, previous=a["previous"], pair=left + "-" + right)
            for name in (*COMPONENTS, "money_change", "stocks_change", "from_start"):
                spread[name] = delta(a[name], b[name])
            pairs.append(spread)
            if spread["pair"] == "B-H":
                candidates[year].append(spread)

    peaks = []
    for group in candidates.values():
        if all(r["gain"] is not None for r in group):
            size = max(abs(r["gain"]) for r in group)
            peaks.extend(r for r in group if abs(r["gain"]) == size)
    detail = {(r["year"], r["date"]): defaultdict(dict) for r in peaks}
    for row in positions:
        key = row["year"], row["date"]
        if key in detail:
            detail[key][row["issue"]][row["model"]] = row

    issues = []
    for (year, day), data in detail.items():
        parts = []
        for issue, models in data.items():
            part = dict(year=year, date=day, issue=issue)
            for model in MODELS:
                entry = models.get(model, {})
                part["shares_" + model] = entry.get("closing_qty", 0)
                for field in ("repricing", "costs"):
                    part[field + "_" + model] = entry.get(field, ZERO)
            for left, right in ("BH", "MH", "BM"):
                part[left + "_" + right] = delta(part["repricing_" + left], part["repricing_" + right])
            parts.append(part)
        issues.extend(sorted(parts, key=lambda x: (x["B_H"] is None, -abs(x["B_H"] or 0), x["issue"])))
    return pairs, peaks, issues


def calculate(tables):
    daily, positions, books = [], [], []
    for _, data, marks in groups(tables):
        rows = list(book_rows(data, marks))
        for day, parts in rows:
            daily.append(day)
            positions.extend(parts)
        first, last = rows[0][0], rows[-1][0]
        books.append(dict(year=last["year"], model=last["model"], start=first["date"],
                          end=last["date"], transitions=len(rows) - 1, start_nav=first["nav"],
                          end_nav=last["nav"], **{n: last["cum_" + n] for n in COMPONENTS},
                          first_mismatch=next((x["date"] for x, _ in rows if x["status"] == "MISMATCH"), ""),
                          first_unknown=next((x["date"] for x, _ in rows if x["status"] == "UNKNOWN"), "")))
    pairs, peaks, issues = comparisons(daily, positions)
    return dict(daily=daily, positions=positions, books=books, spreads=pairs, peak_issues=issues), peaks


def summary(data, peaks, sources):
    daily = data["daily"]
    counts = {s: sum(r["status"] == s for r in daily) for s in ("MATCH", "UNKNOWN", "MISMATCH")}
    return dict(base=BASE, manifest_sha256=MANIFEST, role="astra", version="R70_US",
                scope="ISOLATED_FIXTURE", currency="USD", inputs={k: len(v) for k, v in sources.items()},
                tables={k: len(v) for k, v in data.items()}, balance=counts,
                transitions=sum(b["transitions"] for b in data["books"]),
                largest_daily_B_minus_H=peaks,
                peak_unknown_years=sorted({b["year"] for b in data["books"]} - {r["year"] for r in peaks}),
                matching_assumption="R70 и R116 в одной единице, fixture без изменения количества от событий",
                status="MISMATCH" if counts["MISMATCH"] else "UNKNOWN" if counts["UNKNOWN"] else "CONDITIONAL",
                independent_inventory="UNKNOWN", broker_execution_and_cash="UNKNOWN",
                trading_and_new_decisions="STOP")


def main(root, out):
    sources = inputs(root)
    data, peaks = calculate(sources)
    report = summary(data, peaks, sources)
    section = local("chapter").render(data, peaks, number)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in data.items():
        table(out, name, rows)
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                default=number) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
