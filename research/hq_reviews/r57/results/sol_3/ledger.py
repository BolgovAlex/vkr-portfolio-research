"""Даты возникновения и условной оплаты прав из передачи штаба."""

from collections import defaultdict
from typing import NamedTuple

SCOPE = "PREFIX_R25_R33"
MODELS = ("B", "H", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FEES = (3, 10)
START = "2019-12-31"
JAN_END = "2020-01-31"
END = "2020-02-28"
START_MICRO = 100_000_000_000
PERIODS = (("JAN", START, JAN_END), ("FEB", JAN_END, END), ("FULL", START, END))


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}. Зависимый вывод UNKNOWN")


class Event(NamedTuple):
    key: str
    sid: str
    symbol: str
    ex: str
    pay: str
    grants: dict[str, int]

    def is_open(self, date):
        return self.ex <= date and (not self.pay or date < self.pay)


class Valuation(NamedTuple):
    nav: int
    rights: int

    @property
    def proxy(self):
        return self.nav - self.rights


def load_levels(rows):
    dates = sorted({row["date"] for row in rows})
    require(len(dates) == 41 and dates[0] == START and dates[-1] == END and JAN_END in dates,
            "неполный календарь из 41 закрытия")
    levels = {}
    for row in rows:
        fee, model, date = int(row["fee_bp"]), row["model"], row["date"]
        key = fee, date, model
        require(row["scope"] == SCOPE and model in MODELS and fee in FEES and key not in levels
                and row["status"] == "FIXED", f"область дневной записи {key}")
        nav = int(row["nav_micro"])
        rights = int(row["rights_micro"])
        components = (int(row[k]) for k in ("cash_micro", "pending_micro", "rights_micro", "equity_micro"))
        require(nav > rights >= 0 and sum(components) == nav, f"дневной баланс {key}")
        levels[key] = Valuation(nav, rights)
    require(len(levels) == len(dates) * len(FEES) * len(MODELS), "неполные уровни книг")
    require(all(levels[fee, START, m] == (START_MICRO, 0) for fee in FEES for m in MODELS),
            "исходные счета расходятся")
    return dates, levels


def load_events(rows, positions, dates):
    symbols = {}
    for row in positions:
        sid, symbol = row["security_id"], row["symbol"]
        require(row["scope"] == SCOPE and symbols.setdefault(sid, symbol) == symbol, f"тикер {sid}")
    calendar, grants = {}, defaultdict(dict)
    for row in rows:
        model, key, sid, ex = (row[k] for k in ("model", "event_key", "security_id", "ex"))
        pay = row["paid_conditional_date"]
        qty, rate, grant, paid, end = (int(row[k]) for k in ("quantity_before", "per_share_micro", "grant_micro",
                                                          "paid_by_end_micro", "open_at_end_micro"))
        require(row["scope"] == SCOPE and model in MODELS and model not in grants[key]
                and ex in dates and START < ex <= END and key == f"{ex}/{sid}", f"ключ права {model}/{key}")
        require(qty >= 0 and rate >= 0 and grant == qty * rate, f"начисление {model}/{key}")
        require(not pay or (pay in dates and ex <= pay <= END), f"план платежа за границей {model}/{key}")
        require(paid == (grant if pay else 0) and paid + end == grant
                and row["status_at_end"] == ("PAID_CONDITIONAL" if pay else "OPEN"), f"погашение {model}/{key}")
        require(row["actual_credit"] == row["actual_spendability"] == "UNKNOWN", f"статус брокера {model}/{key}")
        require(calendar.setdefault(key, (sid, ex, pay, rate)) == (sid, ex, pay, rate), f"общий календарь {key}")
        grants[key][model] = grant
    require(len(grants) == 12 and len(rows) == 36 and all(set(values) == set(MODELS) for values in grants.values()),
            "36 строк по 12 общим ключам")
    return [Event(key, sid, symbols.get(sid, ""), ex, pay, grants[key])
            for key, (sid, ex, pay, _) in sorted(calendar.items())]


def open_by_date(events, dates, levels):
    active = {date: [e for e in events if e.is_open(date)] for date in dates}
    for date, available in active.items():
        for model in MODELS:
            total = sum(e.grants[model] for e in available)
            require(all(levels[fee, date, model].rights == total for fee in FEES),
                    f"права не сходятся с дневной оценкой {date}/{model}")
    return active


def period_flows(event, amount, start, end):
    opening = amount if event.is_open(start) else 0
    earned = amount if start < event.ex <= end else 0
    paid = amount if event.pay and start < event.pay <= end else 0
    closing = amount if event.is_open(end) else 0
    require(opening + earned == paid + closing, f"баланс права {event.key} за {start}/{end}")
    opening_paid = paid if event.is_open(start) else 0
    return dict(opening_micro=opening, earned_micro=earned, paid_micro=paid,
                paid_on_opening_micro=opening_paid, paid_on_new_micro=paid - opening_paid, open_micro=closing)


def income_tables(events, levels, active):
    summaries, contributions = [], []
    for period, start, end in PERIODS:
        by_model = {m: [period_flows(e, e.grants[m], start, end) for e in events] for m in MODELS}
        for fee in FEES:
            common = dict(scope=SCOPE, fee_bp=fee, period=period, start=start, end=end, status="FIXED")
            for m in MODELS:
                rows = by_model[m]
                total = {field: sum(row[field] for row in rows) for field in rows[0]}
                require(total["open_micro"] == levels[fee, end, m].rights, f"месячный остаток {m}/{period}")
                summaries.append(dict(**common, model=m, **total, open_count=len(active[end]),
                                      zero_open_count=sum(e.grants[m] == 0 for e in active[end])))
            for left, right in PAIRS:
                for e, a, b in zip(events, by_model[left], by_model[right], strict=True):
                    record = {field: a[field] - b[field] for field in a}
                    contributions.append(dict(
                        **common, pair=f"{left}-{right}", event_key=e.key, security_id=e.sid, symbol=e.symbol,
                        ex=e.ex, paid_conditional_date=e.pay, **record,
                        payment_proxy_effect_micro=record["opening_micro"] - record["open_micro"],
                        actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
                    ))
    return summaries, contributions
