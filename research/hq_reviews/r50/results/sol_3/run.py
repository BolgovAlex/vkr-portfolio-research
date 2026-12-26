"""Дивидендные права, доступность денег и чувствительность в R50."""

import argparse
import csv
import hashlib
import io
import json
from collections import defaultdict
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "1b3f2083aa4c56c84b97b6c91c85a1b9a24aa9b8"
HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
R50 = f"{HQ}/r50/inputs"
R33_DAILY = f"{HQ}/r33/results/sol_2/output/daily.csv"
R33_RIGHTS = f"{HQ}/r33/results/terra_b/output/rights.csv"
PREFLIGHT = f"{HQ}/r44/inputs/preflight.csv"
MODELS = ("B", "H", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
START, JAN_END, JOIN, END = "2019-12-31", "2020-01-31", "2020-02-03", "2020-02-28"
PERIODS = {"WHOLE": (START, END), "JAN": (START, JAN_END), "FEB": (JAN_END, END)}
SCOPE = "PREFIX_R25_R33"
MICRO = 1_000_000


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


def scaled_integer(value, scale):
    amount = Fraction(value) * scale
    require(amount.denominator == 1, f"точность суммы {value}")
    return amount.numerator


def micro(value):
    return scaled_integer(value, MICRO)


def r25_path(model, table):
    return f"{HQ}/r25/pilot/nominal/{model}/{table}.csv"


class Sources:
    def __init__(self, root):
        self.root = root
        self.hashes = dict(reversed(line.split()) for line in (HERE / "inputs.sha256").read_text().splitlines())
        kit = self.table(f"{R50}/kit.csv")
        version = {row["path"]: row["sha256"] for row in kit}
        require(len(version) == len(kit) == 16 and not (self.hashes.keys() & version.keys()), "опись входов R50")
        self.hashes.update(version)

    def table(self, path):
        require(path in self.hashes, f"вход вне описи {path}")
        try:
            body = (self.root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"STOP: недоступен вход {path}") from error
        require(hashlib.sha256(body).hexdigest() == self.hashes[path], f"хеш входа {path}")
        return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline="")))


class Level(NamedTuple):
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int


class Trade(NamedTuple):
    model: str
    signal: str
    date: str
    sid: str
    held: int
    shares: int
    price_cents: int
    commission: int

    @property
    def gross(self):
        return abs(self.shares) * self.price_cents * 10_000


class Claim(NamedTuple):
    model: str
    sid: str
    ex: str
    quantity: int
    rate: int
    amount: int
    planned: str
    paid: str
    source: str
    linked: bool

    @property
    def event_key(self):
        return f"{self.ex}/{self.sid}"


class Receipt(NamedTuple):
    model: str
    key: str
    channel: str
    date: str
    amount: int
    due: str


def load_levels(sources):
    rows = sources.table(f"{R50}/panel.csv")
    levels = {}
    by_step = {model: {} for model in MODELS}
    for row in rows:
        key = row["model"], row["date"]
        step = int(row["step"])
        require(row["scope"] == SCOPE and key not in levels, f"ключ уровня {key}")
        require(row["source"] == ("R25" if row["date"] <= JOIN else "R33"), f"версия уровня {key}")
        level = Level(*(int(row[f"{f}_micro"]) for f in Level._fields))
        require(level.nav == sum(level[:4]), f"состав NAV {key}")
        levels[key] = level
        steps = by_step[row["model"]]
        require(step not in steps, f"повтор шага {key}")
        steps[step] = row["date"]

    dates = sorted(by_step["H"].values())
    require(len(levels) == 123 and len(dates) == 41 and dates[0] == START
            and dates[21:23] == [JAN_END, JOIN] and dates[-1] == END, "границы общей панели")
    require(all(list(sorted(steps.items())) == list(enumerate(dates)) for steps in by_step.values()), "общие шаги панели")
    for model in MODELS:
        archive = sources.table(r25_path(model, "daily"))
        require(sorted(row["date"] for row in archive) == dates[:23], f"сессии R25 {model}")
        for row in archive:
            saved = Level(*(micro(row[f"archive_{f}_usd"]) for f in ("settled", "unsettled", "rights", "equity", "nav")))
            require(row["book"] == model and saved == levels[model, row["date"]], f"уровень R25 {model} {row['date']}")

    carry = sources.table(R33_DAILY)
    r33 = {(row["model"], row["date"]): row for row in carry}
    require(len(r33) == len(carry) and r33.keys() == {(m, d) for m in MODELS for d in dates[22:]}, "сессии R33")
    for key, row in r33.items():
        fields = ("cash_model_usd", "pending_sales_usd", "open_rights_usd", "equity_usd", "nav_usd")
        saved = Level(*(micro(row[f]) for f in fields))
        require(row["path"] == "nominal" and saved == levels[key], f"перенос R25/R33 {key}")
    return levels, dates, r33


