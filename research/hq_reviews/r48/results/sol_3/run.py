"""Чувствительность фиксированных покупок и NAV к модельным выплатам R48."""

import argparse
import csv
import hashlib
import io
import json
import sys
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from regions import affected_regions, allocation_segments

R48 = "research/hq_reviews/r48"
R47 = "research/hq_reviews/r47/results"
EXPECTED = "research/hq_reviews/r21/results/sol_2/output/expected_daily.csv"
START, SIGNAL, CLOSE = "2019-12-31", "2020-01-31", "2020-02-03"
BASE_SHA = "ca5ac0e56a2023ce1b0ca755718ae16f2cc1a8dc"
SCOPE = "FIXED_R21_SIZE"
MODELS = ("H", "B", "M")
RULES = ("FLOOR", "REMAINDER")
PAIRS = (("H", "B"), ("H", "M"), ("B", "M"))
PLAN, DELAY_ALL = "KKKKK", "DDDKK"
START_CASH = 100_000 * 1_000_000
MASK_COUNT = 1 << 14


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


def micro(value):
    scaled = Fraction(value) * 1_000_000
    require(scaled.denominator == 1, f"точность суммы {value}")
    return scaled.numerator


def verified(root, path):
    fingerprints = dict(reversed(line.split()) for line in (HERE / "inputs.sha256").read_text().splitlines())
    try:
        data = (root / path).read_bytes()
    except OSError as error:
        raise ValueError(f"STOP: недоступен вход {path}") from error
    require(hashlib.sha256(data).hexdigest() == fingerprints[path], f"хеш входа {path}")
    return data


def table(root, path):
    return list(csv.DictReader(io.StringIO(verified(root, path).decode("utf-8"), newline="")))


@dataclass(frozen=True)
class Event:
    security: str
    ex: str
    payment: str
    choices: str
    amounts: tuple


@dataclass(frozen=True)
class Balance:
    available: int = 0
    paid: int = 0
    open: int = 0
    omitted: int = 0


@dataclass(frozen=True)
class Sizing:
    events: tuple
    profiles: tuple
    balances: dict
    receipt: int
    orders: dict
    cash: dict
    sizes: dict

    def packet(self, model, rule, mask, profile):
        flag = self.balances[model, profile].available // self.receipt
        return self.sizes[model, rule, flag][mask]


@dataclass(frozen=True)
class Valuation:
    archive: dict
    prices: dict

    def state_at(self, sizing, model, rule, mask, profile):
        balance = sizing.balances[model, profile]
        cash = sizing.cash[model]
        return state(
            model, mask, cash[mask] + balance.available, sizing.packet(model, rule, mask, profile),
            sizing.orders[model], self.prices[model], balance, sizing.balances[model, PLAN],
            self.archive[model], cash[0] - cash[mask],
        )


def load_calendar(root):
    source = table(root, f"{R47}/astra/output/events.csv")
    receipts = table(root, f"{R47}/sol_3/output/receipts.csv")
    archive = {
        (row["model"], row["payout"], row["date"]): row
        for row in receipts
    }
    require(len(archive) == len(receipts), "повтор в receipts")
    require([int(row["position"]) for row in source] == list(range(1, 6)), "порядок прав")
    require([row["ex"] for row in source] == sorted({row["ex"] for row in source}), "даты ex")
    require([row["choices"] for row in source] == ["KDO", "KDO", "KDO", "KO", "KO"], "варианты прав")
    require([row["cash_by_reserve"] for row in source] == ["0", "1", "0", "0", "0"], "доступность выплат")
    events = tuple(
        Event(
            row["security_id"], row["ex"], row["payment_in_window"], row["choices"],
            tuple(micro(archive[(m, "PLAN", row["ex"])]["accrued_usd"]) for m in MODELS),
        )
        for row in source
    )
    for model, index in zip(MODELS, range(len(MODELS))):
        for profile, name in ((PLAN, "PLAN"), (DELAY_ALL, "DELAY_ALL")):
            balance = calendar_balance(events, profile, index)
            closing = archive[(model, name, CLOSE)]
            signal = archive[(model, name, SIGNAL)]
            require(
                (balance.available, balance.open, balance.paid) ==
                (micro(signal["available_next_usd"]), micro(closing["open_usd"]),
                 micro(closing["available_next_usd"])),
                f"сверка календаря {model} {name}",
            )
    return events


