"""Сверка пересечений пяти ролей R79 с общими ключами и порядком учета"""
from collections import Counter
from fractions import Fraction as F
import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("joint", HERE / "joint.py")
j = importlib.util.module_from_spec(spec)
spec.loader.exec_module(j)
need = j.need


def read(role, name, *key):
    return j.index(j.R79 / "results" / role / "output" / (name + ".csv"), *key)


def matches(x, y):
    return abs(F(x) - F(y)) <= F(1, 10**18)


def growth(out):
    idx = ("year", "signal", "mode")
    a = read("astra", "dates", *idx)
    b = read("sol_1", "signals", *idx)
    tab = j.index(out / "forecasts.csv", *idx)
    need(a.keys() == b.keys() == tab.keys(), "forecasts")
    for k, row in tab.items():
        for attr in ("simple_bp", "log_bp", "log_minus_simple_bp"):
            need(matches(row[attr], a[k][attr]), k, attr)
        need(matches(row["simple_bp"], b[k]["delta_mean_bp"])
             and matches(row["variance_diff_bp2"], b[k]["delta_var_bp2"]), k)
        need(a[k]["log_sign"] == row["log_sign"] and a[k]["simple_sign"] == row["simple_sign"]
             and b[k]["mean_sign"] == row["simple_sign"] and b[k]["variance_sign"] == row["risk_sign"], k)
        for ours, field in (("vol_H_bp", "volatility_history_bounds_bp"),
                            ("vol_B_bp", "volatility_boosted_bounds_bp"),
                            ("vol_diff_bp", "delta_volatility_bounds_bp")):
            lo, hi = map(F, b[k][field].split())
            need(lo <= hi and matches(row[ours], lo) and matches(row[ours], hi), k, ours)
    main = [r for key, r in tab.items() if key[-1] == "once"]
    extreme = min(main, key=lambda r: (-abs(F(r["log_minus_simple_bp"])), r["signal"]))
    counts = Counter((r["log_sign"], r["risk_sign"]) for r in main)
    print("MATCH 72 forecasts", extreme["signal"], sorted(counts.items()))


def required(out):
    sets = {k: set(row["security_ids"].split("|")) if row["security_ids"] else set()
            for (k,), row in read("sol_2", "security_sets", "set_id").items()}
    signals = read("sol_2", "signals", "year", "signal")
    control = j.index(out / "signals.csv", "year", "signal")
    need(signals.keys() == control.keys(), "signals")
    idx = ("year", "signal", "security_id")
    slots = j.index(out / "active.csv", *idx)
    marks = read("sol_4", "signal_coverage", *idx)
    held = read("sol_4", "held_marks", "year", "date", "security_id")
    exits = read("sol_2", "exits", *idx, "model")
    need(marks.keys() == slots.keys(), "coverage")
    pairs, extra = [], {}
    for (y, s), r in signals.items():
        names = sets[r["current_active_set"]]
        ids = sets[r["legacy_post_set"]]
        need({i for a, d, i in slots if (y, s) == (a, d)} == names, y, s)
        need({i for a, d, i in held if (y, s) == (a, d)} == ids, y, s)
        n = len(sets[r["all_active_through_signal_set"]])
        need(list(map(int, (control[y, s][k] for k in ("held", "active_held", "outside_held", "union_size"))))
             == [len(ids), len(ids & names), len(ids - names), n], s)
        for i in sorted(ids - names):
            for m in "HBM":
                q = int(held[y, s, i]["post_" + m])
                if q > 0:
                    extra[y, s, i, m] = q
        for i in sorted(names):
            current = slots[y, s, i]
            cov = marks[y, s, i]
            need(current["ordinal"] == cov["ordinal"] and bool(int(current["held"])) == (i in ids)
                 and bool(cov["column"]) == (i in ids), s, i)
            if i in ids:
                need(all(current[m] == held[y, s, i]["post_" + m] for m in "HBM"), s, i)
            pairs.append((y, s, i, current["held"], cov["sums_status"], cov["with_execution_status"],
                          cov["price_status"]))
    need(extra.keys() == exits.keys(), "exits")
    for k, q in extra.items():
        x = exits[k]
        need(q == int(x["signal_held"]) == -int(x["archived_confirmed_fill"]) and x["next_post"] == "0", k)
    j.write(out, "identification.csv", "year signal security_id held sums with_execution market", pairs)
    print("MATCH 576 requirements", len(exits), "exit positions", sorted(Counter(p[4] for p in pairs).items()))


def entitlements(out):
    idx = ("year", "date")
    counts = j.index(out / "claims.csv", *idx)
    transitions = read("sol_3", "transitions", *idx)
    cases = read("sol_3", "identification", *idx)
    need(counts.keys() == cases.keys() == {k for k, r in transitions.items() if r["growth_selection"] == "GROWTH"},
         "claims")
    labels = Counter()
    for k, r in counts.items():
        tr, z = transitions[k], cases[k]
        for m in "HBM":
            need(F(r["count_" + m]) == F(tr[m + "_count_change"])
                 and F(r["usd_" + m]) == F(tr[m + "_rights_change_usd"]), k, m)
        need((int(r["changed_positions"]) > 0) == (z["quantity_changed"] == "True"), k)
        need(z["candidate_sets_changed"] == "False" and z["pre_classification"] == z["post_classification"], k)
        labels[z["pre_classification"]] += 1
    print("MATCH", len(counts), "growth dates", sorted(labels.items()))


if __name__ == "__main__":
    path = Path(sys.argv[1])
    growth(path)
    required(path)
    entitlements(path)
