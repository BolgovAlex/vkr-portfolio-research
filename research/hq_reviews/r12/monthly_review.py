"""Rebuild D2 from pinned receipts and check the R12 probe on every proper subset.

Run with Python 3.11+ and the root of the HQ checkout as the sole argument.
All comparisons determining signs use integers. No trading code is imported.
"""
import csv
import io
import json
import subprocess
import sys
from collections import Counter
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from math import prod
from pathlib import Path

if not __debug__:
    raise SystemExit("Run without -O or -OO. This review requires assertions.")
if sys.version_info < (3, 11):
    raise SystemExit("Python 3.11 or later is required for Decimal.ln.")

SOURCE_PINS = (
    ("reachable_guard_replay",
     "d8ef00743e3040e88e91aa6158a90ded84b8ab49006d6656be17796f249e316f",
     "13c51bd7e719fa16cffabe20a18dde3c801ed99af0852318f1f167592e6058c4"),
    ("reachable_guard_forecast_pair",
     "6f7975f7aabcdd901bc7142e7e84c2912cf49a516beb5f1428b2721f16acc372",
     "7cbe97970a294017f26d3dbd0c68c3a0b031d503423d133d543be7aded1f9e4f"),
    ("reachable_guard_allocation_control",
     "ecc8986166b4a8b723c867c749f67f1dc7979851f442fab6e5fba1c55dd1b5ad",
     "f1ecfdab7000833ee65cc65cb6f9bbc0ff984be08f6d04e83498fd9265c5bb18"),
    ("moment_guard_replay",
     "b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8",
     "179b95b22e54fff2d0d9834c8a5fcefae30a53bde94f496d4006279036fd03bd"),
)
CSV_PIN = "4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac"
PROBE_PIN = "ba4cf3af6bc455aa65cc2c93fb770e07a5b1da3f5e2c69aabee7d288aed042d0"
PATHS = ("0", "1", "2", "2021")
PEERS = ("history", "equal", "no_cap", "cap_2_5")


def pinned(path, digest):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch: {path}")
    return raw


def inputs(hq, probe):
    blobs = []
    pinned(probe, PROBE_PIN)
    control = pinned(hq / "research/hq_reviews/r11/monthly_effects.csv", CSV_PIN)
    for folder, result_pin, protocol_pin in SOURCE_PINS:
        base = hq / "research/mop_dynamic_policy" / folder
        pinned(base / "PROTOCOL.md", protocol_pin)
        blobs.append(pinned(base / "result.json", result_pin))
    return [json.loads(b, parse_float=D) for b in blobs], control


def natural(ratio):
    return (D(ratio.numerator) / D(ratio.denominator)).ln()


def slot(arm, k):
    return arm["calendar_2021"] if k == "2021" else arm["market_paths"][k]


def uncapped(source, k, book):
    if k == "2021":
        ref = source["calendar_2021"]["books"]["guard"]
        assert ref["book"] == book
        return ref["moment_signals"]
    assert source["guard"]["books"][k]["boosted_risk_10bp"] == book
    return source["guard"]["moments"][k]["signals"]