def calendar_balance(events, profile, model_index):
    available = paid = open_rights = omitted = 0
    require(len(events) == len(profile), "длина сценария прав")
    for event, code in zip(events, profile):
        require(code in event.choices, f"код {code} для {event.security}")
        amount = event.amounts[model_index]
        if code == "O":
            omitted += amount
        elif code == "K" and event.payment and event.payment <= CLOSE:
            paid += amount
            if event.payment < SIGNAL:
                available += amount
        else:
            open_rights += amount
    return Balance(available, paid, open_rights, omitted)


def load_orders(root):
    entries = table(root, f"{R48}/inputs/buys.csv")
    orders = {
        model: tuple(sorted(
            (row["security_id"], int(row["quantity"]), int(row["limit_cents"]))
            for row in entries if row["model"] == model
        ))
        for model in MODELS
    }
    require(len(entries) == 20 == sum(map(len, orders.values())), "число заявок")
    return orders


def load_cash(root, orders, receipt):
    shocks = table(root, f"{R48}/inputs/shocks.csv")
    headroom = table(root, f"{R48}/inputs/headroom.csv")
    require([int(row["bit"]) for row in shocks] == list(range(14)), "биты цен")
    require([row["security_id"] for row in shocks] == sorted({row["security_id"] for row in shocks}), "порядок цен")
    cash = {}
    for model, book in orders.items():
        plan, delay = (
            next(row for row in headroom if row["model"] == model and row["payout"] == payout)
            for payout in ("PLAN", "DELAY_ALL")
        )
        gaps = [10003 * int(row[f"{model}_qty"]) * (int(row["limit_cents"]) - int(row["archive_cents"])) for row in shocks]
        changes = [0]
        for gap in gaps:
            changes += [value + gap for value in changes]
        reserve = sum(q * cents * 10003 for _, q, cents in book)
        require(
            min(gaps) >= 0 and sum(gaps) == micro(plan["room_to_limit_usd"])
            and reserve == micro(plan["reserve2_usd"])
            and (receipt, 0) == (micro(plan["paid_usd"]), micro(delay["paid_usd"])),
            f"сверка кассы {model}",
        )
        cash[model] = [START_CASH - micro(plan["debit1_usd"]) - extra for extra in changes]
        require(0 <= cash[model][-1] and len(cash[model]) == MASK_COUNT, f"касса {model}")
    return cash


def size_grid(allocate, orders, cash, receipt):
    sizes = {}
    for model, book in orders.items():
        for rule in RULES:
            by_cash = {}
            for flag in (0, 1):
                grid = []
                for base in cash[model]:
                    available = base + flag * receipt
                    if available not in by_cash:
                        packet = allocate(available, book, rule)
                        by_cash[available] = tuple(packet[sid] for sid, _, _ in book)
                    grid.append(by_cash[available])
                sizes[model, rule, flag] = grid
    return sizes


def dot(quantities, units):
    return sum(quantity * unit for quantity, unit in zip(quantities, units))


def difference(left, right):
    return tuple(a - b for a, b in zip(left, right))


