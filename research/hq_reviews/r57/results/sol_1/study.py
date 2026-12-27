"""Ценовой результат, состав и общие варианты очередности замены"""

from dataclasses import dataclass
from fractions import Fraction
from itertools import product

from .inputs import CENT, ENTRY, FEES, INTERIM, LAST, MODELS, PAIRS, SCOPE, SECOND, START, check


@dataclass(frozen=True)
class Window:
    period: str
    tag: str
    start: str
    end: str
    held_at: str


@dataclass(frozen=True)
class Invested:
    size: int
    price: int

    @property
    def rate(self):
        return Fraction(self.price, self.size)


MAIN = (Window("FIRST", "FIRST", ENTRY, SECOND, ENTRY), Window("SECOND", "SECOND", SECOND, LAST, SECOND))
SUB = (
    Window("FIRST", "THROUGH_31_01", ENTRY, INTERIM, ENTRY),
    Window("FIRST", "LAST_TRANSITION", INTERIM, SECOND, ENTRY),
)
ORDERS = ("SCALE_FIRST", "MIX_FIRST")


def mean(a, b):
    return Fraction(a + b, 2)


def endpoints(quotes, window, sid):
    check((window.start, sid) in quotes and (window.end, sid) in quotes,
          f"UNKNOWN отсутствует общая отметка {window.start} или {window.end} {sid}")
    return quotes[window.start, sid], quotes[window.end, sid]


def price_results(window, holdings, symbols, quotes):
    values, issues = {}, {}
    for model in MODELS:
        rows = []
        for sid, n in holdings[model, window.held_at].items():
            p0, p1 = endpoints(quotes, window, sid)
            rows.append(dict(security_id=sid, symbol=symbols[sid], shares=n, start_cents=p0, end_cents=p1,
                             invested_micro=n * p0 * CENT, price_micro=n * (p1 - p0) * CENT))
        values[model] = Invested(sum(row["invested_micro"] for row in rows), sum(row["price_micro"] for row in rows))
        issues[model] = rows
    return values, issues


def matched_quantities(key, window, left, right, holdings, symbols, quotes, price_gap):
    a, b = (holdings[model, window.held_at] for model in (left, right))
    rows = []
    for sid in sorted(a.keys() | b.keys()):
        l, r = a.get(sid, 0), b.get(sid, 0)
        p0, p1 = endpoints(quotes, window, sid)
        common = min(l, r)
        delta = (p1 - p0) * CENT
        rows.append(dict(
            **key, security_id=sid, symbol=symbols[sid], left_shares=l, right_shares=r, matched_shares=common,
            left_residual_shares=l - common, right_residual_shares=r - common,
            matched_invested_micro=common * p0 * CENT, matched_price_micro=common * delta,
            left_residual_invested_micro=(l - common) * p0 * CENT, right_residual_invested_micro=(r - common) * p0 * CENT,
            left_residual_price_micro=(l - common) * delta, right_residual_price_micro=(r - common) * delta,
            price_gap_micro=(l - r) * delta,
        ))
    fields = ("matched_invested_micro", "matched_price_micro", "left_residual_invested_micro",
              "right_residual_invested_micro", "left_residual_price_micro", "right_residual_price_micro", "price_gap_micro")
    summary = {field: sum(row[field] for row in rows) for field in fields}
    check(summary["price_gap_micro"] == price_gap, f"не сходятся остатки пары {left}-{right} {window.tag}")
    return rows, dict(**key, **summary)


def sequence_splits(left, right):
    delta_size, delta_rate = left.size - right.size, left.rate - right.rate
    return {
        "SCALE_FIRST": (delta_size * right.rate, left.size * delta_rate),
        "MIX_FIRST": (delta_size * left.rate, right.size * delta_rate),
        "MIDPOINT": (delta_size * mean(left.rate, right.rate), mean(left.size, right.size) * delta_rate),
    }


def mix_records(key, window, left, right, measures, holdings, symbols, quotes):
    a, b = (holdings[model, window.held_at] for model in (left, right))
    l, r = measures[left], measures[right]
    center, capital = mean(l.rate, r.rate), mean(l.size, r.size)
    splits = sequence_splits(l, r)
    scale, mix = splits["MIDPOINT"]
    net = l.price - r.price
    rows = []
    for sid in sorted(a.keys() | b.keys()):
        p0, p1 = endpoints(quotes, window, sid)
        lw, rw = Fraction(a.get(sid, 0) * p0 * CENT, l.size), Fraction(b.get(sid, 0) * p0 * CENT, r.size)
        asset_rate = Fraction(p1 - p0, p0)
        membership = "COMMON" if sid in a and sid in b else "LEFT_ONLY" if sid in a else "RIGHT_ONLY"
        rows.append(dict(
            **key, security_id=sid, symbol=symbols[sid], membership=membership,
            left_weight=lw, right_weight=rw, weight_gap=lw - rw, asset_return=asset_rate,
            centered_return=asset_rate - center, mix_micro=capital * (lw - rw) * (asset_rate - center),
        ))
    rows.sort(key=lambda row: (-abs(row["mix_micro"]), row["security_id"]))
    for i, row in enumerate(rows, 1):
        row["rank_absolute"] = i
    check(sum(v["weight_gap"] for v in rows) == 0 and sum(v["mix_micro"] for v in rows) == mix
          and all(s + m == net for s, m in splits.values())
          and (scale, mix) == tuple(mean(x, y) for x, y in zip(*(splits[o] for o in ORDERS), strict=True)),
          f"не сходится декомпозиция {left}-{right} {window.tag}")
    main = dict(
        **key, left_invested_micro=l.size, right_invested_micro=r.size, left_equity_return=l.rate, right_equity_return=r.rate,
        scale_micro=scale, mix_micro=mix, price_micro=net,
    )
    sources = []
    for membership in ("COMMON", "LEFT_ONLY", "RIGHT_ONLY"):
        sample = [row for row in rows if row["membership"] == membership]
        sources.append(dict(**key, membership=membership, issues=len(sample), mix_micro=sum(row["mix_micro"] for row in sample)))
    sequences = [dict(**key, order=order, scale_micro=s, mix_micro=m, price_micro=net)
                 for order, (s, m) in splits.items()]
    return main, rows, sources, sequences, splits