def load_trades(sources):
    prepared = sources.table(f"{R50}/trades.csv")
    trades = []
    for row in prepared:
        trade = Trade(row["model"], row["signal"], row["execution"], row["security_id"],
                      int(row["held"]), int(row["signed_qty"]), int(row["price_cents"]), int(row["commission_micro"]))
        require(
            row["scope"] == SCOPE and trade.model in MODELS and trade.shares != 0 and trade.price_cents > 0
            and trade.commission == abs(trade.shares) * trade.price_cents * 3
            and (trade.signal, trade.date) in ((START, "2020-01-02"), (JAN_END, JOIN)),
            f"исполнение {trade.model} {trade.date} {trade.sid}",
        )
        trades.append(trade)
    observed = {(t.model, t.signal, t.date, t.sid): (t.shares, t.price_cents, t.commission) for t in trades}
    require(len(trades) == len(observed) == 64, "число исполнений R50")
    raw = {}
    count = 0
    for model in MODELS:
        for row in sources.table(r25_path(model, "fills")):
            key = row["model"], row["signal"], row["execution"], row["security_id"]
            require(row["model"] == model and key not in raw, f"ключ исходного исполнения {key}")
            raw[key] = (int(row["archived_fill"]), scaled_integer(row["fill_price_usd"], 100), micro(row["commission_usd"]))
            count += 1
    require(count == 64 and raw == observed, "сверка исполнений R25 nominal")
    return trades


def pretrade_quantities(trades, dates):
    by_day = defaultdict(list)
    for trade in trades:
        by_day[trade.model, trade.date].append(trade)
    quantities = {}
    for model in MODELS:
        held = {}
        for date in dates:
            quantities[model, date] = held.copy()
            for trade in by_day[model, date]:
                require(held.get(trade.sid, 0) == trade.held, f"исходное количество {model} {date} {trade.sid}")
                quantity = trade.held + trade.shares
                require(quantity >= 0, f"отрицательная позиция {model} {date} {trade.sid}")
                held[trade.sid] = quantity
    return quantities