def calculate_sizing(root):
    verified(root, f"{R48}/inputs/kit.csv")
    events = load_calendar(root)
    profiles = tuple("".join(codes) for codes in product(*(event.choices for event in events)))
    balances = {
        (model, profile): calendar_balance(events, profile, index)
        for index, model in enumerate(MODELS)
        for profile in profiles
    }
    available_set = {b.available for b in balances.values()}
    require(len(profiles) == 108 and available_set == {0, 20_480_000}, "сценарии доступных выплат")
    receipt = max(available_set)
    orders = load_orders(root)
    cash = load_cash(root, orders, receipt)
    ns = {}
    exec(compile(verified(root, f"{R48}/allocate.py"), "r48/allocate.py", "exec"), ns)
    sizes = size_grid(ns["allocate"], orders, cash, receipt)
    return Sizing(events, profiles, balances, receipt, orders, cash, sizes)


def sizing_effects(orders, cash, sizes, receipt):
    effects, issue_effects, regions, witnesses = [], [], [], {}
    for model, book in orders.items():
        sids = tuple(sid for sid, _, _ in book)
        nominal_units = tuple(cents * 10000 for _, _, cents in book)
        balances = cash[model]
        for rule in RULES:
            key = model, rule
            baseline = sizes[model, rule, 1]
            delayed = sizes[model, rule, 0]
            deltas = [difference(a, b) for a, b in zip(baseline, delayed)]
            nominals = [dot(d, nominal_units) for d in deltas]
            magnitudes = [sum(map(abs, d)) for d in deltas]
            swaps = [mask for mask, d in enumerate(deltas) if min(d) < 0 < max(d)]
            lo = nominals.index(min(nominals))
            hi = nominals.index(max(nominals))
            worst = max(range(MASK_COUNT), key=lambda mask: (magnitudes[mask], abs(nominals[mask]), -mask))
            highest = max(range(MASK_COUNT), key=lambda mask: (abs(nominals[mask]), magnitudes[mask], -mask))
            choices = {"MAX_L1": worst, "MAX_ABS_NOMINAL": highest}
            if swaps:
                choices["MAX_SWAP_L1"] = max(swaps, key=lambda mask: (magnitudes[mask], abs(nominals[mask]), -mask))
            witnesses[key] = choices
            intervals = affected_regions(min(balances), max(balances), book, rule, receipt)
            region_worst = max(intervals, key=lambda row: (sum(map(abs, row[2])), -row[0]))
            region_nominals = [dot(d, nominal_units) for _, _, d in intervals]
            effects.append(dict(
                model=model, rule=rule, changed_masks=sum(n > 0 for n in magnitudes),
                negative_nominal_masks=sum(n < 0 for n in nominals), swap_masks=len(swaps),
                min_delta_limit_nominal_micro=nominals[lo], min_nominal_mask=lo,
                max_delta_limit_nominal_micro=nominals[hi], max_nominal_mask=hi,
                max_l1_shares=magnitudes[worst], max_l1_mask=worst,
                budget_low_micro=min(balances), budget_high_micro=max(balances), affected_regions=len(intervals),
                budget_min_delta_limit_nominal_micro=min(0, *region_nominals),
                budget_max_delta_limit_nominal_micro=max(0, *region_nominals),
                budget_max_l1_shares=sum(map(abs, region_worst[2])),
                budget_max_l1_cash_lo_micro=region_worst[0], budget_max_l1_cash_hi_micro=region_worst[1],
            ))
            stop = 0
            for mask, available in sorted(enumerate(balances), key=lambda item: item[1]):
                while stop < len(intervals) and intervals[stop][1] < available:
                    stop += 1
                expected = intervals[stop][2] if stop < len(intervals) and intervals[stop][0] <= available else (0,) * len(book)
                require(expected == deltas[mask], f"граница количества {model} {rule} {mask}")
            for low, high, d in intervals:
                regions.append(dict(
                    model=model, rule=rule, cash_lo_micro=low, cash_hi_micro=high,
                    shares_by_security="|".join(f"{sid}={n}" for sid, n in zip(sids, d) if n),
                    delta_limit_nominal_micro=dot(d, nominal_units),
                ))
            for sid, col in zip(sids, zip(*deltas)):
                first_lo, first_hi = col.index(min(col)), col.index(max(col))
                issue_effects.append(dict(
                    model=model, rule=rule, security_id=sid,
                    more_masks=sum(n > 0 for n in col), fewer_masks=sum(n < 0 for n in col),
                    min_delta_shares=col[first_lo], min_mask=first_lo,
                    max_delta_shares=col[first_hi], max_mask=first_hi,
                ))
    return effects, issue_effects, regions, witnesses


