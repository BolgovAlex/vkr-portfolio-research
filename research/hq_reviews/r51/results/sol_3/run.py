"""Права, условная касса и устойчивость вкладов второго пакета R51."""

import argparse
import csv
import hashlib
import io
import json
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "fa35a3658e1e9a7ab84d16b0dd1db2580ac378a9"
HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
R51 = f"{HQ}/r51/inputs"
R50 = f"{HQ}/r50/inputs"
R33_RIGHTS = f"{HQ}/r33/results/terra_b/output/rights.csv"
FIRST, BEGIN, END = "2020-01-02", "2020-02-03", "2020-02-28"
SCOPE = "PREFIX_R25_R33"
MODELS = ("B", "H", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
VARIANTS = ("OLD", "EXIT", "FULL")
CONTRASTS = (("FULL", "OLD"), ("EXIT", "OLD"), ("FULL", "EXIT"))


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


def micro(value):
    exact = Fraction(value) * 1_000_000
    require(exact.denominator == 1, f"точность суммы {value}")
    return exact.numerator


class Sources:
    def __init__(self, root):
        self.root = root
        self.hashes = dict(reversed(line.split()) for line in (HERE / "inputs.sha256").read_text().splitlines())
        kit = self.table(f"{R51}/kit.csv")
        version = {row["path"]: row["sha256"] for row in kit}
        require(len(version) == len(kit) == 9 and not (self.hashes.keys() & version.keys()), "опись входов R51")
        self.hashes.update(version)

    def table(self, path):
        require(path in self.hashes, f"вход вне описи {path}")
        try:
            body = (self.root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"STOP: недоступен вход {path}") from error
        require(hashlib.sha256(body).hexdigest() == self.hashes[path], f"хеш входа {path}")
        return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline="")))


class Position(NamedTuple):
    symbol: str
    active: bool
    before: int
    change: int
    p: int
    z: int
    fee: int

    def change_in(self, variant):
        return self.change if variant == "FULL" or (variant == "EXIT" and not self.active) else 0

    def quantity(self, variant):
        return self.before + self.change_in(variant)


class Level(NamedTuple):
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int


class Claim(NamedTuple):
    model: str
    sid: str
    origin: str
    rate: int
    quantity_full_ex: int
    amount_full: int
    incoming: bool
    planned: str
    paid: str

    @property
    def key(self):
        return f"{self.origin}/{self.sid}"

    def quantity(self, position, variant):
        return self.quantity_full_ex if self.incoming else position.quantity(variant)

    def amount(self, position, variant):
        return self.rate * self.quantity(position, variant)


def load_positions(sources):
    rows = sources.table(f"{R51}/positions.csv")
    positions = {}
    common = {}
    for row in rows:
        model, sid = row["model"], row["security_id"]
        key = model, sid
        require(row["scope"] == SCOPE and model in MODELS and key not in positions
                and row["active"] in ("0", "1"), f"ключ позиции {key}")
        position = Position(
            row["symbol"], row["active"] == "1", int(row["before"]), int(row["change"]),
            int(row["close_0203_cents"]), int(row["close_0228_cents"]), int(row["fee_micro"]),
        )
        require(
            position.before >= 0 and position.quantity("FULL") == int(row["after"]) >= 0
            and min(position.p, position.z) > 0 and position.fee == abs(position.change) * position.p * 3
            and (position.active or (position.change <= 0 and position.quantity("FULL") == 0)),
            f"количество, отметки или комиссия {key}",
        )
        invariant = position.symbol, position.active, position.p, position.z
        require(common.setdefault(sid, invariant) == invariant, f"общая отметка или активность {sid}")
        positions[key] = position
    require(len(positions) == 66 and len(common) == 22 and len(positions) == len(MODELS) * len(common), "сетка R51")

    trades = {}
    for row in sources.table(f"{R50}/trades.csv"):
        key = row["model"], row["security_id"], row["execution"]
        require(row["scope"] == SCOPE and key not in trades and key[:2] in positions
                and key[2] in (FIRST, BEGIN), f"ключ исполнения {key}")
        trades[key] = tuple(int(row[field]) for field in ("held", "signed_qty", "price_cents", "commission_micro"))
    require(len(trades) == 64, "число сохраненных исполнений")
    for key, position in positions.items():
        first = trades.get((*key, FIRST))
        second = trades.get((*key, BEGIN))
        require((first and first[:2] == (0, position.before)) or (first is None and position.before == 0),
                f"начальное количество из R25 {key}")
        require(
            (second and second == (position.before, position.change, position.p, position.fee))
            or (second is None and position.change == 0),
            f"второе исполнение из R25 {key}",
        )
    return positions


