"""Independent exact endpoint and threshold audit for R17/N4"""

import csv
from collections import Counter, defaultdict
from fractions import Fraction as Q
import hashlib
import io
from itertools import product
import json
import runpy
from math import lcm
from unittest.mock import patch
from pathlib import Path
import sys


FEE = Q(3, 10000)
RISK = Q(4, 5)
NAME = Q(1, 10)
ZERO = Q(0)
PINS = {
    "packets.csv": "ba85a2dfc7ef3d049f5d2ec78718fc641b7916cc62c3c3f61d939eacf08bb635",
    "limits.csv": "37e335183f02e5e46b352c666a85312f580550f9cf02a331046a2f797a980a65",
    "observed.csv": "486e7d5b447ccf99d188719c0edac44a3a2e2f5b619fa1d24e80faa9fa189fec",
}


def pinned_rows(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[path.name]:
        raise ValueError(f"SHA-256 mismatch before rows: {path.name}")
    return list(csv.DictReader(data.decode().splitlines()))


def full(nav, rows, qty, fill, fee=FEE):
    loss = sum(d * (a - p) + fee * abs(d) * a for (_, _, p, _), d, a in zip(rows, qty, fill, strict=True))
    gross = nav - loss
    equity = [p * (n + d) for (_, n, p, _), d in zip(rows, qty, strict=True)]
    return RISK * gross - sum(equity), *(NAME * gross - val for val in equity)


def check_box(nav, cash, rows, prices):
    """Integer-scaled direct accounting. The argument is a cap on each signed fill."""
    units = []
    for (_, n, p, sent), a in zip(rows, prices, strict=True):
        loss = (a - p if sent >= 0 else p - a) + FEE * a
        assert loss >= 0
        if sent < 0:
            assert loss < p
        units.append((p * n, p, loss, a * (1 + FEE)))
    denom = lcm(*(x.denominator for v, p, c, debit in units
                  for x in (v, p, c, debit, RISK*c, NAME*c)),
                nav.denominator, cash.denominator, (nav * RISK).denominator, (nav * NAME).denominator)
    u = [(int(v * denom), int(p * denom), int(c * denom), int(debit * denom))
         for v, p, c, debit in units]
    initial_equity = sum(v for v, *_ in u)
    nav = int(nav * denom)
    cash = int(cash * denom)

    def evaluated(qty):
        fee_buy = debit_buy = buy_value = fee_sale = 0
        for (_, p, c, debit), d in zip(u, qty, strict=True):
            if d > 0:
                fee_buy += c * d
                debit_buy += debit * d
                buy_value += p * d
            elif d < 0:
                fee_sale -= c * d
        shares = [n + min(d, 0) for (_, n, _, _), d in zip(rows, qty, strict=True)]
        gross = nav - fee_buy - fee_sale
        raw_total_slack = 4 * (nav - fee_buy) - 5 * (initial_equity + buy_value)
        name_slacks = [gross + (-d * c if d < 0 else 0) - 10 * (v + p * max(d, 0))
                       for (v, p, c, _), d in zip(u, qty, strict=True)]
        return cash - debit_buy, min(shares), gross, raw_total_slack, name_slacks

    def summary(qty):
        settled, short, gross, total, name = evaluated(qty)
        return (Q(settled, denom), short, Q(gross, denom),
                Q(total, 5 * denom), tuple(Q(x, 10 * denom) for x in name))

    return evaluated, summary


def controls():
    nav, cash = Q("100.003"), Q("100.003")
    rows = (("A", 0, Q(10), 3),)
    result = boundaries(nav, cash, rows, (Q(10),))
    check = result["strict"]
    assert check["first_bad"] == Q(2, 3) and check["last_left"] == Q(1, 3)
    assert check["last_quantities"] == (1,) and check["last_box"][4][0] == 0

    rows = (("A", 1, Q(10), 0), ("B", 1, Q(5), -1))
    result = boundaries(Q(100), Q(85), rows, (Q(10), Q(5)))
    assert result["strict"]["status"] == result["weak"]["status"] == "sales_only"
    assert result["strict"]["bad_box"][4][0] == -Q("0.00015")
    assert full(Q(100), rows, (0, -1), (Q(10), Q(5)), fee=ZERO)[1] == 0

    rows = (("A", 1, Q(12), -1), ("B", 0, Q(1), 1))
    prices = (Q(12), Q(1))
    assert min(full(Q(100), rows, (-1, 1), prices)) >= 0
    assert min(full(Q(100), rows, (0, 0), prices)) == -2
    assert boundaries(Q(100), Q(88), rows, prices)["strict"]["status"] == "start"

    rows = (("A", 0, Q(4), 2),)
    result = boundaries(Q(100), Q(6), rows, (Q(4),))
    check = result["strict"]
    assert check["first_bad"] == 1 and check["bad_box"][0] < 0
    assert check["bad_box"][3] >= 0 and min(check["bad_box"][4]) >= 0

    rows = (("A", 1, Q(12), 0),)
    result = boundaries(Q(100), Q(88), rows, (Q(12),))
    assert result["strict"]["status"] == "start" and result["weak"]["status"] == "full"

    rows = (("A", 1, Q(5), -2),)
    result = boundaries(Q(100), Q(95), rows, (Q(5),))
    assert result["strict"]["bad_box"][1] == -1

    rows = (("A", 0, Q(3), 4), ("B", 0, Q(4), 2), ("C", 1, Q(6), -1))
    prices = (Q("3.15"), Q("4.20"), Q("5.70"))
    ev, box = check_box(Q(104), Q(98), rows, prices)
    for alpha in (Q(0), Q(1, 4), Q(1, 2), Q(3, 4), Q(1)):
        caps = tuple(min(q, 0) + max(q, 0) * alpha for _, _, _, q in rows)
        qty = tuple(int(q) for q in caps)
        choices = [range(min(0, d), max(0, d) + 1) for d in qty]
        all_masks = [full(Q(104), rows, candidate, prices) for candidate in product(*choices)]
        assert (box(qty)[3], *box(qty)[4]) == tuple(map(min, zip(*all_masks, strict=True)))


def boundaries(nav, cash, rows, prices):
    evaluate, summary = check_box(nav, cash, rows, prices)
    q = tuple(row[3] for row in rows)
    b = sorted({ZERO, Q(1)} | {Q(k, d) for d in q if d > 0 for k in range(1, d + 1)})
    before = evaluate((0,) * len(rows))
    sums = {}
    seen_bad = dict(strict=False, weak=False)
    for a in b:
        caps = tuple(d if d <= 0 else int(a * d) for d in q)
        settled, short, gross, equity, names = evaluate(caps)
        checks = {
            "strict": settled >= 0 and short >= 0 and gross > 0 and equity >= 0 and min(names) >= 0,
            "weak": settled >= 0 and short >= 0 and gross > 0 and equity >= min(0, before[3])
                    and all(slack >= min(0, initial) for slack, initial in zip(names, before[4], strict=True)),
        }
        for policy, ok in checks.items():
            value = sums.setdefault(policy, {"last_quantities": None})
            if ok:
                assert not seen_bad[policy], "nonmonotone result"
                value["last_quantities"] = caps
            elif not seen_bad[policy]:
                seen_bad[policy] = True
                value["first_bad"] = a
                value["bad_quantities"] = caps
                value["bad_box"] = summary(caps)
    for policy, value in sums.items():
        last = value["last_quantities"]
        if last is None:
            value["status"] = "start" if (policy == "strict" and (before[3] < 0 or min(before[4]) < 0)) else "sales_only"
        else:
            value["status"] = "reduced" if seen_bad[policy] else "full"
            value["last_left"] = max((Q(n, d) for n, d in zip(last, q, strict=True) if d > 0), default=ZERO)
            value["last_box"] = summary(last)
    return {**sums, "jumps": len(b) - 1}


def run(root):
    q = root / "research/hq_reviews/r17"
    packets, limits, observed = [pinned_rows(q / p) for p in PINS]
    groups, hq_state = defaultdict(list), defaultdict(dict)
    for row in packets:
        groups[row["model"], row["signal"], row["rule"]].append(row)
    for row in limits:
        hq_state[row["model"], row["signal"], row["rule"]][row["scenario"]] = row
    assert len(groups) == len(hq_state) == 48
    output = {}
    for key, group in sorted(groups.items()):
        group.sort(key=lambda r:r["security_id"])
        assert len({r["security_id"] for r in group}) == len(group)
        state = hq_state[key]
        start = state["start"]
        nav, cash = Q(start["nav_usd"]), Q(start["cash_usd"])
        rows = tuple((r["security_id"], int(r["held"]), Q(r["mark"]), int(r["sent"])) for r in group)
        mark = tuple(r[2] for r in rows)
        limit = tuple(Q(r["limit"]) if r["limit"] else p for r, p in zip(group, mark, strict=True))
        qty = tuple(r[3] for r in rows)
        reserve = sum(d * a * (1 + FEE) for d, a in zip(qty, limit, strict=True) if d > 0)
        assert reserve == Q(start["sent_reserve_usd"]) <= cash
        start_slacks = full(nav, rows, (0,) * len(rows), mark)
        assert start_slacks[0] == Q(start["risky_slack_usd"]) and min(start_slacks[1:]) == Q(start["name_slack_usd"])
        for regime, prices in (("mark", mark), ("limit", limit)):
            _, box = check_box(nav, cash, rows, prices)
            worst = box(qty)
            signed = full(nav, rows, qty, prices)
            for reference, equity, names in ((state["box_" + regime], worst[3], worst[4]),
                                              (state["full_" + regime], signed[0], signed[1:])):
                assert Q(reference["risky_slack_usd"]) == equity and Q(reference["name_slack_usd"]) == min(names)
                assert reference["tightest"] == next(r[0] for r, s in zip(rows, names, strict=True) if s == min(names))
                assert int(reference["violating_names"]) == sum(s < 0 for s in names)
            outcome = boundaries(nav, cash, rows, prices)
            output[key + (regime,)] = outcome

    key = ("B", "2020-11-30", "archive")
    control = hq_state[key]
    assert Q(control["start"]["cash_usd"]) == Q("31311.712126")
    assert Q(control["start"]["sent_reserve_usd"]) == Q("31023.324206")
    assert Q(control["box_mark"]["risky_slack_usd"]) == -Q("21896.1554744")
    actual, = [r for r in observed if r["model"] == "B" and r["signal"] == "2020-11-30"]
    assert actual["submitted"] == "12" and actual["unfilled"] == "0"
    assert Q(actual["total_slack_usd_exact"]) == Q("44099.69172") == Q(control["full_mark"]["risky_slack_usd"])
    return output



def check_author_boxes(root, published):
    here = root / "research/mop_dynamic_policy/robust_buy_reduction_n4"
    api = runpy.run_path(str(here / "bounds.py"))
    q = root / "research/hq_reviews/r17"
    groups = defaultdict(list)
    for row in pinned_rows(q / "packets.csv"):
        groups[row["model"], row["signal"], row["rule"]].append(row)
    states = {(r["model"], r["signal"], r["rule"]): r
              for r in pinned_rows(q / "limits.csv") if r["scenario"] == "start"}
    checked = 0
    for group, source in sorted(groups.items()):
        source.sort(key=lambda r:r["security_id"])
        rows = tuple((r["security_id"], int(r["held"]), Q(r["mark"]), int(r["sent"])) for r in source)
        mark = tuple(r[2] for r in rows)
        limits = tuple(Q(r["limit"]) if r["limit"] else p for r, p in zip(source, mark, strict=True))
        nav, cash = (Q(states[group][k]) for k in ("nav_usd", "cash_usd"))
        q = tuple(r[3] for r in rows)
        expected = sorted({ZERO, Q(1)} | {Q(k, d) for d in q if d > 0 for k in range(1, d + 1)})
        state = dict(nav=nav, cash=cash, rows=[dict(key=k, held=n, mark=p, sent=d, limit=a)
                     for (k, n, p, d), a in zip(rows, limits, strict=True)])
        for mode, prices in (("mark", mark), ("limit", limits)):
            box = api["Box"](state, mode)
            _, oracle = check_box(nav, cash, rows, prices)
            previous = tuple(min(0, d) for d in q)
            initial = oracle((0,) * len(rows))
            for alpha, row in zip(expected, box.steps(), strict=True):
                caps = tuple(min(0, d) + int(max(0, d) * alpha) for d in q)
                expected_changes = sum(a != b for a, b in zip(previous, caps, strict=True))
                assert (row.alpha, row.sizes, row.changed_buy_lines) == (alpha, tuple(map(abs, caps)), expected_changes), (group, mode, alpha)
                previous = caps
                cash_low, short_low, nav_low, slack, name = oracle(caps)
                lower_positions = tuple(n + min(0, d) for (_, n, _, _), d in zip(rows, caps, strict=True))
                assert min(lower_positions) == short_low
                assert row.slack == (cash_low, nav_low, slack, *name, *lower_positions), (group, mode, alpha)
                admissible = cash_low >= 0 and short_low >= 0 and nav_low > 0
                strict = admissible and slack >= 0 and min(name) >= 0
                weak = admissible and slack >= min(0, initial[3]) and all(v >= min(0, s) for v, s in zip(name, initial[4], strict=True))
                assert (not box.failures(row.slack, "strict"), not box.failures(row.slack, "no_deeper")) == (strict, weak), (group, mode, alpha)
                logged = published.pop((*group, mode, alpha))
                expected_log = (
                    expected_changes, sum(max(0, d) for d in caps),
                    cash_low, nav_low, slack, min(name), Q(short_low),
                    slack - min(0, initial[3]),
                    min(v - min(0, s) for v, s in zip(name, initial[4], strict=True)),
                    int(strict), int(weak),
                )
                assert tuple(Q(logged[key]) for key in JUMP_VALUES) == expected_log, (group, mode, alpha)
                checked += 1
    assert not published
    return checked



JUMP_VALUES = (
    "added_buy_lines", "total_buy_shares", "cash_min_usd", "nav_min_usd", "risky_slack_usd",
    "name_slack_usd", "minimum_inventory_shares", "weak_risky_margin_usd",
    "weak_name_margin_usd", "strict_ok", "weak_ok",
)


def rows_file(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def index(rows, columns):
    out = {tuple(r[k] for k in columns): r for r in rows}
    assert len(out) == len(rows)
    return out


def check_mask(mask, qty, rows, prices, initial, criterion, oracle, nav, cash):
    keys = [r[0] for r in rows]
    assert mask["signed_submission"] == {k: d for k, d in zip(keys, qty, strict=True) if d}
    cash_low, _, nav_low, risky, names = oracle(qty)
    low = {
        "cash": cash_low, "nav": nav_low, "risky": risky,
        **{"name/" + key: s for key, s in zip(keys, names, strict=True)},
        **{"short/" + key: n + min(d, 0) for (key, n, _, _), d in zip(rows, qty, strict=True)},
    }
    assert {k: Q(v) for k, v in mask["all_minimum_slacks"].items()} == low
    required = dict.fromkeys(low, ZERO)
    if criterion == "weak":
        required["risky"] = min(0, initial[3])
        required.update({"name/" + k: min(0, v) for k, v in zip(keys, initial[4], strict=True)})
    errors = {k for k, s in low.items() if s < required[k] or (k == "nav" and s == 0)}
    assert set(mask["failed_constraints"]) == errors
    witnessed = set()
    for rec in mask["witnesses"]:
        constraint = rec["constraint"]
        witnessed.add(constraint)
        assert rec["signed_execution"].keys() <= set(keys)
        fill = tuple(rec["signed_execution"].get(key, 0) for key in keys)
        assert all(min(0, d) <= x <= max(0, d) for x, d in zip(fill, qty, strict=True))
        fill_total, *fill_names = full(nav, rows, fill, prices)
        fee_buy = FEE * sum(max(0, d) * a for d, a in zip(fill, prices, strict=True))
        fee_sell = FEE * sum(max(0, -d) * a for d, a in zip(fill, prices, strict=True))
        price_loss = sum(d * (a - r[2]) for d, a, r in zip(fill, prices, rows, strict=True))
        remaining_cash = cash - (1 + FEE) * sum(max(0, d) * a for d, a in zip(fill, prices, strict=True))
        remaining_nav = nav - price_loss - fee_buy - fee_sell
        remaining_stock = sum((n + d) * p for (_, n, p, _), d in zip(rows, fill, strict=True))
        realized = {
            "cash": remaining_cash, "nav": remaining_nav, "risky": fill_total,
            **{"name/" + key: s for key, s in zip(keys, fill_names, strict=True)},
            **{"short/" + key: n + d for (key, n, _, _), d in zip(rows, fill, strict=True)},
        }
        assert realized[constraint] == Q(rec["slack"]) == low[constraint]
        assert Q(rec["required_slack"]) == required[constraint]
        assert (Q(rec["commission_on_buys"]), Q(rec["commission_on_sales"]),
                Q(rec["price_loss_at_frozen_marks"]), Q(rec["settled_cash_after_buys"]),
                Q(rec["nav_after_execution"]), Q(rec["total_stock_after"])) == (
                    fee_buy, fee_sell, price_loss, remaining_cash, remaining_nav, remaining_stock)
    assert errors <= witnessed and {"cash", "nav", "risky"} <= witnessed
    return errors


def check_published(root, results):
    folder = root / "research/mop_dynamic_policy/robust_buy_reduction_n4/results"
    receipt = json.loads((folder / "receipt.json").read_bytes())
    for name, sha in receipt["output_sha256"].items():
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == sha
    assert receipt["optimizer_calls"] == receipt["engine_calls"] == 0
    assert receipt["packets"] == 48 and receipt["packet_price_pairs"] == 96
    prefix = ("model", "signal", "rule")
    q = root / "research/hq_reviews/r17"
    sources = defaultdict(list)
    for row in pinned_rows(q / "packets.csv"):
        sources[tuple(row[k] for k in prefix)].append(row)
    starts = {tuple(r[k] for k in prefix): r
              for r in pinned_rows(q / "limits.csv") if r["scenario"] == "start"}
    reference = index(pinned_rows(q / "limits.csv"), (*prefix, "scenario"))
    published = index(rows_file(folder / "baseline.csv"), (*prefix, "scenario"))
    assert reference.keys() == published.keys()
    exact_text_fields = set((*prefix, "scenario", "tightest"))
    for key, row in published.items():
        assert row.keys() == reference[key].keys()
        assert all(v == reference[key][k] if k in exact_text_fields else Q(v) == Q(reference[key][k])
                   for k, v in row.items())

    frontier = index(rows_file(folder / "frontiers.csv"), (*prefix, "prices", "criterion"))
    audit = json.loads((folder / "witnesses.json").read_bytes())
    assert len(audit) == len(frontier) == 192
    statuses = {"full": "FULL", "reduced": "REDUCED", "start": "STOP_PREEXISTING", "sales_only": "STOP_SALES_ONLY"}
    for group, result in results.items():
        base, mode = group[:3], group[3]
        source = sorted(sources[base], key=lambda r:r["security_id"])
        rows = tuple((r["security_id"], int(r["held"]), Q(r["mark"]), int(r["sent"])) for r in source)
        mark = tuple(r[2] for r in rows)
        limits = tuple(Q(r["limit"]) if r["limit"] else p for r, p in zip(source, mark, strict=True))
        prices = mark if mode == "mark" else limits
        nav, cash = (Q(starts[base][k]) for k in ("nav_usd", "cash_usd"))
        _, oracle = check_box(nav, cash, rows, prices)
        q = tuple(r[3] for r in rows)
        no_fills = (0,) * len(rows)
        no_buys = tuple(min(0, d) for d in q)
        initial = oracle(no_fills)
        for policy in ("strict", "weak"):
            tag = (*group, policy if policy == "strict" else "no_deeper")
            front, witnesses = frontier[tag], audit["/".join(tag)]
            expect = result[policy]
            assert front["status"] == witnesses["status"] == statuses[expect["status"]], tag
            assert Q(front["opening_risky_slack_usd"]) == initial[3]
            assert Q(front["opening_name_slack_usd"]) == min(initial[4])
            sales_case = oracle(no_buys)
            assert Q(front["sales_only_risky_slack_usd"]) == sales_case[3]
            assert Q(front["sales_only_name_slack_usd"]) == min(sales_case[4])
            errors = check_mask(witnesses["opening_no_fills"], no_fills, rows, prices, initial, policy, oracle, nav, cash)
            assert bool(errors) == (policy == "strict" and expect["status"] == "start"), tag
            check_mask(witnesses["original_sales_and_zero_buys"], no_buys, rows, prices, initial, policy, oracle, nav, cash)
            first_bad = expect.get("first_bad")
            assert (Q(front["first_bad_alpha"]) if front["first_bad_alpha"] else None) == first_bad
            if first_bad is not None:
                assert Q(witnesses["first_bad"]["alpha"]) == first_bad
                errors = check_mask(witnesses["first_bad"], expect["bad_quantities"], rows, prices,
                                    initial, policy, oracle, nav, cash)
                assert errors == set(front["first_bad_constraints"].split("|"))
            else:
                assert witnesses["first_bad"] is None
            if expect["last_quantities"] is None:
                assert witnesses["last_package"] is None and not front["alpha_feasible"] and not front["alpha_supremum"]
                continue
            last = expect["last_quantities"]
            upper = first_bad if first_bad is not None else Q(1)
            closer = ")" if first_bad is not None else "]"
            assert front["alpha_feasible"] == f"[0,{upper}{closer}"
            assert front["last_package_alpha"] == f"[{expect['last_left']},{upper}{closer}"
            assert Q(front["last_package_left"]) == expect["last_left"]
            assert Q(front["alpha_supremum"]) == upper
            assert int(front["alpha_supremum_attained"]) == int(first_bad is None)
            assert not check_mask(witnesses["last_package"], last, rows, prices, initial, policy, oracle, nav, cash)
            drop = tuple(max(0, b) - max(0, a) for b, a in zip(q, last, strict=True))
            assert (
                int(front["buy_lines_reduced"]), int(front["buy_lines_removed"]), int(front["buy_shares_removed"]),
                Q(front["nominal_removed_usd"]), Q(front["released_at_execution_prices_usd"]),
                Q(front["released_limit_reserve_usd"]),
            ) == (
                sum(d > 0 for d in drop), sum(d > 0 and not left for d, left in zip(drop, last, strict=True)), sum(drop),
                sum(d * p for d, p in zip(drop, mark, strict=True)),
                (1 + FEE) * sum(d * a for d, a in zip(drop, prices, strict=True)),
                (1 + FEE) * sum(d * a for d, a in zip(drop, limits, strict=True)),
            ), tag
            settled, short, gross, total, names = expect["last_box"]
            assert (Q(front["cash_min_usd"]), int(front["min_inventory_shares"]), Q(front["nav_min_usd"]),
                    Q(front["risky_slack_usd"]), Q(front["name_slack_usd"])) == (settled, short, gross, total, min(names)), tag

    jumps = {}
    for r in rows_file(folder / "jumps.csv"):
        k = (*(r[k] for k in (*prefix, "prices")), Q(r["alpha"]))
        assert k not in jumps
        jumps[k] = r
    return check_author_boxes(root, jumps)


def main():
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    root = Path(sys.argv[1]).resolve()
    controls()
    source = root / "research/hq_reviews/r17/packets.csv"
    real = Path.read_bytes

    def taint(path):
        data = real(path)
        return data + b"\n" if path == source else data

    with patch.object(Path, "read_bytes", taint):
        try:
            pinned_rows(source)
        except ValueError as exc:
            assert "SHA-256 mismatch before rows" in str(exc)
        else:
            raise AssertionError("altered input bytes were admitted")
    n4 = root / "research/mop_dynamic_policy/robust_buy_reduction_n4"
    frozen = json.loads((n4 / "manifest.json").read_bytes())["files_sha256"]
    author_gate = runpy.run_path(str(n4 / "inputs.py"))["verify_hashes"]
    real_open = Path.open

    def taint_open(path, *args, **kwargs):
        if path == source:
            with real_open(path, "rb") as file:
                return io.BytesIO(file.read() + b"\n")
        return real_open(path, *args, **kwargs)

    with patch.object(Path, "open", taint_open):
        try:
            author_gate(root, frozen)
        except ValueError as exc:
            assert "Вход изменен до разбора:" in str(exc) and str(source.relative_to(root)) in str(exc)
        else:
            raise AssertionError("altered input bytes bypassed the author gate")
    results = run(root)
    assert len(results) == 96
    for policy in ("strict", "weak"):
        for rule, regime in product(("archive", "hold"), ("mark", "limit")):
            counts = Counter(out[policy]["status"] for key, out in results.items() if key[2:] == (rule, regime))
            print(policy, rule, regime, json.dumps(counts, sort_keys=True))
    print("B 2020-11-30: archived buy reserve 31023.324206, worst total at marks -21896.1554744, actually saved total 44099.69172 USD")
    print("96 fixed cases, total event/right-endpoint checks", sum(r["jumps"] for r in results.values()))
    print("Synthetic exhaustive fills, zero slack, strict-open bound, no fills, sale fees, cash, existing excess, shorts and source mutation verified")
    print("All author cash/NAV/short/total/per-name step rows independently matched", check_published(root, results))
    print("All 192 frontiers, exact intervals, reductions and fill witnesses verified")
    print("Solver calls 0; execution calls 0")


if __name__ == "__main__":
    main()
