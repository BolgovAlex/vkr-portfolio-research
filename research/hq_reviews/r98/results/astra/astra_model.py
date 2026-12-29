"""Ограничения прежних количеств, без движения активов или денег"""

from dataclasses import dataclass
from fractions import Fraction as Q
from math import ceil
from typing import TypedDict

MODELS = ("B", "H", "M")
PAIRS = ("B-M", "B-H", "H-M")
MAX = Q(200)
CHECKS = (0, 1, 10, 25, 50, 100, 150, 200)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def index(rows, *columns):
    result = {tuple(r[k] for k in columns): r for r in rows}
    require(len(rows) == len(result), "Повтор ключа "+",".join(columns))
    return result


@dataclass(frozen=True)
class Fill:
    model: str
    cents: int
    qty: int
    limit: int
    execution: str
    security: str

    @property
    def sign(self):
        return 1 if self.qty > 0 else -1

    @property
    def tick(self):
        return abs(self.qty)*(10_000+3*self.sign)

    @property
    def slope(self):
        return Q(self.cents*self.tick, 10_000)

    @property
    def room(self):
        return self.sign*(self.limit-self.cents)

    def ticks(self, rate):
        return ceil(Q(rate)*self.cents/10_000)


def common_domain(rows):
    if any(r["status"] == "EMPTY" for r in rows):
        return "EMPTY", None
    if any(r["status"] == "UNKNOWN" for r in rows):
        return "UNKNOWN", None
    require(all(r["status"] in ("FULL", "BOUND") for r in rows), "Статус области")
    last = min(Q(r["last_bp"]) for r in rows)
    require(0 <= last <= MAX, "Область вне диапазона")
    return ("BOUND" if last < MAX else "FULL"), last


def packet(p, orders):
    require(len(orders) == int(p["submitted"]), "Число подач")
    fills = []
    reserve = 0
    for o in orders:
        require(all(p[k] == o[k] for k in ("year", "model", "month", "signal", "execution")),
                "Ключ партии")
        submitted, limit = int(o["submitted"]), int(o["limit_cents"])
        require(submitted != 0 and limit > 0, "Количество или лимит")
        reserve += max(0, submitted)*limit*10003
        if o["status"] == "UNKNOWN":
            require(not o["filled"] and not o["price_cents"], "У пропуска есть цена или количество")
            continue
        require(o["status"] == "RECORDED", "Статус исполнения")
        c, q = int(o["price_cents"]), int(o["filled"])
        require(q*submitted > 0 and abs(q) <= abs(submitted) and c > 0, "Запись исполнения")
        fills.append(Fill(o["model"], c, q, limit, o["execution"], o["security_id"]))
    buy = sum(f.cents*f.qty for f in fills if f.qty > 0)
    sell = sum(-f.cents*f.qty for f in fills if f.qty < 0)
    require((len(fills), reserve, buy*10000, sell*10000, 3*(buy+sell)) ==
            tuple(int(p[k]) for k in ("recorded","reserve_micro","buy_micro","sell_micro","fees_micro")),
            "Номинал, резерв или комиссия")
    return fills


def linear_bound(packets):
    """Все верхние ограничения получены на исходных документах одного года и модели"""
    limits, reserves = [], []
    slope = Q(0)
    unknown, empty = False, False
    cleared = True
    for p, fills in packets:
        if p["prior_status"] != "PASS" or not cleared or p["cash_micro"] != p["day_cash_micro"]:
            unknown = True
        else:
            slack = int(p["cash_micro"])-int(p["reserve_micro"])
            if slack < 0:
                empty = True
            if slope:
                reserves.append((Q(slack)/slope, p["signal"], slack, slope))
        for f in fills:
            # При b <= 200 продажа оставляет не менее 98% цены до округления
            limits.append((Q(10_000*f.room, f.cents), f.execution, f.security))
            empty |= f.room < 0
            slope += f.slope
        if int(p["sell_micro"]):
            cleared &= p["sale_status"] == "CLEARED" and p["execution"] < p["first_zero"] <= p["end"]
        else:
            cleared &= p["sale_status"] == "NO_RECORDED_SALE" and not p["first_zero"]
    price, execution, security = min(limits, default=(None, None, None))
    cash, signal, slack, prior = min(reserves, default=(None, None, None, None))
    if unknown:
        cash = signal = slack = prior = None
    if empty or unknown:
        status, last = ("EMPTY" if empty else "UNKNOWN"), None
    else:
        last = min(x for x in (MAX, price, cash) if x is not None)
        status = "FULL" if last == MAX else "BOUND"
    return dict(status=status, last_bp=last, price_bp=price, execution=execution,
                security_id=security, reserve_bp=cash, signal=signal,
                slack_micro=slack, prior_slope_micro_q=prior, slope_micro_q=slope)