def load_levels(sources):
    levels = {}
    for row in sources.table(f"{R50}/panel.csv"):
        model, date = row["model"], row["date"]
        if date not in (BEGIN, END):
            continue
        key = model, date
        require(row["scope"] == SCOPE and model in MODELS and key not in levels
                and row["source"] == ("R25" if date == BEGIN else "R33"), f"ключ уровня {key}")
        level = Level(*(int(row[f"{f}_micro"]) for f in Level._fields))
        require(level.nav == sum(level[:4]), f"состав NAV {key}")
        levels[key] = level
    require(levels.keys() == {(model, date) for model in MODELS for date in (BEGIN, END)}, "уровни 03.02 и 28.02")
    return levels


def load_claims(sources, positions):
    claims = {}
    shared = {}
    for row in sources.table(R33_RIGHTS):
        model, sid, origin = row["model"], row["security_id"], row["origin"]
        key = model, sid, origin
        entry = row["entry"]
        incoming = entry == "OPEN_AT_2020_02_03"
        require(key[:2] in positions and key not in claims
                and entry in ("OPEN_AT_2020_02_03", "NEW_IN_WINDOW"), f"ключ права {key}")
        quantity, rate, amount = int(row["quantity_before"]), micro(row["per_share_usd"]), micro(row["amount_usd"])
        planned, paid = row["planned_date"], row["paid_date"]
        position = positions[model, sid]
        require(
            quantity >= 0 and rate >= 0 and amount == quantity * rate
            and ((origin <= BEGIN < planned) if incoming else (BEGIN < origin <= END and origin <= planned))
            and (paid == planned if planned <= END else paid == "")
            and row["status_at_2020_02_28"] == ("PAID_CONDITIONAL" if paid else "OPEN")
            and row["source_admission"] == "SOURCE_CONDITIONAL"
            and row["actual_credit"] == row["cash_available"] == "UNKNOWN"
            and position.symbol == row["symbol"] and (incoming or quantity == position.quantity("FULL")),
            f"условия права {key}",
        )
        invariant = rate, incoming, planned, paid
        require(shared.setdefault((origin, sid), invariant) == invariant, f"общие условия права {origin}/{sid}")
        claims[key] = Claim(model, sid, origin, rate, quantity, amount, incoming, planned, paid)
    require(len(claims) == 27 and len(shared) == 9
            and sum(v[1] for v in shared.values()) == 2, "два переноса и семь новых прав на книгу")
    return sorted(claims.values(), key=lambda c: (c.model, c.origin, c.sid))


def trade_kind(position):
    if position.change == 0:
        return "UNCHANGED"
    if not position.active:
        return "MANDATORY_EXIT"
    return "ACTIVE_BUY" if position.change > 0 else "ACTIVE_SALE"


