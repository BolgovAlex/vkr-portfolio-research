"""Совместная сверка опубликованных проводок TEST без вызова модели."""

import csv
import gzip
import json
import subprocess
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
from pathlib import Path

P = Path(__file__).resolve().parents[1]
OUT = P / "results"
CHAINS = list(product("HBM", ("0", "1", "2", "ALL")))
COSTS = "orders fills gross mark_value fee slippage".split()
CASH = "opening reserve paid cash earned sales claims nav nav_after".split()


def require(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        for row in reader:
            require(
                None not in row and None not in row.values(),
                (path.name, reader.line_num),
            )
            yield row


def index(rows, size, more=None):
    result = {}
    for row in rows:
        key = (row["model"], row["budget"])
        if more:
            key += (int(row[more]),)
        require(key not in result, ("дубль", key))
        result[key] = row
    require(len(result) == size, ("мощность", size, len(result)))
    return result


def table(role, name, size=12, more=None):
    return index(read(OUT / role / "output" / (name + ".csv")), size, more)


def equal(row, key, **values):
    for name, value in values.items():
        require(str(value) == row[name], (key, name, row[name], value))


def fraction_ok(text, expected, key):
    require(abs(Fraction(text) - expected) <= Fraction(1, 2 * 10**18), key)


def risk(chain, rows, blocks, paths):
    losses = []
    for b in range(50):
        key = (*chain, b)
        segment = rows[12 * b : 12 * b + 12]
        base = int(segment[0]["nav"])
        end = int(segment[-1]["nav_after"])
        peak = base
        drop = Fraction(0)
        for row in segment:
            level = int(row["nav_after"])
            peak = max(peak, level)
            drop = max(drop, Fraction(peak - level, peak))
        loss = Fraction(base - end, base)
        losses.append(loss)
        block = blocks[key]
        equal(
            block,
            key,
            nav_start=base,
            nav_end=end,
            first_step=12 * b,
            last_step=12 * b + 11,
        )
        fraction_ok(block["loss"], loss, (key, "потеря"))
        fraction_ok(block["drawdown"], drop, (key, "просадка"))
    losses.sort()
    row = paths[chain]
    tail = sum(losses[-5:]) / 5
    equal(
        row,
        chain,
        nav_start=rows[0]["nav"],
        nav_end=rows[-1]["nav_after"],
        negative_blocks=sum(v > 0 for v in losses),
    )
    fraction_ok(row["tail_loss"], tail, (*chain, "хвост"))
    fraction_ok(row["loss_p90"], losses[44], (*chain, "квантиль"))
    return row["tail_loss"]


def margins(row, phase, nav, values, key):
    equal(
        row,
        key,
        **{
            phase + "80": 8 * nav - 10 * sum(values),
            phase + "10": nav - 10 * max(values, default=0),
        },
    )
    return min(int(row[phase + s]) for s in ("80", "10")) < 0


def check_step(key, row, orders, old, prior, cash, cost):
    opening, divs, receipts = prior
    account = opening + divs + receipts
    submitted = Counter()
    invested = {}
    required = confirmed = 0
    before, trade, close = [], [], []
    stopped = row["action"] == "STOP"
    require(row["action"] in ("FULL", "CUT", "STOP"), key)
    require(set(old) == {k for k, o in orders.items() if int(o["old"])}, key)
    require(sum(int(o["selected"]) for o in orders.values()) == 8, key)
    for k, o in orders.items():
        a = (key, k)
        q, p, prior_q, mark, final, initial, allowed, sent, filled, units = (
            int(o[s])
            for s in (
                "after",
                "close",
                "old",
                "mark",
                "target",
                "initial",
                "conditional",
                "sent",
                "filled",
                "units",
            )
        )
        require(
            (int(o["selected"]) or prior_q > 0)
            and min(q, prior_q, final, units) >= 0
            and min(mark, p) > 0,
            a,
        )
        if prior_q:
            require(old[k] == (prior_q, mark), a)
        if initial < 0:
            require(initial == allowed == final - prior_q == sent, a)
        else:
            require(0 <= allowed <= initial <= final - prior_q, a)
            require(sent == (allowed if row["gate"] == "ADMITTED" else 0), a)
            if stopped:
                require(allowed == 0, a)
        require(o["required"] in (("",) if stopped else ("0", "1")), a)
        if o["required"] == "1":
            require(initial < 0, a)
            required += 1
            confirmed += filled == initial
        limit = mark + mark // 1000 * (1 if initial > 0 else -1)
        if initial:
            equal(o, a, limit=limit)
        else:
            require(o["limit"] == "", a)
        for field, n in (
            ("initial_reserve", initial),
            ("conditional_reserve", allowed),
            ("reserve", sent),
        ):
            submitted[field] += max(n, 0) * limit * 10003
        require(bool(sent) == bool(o["price"]), a)
        price = int(o["price"] or 0)
        if sent:
            require(price > 0, a)
        require(
            filled == (sent if sent * (price - limit) <= 0 else 0)
            and q == prior_q + filled,
            a,
        )
        sale = max(-filled, 0) * price * 9997
        equal(o, a, dividend=prior_q * units, sale=sale)
        submitted.update(
            dict(
                orders=int(bool(sent)),
                fills=int(bool(filled)),
                gross=abs(filled) * price * 10000,
                mark_value=abs(filled) * mark * 10000,
                slippage=filled * (price - mark) * 10000,
                fee=abs(filled) * price * 3,
                earned=prior_q * units,
                sales=sale,
                paid=max(filled, 0) * price * 10003,
            )
        )
        before.append(prior_q * mark * 10000)
        trade.append(q * mark * 10000)
        close.append(q * p * 10000)
        if q:
            invested[k] = (q, p)
    if stopped:
        submitted["conditional_reserve"] = ""
        equal(row, key, required="", confirmed="", guarantee80="", guarantee10="")
    else:
        equal(row, key, required=required, confirmed=confirmed)
        require(key[1] == "ALL" or required <= int(key[1]), key)
        require(
            (row["action"] == "FULL")
            == (submitted["initial_reserve"] == submitted["conditional_reserve"]),
            key,
        )
    gate = (
        "NO_GUARANTEE"
        if stopped
        else "SALE_FAILED"
        if confirmed < required
        else "ADMITTED"
    )
    free = account - submitted["paid"]
    claims = submitted["sales"] + submitted["earned"]
    nav = account + sum(before)
    value = free + claims + sum(close)
    equal(
        row,
        key,
        **submitted,
        opening=account,
        cash=free,
        claims=claims,
        nav=nav,
        nav_after=value,
        gate=gate,
        revaluation=sum(close) - sum(trade),
    )
    require(
        submitted["paid"]
        <= submitted["reserve"]
        <= submitted["initial_reserve"]
        <= account,
        key,
    )
    equal(
        cash,
        key,
        **{n: row[n] for n in CASH},
        previous_cash_micro=opening,
        released_dividends_micro=divs,
        released_sales_micro=receipts,
        gate=gate,
        rows=len(orders),
    )
    equal(
        cost,
        key,
        **{n: row[n] for n in COSTS},
        nav=nav,
        gate=gate,
        total_cost=submitted["fee"] + submitted["slippage"],
    )
    margins(row, "old", nav, before, key)
    breached = margins(
        row, "before_rights", free + submitted["sales"] + sum(trade), trade, key
    )
    new = margins(row, "trade", free + claims + sum(trade), trade, key)
    last = margins(row, "close", value, close, key)
    passed = gate == "ADMITTED"
    if passed:
        for cap in ("80", "10"):
            require(
                int(row["before_rights" + cap]) >= int(row["guarantee" + cap]) >= 0, key
            )
    stats = Counter(
        admitted=passed,
        failed=gate == "SALE_FAILED",
        unguaranteed=stopped,
        breach_before_rights=breached,
        breach_trade=new,
        breach_close=last,
        breach_admitted_before=passed and breached,
        breach_admitted_close=passed and last,
    )
    return invested, (free, submitted["earned"], submitted["sales"]), stats


def demo(ledger):
    args = [
        sys.executable,
        "-I",
        "-B",
        str(OUT / "sol_2/show.py"),
        "--model",
        "H",
        "--budget",
        "1",
        "--step",
        "32",
        "--json",
    ]
    shown = json.loads(subprocess.check_output(args, cwd=P.parents[2]))
    require(
        shown == json.loads((OUT / "sol_2/output/h_1_32.json").read_text()),
        "пример JSON",
    )
    now = ledger["H", "1", 32]
    nxt = ledger["H", "1", 33]
    require(shown["result"]["gate"] == now["gate"] == "SALE_FAILED", "пример срыва")
    require(
        shown["next"]["opening"] == int(nxt["opening"])
        and shown["next"]["nav"] == int(nxt["nav"]),
        "переход 32-33",
    )


def write(path, rows):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(dest):
    ledger = index(read(P / "shared/ledger.csv"), 7200, "step")
    orders = defaultdict(dict)
    with gzip.open(P / "shared/orders.csv.gz", "rt", newline="") as f:
        for o in csv.DictReader(f):
            key = o["model"], o["budget"], int(o["step"])
            require(key in ledger and o["key"] not in orders[key], key)
            orders[key][o["key"]] = o
    blocks = table("astra", "blocks", 750, "block")
    paths = table("astra", "paths", 15)
    limits = table("sol_1", "limits")
    accounts = table("sol_2", "accounts")
    rights = table("sol_3", "states", 7200, "step")
    claims = table("sol_3", "claims")
    costs = table("sol_4", "costs")
    executions = table("sol_4", "steps", 7200, "step")
    previous = index(
        (dict(r, budget="PREVIOUS") for r in read(P / "shared/previous.csv")),
        1800,
        "step",
    )
    summaries = []
    for m in "HBM":
        rows = [previous[m, "PREVIOUS", s] for s in range(600)]
        risk((m, "PREVIOUS"), rows, blocks, paths)
    for chain in CHAINS:
        model, budget = chain
        prior = (100_000_000_000, 0, 0)
        old = {}
        counts = Counter()
        values = Counter()
        rows = []
        for t in range(600):
            key = (*chain, t)
            r = ledger[key]
            old, prior, stats = check_step(
                key, r, orders[key], old, prior, rights[key], executions[key]
            )
            counts.update(stats)
            values.update(
                {s: int(r[s]) for s in COSTS + ["earned", "sales", "revaluation"]}
            )
            rows.append(r)
        equal(limits[chain], chain, steps=len(rows), **counts)
        equal(
            accounts[chain],
            chain,
            final_nav=r["nav_after"],
            final_cash=prior[0],
            final_claims=prior[1] + prior[2],
            final_stock=sum(q * p * 10000 for q, p in old.values()),
            links=599,
        )
        equal(
            claims[chain],
            chain,
            dividends=values["earned"],
            sales=values["sales"],
            released_dividends=values["earned"] - prior[1],
            released_sales=values["sales"] - prior[2],
            end_dividends=prior[1],
            end_sales=prior[2],
        )
        equal(costs[chain], chain, **{n: values[n] for n in COSTS})
        fee = values["fee"] + values["slippage"]
        tail = risk(chain, rows, blocks, paths)
        base = [previous[model, "PREVIOUS", t] for t in range(600)]
        delta = int(r["nav_after"]) - int(base[-1]["nav_after"])
        changes = {
            name: values[name] - sum(int(x[name]) for x in base)
            for name in ("earned", "revaluation", "fee", "slippage")
        }
        require(
            delta
            == changes["revaluation"]
            + changes["earned"]
            - changes["fee"]
            - changes["slippage"],
            chain,
        )
        summaries.append(
            dict(
                model=model,
                budget=budget,
                **counts,
                **values,
                total_cost=fee,
                nav_end=r["nav_after"],
                tail_loss=tail,
                vs_previous=delta,
                **{"delta_" + n: v for n, v in changes.items()},
            )
        )
    demo(ledger)
    dest.mkdir()
    write(dest / "chains.csv", summaries)
    print(
        "MATCH R109",
        len(ledger),
        "переходов,",
        sum(map(len, orders.values())),
        "строк,",
        len(blocks),
        "блоков с учетом NEXT",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