def build_claims(sources, trades, dates):
    holdings = pretrade_quantities(trades, dates)
    claims = {}
    for signal in (START, JAN_END):
        events = sources.table(f"{HQ}/r21/market/{signal}/events.csv")
        for event in events:
            ex, sid, planned = event["date"], event["security_id"], event["scheduled_date"]
            require(ex in dates and START < ex <= JOIN and planned >= ex
                    and (planned > END or planned in dates), f"календарь R21 {ex} {sid}")
            rate = micro(event["per_share_usd"])
            for model in MODELS:
                key = model, sid, ex
                require(key not in claims, f"дубликат права R21 {key}")
                quantity = holdings[model, ex].get(sid, 0)
                claims[key] = Claim(model, sid, ex, quantity, rate, quantity * rate, planned,
                                    planned if planned <= END else "", f"R21/{signal}+R25", False)

    linked_keys = set()
    for row in sources.table(R33_RIGHTS):
        model, sid, ex = row["model"], row["security_id"], row["origin"]
        key = model, sid, ex
        quantity, rate = int(row["quantity_before"]), micro(row["per_share_usd"])
        amount, planned, paid = micro(row["amount_usd"]), row["planned_date"], row["paid_date"]
        require(
            ex in dates and planned >= ex and quantity >= 0 and rate >= 0 and quantity * rate == amount
            and (not paid or (paid == planned and paid in dates))
            and row["status_at_2020_02_28"] == ("PAID_CONDITIONAL" if paid else "OPEN")
            and row["source_admission"] == "SOURCE_CONDITIONAL"
            and row["actual_credit"] == row["cash_available"] == "UNKNOWN"
            and quantity == holdings[model, ex].get(sid, 0),
            f"поля права R33 {key}",
        )
        if row["entry"] == "OPEN_AT_2020_02_03":
            require(key in claims and key not in linked_keys, f"перенос права R33 {key}")
            claim = claims[key]
            require((quantity, rate, amount, planned, paid) ==
                    (claim.quantity, claim.rate, claim.amount, claim.planned, claim.paid)
                    and ex <= JOIN < planned, f"стык права R33 {key}")
            claims[key] = claim._replace(linked=True)
            linked_keys.add(key)
        else:
            require(row["entry"] == "NEW_IN_WINDOW" and key not in claims and JOIN < ex <= END, f"новое право R33 {key}")
            claims[key] = Claim(model, sid, ex, quantity, rate, amount, planned, paid, "R33", False)

    require(linked_keys == {key for key, c in claims.items() if c.ex <= JOIN < c.planned}
            and all(sum(k[0] == model for k in linked_keys) == 2 for model in MODELS)
            and len(claims) == 36, "два входящих права на книгу и 36 уникальных ключей")
    return sorted(claims.values(), key=lambda c: (c.model, c.ex, c.sid))


def reconcile_days(claims, trades, levels, dates, r33):
    new, paid, deals = defaultdict(list), defaultdict(list), defaultdict(list)
    for claim in claims:
        new[claim.model, claim.ex].append(claim)
        if claim.paid:
            paid[claim.model, claim.paid].append(claim)
    for trade in trades:
        deals[trade.model, trade.date].append(trade)
    daily, sales = [], []
    for model in MODELS:
        prior = levels[model, START]
        require(prior == Level(100_000 * MICRO, 0, 0, 0, 100_000 * MICRO), f"начальный счет {model}")
        awaiting = []
        open_claims = {}
        for step, date in enumerate(dates):
            key = model, date
            level = levels[key]
            granted = sum(c.amount for c in new[key])
            payment = sum(c.amount for c in paid[key])
            for claim in new[key]:
                require(claim.event_key not in open_claims, f"повтор начисления {model}/{claim.event_key}")
                open_claims[claim.event_key] = claim
            for claim in paid[key]:
                require(open_claims.pop(claim.event_key, None) == claim, f"платеж без права {model}/{claim.event_key}")
            open_total = sum(c.amount for c in open_claims.values())
            require(open_total == level.rights, f"остаток прав {key}")
            buys = sum(t.gross + t.commission for t in deals[key] if t.shares > 0)
            today_sales = [t for t in deals[key] if t.shares < 0]
            awaiting.extend(today_sales)
            accrued_sales = sum(t.gross - t.commission for t in today_sales)
            released = prior.pending + accrued_sales - level.pending
            require(released >= 0 and prior.cash - buys + payment + released == level.cash, f"касса {key}")
            if date > JOIN:
                raw = r33[key]
                require(
                    (granted, payment, released, len(new[key]), len(paid[key])) ==
                    (micro(raw["new_rights_usd"]), micro(raw["cash_payments_usd"]), micro(raw["released_sales_usd"]),
                     int(raw["new_events"]), int(raw["payment_events"]))
                    and {f"{c.sid}/{c.ex}" for c in paid[key]} == set(filter(None, raw["paid_origins"].split("|"))),
                    f"потоки R33 {key}",
                )
            if released:
                require(date > JOIN, f"неподтвержденный расчет продажи {key}")
                raw = r33[key]
                due = r33[model, JOIN]["sales_due_dates"]
                require(
                    raw["sale_release_dates"] == date and level.pending == 0
                    and (model, due) in r33 and r33[model, due]["sales_due_on_day"] == due < date
                    and len(awaiting) == int(raw["released_sales"])
                    and sum(t.gross - t.commission for t in awaiting) == released,
                    f"сверка одного пакета расчетов продаж {key}",
                )
                sales.extend(Receipt(model, f"{t.date}/{t.sid}", "SALE", date, t.gross - t.commission, due) for t in awaiting)
                awaiting.clear()
            daily.append(dict(
                scope=SCOPE, model=model, date=date, step=step, granted_count=len(new[key]),
                grants_micro=granted, payments_count=len(paid[key]), payments_micro=payment,
                open_rights_count=len(open_claims), open_zero_count=sum(c.amount == 0 for c in open_claims.values()),
                open_rights_micro=open_total, released_sales_micro=released,
            ))
            prior = level
        require(not awaiting, f"незакрытые расчеты продаж {model}")
    return daily, sales