def recover(replay, forecast, allocation, control):
    focus = forecast["experiments"]["equity_5pct"]
    lower = forecast["experiments"]["equity_2_5pct"]
    models = {
        "B": allocation["kelly"],
        "history": focus["forecasts"]["history"],
        "equal": allocation["equal"],
        "no_cap": replay["arms"]["control"],
        "cap_2_5": lower["forecasts"]["boosted_market"],
    }
    assert replay["setup"] == allocation["setup"] == forecast["setup"]
    assert replay["setup"]["market_weights"] == {"0": "1/9", "1": "4/9", "2": "4/9"}
    threshold = Q(replay["setup"]["g"])
    days, cash_values, flows = {}, {}, {}
    status, hashes = Counter(), set()
    for k in PATHS:
        assert slot(models["B"], k) == slot(replay["arms"]["equity_5pct"], k)
        assert slot(models["B"], k) == slot(focus["forecasts"]["boosted_market"], k)
        assert slot(models["cap_2_5"], k) == slot(replay["arms"]["equity_2_5pct"], k)
        for arm, record in models.items():
            line = slot(record, k)
            book, signals = line["book"], line["signals"]
            assert book["status"] == "complete" and book["missing_input"] is None
            assert book["decisions"] == len(signals) == 12 and book["sessions"] == 253
            dates = sorted(signals) + [book["last_reconciled_date"]]
            assert dates == sorted(set(dates)) and len(dates) == 13
            assert dates == days.setdefault(k, dates)
            hashes.add(book["ledger_sha256"]["daily"])
            if arm == "no_cap":
                secondary = uncapped(control, k, book)
                assert sorted(secondary) == sorted(signals)
            values = []
            for day in sorted(signals):
                state = signals[day]
                for field, flag in (("holding_moment", "holding_limit_breach"),
                                    ("selected_moment", "selected_moment_breach")):
                    high = Q(state[field]) > threshold
                    assert high is state[flag]
                    if high:
                        status[k, arm, field] += 1
                assert state["selected_monthly_probability_breach"] is False
                if arm == "no_cap":
                    s = secondary[day]
                    assert s["selected_package"] == state["selected_package"]
                    assert Q(s["K_t"]) == Q(state["selected_moment"])
                    assert Q(s["candidate_scores"]["hold"]["K_t"]) == Q(state["holding_moment"])
                    assert Q(s["upper_monthly_loss_probability"]) == 0
                    value = Q(s["pre_order_nav_usd"])
                else:
                    budget = Q(state["pretrade_budget_usd"])
                    share = Q(state["pretrade_equity_share"])
                    h = 40 if arm == "cap_2_5" else 20
                    assert budget > 0 and 0 <= share*h < 1 and state["pretrade_over_cap"] is False
                    value = h * budget / (1 - h*share)
                assert value > 0
                values.append(value)
            assert values[0] == 100000
            terminal = 100000 - Q(book["terminal_loss_usd"])
            assert terminal == Q(book["accounting"]["terminal_nav_usd"]) > 0
            assert terminal == Q(book["summary"]["terminal_nav_usd"])
            values.append(terminal)
            assert all((v*10**6).denominator == 1 for v in values)
            cash_values[k, arm] = [int(v*10**6) for v in values]
            flows[k, arm] = [v/u for u, v in zip(values, values[1:])]
            assert prod(flows[k, arm]) == terminal/100000
        for monthly, peer, field, delta in (
            (focus["paired"][k]["months"], "history", "boosted_market", "boosting_minus_history"),
            (allocation["pairs"][k]["months"], "equal", "kelly", "kelly_minus_equal"),
        ):
            assert len(monthly) == 12
            for j, entry in enumerate(monthly):
                assert (entry["start"], entry["end"]) == (dates[j], dates[j+1])
                x, y = flows[k, "B"][j], flows[k, peer][j]
                for col, value in ((field, x), (peer, y), (delta, x/y)):
                    assert abs(entry[col] - natural(value)) < D("1e-12")
    assert days["0"] == days["1"] == days["2"]
    assert len(hashes) == 20
    assert status == Counter({(k, "no_cap", x): 6 for k in PATHS[:3]
                              for x in ("holding_moment", "selected_moment")})
    # Each atom has more than 1% mass on M04. ES99 is the worst terminal loss.
    es = {arm: max(100000*10**6 - cash_values[k, arm][-1] for k in PATHS[:3]) for arm in models}
    assert es["B"] - es["equal"] == 10634111
    return days, cash_values, flows


def verify_control(raw, days, nav, flows):
    rows = list(csv.DictReader(io.StringIO(raw.decode("ascii"))))
    assert len(rows) == len({(r["path"], r["start"]) for r in rows}) == 48
    for row in rows:
        k = row["path"]
        j = days[k].index(row["start"])
        assert row["end"] == days[k][j+1]
        for arm in ("B",) + PEERS:
            assert Q(row[arm+"_start_usd"]) * 10**6 == nav[k, arm][j]
            assert Q(row[arm+"_end_usd"]) * 10**6 == nav[k, arm][j+1]
            if arm != "B":
                value = natural(flows[k, "B"][j]/flows[k, arm][j]) * 10000
                assert row["B_minus_"+arm+"_log_bp"] == f"{value:.12f}"