def calendar_tables(events, balances):
    rights = [
        dict(position=index, model=model, security_id=event.security, ex_date=event.ex,
             plan_payment_in_window=event.payment, choices=event.choices, amount_micro=event.amounts[model_index])
        for index, event in enumerate(events, 1)
        for model_index, model in enumerate(MODELS)
    ]
    classes = {}
    timings = []
    for codes in product("KD", "KD", "KD", "K", "K"):
        profile = "".join(codes)
        accounts = [balances[model, profile] for model in MODELS]
        closing_key = tuple((account.paid, account.open) for account in accounts)
        money_class = classes.setdefault(closing_key, len(classes) + 1)
        disposition = "|".join(
            "PAID" if code == "K" and event.payment and event.payment <= CLOSE else "OPEN"
            for event, code in zip(events, codes)
        )
        for model, balance in zip(MODELS, accounts):
            timings.append(dict(
                profile=profile, model=model, available_by_reserve_micro=balance.available,
                paid_by_close_micro=balance.paid, open_rights_at_close_micro=balance.open,
                joint_close_money_class=money_class, event_states_at_close=disposition,
            ))
    return rights, timings


def load_valuation(root, orders, balances):
    marks = table(root, f"{R48}/inputs/valuation.csv")
    cents = {(row["model"], row["security_id"]): int(row["close_cents"]) for row in marks}
    wanted = {(model, sid) for model, book in orders.items() for sid, _, _ in book}
    require(len(marks) == len(cents) and cents.keys() == wanted and min(cents.values()) > 0, "ключи оценок")
    closes = [row for row in table(root, EXPECTED) if row["date"] == CLOSE]
    archive = {
        row["book"]: {k.removeprefix("archive_").removesuffix("_usd"): micro(v)
                      for k, v in row.items() if k.startswith("archive_")}
        for row in closes
    }
    require(len(closes) == 3 and archive.keys() == set(MODELS), "базовые счета")
    for model, fields in archive.items():
        require(
            fields["rights"] == balances[model, PLAN].open
            and fields["nav"] == fields["settled"] + fields["unsettled"] + fields["rights"] + fields["equity"],
            f"равенство архивного NAV {model}",
        )
    prices = {model: tuple(cents[model, sid] for sid, _, _ in book) for model, book in orders.items()}
    return Valuation(archive, prices)


def state(model, mask, available, packet, book, prices, balance, plan_balance, archive, first_extra):
    missing = difference(tuple(q for _, q, _ in book), packet)
    limit_nominal = dot(packet, (10000 * cents for _, _, cents in book))
    reserve = dot(packet, (10003 * cents for _, _, cents in book))
    equity_reduction = dot(missing, (10000 * cents for cents in prices))
    avoided_fee = dot(missing, (3 * cents for cents in prices))
    settled = archive["settled"] - first_extra + balance.paid - plan_balance.paid + equity_reduction + avoided_fee
    equity = archive["equity"] - equity_reduction
    nav = settled + archive["unsettled"] + balance.open + equity
    require(
        reserve <= available and nav == archive["nav"] - first_extra + avoided_fee - balance.omitted,
        f"сверка NAV {model} {mask}",
    )
    return dict(
        first_extra_micro=first_extra, reserve_cash_micro=available,
        limit_nominal_micro=limit_nominal, reserved_micro=reserve, free_micro=available-reserve,
        second_debit_micro=dot(packet, (10003 * cents for cents in prices)),
        paid_by_close_micro=balance.paid, open_rights_at_close_micro=balance.open,
        omitted_rights_micro=balance.omitted, settled_ledger_micro=settled,
        unsettled_ledger_micro=archive["unsettled"], equity_micro=equity,
        saved_second_fee_micro=avoided_fee, nav_micro=nav,
    )


