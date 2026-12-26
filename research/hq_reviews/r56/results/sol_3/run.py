"""Денежные статьи, права и частичное признание при условном выходе R56."""

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "ef92c6c694ea962311bb32f1edb5d877db5add13"
HERE = Path(__file__).resolve().parent
R56 = "research/hq_reviews/r56/inputs"
SCOPE = "PREFIX_R25_R33"
CLOSE = "2020-02-28"
LAST_EXECUTION = "2020-02-03"
MODELS = ("B", "H", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FEES = (0, 3, 5, 10, 25, 50)
PAR = 10_000


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}. Результат UNKNOWN")


def load_tables(root):
    contents = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split()
        path = Path(relative)
        require(path.parent.as_posix() == R56, f"путь вне передачи {relative}")
        try:
            body = (root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"STOP: недоступен вход {relative}. Результат UNKNOWN") from error
        require(hashlib.sha256(body).hexdigest() == expected, f"хеш входа {relative}")
        contents[path.stem] = body
    return {
        name: list(csv.DictReader(io.StringIO(contents[name].decode("utf-8-sig"), newline="")))
        for name in ("daily", "trades", "terminal", "claims")
    }


class Holding(NamedTuple):
    symbol: str
    shares: int
    cents: int


class Claim(NamedTuple):
    model: str
    sid: str
    ex: str
    key: str
    shares: int
    amount: int


class Book(NamedTuple):
    cash: int
    proceeds: int
    claims: int
    mark: int
    exit_cost: int
    status: str

    def value(self, x, y):
        return self.cash + x * self.proceeds + y * self.claims


def combined_status(*books):
    return "PRO_FORMA" if any(book.status == "PRO_FORMA" for book in books) else "FIXED"


def load_positions(tables):
    positions, common = {}, {}
    for row in tables["terminal"]:
        model, sid = row["model"], row["security_id"]
        key = model, sid
        item = Holding(row["symbol"], int(row["shares"]), int(row["cents"]))
        require(row["date"] == CLOSE and row["scope"] == SCOPE and model in MODELS and key not in positions
                and item.shares > 0 and item.cents > 0, f"конечная позиция {key}")
        require(common.setdefault(sid, (item.symbol, item.cents)) == (item.symbol, item.cents), f"общая отметка {sid}")
        positions[key] = item
    require(len(positions) == 30 and len(common) == 11, "30 положительных остатков по 11 выпускам")

    prior, sold, keys = defaultdict(int), set(), set()
    for row in sorted(tables["trades"], key=lambda r: (r["execution"], r["model"], r["security_id"])):
        key = row["model"], row["security_id"]
        date = row["execution"]
        old, change, price, fee = (int(row[k]) for k in ("held", "signed_qty", "price_cents", "commission_micro"))
        require(row["scope"] == SCOPE and key[0] in MODELS and (*key, date) not in keys
                and date in ("2020-01-02", LAST_EXECUTION) and old == prior[key] and change != 0
                and price > 0 and fee == 3 * abs(change) * price and old + change >= 0, f"условное исполнение {key}/{date}")
        keys.add((*key, date))
        prior[key] += change
        if change < 0 and old + change == 0:
            sold.add(key)
    require(len(keys) == 64 and {k: q for k, q in prior.items() if q > 0} ==
            {k: holding.shares for k, holding in positions.items()}, "сверка условных исполнений и остатков")
    return positions, sold


def load_claims(tables, positions):
    claims = {}
    for row in tables["claims"]:
        model, sid, ex, key = row["model"], row["security_id"], row["ex"], row["event_key"]
        shares, amount = int(row["quantity_before"]), int(row["open_at_end_micro"])
        held = positions.get((model, sid))
        require(
            model in MODELS and row["scope"] == SCOPE and LAST_EXECUTION < ex <= CLOSE and key == f"{ex}/{sid}"
            and (model, key) not in claims and shares == (held.shares if held else 0)
            and amount >= 0 and (shares > 0 or amount == 0)
            and row["actual_credit"] == row["actual_spendability"] == "UNKNOWN", f"открытое право {model}/{key}",
        )
        claims[model, key] = Claim(model, sid, ex, key, shares, amount)
    events = tuple(sorted({key for _, key in claims}))
    require(len(events) == 6 and len(claims) == 18, "18 прав по шести общим событиям")
    return claims, events


