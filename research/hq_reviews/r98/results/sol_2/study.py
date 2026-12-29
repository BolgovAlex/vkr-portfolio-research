"""Статическая поправка к сохраненным оценкам R98"""

from bisect import bisect_left
from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction


YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
RATES = (0, 1, 10, 25, 50, 100, 150, 200)
MONTHS = tuple(range(1, 13))
START_NAV = 100_000_000_000
STATUS = ("PASS", "FAIL", "UNKNOWN")


@dataclass(frozen=True)
class Archive:
    days: dict
    years: dict
    packets: dict
    controls: dict
    domains: dict


def require(condition, key):
    if not condition:
        raise ValueError(f"{key} - нарушен контракт исходного журнала")


def read_table(path, key):
    result = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            item = key(row)
            require(item not in result, f"{path.name}/{item}")
            result[item] = row
    return result


def read_archive(shared):
    book = lambda row: (row["year"], row["model"])
    packet = lambda row: (*book(row), int(row["month"]))
    data = Archive(
        days=read_table(shared / "days.csv", lambda row: (*book(row), row["date"])),
        years=read_table(shared / "years.csv", book),
        packets=read_table(shared / "packets.csv", packet),
        controls=read_table(shared / "controls.csv", lambda row: (*packet(row), int(row["bp"]))),
        domains=read_table(shared / "domain.csv", book),
    )
    validate(data)
    return data


def money(row, field):
    return int(row[field])


def cash_slack(control):
    value = control["slack_micro"]
    return None if value == "" else int(value)


def tape(data, year, model):
    return sorted(item[-1] for item in data.days if item[:2] == (year, model))


def validate(data):
    books = {(year, model) for year in YEARS for model in MODELS}
    batch_keys = {(*book, month) for book in books for month in MONTHS}
    require(data.years.keys() == data.domains.keys() == books, "years/domain")
    require(data.packets.keys() == batch_keys, "packets")
    require(data.controls.keys() == {(*key, rate) for key in batch_keys for rate in RATES}, "controls")
    require({item[:2] for item in data.days} == books, "days")
    for year in YEARS:
        dates = tape(data, year, MODELS[0])
        require(all(date.fromisoformat(day).isoformat() == day for day in dates), f"{year}/date")
        for model in MODELS:
            key = (year, model)
            total = data.years[key]
            require(tape(data, *key) == dates and dates[0] == total["start"] and dates[-1] == total["end"]
                    and len(dates) == int(total["transitions"]) + 1 and dates[0] == f"{int(year)-1}-12-31"
                    and all(day[:4] == year for day in dates[1:]) and dates[-1] == f"{year}-12-31",
                    f"{key}/calendar")
            require(money(data.days[(*key, dates[0])], "nav_micro") == START_NAV
                    and money(data.days[(*key, dates[-1])], "nav_micro") == money(total, "nav_micro"), f"{key}/ends")
            for day in dates:
                row = data.days[(*key, day)]
                parts = [money(row, name) for name in ("cash_micro", "sales_micro", "rights_micro", "stocks_micro")]
                require(min(parts) >= 0 and money(row, "nav_micro") == sum(parts) > 0, f"{key}/{day}/nav_micro")
            if model != MODELS[0]:
                for month in MONTHS:
                    columns = ("signal", "execution", "end")
                    require(tuple(data.packets[(*key, month)][c] for c in columns)
                            == tuple(data.packets[(year, MODELS[0], month)][c] for c in columns),
                            f"{key}/{month}/packet_calendar")
            validate_packets(data, key, dates)


def validate_packets(data, key, dates):
    index = {day: number for number, day in enumerate(dates)}
    period_start = dates[0]
    submitted = recorded = 0
    prior = dict.fromkeys(RATES, 0)
    for month in MONTHS:
        packet = data.packets[(*key, month)]
        signal, execution, end = (packet[name] for name in ("signal", "execution", "end"))
        require(signal == period_start and execution in index and end in index
                and index[signal] + 1 == index[execution] <= index[end] and execution[5:7] == f"{month:02d}",
                f"{key}/{month}/calendar")
        period_start = end
        submitted_n, recorded_n = int(packet["submitted"]), int(packet["recorded"])
        require(0 <= recorded_n <= submitted_n, f"{key}/{month}/submissions")
        submitted += submitted_n
        recorded += recorded_n
        cash, reserve = money(packet, "cash_micro"), money(packet, "reserve_micro")
        require(min(cash, reserve) >= 0 and money(packet, "day_cash_micro")
                == money(data.days[(*key, signal)], "cash_micro") and packet["prior_status"] in STATUS,
                f"{key}/{month}/packet")
        for bp in RATES:
            control = data.controls[(*key, month, bp)]
            buy, sell = money(control, "buy_extra_micro"), money(control, "sell_extra_micro")
            slack, conflicts = cash_slack(control), int(control["limit_conflicts"])
            issue = f"{key}/{month}/{bp}"
            require(min(buy, sell, conflicts) >= 0 and (bp != 0 or (buy == sell == 0)), f"{issue}/cost")
            require(money(control, "prior_micro") == prior[bp]
                    and (slack is None or slack == cash - reserve - prior[bp]),
                    f"{issue}/cash")
            cash_status, limit_status = control["cash_status"], control["limit_status"]
            require(cash_status in STATUS and limit_status in STATUS, f"{issue}/status")
            if cash_status != "UNKNOWN":
                require(slack is not None and packet["prior_status"] == "PASS"
                        and cash_status == ("FAIL" if slack < 0 else "PASS"),
                        f"{issue}/cash_status")
            if limit_status != "UNKNOWN" or conflicts:
                require(limit_status == ("FAIL" if conflicts else "PASS"), f"{issue}/limit_status")
            prior[bp] += buy + sell
    total = data.years[key]
    require(period_start == dates[-1] and submitted == int(total["submitted"]) and recorded == int(total["recorded"]),
            f"{key}/packet_totals")