def rights_tables(claims, levels):
    rights = [
        dict(
            scope=SCOPE, model=c.model, security_id=c.sid, ex=c.ex, event_key=c.event_key,
            phase="BEFORE_TRADE", quantity_before=c.quantity, per_share_micro=c.rate,
            grant_micro=c.amount, planned_payment=c.planned, paid_conditional_date=c.paid,
            paid_by_end_micro=c.amount if c.paid else 0, open_at_end_micro=c.amount if not c.paid else 0,
            status_at_end="PAID_CONDITIONAL" if c.paid else "OPEN", origin_source=c.source,
            r33_carry="LINKED_ONCE" if c.linked else "",
            actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
        )
        for c in claims
    ]
    periods = []
    for period, (start, end) in PERIODS.items():
        for model in MODELS:
            first, last = levels[model, start], levels[model, end]
            origins = [c for c in claims if c.model == model and start < c.ex <= end]
            payments = [c for c in claims if c.model == model and start < c.paid <= end]
            accrued = sum(c.amount for c in origins)
            paid = sum(c.amount for c in payments)
            require(first.rights + accrued - paid == last.rights, f"итог прав {period} {model}")
            periods.append(dict(
                scope=SCOPE, period=period, model=model, start=start, end=end,
                open_at_start_micro=first.rights, granted_count=len(origins), grants_micro=accrued,
                paid_count=len(payments), paid_conditional_micro=paid, open_at_end_micro=last.rights,
                nav_gain_micro=last.nav-first.nav, nav_gain_excluding_grants_micro=last.nav-first.nav-accrued,
                grant_fraction_of_start_nav=str(Fraction(accrued, first.nav)),
            ))
    return rights, periods


def load_reserves(sources, levels):
    preflight = sources.table(PREFLIGHT)
    require(len(preflight) == 3 and {row["model"] for row in preflight} == set(MODELS), "пакеты R44")
    reserves = {}
    for row in preflight:
        model = row["model"]
        reserve = micro(row["reserve_usd"])
        require(row["signal"] == END and row["transition"] == row["submission"] == "STOP"
                and int(row["price_reads"]) == 0 and reserve + micro(row["unused_usd"]) == levels[model, END].cash,
                f"потребность R44 {model}")
        reserves[model, END] = (reserve, "R44_PREFLIGHT_STOP")

    for model in MODELS:
        second = [row for row in sources.table(r25_path(model, "submitted")) if row["signal"] == JAN_END]
        require(all(row["model"] == model and row["execution"] == JOIN for row in second), f"ключ заявки R25 {model}")
        buys = {row["security_id"]: (int(row["signed_order"]), scaled_integer(row["order_limit_usd"], 100))
                for row in second if int(row["signed_order"]) > 0}
        require(buys and len(buys) == sum(int(row["signed_order"]) > 0 for row in second)
                and all(cents > 0 for _, cents in buys.values()), f"ценовые лимиты заявок R25 {model}")
        reserves[model, JAN_END] = (sum(q * cents * 10_003 for q, cents in buys.values()), "R25_SUBMITTED")
    return reserves