def cash_slack(p, prior):
    if p["prior_status"] != "PASS":
        return None
    return int(p["cash_micro"])-int(p["reserve_micro"])-prior


def condition(packets, rate, right=False):
    """Сравнение в точке либо сразу справа от нее, без выбора малого шага"""
    total = 0
    failures = []
    for p, fills in packets:
        slack = cash_slack(p, total)
        if slack is None:
            failures.append((p["signal"], p["model"]+"/UNKNOWN"))
        elif slack < 0:
            failures.append((p["signal"], p["model"]+"/CASH"))
        for f in fills:
            n = int(rate*f.cents//10000)+1 if right else f.ticks(rate)
            if n > f.room or f.cents+f.sign*n <= 0:
                failures.append((f.execution, f.model+"/LIMIT/"+f.security))
            total += n*f.tick
    return total, failures


def controls(packets, refs):
    amounts, issues = {}, {}
    for rate in CHECKS:
        prior = 0
        for p, fills in packets:
            r = refs[p["model"], p["month"], str(rate)]
            buy = sum(f.ticks(rate)*f.tick for f in fills if f.qty > 0)
            sell = sum(f.ticks(rate)*f.tick for f in fills if f.qty < 0)
            conflicts = sum(f.ticks(rate) > f.room for f in fills)
            require((prior, buy, sell, conflicts) == tuple(int(r[k]) for k in
                    ("prior_micro", "buy_extra_micro", "sell_extra_micro", "limit_conflicts")),
                    "Контроль поправок по партии")
            slack = cash_slack(p, prior)
            if slack is None:
                require(r["cash_status"] == "UNKNOWN" and r["slack_micro"] == "",
                        "Ожидается неизвестный остаток")
            else:
                require(r["cash_status"] == ("PASS" if slack >= 0 else "FAIL")
                        and r["slack_micro"] == str(slack), "Контроль остатка по партии")
            prior += buy+sell
        amounts[rate], issues[rate] = condition(packets, Q(rate))
        require(amounts[rate] == prior, "Сумма по контрольной ставке")
    return amounts, issues


class YearData(TypedDict):
    year: str
    books: dict[str, list[tuple[dict, list[Fill]]]]
    nav: dict[str, int]
    lines: list[dict]
    fills: list[Fill]
    costs: dict[str, dict[int, int]]
    issues: dict[str, dict[int, list[tuple[str, str]]]]
    status: str
    last: Q | None
    linear_status: str
    linear_last: Q | None
    slope: dict[str, Q]


def prepare(tables, year) -> YearData:
    years = index(tables["years"], "model")
    domain = index(tables["domain"], "model")
    packets = index(tables["packets"], "model", "month")
    index(tables["orders"], "model", "signal", "security_id")
    refs = index(tables["controls"], "model", "month", "bp")
    require((len(years), len(domain), len(packets), len(refs)) == (3, 3, 36, 288), "Покрытие года")
    orders = {k: [] for k in packets}
    for o in tables["orders"]:
        orders[o["model"], o["month"]].append(o)
    books, nav, lines, costs, issues = {}, {}, [], {}, {}
    for model in MODELS:
        yr = years[model,]
        seq = []
        prev = yr["start"]
        for n in range(1, 13):
            key = model, str(n)
            p = packets[key]
            require(p["signal"] == prev < p["execution"] <= p["end"], "Границы партии")
            seq.append((p, packet(p, orders[key])))
            prev = p["end"]
        require(prev == yr["end"] == year+"-12-31", "Граница года")
        count = sum(len(f) for _, f in seq)
        require(count == int(yr["recorded"]) and
                sum(int(p["submitted"]) for p, _ in seq) == int(yr["submitted"]), "Итоги года")
        nav[model] = int(yr["nav_micro"])
        books[model] = seq
        costs[model], issues[model] = controls(seq, refs)
        lines.append(dict(year=year, model=model, recorded=count, unknown=int(yr["submitted"])-count,
                          **linear_bound(seq)))
    status, last = common_domain(list(domain.values()))
    ls, continuous = common_domain(lines)
    return YearData(year=year, books=books, nav=nav, lines=lines,
                fills=[f for seq in books.values() for _, rows in seq for f in rows],
                costs=costs, issues=issues, status=status, last=last,
                linear_status=ls, linear_last=continuous,
                slope={r["model"]: r["slope_micro_q"] for r in lines})