def sizing_examples(witnesses, sizing, valuation):
    examples, issues = [], []
    for (model, rule), choices in witnesses.items():
        for label, mask in choices.items():
            delay, plan = (
                valuation.state_at(sizing, model, rule, mask, profile)
                for profile in (DELAY_ALL, PLAN)
            )
            key = dict(model=model, rule=rule, example=label, mask=mask)
            row = key.copy()
            for field in plan:
                row[f"plan_{field}"] = plan[field]
                row[f"delay_{field}"] = delay[field]
                row[f"delta_{field}"] = plan[field] - delay[field]
            examples.append(row)
            updates = zip(sizing.orders[model], sizing.packet(model, rule, mask, DELAY_ALL),
                          sizing.packet(model, rule, mask, PLAN))
            for (sid, original, cents), before, after in updates:
                issues.append(dict(
                    **key, security_id=sid, original_shares=original, plan_shares=after,
                    delay_shares=before, delta_shares=after-before, limit_cents=cents,
                    delta_limit_nominal_micro=(after-before)*10000*cents,
                    delta_reserved_micro=(after-before)*10003*cents,
                ))
    return examples, issues


def nav_grid(archive, prices, orders, cash, sizes):
    grid = {}
    for model, book in orders.items():
        original = tuple(q for _, q, _ in book)
        fees = tuple(3 * cents for cents in prices[model])
        base = archive[model]["nav"]
        extras = [cash[model][0] - available for available in cash[model]]
        for rule in RULES:
            saved = {}
            for flag in (0, 1):
                values = []
                for packet, extra in zip(sizes[model, rule, flag], extras):
                    if packet not in saved:
                        saved[packet] = dot(difference(original, packet), fees)
                    values.append(base - extra + saved[packet])
                grid[model, rule, flag] = values
    return grid


