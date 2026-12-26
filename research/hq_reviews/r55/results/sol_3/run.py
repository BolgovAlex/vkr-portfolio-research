"""Доступность денежных поступлений и лимитный резерв на трех срезах R55."""

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import defaultdict
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "67b2c1b47552c8530e46032b867a209c2a574e22"
HERE = Path(__file__).resolve().parent
R55 = "research/hq_reviews/r55/inputs"
SCOPE = "PREFIX_R25_R33"
PREPARATION = "PREPARATION_ONLY"
MODELS = ("B", "H", "M")
START, JAN, END = "2019-12-31", "2020-01-31", "2020-02-28"
SIGNALS = (START, JAN, END)
FEES = (0, 3, 5, 10, 25, 50)
MICRO = 1_000_000
PAR = 10_000


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


def load_tables(root):
    contents = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split()
        path = Path(relative)
        require(path.parent.as_posix() == R55, f"путь вне передачи {relative}")
        try:
            body = (root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"STOP: недоступен вход {relative}") from error
        require(hashlib.sha256(body).hexdigest() == expected, f"хеш входа {relative}")
        contents[path.stem] = body
    return {
        name: list(csv.DictReader(io.StringIO(contents[name].decode("utf-8-sig"), newline="")))
        for name in ("days", "trades", "next_buys")
    }


class Funding(NamedTuple):
    model: str
    signal: str
    starting_cash: int
    buy_units: int
    sell_units: int
    release_units: int
    limit_units: int
    payments: tuple

    @property
    def paid(self):
        return sum(amount for _, amount in self.payments)

    @property
    def locked_units(self):
        return self.buy_units + self.limit_units

    def cash_base(self, fee):
        return self.starting_cash - (PAR + fee) * self.buy_units

    def released(self, fee):
        return (PAR - fee) * self.release_units

    def reserve(self, fee):
        return (PAR + fee) * self.limit_units

    def free(self, fee, payment_share=1, sale_share=1):
        return self.cash_base(fee) - self.reserve(fee) + payment_share * self.paid + sale_share * self.released(fee)

    def max_fee(self, payment_micro, sale_share=1):
        sold = sale_share * self.release_units
        return Fraction(self.starting_cash + payment_micro + PAR*(sold-self.locked_units), self.locked_units+sold)


def funding_inputs(tables):
    days, holdings, orders, releases = {}, defaultdict(list), defaultdict(int), {}
    for row in tables["days"]:
        key = row["model"], row["date"]
        require(key[0] in MODELS and key not in days and START <= key[1] <= END and row["scope"] == SCOPE,
                f"ключ уровня {key}")
        amounts = {f: int(row[f]) for f in ("step", "cash_micro", "pending_micro", "rights_micro",
                   "equity_micro", "nav_micro", "payments_micro", "released_sales_micro")}
        require(amounts["nav_micro"] == sum(amounts[f] for f in ("cash_micro", "pending_micro", "rights_micro", "equity_micro"))
                and amounts["payments_micro"] >= 0 and amounts["released_sales_micro"] >= 0, f"состав уровня {key}")
        days[key] = amounts

    seen = set()
    for row in tables["trades"]:
        model, signal, execution, sid = (row[k] for k in ("model", "signal", "execution", "security_id"))
        signed, price, limit, commission = (int(row[k]) for k in ("signed_qty", "price_cents", "limit_cents", "commission_micro"))
        key = model, signal, sid
        require(
            model in MODELS and row["scope"] == SCOPE and key not in seen and signed != 0 and min(price, limit) > 0
            and (signal, execution) in ((START, "2020-01-02"), (JAN, "2020-02-03"))
            and commission == 3*abs(signed)*price and (price <= limit if signed > 0 else price >= limit),
            f"исполнение {key}",
        )
        seen.add(key)
        holdings[model].append((execution, signed > 0, abs(signed)*price))
        if signed > 0:
            orders[model, signal] += signed*limit
    require(len(seen) == 64, "64 исполнения")

    seen.clear()
    for row in tables["next_buys"]:
        model, sid = row["model"], row["security_id"]
        key = model, sid
        qty, limit = int(row["quantity"]), int(row["limit_cents"])
        require(model in MODELS and row["scope"] == PREPARATION and row["submission"] == "STOP"
                and key not in seen and min(qty, limit) > 0, f"потребность третьего пакета {key}")
        seen.add(key)
        orders[model, END] += qty*limit
    require(len(seen) == 27 and all(orders[m, s] > 0 for m in MODELS for s in SIGNALS), "полные входы резерва")

    dates = sorted(d for m, d in days if m == MODELS[0])
    require(len(dates) == 41 and len(days) == 123 and (dates[0], dates[21], dates[-1]) == SIGNALS,
            "общий календарь")
    snapshots = {}
    for model in MODELS:
        initial = days[model, START]["cash_micro"]
        require(initial == 100_000*MICRO and all(days[model, date]["step"] == step for step, date in enumerate(dates)),
                f"начало и шаги {model}")
        nonzero_sales = [(d, days[model, d]["released_sales_micro"]) for d in dates if days[model, d]["released_sales_micro"]]
        total_sales = sum(u for _, buy, u in holdings[model] if not buy)
        require(len(nonzero_sales) == 1 and nonzero_sales[0][1] == (PAR-3)*total_sales
                and all(d < nonzero_sales[0][0] for d, buy, _ in holdings[model] if not buy),
                f"освобождение чистой выручки {model}")
        releases[model] = nonzero_sales[0][0]
        for signal in SIGNALS:
            bought = sum(u for d, buy, u in holdings[model] if buy and d <= signal)
            sold = sum(u for d, buy, u in holdings[model] if not buy and d <= signal)
            released = total_sales if releases[model] <= signal else 0
            payments = tuple((d, days[model, d]["payments_micro"]) for d in dates
                             if d <= signal and days[model, d]["payments_micro"] > 0)
            case = Funding(model, signal, initial, bought, sold, released, orders[model, signal], payments)
            require(
                case.cash_base(3) + case.paid + case.released(3) == days[model, signal]["cash_micro"]
                and (PAR-3)*(sold-released) == days[model, signal]["pending_micro"],
                f"касса и очередь на срезе {model}/{signal}",
            )
            snapshots[model, signal] = case
    return snapshots, releases