def subsets(records):
    for size in range(len(records) + 1):
        yield from combinations(records, size)


def keys_text(keys):
    return "|".join(keys) if keys else "EMPTY"


def channel_delay(receipts, free, cutoff, steps):
    positive = tuple(sorted((r for r in receipts if r.amount > 0), key=lambda r: r.key))
    total = sum(r.amount for r in positive)
    breaches = [
        (len(group), lost, tuple(r.key for r in group))
        for group in subsets(positive)
        if (lost := sum(r.amount for r in group)) > free
    ]
    count, loss, keys = min(breaches) if breaches else (None, None, ())
    least_full_loss = min((lost for _, lost, _ in breaches), default=None)
    delays = [(steps[cutoff]-steps[r.date]+1, r.amount) for r in positive]
    first_uniform = next(
        (lag for lag in sorted({lag for lag, _ in delays}) if sum(a for needed, a in delays if needed <= lag) > free),
        None,
    )
    return dict(
        credited_micro=total, positive_receipts=len(positive), free_after_all_delayed_micro=free-total,
        status="POSSIBLE" if breaches else "IMPOSSIBLE_FROM_THIS_CHANNEL",
        first_partial_withheld_micro=free+1 if breaches else None,
        first_full_receipts_withheld_micro=least_full_loss,
        min_delayed_receipts=count, min_count_witness_withheld_micro=loss,
        min_count_witness_keys=keys_text(keys) if breaches else "",
        first_uniform_delay_sessions=first_uniform,
    )


def liquidity_tables(claims, sales, levels, dates, reserves):
    inflows = sales + [Receipt(c.model, c.event_key, "DIVIDEND", c.paid, c.amount, c.planned) for c in claims if c.paid]
    steps = {date: idx for idx, date in enumerate(dates)}
    records, injections = [], []
    for signal in (JAN_END, END):
        for model in MODELS:
            key = dict(scope=SCOPE, model=model, signal=signal)
            level = levels[model, signal]
            reserve, source = reserves[model, signal]
            free = level.cash - reserve
            require(free >= 0, f"исходный дефицит {model} {signal}")
            row = dict(
                **key, modeled_cash_micro=level.cash, limit_buy_reserve_micro=reserve,
                free_micro=free, excluded_pending_sales_micro=level.pending, excluded_open_rights_micro=level.rights,
                reserve_source=source, actual_spendability="UNKNOWN",
            )
            for channel, field in (("DIVIDEND", "dividend"), ("SALE", "sale")):
                candidates = [r for r in inflows if r.model == model and r.channel == channel and r.date <= signal]
                row.update({f"{field}_{name}": val for name, val in channel_delay(candidates, free, signal, steps).items()})
                injections.extend(dict(
                    **key, channel=channel, receipt_key=r.key, modeled_cash_date=r.date, planned_or_settlement_date=r.due,
                    amount_micro=r.amount, delay_sessions_to_miss_signal=steps[signal]-steps[r.date]+1,
                ) for r in sorted(candidates, key=lambda x: (x.date, x.key)))
            records.append(row)
    return records, injections


def sign(value):
    return (value > 0) - (value < 0)