def dominant(scale, mix):
    return "SCALE" if abs(scale) > abs(mix) else "MIX" if abs(mix) > abs(scale) else "TIE"


def aggregate_sequences(day_keys, splits):
    sequences, ranges = [], []
    for orders in product(ORDERS, repeat=2):
        for pair in day_keys:
            first = splits[pair, "FIRST"][orders[0]]
            second = splits[pair, "SECOND"][orders[1]]
            scale, mix = first[0] + second[0], first[1] + second[1]
            sequences.append(dict(
                **day_keys[pair], scenario="/".join(orders), first_order=orders[0], second_order=orders[1],
                scale_micro=scale, mix_micro=mix, price_micro=scale + mix, dominant=dominant(scale, mix),
            ))
    for pair, key in day_keys.items():
        rows = [r for r in sequences if r["pair"] == pair]
        extrema = {}
        for field in ("scale", "mix"):
            for name, select in (("low", min), ("high", max)):
                entry = select(rows, key=lambda row: row[field + "_micro"])
                extrema[field + "_" + name + "_micro"] = entry[field + "_micro"]
                extrema[field + "_" + name + "_scenario"] = entry["scenario"]
        leading = sorted({row["dominant"] for row in rows})
        midpoint = [splits[pair, window]["MIDPOINT"] for window in ("FIRST", "SECOND")]
        scale, mix = (sum(items) for items in zip(*midpoint, strict=True))
        ranges.append(dict(
            **key, **extrema, midpoint_scale_micro=scale, midpoint_mix_micro=mix, price_micro=scale + mix,
            dominant_outcomes=" ".join(leading), dominant_changes=len(leading) > 1,
            scale_leading_scenarios=" ".join(row["scenario"] for row in rows if row["dominant"] == "SCALE"),
            mix_leading_scenarios=" ".join(row["scenario"] for row in rows if row["dominant"] == "MIX"),
        ))
    return sequences, ranges


def calculate(days, trades, holdings, symbols, quotes, income):
    names = ("prices", "first_subperiods", "price_issues", "matched_quantities", "matched_totals", "mix",
             "mix_issues", "mix_membership", "sequence_periods", "sequence_cases", "sequence_ranges")
    tables = {name + ".csv": [] for name in names}
    values, positions = {}, {}
    for window in (*MAIN, *SUB):
        values[window.tag], positions[window.tag] = price_results(window, holdings, symbols, quotes)
    sample = {}
    for fee in FEES:
        for model in MODELS:
            first, second = (values[window][model].price for window in ("FIRST", "SECOND"))
            charge = fee * sum(item.units for day in (ENTRY, SECOND) for item in trades[model, day].values())
            check(first == values[SUB[0].tag][model].price + values[SUB[1].tag][model].price and
                  START + first + second + income[model] - charge == days[model, fee, LAST].nav,
                  f"цены, права и расходы не сходятся с конечной стоимостью {model} {fee}")
        day_keys = {f"{a}-{b}": dict(scope=SCOPE, fee_bp=fee, pair=f"{a}-{b}",
                                   status="FIXED" if days[a, fee, LAST].status == days[b, fee, LAST].status == "FIXED"
                                   else "PRO_FORMA") for a, b in PAIRS}
        splits = {}
        for window in (*MAIN, *SUB):
            time = dict(period=window.period, window=window.tag, start=window.start, end=window.end)
            measures = values[window.tag]
            for model in MODELS:
                key = dict(scope=SCOPE, fee_bp=fee, model=model, status=days[model, fee, LAST].status, **time)
                item = measures[model]
                filename = "prices.csv" if window in MAIN else "first_subperiods.csv"
                tables[filename].append(dict(**key, invested_micro=item.size, price_micro=item.price, equity_return=item.rate))
                tables["price_issues.csv"].extend(dict(**key, **row) for row in positions[window.tag][model])
            for left, right in PAIRS:
                pair = f"{left}-{right}"
                key = dict(**day_keys[pair], **time)
                matched, summary = matched_quantities(key, window, left, right, holdings, symbols, quotes,
                                                      measures[left].price - measures[right].price)
                tables["matched_quantities.csv"].extend(matched)
                tables["matched_totals.csv"].append(summary)
                if window in MAIN:
                    mid, issues, sources, sequences, split = mix_records(key, window, left, right, measures,
                                                                         holdings, symbols, quotes)
                    tables["mix.csv"].append(mid)
                    tables["mix_issues.csv"].extend(issues)
                    tables["mix_membership.csv"].extend(sources)
                    tables["sequence_periods.csv"].extend(sequences)
                    splits[pair, window.period] = split
        cases, ranges = aggregate_sequences(day_keys, splits)
        tables["sequence_cases.csv"].extend(cases)
        tables["sequence_ranges.csv"].extend(ranges)
        sample[fee] = days["B", fee, LAST].nav - days["M", fee, LAST].nav
    return tables, sample