def terminal_books(tables, positions, claims):
    units = {m: sum(p.shares * p.cents for (model, _), p in positions.items() if model == m) for m in MODELS}
    rights = {m: sum(c.amount for c in claims.values() if c.model == m) for m in MODELS}
    books = {}
    for row in tables["daily"]:
        if row["date"] != CLOSE:
            continue
        model, fee = row["model"], int(row["fee_bp"])
        key = fee, model
        require(row["scope"] == SCOPE and model in MODELS and fee in FEES and key not in books
                and row["status"] in ("FIXED", "PRO_FORMA"), f"конечный уровень {key}")
        cash, pending, claimed, equity, nav = (int(row[k]) for k in ("cash_micro", "pending_micro", "rights_micro",
                                                                  "equity_micro", "nav_micro"))
        require(pending == 0 and claimed == rights[model] and equity == PAR * units[model]
                and nav == cash + claimed + equity, f"баланс до оценки выхода {key}")
        proceeds = (PAR - fee) * units[model]
        book = Book(cash, proceeds, claimed, nav, fee * units[model], row["status"])
        require(book.value(1, 1) == nav - book.exit_cost, f"баланс оценки выхода {key}")
        books[key] = book
    require(len(books) == 18, "18 конечных уровней")
    return books


def funds_tables(books, claims):
    counts = {m: sum(c.amount == 0 for c in claims.values() if c.model == m) for m in MODELS}
    funds, gaps = [], []
    for fee in FEES:
        for model in MODELS:
            b = books[fee, model]
            funds.append(dict(
                scope=SCOPE, model=model, fee_bp=fee, status=b.status, valuation="CONDITIONAL_EXIT",
                cash_micro=b.cash, proceeds_micro=b.proceeds, claims_micro=b.claims, value_micro=b.value(1, 1),
                zero_count=counts[model], cash_plus_proceeds_micro=b.value(1, 0), mark_micro=b.mark,
                exit_cost_micro=b.exit_cost, drop_all_at_exit_delta_value_micro=-b.claims,
                early_move_delta_available_micro=b.claims, early_move_delta_value_micro=0,
                early_duplicate_delta_value_micro=b.claims, actual_spendability="UNKNOWN",
            ))
        for left, right in PAIRS:
            a, b = books[fee, left], books[fee, right]
            gaps.append(dict(
                scope=SCOPE, pair=f"{left}-{right}", fee_bp=fee, status=combined_status(a, b),
                cash_gap_micro=a.cash - b.cash, proceeds_contribution_micro=a.proceeds - b.proceeds,
                cash_plus_proceeds_gap_micro=a.value(1, 0) - b.value(1, 0), claims_contribution_micro=a.claims - b.claims,
                full_gap_micro=a.value(1, 1) - b.value(1, 1), mark_gap_micro=a.mark - b.mark,
                exit_cost_contribution_micro=b.exit_cost - a.exit_cost,
            ))
    return funds, gaps


