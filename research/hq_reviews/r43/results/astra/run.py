"""R43 Astra - достижимость строгих порядков при трех одновременных ограничениях"""
import csv
from fractions import Fraction as Q
import io
from itertools import combinations, product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import BOOKS, PAIRS, RANKINGS, Experiment, decimal, feasible, interval, require
from source import MODES, PIN, budgets, checked, digest, inputs, method


def single_cases(exp, mode, forecast, cases, signs):
    # Проверка штаба относится к двум книгам, прием свидетеля всегда ко всем трем
    checked_points = 0
    pair_counts = dict.fromkeys(PAIRS, 0)
    for k, group in exp.grid.items():
        for pair in PAIRS:
            a, b = pair.split("-")
            r = cases[mode, forecast, pair, *k]
            subset = {d: signs.compare(exp.band(a, x[a]), exp.band(b, x[b]))
                      for d, x in group.items() if feasible(exp.books, x, a+b)}
            neg = [d for d, s in subset.items() if s == "NEG"]
            require(len(subset) == int(r["admissible_depths"]) and len(neg) == int(r["admissible_negative_depths"])
                    and sum(s == "UNKNOWN" for s in subset.values()) == int(r["admissible_unknown_depths"])
                    and (str(min(neg)) if neg else "") == r["first_admissible_negative"], f"case {pair} {k}")
            pair_counts[pair] += len(subset)
        for d, loss in group.items():
            if d != exp.full[k] and feasible(exp.books, loss):
                exp.try_vector({**exp.full, k: d})
                checked_points += 1
    return checked_points, pair_counts


def save(exp, key, refs, tables):
    mode, forecast = key["interpolation"], key["forecast"]
    for ranking in RANKINGS:
        pid = f"{mode}_{forecast}_{ranking}"
        if ranking in exp.found:
            status = "YES"
            depths, losses, bands = exp.found[ranking]
            for (sid, side), d in depths.items():
                tables["witnesses"].append(dict(proof_id=pid, security_id=sid, trade_side=side,
                                                 depth_shares=d, full_depth=exp.full[sid, side]))
            for m in BOOKS:
                book = exp.books[m]
                spare, s80, s10 = book.slacks(losses[m])
                tables["balances"].append(dict(proof_id=pid, model=m, loss_usd=decimal(losses[m]),
                                               cap_usd=decimal(book.cap), spare_usd=decimal(spare),
                                               slack80_usd=decimal(s80), slack10_usd=decimal(s10)))
            for a, b in combinations(ranking, 2):
                tables["signs"].append(interval(pid, a, b, bands[a], bands[b]))
        elif ranking in exp.blocked:
            status = "NO"
            a, b, worst, best = exp.blocked[ranking]
            ref = refs[mode, forecast, a+"-"+b]
            tables["exclusions"].append(dict(**interval(pid, a, b, worst, best),
                                              higher_loss_usd=decimal(exp.books[a].cap), lower_loss_usd="0",
                                              r41_lower_usd=ref["lower_usd"], r41_upper_usd=ref["upper_usd"],
                                              r41_sign_cap=ref["sign_cap"]))
        else:
            status, pid = "UNKNOWN", ""
        tables["orders"].append(dict(**key, ranking=ranking, status=status, proof_id=pid))


def prove(mode, forecast, grid, books, cases, series, nav, refs, signs, tables):
    products = {p: signs.Product(series[mode, forecast, p], nav[p]) for p in BOOKS}

    def band(m, x):
        return products[m].at(signs.units(x))

    exp = Experiment(grid, books, band)
    key = dict(interpolation=mode, forecast=forecast)
    full = exp.try_vector(exp.full)
    singles, pair_counts = single_cases(exp, mode, forecast, cases, signs)
    found_before_pairs = set(exp.found)
    for pair in PAIRS:
        a, b = pair.split("-")
        r = refs[mode, forecast, pair]
        base = band(b, Q(0))
        require(books[a].cap == Q(r["cap_usd"])
                and signs.compare(band(a, Q(r["lower_usd"])), base) == "POS"
                and signs.compare(band(a, Q(r["upper_usd"])), base) == "NEG"
                and signs.compare(band(a, books[a].cap), base) == r["sign_cap"], "R41 bound")
        exp.exclude(a, b)
    pairs = exp.two_issues() if exp.pending() else 0
    tables["checks"].append(dict(**key, full=full, single_changes=singles, cases_checked=57,
                                 pair_BH_points=pair_counts["B-H"], pair_BM_points=pair_counts["B-M"],
                                 pair_HM_points=pair_counts["H-M"],
                                 additional_single="|".join(sorted(found_before_pairs-{full})),
                                 double_changes=pairs, additional_double="|".join(sorted(exp.found.keys()-found_before_pairs)),
                                 excluded="|".join(sorted(exp.blocked)), unknown="|".join(sorted(exp.pending()))))
    save(exp, key, refs, tables)


def encode(records):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(records[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode()


def run(root, out):
    require(not out.exists() and root == Path(__file__).resolve().parents[5], "paths")
    spec, data = checked(root)
    api, signs = method(root)
    grid, cases = inputs(data, api)
    books = budgets(data, api)
    series, nav, refs = api.samples(data)
    tables = {n: [] for n in ("orders", "witnesses", "balances", "signs", "exclusions", "checks")}
    for mode, forecast in product(MODES, "HB"):
        prove(mode, forecast, grid, books, cases, series, nav, refs, signs, tables)
    totals = {s: sum(r["status"] == s for r in tables["orders"]) for s in ("YES", "NO", "UNKNOWN")}
    require(sum(totals.values()) == 24 and len(tables["witnesses"]) == 19*totals["YES"]
            and len(tables["signs"]) == len(tables["balances"]) == 3*totals["YES"]
            and len(tables["exclusions"]) == totals["NO"], "certificate counts")
    files = {name+".csv": encode(records) for name, records in tables.items() if records}
    result = dict(base=spec["base"], inputs_sha256=PIN, signal="2020-02-28",
                  scope="US_CONDITIONAL_COMMON_VECTOR", status="UNKNOWN" if totals["UNKNOWN"] else "PASS",
                  orders=totals, grid_rows=1681, issues=19, scenario_weight="1/60", turnover_cap_rate="0.001",
                  rows={p: len(t) for p, t in tables.items()}, output_sha256={p: digest(v) for p, v in files.items()},
                  multiplier_error="1e-36", nav_error_usd="1e-36", additional_commission=False,
                  authorization="NOT_GRANTED", slots_not_granted=72, submission="STOP", trading="STOP",
                  transition="STOP", fe="STOP", actual_execution="UNKNOWN", actual_depth="UNKNOWN",
                  actual_credit="UNKNOWN", spendable_cash="UNKNOWN", realized="UNKNOWN", ml_benefit="UNKNOWN",
                  annual_risk="NOT_RUN", new_trades=0, new_searches=0)
    out.mkdir()
    for name, raw in files.items():
        (out/name).write_bytes(raw)
    (out/"result.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(result["status"], totals, result["rows"])


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