def scope_fields(signal):
    return dict(scope=PREPARATION, submission="STOP", signal=signal) if signal == END else dict(scope=SCOPE, signal=signal)


def prefix_status(snapshots, model, signal, fee):
    past = (s for s in (START, JAN) if s <= signal)
    return "FIXED" if all(snapshots[model, s].free(fee) >= 0 for s in past) else "PRO_FORMA"


def fund_tables(snapshots, releases):
    funds, next_pack, coeffs = [], [], []
    for signal in SIGNALS:
        for model in MODELS:
            case = snapshots[model, signal]
            key = dict(**scope_fields(signal), model=model)
            coeffs.append(dict(
                **key, start_cash_micro=case.starting_cash, buy_units=case.buy_units, sold_units=case.sell_units,
                released_sale_units=case.release_units, limit_units=case.limit_units, locked_units=case.locked_units,
                paid_micro=case.paid, modeled_release_date=releases[model] if case.release_units else None,
                full_access_fee_limit_bp=case.max_fee(case.paid), no_payments_fee_limit_bp=case.max_fee(0),
            ))
            for fee in FEES:
                free = case.free(fee)
                delta_buy = (fee-3)*case.buy_units
                delta_sale = (fee-3)*case.release_units
                delta_reserve = (fee-3)*case.limit_units
                require(free-case.free(3) == -delta_buy-delta_sale-delta_reserve, "сверка моста тарифа")
                row = dict(
                    **key, fee_bp=fee, cash_base_micro=case.cash_base(fee),
                    cash_before_reserve_micro=case.cash_base(fee)+case.paid+case.released(fee),
                    reserve_micro=case.reserve(fee), paid_micro=case.paid, released_micro=case.released(fee),
                    free_micro=free, free_without_payments_micro=case.free(fee, 0, 1),
                    free_without_released_sales_micro=case.free(fee, 1, 0),
                    free_without_either_micro=case.free(fee, 0, 0), purchase_fee_delta_from_3_micro=delta_buy,
                    released_sales_fee_delta_from_3_micro=delta_sale, reserve_fee_delta_from_3_micro=delta_reserve,
                    free_delta_from_3_micro=free-case.free(3), nav_delta_from_3_micro=(3-fee)*(case.buy_units+case.sell_units),
                    reserve_status="FUNDED" if free >= 0 else "SHORT",
                    prefix_status=prefix_status(snapshots, model, signal, fee), actual_spendability="UNKNOWN",
                )
                (next_pack if signal == END else funds).append(row)
    return funds, next_pack, coeffs


def delay_profiles(cases):
    dates = sorted({d for case in cases for d, amount in case.payments if amount > 0})
    records = []
    for size in range(len(dates)+1):
        for chosen in combinations(dates, size):
            withheld = tuple(sum(amount for d, amount in case.payments if d in chosen) for case in cases)
            thresholds = tuple(case.max_fee(case.paid-missed) for case, missed in zip(cases, withheld))
            low = min(thresholds)
            binding = " ".join(case.model for case, limit in zip(cases, thresholds) if limit == low)
            records.append(Delay(chosen, withheld, low, binding))
    return records


class Delay(NamedTuple):
    dates: tuple
    withheld: tuple
    limit: Fraction
    binding: str