def claim_links(claims, positions, sold):
    symbols = {sid: holding.symbol for (_, sid), holding in positions.items()}
    rows = []
    for c in sorted(claims.values(), key=lambda c: (c.model, c.key)):
        key = c.model, c.sid
        holding = positions.get(key)
        presence = "HELD" if holding else "PRIOR_FULL_SALE" if key in sold else "NO_POSITION_IN_PREFIX"
        rows.append(dict(
            scope=SCOPE, model=c.model, security_id=c.sid, symbol=symbols.get(c.sid),
            ex=c.ex, event_key=c.key, shares_at_ex=c.shares, terminal_shares=holding.shares if holding else 0,
            holding_status=presence, claims_micro=c.amount, zero_amount=c.amount == 0,
            hypothetical_drop_prior_sale_delta_micro=-c.amount if presence == "PRIOR_FULL_SALE" else 0,
            hypothetical_drop_on_exit_delta_micro=-c.amount,
            hypothetical_early_credit_cash_delta_micro=c.amount, hypothetical_early_credit_claims_delta_micro=-c.amount,
            actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
        ))
    return rows


def valuation_tables(books, claims, events):
    from geometry import Form, boundary_rows, edge_rows, pair_forms, polygon_rows, subset_tables

    regions, equalities, edges, subsets, switches, envelopes = [], [], [], [], [], []
    for fee in FEES:
        active = {m: books[fee, m] for m in MODELS}
        forms = {m: Form(b.cash, b.proceeds, b.claims) for m, b in active.items()}
        joint = dict(scope=SCOPE, model="JOINT", fee_bp=fee, status=combined_status(*active.values()))
        cells = polygon_rows(forms)
        require(sum(cell["area"] for cell in cells) == 1, f"полное покрытие площадей {fee}")
        regions.extend(dict(**joint, **row) for row in cells)
        edges.extend(dict(**joint, **row) for row in edge_rows(forms, PAIRS))
        by_pair = {
            f"{left}-{right}": dict(scope=SCOPE, fee_bp=fee, status=combined_status(active[left], active[right]))
            for left, right in PAIRS
        }
        equalities.extend(dict(**by_pair[row["pair"]], **row) for row in boundary_rows(forms, PAIRS))
        lines = pair_forms(forms, PAIRS)
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            base = dict(**by_pair[pair], pair=pair)
            effects = tuple(claims[left, e].amount - claims[right, e].amount for e in events)
            cuts, examples, totals = subset_tables(lines[pair], events, effects)
            subsets.extend(dict(**base, **row) for row in cuts)
            switches.extend(dict(**base, **row) for row in examples)
            envelopes.append(dict(**base, **totals))
    return regions, equalities, edges, subsets, switches, envelopes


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
    from figure import write_figure

    tables = load_tables(args.root)
    positions, sold = load_positions(tables)
    claims, events = load_claims(tables, positions)
    books = terminal_books(tables, positions, claims)
    funds, gaps = funds_tables(books, claims)
    regions, boundaries, edges, subsets, switches, envelopes = valuation_tables(books, claims, events)
    event_rows = [
        dict(scope=SCOPE, bit_index0=bit, event_key=key,
             **{f"{model}_claims_micro": claims[model, key].amount for model in MODELS},
             zero_in_all_books=all(claims[m, key].amount == 0 for m in MODELS))
        for bit, key in enumerate(events)
    ]
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, records in (
        ("funds", funds), ("pair_funds", gaps), ("claims_link", claim_links(claims, positions, sold)),
        ("regions", regions), ("equalities", boundaries), ("edges", edges),
        ("event_keys", event_rows), ("subset_intervals", subsets), ("subset_switches", switches),
        ("right_envelopes", envelopes),
    ):
        write_csv(args.output / f"{name}.csv", records)
    write_figure(args.output / "recognition.svg", {m: books[10, m] for m in MODELS})
    status = dict(
        scope=SCOPE, base_sha=BASE_SHA, valuation_date=CLOSE, valuation="CONDITIONAL_EXIT",
        submission="STOP", real_transition="STOP", S09_M2="STOP", annual_slots_not_granted=72,
        actual_execution="UNKNOWN", actual_sale_receipt="UNKNOWN", actual_rights_credit="UNKNOWN",
        actual_spendability="UNKNOWN", settlement_dates="UNKNOWN",
    )
    (args.output / "status.json").write_text(json.dumps(status, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