def rights_details(claims, positions):
    rows = []
    for c in claims:
        p = positions[c.model, c.sid]
        row = dict(
            scope=SCOPE, model=c.model, security_id=c.sid, symbol=p.symbol, origin=c.origin, event_key=c.key,
            entry="CARRIED_IN_V" if c.incoming else "NEW_AFTER_03_02",
            trade_kind=trade_kind(p), shares_before_second=p.before, shares_after_second=p.quantity("FULL"),
            incoming_amount_micro=c.amount_full if c.incoming else 0, rate_micro=c.rate,
            planned_date=c.planned, paid_conditional_date=c.paid,
            full_status="PAID_CONDITIONAL" if c.paid else "OPEN",
        )
        for variant in VARIANTS:
            quantity = c.quantity(p, variant)
            amount = c.rate * quantity
            prefix = variant.lower()
            row.update({
                f"{prefix}_shares_at_ex": quantity,
                f"{prefix}_amount_micro": amount,
                f"{prefix}_paid_micro": amount if c.paid else 0,
                f"{prefix}_open_micro": amount if not c.paid else 0,
            })
        row.update(
            mandatory_exit_effect_micro=row["exit_amount_micro"]-row["old_amount_micro"],
            active_effect_micro=row["full_amount_micro"]-row["exit_amount_micro"],
            full_effect_micro=row["full_amount_micro"]-row["old_amount_micro"],
            actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
        )
        rows.append(row)
    return rows


def book_closings(claims, positions, panel):
    levels, rows = {}, []
    for model in MODELS:
        book = {sid: p for (m, sid), p in positions.items() if m == model}
        rights = [c for c in claims if c.model == model]
        received_open = sum(c.amount_full for c in rights if c.incoming)
        posted, end = panel[model, BEGIN], panel[model, END]
        full_fees = sum(p.fee for p in book.values())
        v = posted.nav + full_fees
        pretrade_equity = sum(p.before * p.p * 10_000 for p in book.values())
        start_cash = posted.cash + sum(p.change * p.p * 10_000 + p.fee for p in book.values() if p.change > 0)
        sold_net = sum(-p.change * p.p * 10_000 - p.fee for p in book.values() if p.change < 0)
        require(
            pretrade_equity + start_cash + received_open == v and received_open == posted.rights
            and sum(p.quantity("FULL") * p.p * 10_000 for p in book.values()) == posted.equity
            and sold_net == posted.pending and end.pending == 0,
            f"стартовый мост и расчеты продаж {model}",
        )
        for variant in VARIANTS:
            amounts = [(c, c.amount(book[c.sid], variant)) for c in rights]
            new_total = sum(amount for c, amount in amounts if not c.incoming)
            paid_old = sum(amount for c, amount in amounts if c.incoming and c.paid)
            paid_new = sum(amount for c, amount in amounts if not c.incoming and c.paid)
            fee = sum(p.fee for p in book.values() if p.change_in(variant))
            signed_nominal = sum(p.change_in(variant) * p.p * 10_000 for p in book.values())
            equity = sum(p.quantity(variant) * p.z * 10_000 for p in book.values())
            price_change = sum(p.quantity(variant) * (p.z - p.p) * 10_000 for p in book.values())
            open_rights = received_open + new_total - paid_old - paid_new
            cash = start_cash - signed_nominal - fee + paid_old + paid_new
            nav = v - fee + price_change + new_total
            require(cash + open_rights + equity == nav, f"сверка NAV {model} {variant}")
            level = Level(cash, 0, open_rights, equity, nav)
            if variant == "FULL":
                require(level == end, f"FULL против панели {model}")
            levels[model, variant] = level
            delay = paid_old + paid_new
            rows.append(dict(
                scope=SCOPE, model=model, variant=variant, start_v_micro=v, start_cash_micro=start_cash,
                carried_rights_micro=received_open, new_rights_micro=new_total,
                closed_carried_micro=paid_old, closed_new_micro=paid_new, fee_micro=fee,
                price_change_micro=price_change, pending_at_end_micro=0, equity_at_end_micro=equity,
                plan_cash_micro=cash, plan_open_rights_micro=open_rights, plan_w_micro=nav,
                delayed_all_cash_micro=cash-delay, delayed_all_open_rights_micro=open_rights+delay, delayed_all_w_micro=nav,
                min_cash_excluding_new_micro=cash-paid_new, max_cash_excluding_new_micro=cash,
                min_open_rights_excluding_new_micro=received_open-paid_old, max_open_rights_excluding_new_micro=open_rights,
                actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
            ))
    return levels, rows