def delay_outcome(profiles, fee):
    hits = [item for item in profiles if fee > item.limit]
    if not hits:
        return "IMPOSSIBLE", None, 0, None
    least = min(len(item.dates) for item in hits)
    minimal = [item for item in hits if len(item.dates) == least]
    return "ALREADY_DEFICIT" if least == 0 else "DELAY_CAN_CAUSE_DEFICIT", least, len(minimal), minimal[0]


def delay_details(cases, fee, outcome):
    state, count, number, witness = outcome
    row = dict(status=state, min_delay_days=count, number_minimal_masks=number,
               delayed_dates=(" ".join(witness.dates) or "EMPTY") if witness is not None else None)
    if witness is not None:
        for case, lost in zip(cases, witness.withheld):
            row.update({
                f"{case.model}_withheld_micro": lost, f"{case.model}_free_after_micro": case.free(fee)-lost,
                f"{case.model}_delay_equivalent_fee_bp": Fraction(lost, case.locked_units+case.release_units),
            })
    return row


def delay_tables(snapshots):
    examined, intervals, masks = [], [], []
    for signal in SIGNALS:
        key = dict(**scope_fields(signal), model="JOINT")
        cases = tuple(snapshots[model, signal] for model in MODELS)
        profiles = delay_profiles(cases)
        for profile in profiles:
            masks.append(dict(
                **key, dates=" ".join(profile.dates) or "EMPTY", delay_days=len(profile.dates),
                deficit_above_fee_bp=profile.limit, binding_book=profile.binding,
                **{f"{case.model}_withheld_micro": amount for case, amount in zip(cases, profile.withheld)},
            ))
        for fee in FEES:
            examined.append(dict(
                **key, fee_bp=fee, prefix_status="FIXED" if all(prefix_status(snapshots,m,signal,fee) == "FIXED" for m in MODELS) else "PRO_FORMA",
                **{f"{case.model}_effect_10_vs_3_micro": 7*(case.locked_units+case.release_units) for case in cases},
                **delay_details(cases, fee, delay_outcome(profiles, fee)),
            ))

        cuts = sorted({Fraction(0), Fraction(50), *(p.limit for p in profiles if 0 < p.limit < 50)})
        pieces = [(cuts[0], cuts[0], True, delay_outcome(profiles, cuts[0]))]
        for lo, hi in zip(cuts, cuts[1:]):
            result = delay_outcome(profiles, hi)
            if pieces[-1][3] == result:
                first, _, included, _ = pieces.pop()
                pieces.append((first, hi, included, result))
            else:
                pieces.append((lo, hi, False, result))
        intervals.extend(dict(
            **key, fee_bp_lo=lo, fee_bp_hi=hi, includes_lo=included, includes_hi=True, witness_fee_bp=hi,
            **delay_details(cases, hi, result),
        ) for lo, hi, included, result in pieces)
    return examined, intervals, masks


def write_csv(path, records):
    fields = list(dict.fromkeys(key for row in records for key in row))
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(HERE))
    from frontier import availability_grid, continuous_february, continuous_january, fixed_segments
    from figure import write_figure

    snapshots, releases = funding_inputs(load_tables(args.root))
    funds, next_pack, coeffs = fund_tables(snapshots, releases)
    delays, continuous_delay, profiles = delay_tables(snapshots)
    lookup = {signal: tuple(snapshots[model, signal] for model in MODELS) for signal in (JAN, END)}
    frontier, checkpoints = [], []
    for signal, cases in lookup.items():
        for fee in FEES:
            key = dict(**scope_fields(signal), model="JOINT", fee_bp=fee)
            frontier.extend(dict(**key, **row) for row in fixed_segments(cases, fee))
            checkpoints.extend(dict(**key, **row) for row in availability_grid(cases, fee))

    january = [dict(**scope_fields(JAN), model="JOINT", **row) for row in continuous_january(lookup[JAN])]
    february = [dict(**scope_fields(END), model="JOINT", **row) for row in continuous_february(lookup[END])]
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, rows in (
        ("funds", funds), ("next", next_pack), ("funding_coefficients", coeffs),
        ("frontier", frontier), ("availability", checkpoints), ("frontier_january", january), ("frontier_february", february),
        ("delay", delays), ("delay_intervals", continuous_delay), ("delay_masks", profiles),
    ):
        write_csv(args.output / f"{name}.csv", rows)
    write_figure(args.output / "availability.svg", lookup[JAN], lookup[END])

    status = dict(
        scope=SCOPE, base_sha=BASE_SHA, fees_bp=list(FEES), next_scope=PREPARATION, next_submission="STOP", S09_M2="STOP",
        annual_slots_not_granted=72, actual_execution="UNKNOWN", actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
        comparison="CONDITIONAL_FIXED_TRADES",
    )
    (args.output / "status.json").write_text(json.dumps(status, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