def sign(x, y):
    return int(x > y) - int(x < y)


def exhaustive(nav, days, arm, group):
    weights = {"0": 1, "1": 4, "2": 4} if group == "M04" else {group: 1}
    starts = days[next(iter(weights))][:-1]

    def cross(x, y):
        return [prod((nav[k, x][i+1] * nav[k, y][i])**w
                     for k, w in weights.items()) for i in range(12)]

    def report(x, y):
        return (D(x)/D(y)).ln() * D(10000) / sum(weights.values())

    num, den = cross("B", arm), cross(arm, "B")
    full = sign(prod(num), prod(den))
    assert full != 0
    sides = Counter()
    witnesses, one = {}, []
    for mask in range(1, 4095):
        removed = tuple(starts[i] for i in range(12) if not (mask >> i) & 1)
        m = len(removed)
        a = prod(num[i] for i in range(12) if (mask >> i) & 1)
        b = prod(den[i] for i in range(12) if (mask >> i) & 1)
        kind = full * sign(a, b)
        sides[m, kind] += 1
        if m == 1:
            one.append(report(a, b))
        if kind == -1:
            witnesses[removed] = (a, b)
    assert sum(sides.values()) == 4094
    first = min(m for m in range(1, 12) if sides[m, -1])
    witness = min(t for t in witnesses if len(t) == first)
    ties = {m: sides[m, 0] for m in range(1, 12) if sides[m, 0]}
    assert not any(m <= first for m in ties)
    fields = {
        "total_bp": f"{report(prod(num), prod(den)):.6f}",
        "min11_bp": f"{min(one):.6f}",
        "max11_bp": f"{max(one):.6f}",
        "first_strict_flip": str(first),
        "count": str(sides[first, -1]),
        "ties_at_k": str(sides[first, 0]),
        "example_starts": "|".join(witness),
        "example_bp": f"{report(*witnesses[witness]):.6f}",
    }
    # These are exact signs at the vertices of the simplex of common masses.
    vertex = {full * s for s in (-1, 0, 1) if sides[1, s]}
    return fields, ties, vertex


def main(hq):
    probe = Path(__file__).with_name("monthly_probe.py")
    docs, raw = inputs(hq, probe)
    days, nav, flows = recover(*docs)
    verify_control(raw, days, nav, flows)
    print("20 books, 480 NAV cells, 192 contrasts, ES99 difference +10.634111 USD")
    references = {(arm, group): exhaustive(nav, days, arm, group)
                  for arm in PEERS for group in PATHS + ("M04",)}
    for arm in PEERS:
        union = set().union(*(references[arm, k][2] for k in PATHS[:3]))
        assert union == ({1} if arm == "history" else {-1, 1})
    assert references["history", "2021"][2] == {-1}
    # The candidate is invoked only after all reference quantities are frozen.
    pinned(probe, PROBE_PIN)
    output = subprocess.check_output([sys.executable, "-I", "-B", str(probe), str(hq)])
    rows = list(csv.DictReader(io.StringIO(output.decode("ascii"))))
    assert len(rows) == len(references) == 20
    assert set((row["peer"], row["group"]) for row in rows) == set(references)
    zeroes = 0
    for row in rows:
        arm, group = row["peer"], row["group"]
        expected, ties, signs = references[arm, group]
        assert row == dict(expected, peer=arm, group=group), (row, expected)
        zeroes += sum(ties.values())
        print(arm, group, "first/count", row["first_strict_flip"], row["count"],
              "ties by exclusions", ties, "signs after one omission", sorted(signs))
    assert zeroes == 19
    print("PASS 81880 proper nonempty subsets, 19 exact ties, none before or at first strict flip")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -B monthly_review.py HQ")
    with localcontext() as ctx:
        ctx.prec = 72
        main(Path(sys.argv[1]).resolve())