def basis(claims, positions, levels):
    new = {(c.model, c.key): c for c in claims if not c.incoming}
    keys = sorted({key for _, key in new})
    require(len(keys) == 7 and len(new) == len(keys) * len(MODELS), "общие ключи исключения")
    masks = [tuple(key for bit, key in enumerate(keys) if mask & (1 << bit)) for mask in range(1 << len(keys))]
    accruals, wealth = {}, {}
    for model in MODELS:
        for variant in VARIANTS:
            amounts = {
                key: new[model, key].amount(positions[model, new[model, key].sid], variant)
                for key in keys
            }
            excluded = [sum(amounts[key] for key in mask) for mask in masks]
            accruals[model, variant] = [sum(amounts.values()) - loss for loss in excluded]
            wealth[model, variant] = [levels[model, variant].nav - loss for loss in excluded]
    samples = [
        dict(scope=SCOPE, bit_index0=bit, event_key=key,
             symbol=positions[MODELS[0], new[MODELS[0], key].sid].symbol,
             paid_in_window=bool(new[MODELS[0], key].paid))
        for bit, key in enumerate(keys)
    ]
    return masks, accruals, wealth, samples


def vector_difference(left, right):
    return [a - b for a, b in zip(left, right)]


def witness(field, mask, values, masks):
    return {
        f"{field}_micro": values[mask] if mask is not None else None,
        f"{field}_mask": mask,
        f"{field}_excluded_count": len(masks[mask]) if mask is not None else None,
        f"{field}_excluded_keys": ("|".join(masks[mask]) or "EMPTY") if mask is not None else None,
    }


def preference(mask, masks):
    return len(masks[mask]), mask


def extrema(values, masks):
    indices = range(len(masks))
    low = min(indices, key=lambda m: (values[m], *preference(m, masks)))
    high = min(indices, key=lambda m: (-values[m], *preference(m, masks)))
    return {**witness("min", low, values, masks), **witness("max", high, values, masks)}


def sign(value):
    return (value > 0) - (value < 0)


def sign_report(values, masks):
    targets = {sgn: [mask for mask, value in enumerate(values) if sign(value) == sgn] for sgn in (-1, 0, 1)}
    base_sign = sign(values[0])
    least = {sgn: min(indices, key=lambda m: preference(m, masks), default=None) for sgn, indices in targets.items()}
    reverse = least[-base_sign] if base_sign else None
    nearest = min(range(len(masks)), key=lambda m: (abs(values[m]), *preference(m, masks)))
    changed = min((m for m, value in enumerate(values) if value != values[0]),
                  key=lambda m: (abs(values[m]), *preference(m, masks)), default=None)
    row = dict(
        base_micro=values[0], base_sign=base_sign, masks=len(masks),
        negative_masks=len(targets[-1]), equal_masks=len(targets[0]), positive_masks=len(targets[1]),
        tie_status="FOUND" if least[0] is not None else "IMPOSSIBLE",
        reversal_status=("BASE_ZERO" if base_sign == 0 else "FOUND" if reverse is not None else "IMPOSSIBLE"),
        nearest_distance_micro=abs(values[nearest]),
    )
    for field, mask in (
        ("first_negative", least[-1]), ("first_tie", least[0]), ("first_positive", least[1]),
        ("strict_reversal", reverse), ("nearest", nearest), ("nearest_effective", changed),
    ):
        row.update(witness(field, mask, values, masks))
    return row


def effect_tables(masks, accruals, wealth):
    effects, signs = [], []
    for metric, series in (("W_EFFECT", wealth), ("RIGHTS_EFFECT", accruals)):
        for later, earlier in CONTRASTS:
            by_model = {
                model: vector_difference(series[model, later], series[model, earlier])
                for model in MODELS
            }
            entities = [(m, None, v) for m, v in by_model.items()] + [
                (None, f"{left}-{right}", vector_difference(by_model[left], by_model[right]))
                for left, right in PAIRS
            ]
            for model, pair, values in entities:
                key = dict(scope=SCOPE, metric=metric, contrast=f"{later}-{earlier}", model=model, pair=pair)
                effects.append(dict(
                    **key, base_micro=values[0], pay_delay_only_micro=values[0],
                    all_new_excluded_micro=values[-1], masks=len(masks), **extrema(values, masks),
                ))
                signs.append(dict(**key, **sign_report(values, masks)))

    for left, right in PAIRS:
        values = vector_difference(wealth[left, "FULL"], wealth[right, "FULL"])
        signs.append(dict(scope=SCOPE, metric="FULL_W_GAP", contrast="FULL", model=None,
                          pair=f"{left}-{right}", **sign_report(values, masks)))
    return effects, signs