def logarithm_bp(start, end):
    with localcontext() as context:
        context.prec = 48
        return format(10_000 * (Decimal(end) / Decimal(start)).ln(), ".12f")


def metrics(dates, nav):
    """Просадка как положительная доля спада относительно максимума"""
    if len(dates) < 2:
        return None
    peak = trough = best_peak = dates[0]
    highest = nav[0]
    worst = Fraction(0)
    for day, value in zip(dates, nav, strict=True):
        if value > highest:
            peak, highest = day, value
        depth = Fraction(highest - value, highest)
        if depth > worst:
            worst, best_peak, trough = depth, peak, day
    return dict(nav_micro=nav[-1], delta_nav_micro=nav[-1] - nav[0],
                peak=best_peak, trough=trough, drawdown=str(worst), log_bp=logarithm_bp(nav[0], nav[-1]))


def leaders(books):
    if any(value is None for value in books.values()):
        return None
    maximum = max(value["nav_micro"] for value in books.values())
    return [model for model, value in books.items() if value["nav_micro"] == maximum]


def restrict(data, year, bp):
    """Препятствия привязаны к собственной дате проверки каждого пакета"""
    costs = {model: {} for model in MODELS}
    first = defaultdict(list)
    incomplete = defaultdict(dict)
    for model in MODELS:
        for month in MONTHS:
            packet = data.packets[(year, model, month)]
            check = data.controls[(year, model, month, bp)]
            execution, signal = packet["execution"], packet["signal"]
            costs[model][execution] = (money(check, "buy_extra_micro"), money(check, "sell_extra_micro"))
            if check["cash_status"] != "PASS":
                reason = dict(model=model, check="CASH", status=check["cash_status"], slack_micro=cash_slack(check))
                if check["cash_status"] == "UNKNOWN":
                    reason["prior_status"] = packet["prior_status"]
                first[signal].append(reason)
            if check["limit_status"] != "PASS":
                first[execution].append(dict(model=model, check="LIMIT", status=check["limit_status"],
                                             limit_conflicts=int(check["limit_conflicts"])))
            missing = int(packet["submitted"]) - int(packet["recorded"])
            if missing:
                incomplete[execution][model] = missing
    return costs, first, incomplete


def analyze(data, year, bp):
    dates = tape(data, year, MODELS[0])
    full_nav = {model: [money(data.days[(year, model, day)], "nav_micro") for day in dates] for model in MODELS}
    expenses, blocks, incomplete = restrict(data, year, bp)
    first = min(blocks, default=None)
    candidate = dates if first is None else dates[:bisect_left(dates, first)]
    included = []
    adjusted = {model: [] for model in MODELS}
    paid = {model: (0, 0) for model in MODELS}
    for index, day in enumerate(candidate):
        accepted = {}
        next_paid = {}
        for model in MODELS:
            debit_buy, debit_sell = expenses[model].get(day, (0, 0))
            old_buy, old_sell = paid[model]
            new_buy, new_sell = old_buy + debit_buy, old_sell + debit_sell
            next_paid[model] = (new_buy, new_sell)
            accepted[model] = full_nav[model][index] - new_buy - new_sell
        nonpositive = [dict(model=model, check="NAV", status="STOP", nav_micro=value)
                       for model, value in accepted.items() if value <= 0]
        if nonpositive:
            first = day
            blocks[day] = nonpositive
            break
        included.append(day)
        paid = next_paid
        for model in MODELS:
            adjusted[model].append(accepted[model])
    length = max(0, len(included) - 1)
    through = included[-1] if included else None
    books = {}
    for model in MODELS:
        before, after = full_nav[model], adjusted[model]
        book = books[model] = dict(full_base=metrics(dates, before),
                                  base=metrics(included, before[:len(included)]), adjusted=metrics(included, after))
        book["buy_extra_micro"], book["sell_extra_micro"] = paid[model] if length else (None, None)
        book["path_nav"] = after if length else []

    # Неполнота подач отдельно от статусов двух проверок на записанных количествах
    missing_date = min(incomplete, default=None)
    complete_dates = included if missing_date is None else [day for day in included if day < missing_date]
    orders = {scope: leaders({model: books[model][scope] for model in MODELS})
              for scope in ("full_base", "base", "adjusted")}
    return dict(
        year=year, bp=bp, status="OK" if length else "UNKNOWN", start=dates[0], through=through,
        transitions=length, total_transitions=len(dates)-1, first_block_date=first,
        reasons=blocks[first] if first is not None else [], books=books, leaders=orders,
        record_coverage=dict(first_missing_date=missing_date, missing_on_first=incomplete.get(missing_date, {}),
                             missing_submissions=sum(sum(by_model.values()) for by_model in incomplete.values()),
                             through=complete_dates[-1] if complete_dates else None,
                             transitions=max(0, len(complete_dates)-1)),
    )


def common_domain(data, year):
    rows = [data.domains[(year, model)] for model in MODELS]
    statuses = {row["status"] for row in rows}
    require(statuses <= {"EMPTY", "UNKNOWN", "BOUND", "FULL"}, f"{year}/domain")
    for status in ("EMPTY", "UNKNOWN"):
        if status in statuses:
            return dict(status=status, last_bp=None)
    bounds = [Fraction(row["last_bp"]) for row in rows]
    require(all(0 <= bound <= RATES[-1] for bound in bounds), f"{year}/domain")
    limit = min(bounds)
    return dict(status="BOUND" if limit < RATES[-1] else "FULL", last_bp=str(limit),
                binding_models=[model for model, bound in zip(MODELS, bounds, strict=True) if bound == limit])