def exclusion_limits(baseline, amounts):
    paths = [
        (baseline - sum(amount for _, amount in group), len(group), tuple(key for key, _ in group))
        for group in subsets(tuple(sorted(amounts.items())))
    ]
    lo = min(paths)
    hi = min(paths, key=lambda row: (-row[0], row[1], row[2]))
    nearest = min(paths, key=lambda row: (abs(row[0]), row[1], row[2]))
    effective = min((row for row in paths if row[0] != baseline),
                    key=lambda row: (abs(row[0]), row[1], row[2]), default=None)
    flips = [row for row in paths if sign(row[0]) * sign(baseline) < 0]
    flip = min(flips, key=lambda row: (row[1], abs(row[0]), row[2]), default=None)
    tie = min((row for row in paths if row[0] == 0), default=None)
    return dict(
        event_keys=len(amounts), subsets=len(paths),
        min_adjusted_gain_gap_micro=lo[0], min_gap_excluded_keys=keys_text(lo[2]),
        max_adjusted_gain_gap_micro=hi[0], max_gap_excluded_keys=keys_text(hi[2]),
        nearest_gain_gap_micro=nearest[0], nearest_excluded_keys=keys_text(nearest[2]),
        nearest_effective_gain_gap_micro=effective[0] if effective else None,
        nearest_effective_excluded_keys=keys_text(effective[2]) if effective else "",
        reversal_status="FOUND" if flip else "IMPOSSIBLE",
        reversal_min_keys=flip[1] if flip else None,
        reversal_gain_gap_micro=flip[0] if flip else None,
        reversal_excluded_keys=keys_text(flip[2]) if flip else "",
        equality_status="FOUND" if tie else "IMPOSSIBLE",
        equality_min_keys=tie[1] if tie else None,
        equality_excluded_keys=keys_text(tie[2]) if tie else "",
    )


def sensitivity_tables(claims, levels):
    source = defaultdict(dict)
    for c in claims:
        source[c.ex, c.event_key][c.model] = c.amount
    require(all(set(amounts) == set(MODELS) for amounts in source.values()), "общие ключи прав")
    results = []
    for period, (start, end) in PERIODS.items():
        for left, right in PAIRS:
            left_gain = levels[left, end].nav - levels[left, start].nav
            right_gain = levels[right, end].nav - levels[right, start].nav
            baseline = left_gain - right_gain
            amounts = {
                key: amounts[left] - amounts[right]
                for (ex, key), amounts in source.items() if start < ex <= end
            }
            results.append(dict(
                scope=SCOPE, period=period, pair=f"{left}-{right}", start=start, end=end,
                base_gain_gap_micro=baseline, period_grant_gap_micro=sum(amounts.values()),
                all_excluded_gain_gap_micro=baseline-sum(amounts.values()),
                delayed_payments_only_gain_gap_micro=baseline,
                **exclusion_limits(baseline, amounts),
            ))
    return results


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = Sources(args.root)
    levels, dates, r33 = load_levels(sources)
    trades = load_trades(sources)
    claims = build_claims(sources, trades, dates)
    daily, sales = reconcile_days(claims, trades, levels, dates, r33)
    rights, periods = rights_tables(claims, levels)
    reserves = load_reserves(sources, levels)
    liquidity, receipts = liquidity_tables(claims, sales, levels, dates, reserves)
    results = {
        "rights": rights, "rights_daily": daily, "period_income": periods,
        "liquidity": liquidity, "liquidity_receipts": receipts, "sensitivity": sensitivity_tables(claims, levels),
    }
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, rows in results.items():
        write_csv(args.output / f"{name}.csv", rows)
    status = {
        "scope": SCOPE, "base_sha": BASE_SHA, "right_records": len(claims), "daily_levels": len(levels),
        "trades": len(trades), "actual_cash_credit": "UNKNOWN", "actual_spendability": "UNKNOWN",
        "real_transition_2020_03_02": "STOP", "submission": "STOP", "S09-M2": "STOP", "annual_slots_not_granted": 72,
    }
    (args.output / "status.json").write_text(json.dumps(status, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