def ranking(values):
    groups = []
    for model in sorted(MODELS, key=lambda m: (-values[m], m)):
        if groups and values[groups[-1][0]] == values[model]:
            groups[-1].append(model)
        else:
            groups.append([model])
    return tuple(tuple(group) for group in groups)


def order_text(rank):
    return ">".join("=".join(group) for group in rank)


def order_report(masks, wealth):
    all_values = [{model: wealth[model, "FULL"][mask] for model in MODELS} for mask in range(len(masks))]
    baseline = all_values[0]
    base_order = ranking(baseline)
    pair_values = {
        f"{left}-{right}": vector_difference(wealth[left, "FULL"], wealth[right, "FULL"])
        for left, right in PAIRS
    }
    orders = defaultdict(list)
    changed, ties, any_reversal, all_reversed, leaders = [], [], [], [], []
    for mask, levels in enumerate(all_values):
        order = ranking(levels)
        orders[order].append(mask)
        if order != base_order:
            changed.append(mask)
        if any(len(group) > 1 for group in order):
            ties.append(mask)
        opposite = [v[0] * v[mask] < 0 for v in pair_values.values()]
        if any(opposite):
            any_reversal.append(mask)
        if all(opposite):
            all_reversed.append(mask)
        if len(order[0]) == 1 and order[0] != base_order[0]:
            leaders.append(mask)

    def proof(matched):
        minimum = min(matched, key=lambda m: preference(m, masks), default=None)
        return dict(
            masks=len(matched), status="FOUND" if minimum is not None else "IMPOSSIBLE",
            witness=None if minimum is None else dict(
                mask=minimum, excluded_count=len(masks[minimum]), excluded_keys=list(masks[minimum]),
                full_w_micro=all_values[minimum],
            ),
        )

    nearest = min(
        (abs(gap), *preference(mask, masks), pair, gap)
        for pair, values in pair_values.items()
        for mask, gap in enumerate(values)
    )
    distance, _, mask, pair, gap = nearest
    return dict(
        scope=SCOPE, from_date=BEGIN, to_date=END, masks=len(masks), base_order=order_text(base_order),
        base_full_w_micro=baseline,
        reachable_orders=[dict(order=order_text(order), **proof(orders[order])) for order in sorted(orders)],
        any_order_change=proof(changed), any_tie=proof(ties), any_pair_reversal=proof(any_reversal),
        full_reversal=proof(all_reversed), different_unique_leader=proof(leaders),
        nearest_to_tie=dict(pair=pair, distance_micro=distance, signed_gap_micro=gap, mask=mask,
                            excluded_keys=list(masks[mask]), full_w_micro=all_values[mask]),
    )


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = Sources(args.root)
    positions = load_positions(sources)
    panel = load_levels(sources)
    claims = load_claims(sources, positions)
    levels, cash = book_closings(claims, positions, panel)
    masks, accruals, wealth, keys = basis(claims, positions, levels)
    effects, signs = effect_tables(masks, accruals, wealth)

    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, rows in (
        ("rights", rights_details(claims, positions)), ("cash", cash), ("event_keys", keys),
        ("effects", effects), ("signs", signs),
    ):
        write_csv(args.output / f"{name}.csv", rows)
    write_json(args.output / "order.json", order_report(masks, wealth))
    write_json(args.output / "status.json", dict(
        scope=SCOPE, base_sha=BASE_SHA, real_transition="STOP", S09_M2="STOP", annual_slots_not_granted=72,
        market_coverage="UNKNOWN", actual_execution="UNKNOWN", actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
        comparison="CONDITIONAL_FIXED_TRADES",
    ))


if __name__ == "__main__":
    main()