def pair_offsets(profiles, balances, receipt, left, right):
    groups = {0: {}, 1: {}}
    for profile in profiles:
        a, b = balances[left, profile], balances[right, profile]
        require(a.available == b.available, "несогласованная доступность по книгам")
        group = groups[a.available // receipt]
        offset = b.omitted - a.omitted
        candidate = sum(code != "K" for code in profile), profile
        group[offset] = min(group.get(offset, candidate), candidate)
    return groups


def sign_of(amount):
    return int(amount > 0) - int(amount < 0)


def compare_pair(plan_branch, delayed_branch, groups):
    branches = (delayed_branch, plan_branch)
    floors = [min(groups[flag]) for flag in (0, 1)]
    ceilings = [max(groups[flag]) for flag in (0, 1)]
    states = {}
    counts = dict(
        strict_reversal_masks=0, touch_zero_masks=0, baseline_zero_masks=0,
        zero_to_nonzero_masks=0, any_sign_change_masks=0,
        delay_only_strict_reversal_masks=0, delay_only_touch_zero_masks=0,
    )
    examples = {}
    nearest_zero = (max(map(abs, plan_branch)) + 1, 0, PLAN)

    def record(label, candidates):
        if candidates:
            witness = min(candidates)
            examples[label] = min(examples.get(label, witness), witness)
            return True
        return False

    for mask, baseline in enumerate(plan_branch):
        sign = sign_of(baseline)
        bases = [branch[mask] for branch in branches]
        nearest_zero = min(nearest_zero, *(
            (abs(bases[flag] + offset), mask, profile)
            for flag, group in groups.items() for offset, (_, profile) in group.items()
        ))
        low = min((bases[flag] + floors[flag], mask, groups[flag][floors[flag]][1]) for flag in (0, 1))
        high = min((-bases[flag] - ceilings[flag], mask, groups[flag][ceilings[flag]][1]) for flag in (0, 1))
        count, old_low, old_high = states.get(sign, (0, low, high))
        states[sign] = (count + 1, min(low, old_low), min(high, old_high))
        reverse_possible = (sign > 0 and low[0] < 0) or (sign < 0 and high[0] < 0)
        flipped = reverse_possible and record("STRICT_REVERSAL", [
            (events, mask, profile)
            for flag, group in groups.items()
            for offset, (events, profile) in group.items()
            if sign * (bases[flag] + offset) < 0
        ])
        touched = sign != 0 and record("TOUCH_ZERO", [
            (group[-bases[flag]][0], mask, group[-bases[flag]][1])
            for flag, group in groups.items() if -bases[flag] in group
        ])
        left_zero = sign == 0 and record("ZERO_TO_NONZERO", [
            (events, mask, profile)
            for flag, group in groups.items()
            for offset, (events, profile) in group.items()
            if bases[flag] + offset != 0
        ])
        counts["strict_reversal_masks"] += flipped
        counts["touch_zero_masks"] += touched
        counts["baseline_zero_masks"] += sign == 0
        counts["zero_to_nonzero_masks"] += left_zero
        counts["any_sign_change_masks"] += flipped or touched or left_zero
        counts["delay_only_strict_reversal_masks"] += sign * bases[0] < 0
        counts["delay_only_touch_zero_masks"] += sign != 0 and bases[0] == 0
    return counts, states, examples, nearest_zero


def nav_sensitivity(sizing, valuation):
    grid = nav_grid(valuation.archive, valuation.prices, sizing.orders, sizing.cash, sizing.sizes)
    summaries, bounds, examples, timing_fees = [], [], [], []
    for model in MODELS:
        for rule in RULES:
            deltas = difference(grid[model, rule, 1], grid[model, rule, 0])
            lo, hi = min(deltas), max(deltas)
            timing_fees.append(dict(
                model=model, rule=rule, min_plan_minus_delay_nav_micro=lo, min_mask=deltas.index(lo),
                max_plan_minus_delay_nav_micro=hi, max_mask=deltas.index(hi),
            ))
    for left, right in PAIRS:
        groups = pair_offsets(sizing.profiles, sizing.balances, sizing.receipt, left, right)
        for rule in RULES:
            delayed, plan = [
                difference(grid[left, rule, flag], grid[right, rule, flag])
                for flag in (0, 1)
            ]
            counts, states, witnesses, nearest_zero = compare_pair(plan, delayed, groups)
            key = dict(pair=f"{left}-{right}", rule=rule)
            row = dict(**key, price_masks=len(plan), right_profiles=len(sizing.profiles),
                       grouped_offsets_delay=len(groups[0]), grouped_offsets_plan=len(groups[1]), **counts)
            row["min_abs_delta_nav_micro"], row["min_abs_mask"], row["min_abs_profile"] = nearest_zero
            for label in ("STRICT_REVERSAL", "TOUCH_ZERO", "ZERO_TO_NONZERO"):
                name = label.lower()
                row[f"{name}_status"] = "FOUND" if label in witnesses else "IMPOSSIBLE_ON_GRID"
                events, mask, profile = witnesses.get(label, ("", "", ""))
                row[f"{name}_min_events"] = events
                row[f"{name}_mask"] = mask
                row[f"{name}_profile"] = profile
            summaries.append(row)
            for sign, (count, low, high) in sorted(states.items()):
                bounds.append(dict(
                    **key, plan_sign=sign, masks=count, min_delta_nav_micro=low[0],
                    min_mask=low[1], min_profile=low[2], max_delta_nav_micro=-high[0],
                    max_mask=high[1], max_profile=high[2],
                ))
            for label, (events, mask, profile) in witnesses.items():
                model_navs = []
                for chosen_profile in (PLAN, profile):
                    model_navs.append([
                        valuation.state_at(sizing, model, rule, mask, chosen_profile)["nav_micro"]
                        for model in (left, right)
                    ])
                (plan_left, plan_right), (other_left, other_right) = model_navs
                examples.append(dict(
                    **key, example=label, minimum_affected_events=events, mask=mask, profile=profile,
                    plan_left_nav_micro=plan_left, plan_right_nav_micro=plan_right,
                    alternative_left_nav_micro=other_left, alternative_right_nav_micro=other_right,
                    plan_delta_nav_micro=plan_left-plan_right, alternative_delta_nav_micro=other_left-other_right,
                ))
    return summaries, bounds, examples, timing_fees


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, [*rows[0], "scope"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(dict(**row, scope=SCOPE) for row in rows)


def budget_witness(sizing, model, rule, base):
    require(model in MODELS and rule in RULES, "ключ области кассы")
    require(min(sizing.cash[model]) <= base <= max(sizing.cash[model]), "касса за пределами области")
    book = sizing.orders[model]
    rows = {}
    for label, amount in (("DELAY_ALL", base), ("PLAN", base + sizing.receipt)):
        packet = allocation_segments(amount, amount, book, rule)[0][2]
        reserved = dot(packet, (10003 * cents for _, _, cents in book))
        rows[label] = dict(
            reserve_cash_micro=amount, reserved_micro=reserved, free_micro=amount-reserved,
            quantities={sid: n for (sid, _, _), n in zip(book, packet)},
        )
    return dict(model=model, rule=rule, scope=SCOPE, **rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--witness", metavar=("MODEL", "RULE", "MASK", "PROFILE"), nargs=4)
    modes.add_argument("--budget", metavar=("MODEL", "RULE", "CASH_MICRO"), nargs=3)
    args = parser.parse_args()
    sizing = calculate_sizing(args.root)
    if args.budget:
        model, rule, base = args.budget
        print(json.dumps(budget_witness(sizing, model, rule, int(base)), indent=2))
        return
    effects, issue_effects, regions, witnesses = sizing_effects(sizing.orders, sizing.cash, sizing.sizes, sizing.receipt)
    valuation = load_valuation(args.root, sizing.orders, sizing.balances)
    if args.witness:
        model, rule, mask, profile = args.witness
        mask = int(mask)
        require(model in MODELS and rule in RULES and 0 <= mask < MASK_COUNT and profile in sizing.profiles, "ключ примера")
        row = valuation.state_at(sizing, model, rule, mask, profile)
        row.update(model=model, rule=rule, mask=mask, profile=profile, scope=SCOPE, quantities={
            sid: quantity for (sid, _, _), quantity in zip(sizing.orders[model], sizing.packet(model, rule, mask, profile))
        })
        print(json.dumps(row, ensure_ascii=False, indent=2))
        return
    rights, timings = calendar_tables(sizing.events, sizing.balances)
    examples, issue_examples = sizing_examples(witnesses, sizing, valuation)
    signs, bounds, sign_examples, timing_fees = nav_sensitivity(sizing, valuation)
    files = {
        "effects": effects, "issue_effects": issue_effects, "budget_regions": regions,
        "rights": rights, "calendar": timings, "sizing_examples": examples, "sizing_example_issues": issue_examples,
        "nav_signs": signs, "nav_bounds": bounds, "nav_examples": sign_examples, "calendar_nav": timing_fees,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, rows in files.items():
        write_csv(args.output / f"{name}.csv", rows)
    status = {
        "base_sha": BASE_SHA, "scope": SCOPE, "price_masks": MASK_COUNT, "right_profiles": len(sizing.profiles),
        "strict_transition": "STOP", "S09-M2": "STOP", "authorization": {"NOT_GRANTED": 72},
        "actual_execution": "UNKNOWN", "market_depth": "UNKNOWN", "actual_cash_credit": "UNKNOWN",
        "actual_cash_spendability": "UNKNOWN",
    }
    (args.output / "status.json").write_text(json.dumps(status, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
