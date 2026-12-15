"""Cross-check archived monthly log growth at the signal boundaries. No new trades."""
import argparse
import csv
import importlib.util
import io
import json
from contextlib import redirect_stdout
from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

R10 = "8ece24884bb0095c9b8109c03182ec7b3c2d6116629d2ec41dddaaf35ebb94a2"
AUX = "b5c1fd4351080cd703c69f4b0507a881003734d57658a36c2397c0b395a230b8"
TOL = D("1e-12")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def read(root):
    file = root / "research/hq_reviews/r10/three_effects.py"
    check(sha256(file.read_bytes()).hexdigest() == R10, "R10 code")
    spec = importlib.util.spec_from_file_location("r10", file)
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    buf = (root / "research/mop_dynamic_policy/moment_guard_replay/result.json").read_bytes()
    check(sha256(buf).hexdigest() == AUX, "moment source")
    docs = old.read(root)
    check([x["sha256"] for x in docs[0]["inputs"]
           if x["path"].endswith("/moment_guard_replay/result.json")] == [AUX], "link to earlier control")
    return old, docs, json.loads(buf, parse_float=D)


def ln(x):
    return D(x.numerator).ln() - D(x.denominator).ln()


def from_budget(signal, cap):
    gap = cap - Q(signal["pretrade_equity_share"])
    budget = Q(signal["pretrade_budget_usd"])
    check(budget > 0 and 0 < gap <= cap and not signal["pretrade_over_cap"], "NAV not identified by budget")
    return budget / gap


def control(aux, k, row):
    if k == "2021":
        ref = aux["calendar_2021"]["books"]["guard"]
        book, records = ref["book"], ref["moment_signals"]
    else:
        book = aux["guard"]["books"][k]["boosted_risk_10bp"]
        records = aux["guard"]["moments"][k]["signals"]
    check(book == row["book"] and set(records) == set(row["signals"]), "control link")
    for day, state in records.items():
        current = row["signals"][day]
        check(state["selected_package"] == current["selected_package"], "selected package")
        check(Q(state["K_t"]) == Q(current["selected_moment"]), "moment")
        check(Q(state["candidate_scores"]["hold"]["K_t"]) == Q(current["holding_moment"]), "hold moment")
        check(state["moment_breach"] == current["selected_moment_breach"], "risk flag")
        prob = Q(state["upper_monthly_loss_probability"])
        check(prob == 0 and (prob > Q(1, 20)) is current["selected_monthly_probability_breach"],
              "monthly probability")
    return [Q(records[d]["pre_order_nav_usd"]) for d in sorted(records)]


def verify(old, docs, aux):
    replay, pair, alloc = docs
    with redirect_stdout(io.StringIO()):
        old.verify(*docs)
    exp = pair["experiments"]["equity_5pct"]
    arms = [replay["arms"]["equity_5pct"], exp["forecasts"]["history"], alloc["equal"],
            replay["arms"]["control"], replay["arms"]["equity_2_5pct"]]
    result = {}
    for k in old.PATHS:
        path = [old.cell(arm, k) for arm in arms]
        dates = sorted(path[0]["signals"]) + [path[0]["book"]["last_reconciled_date"]]
        check(len(dates) == len(set(dates)) == 13 and dates == sorted(dates), "schedule")
        series, logs = [], []
        for i, row in enumerate(path):
            cap = Q(1, 40 if i == 4 else 20)
            nav = (control(aux, k, row) if i == 3 else
                   [from_budget(row["signals"][d], cap) for d in dates[:-1]])
            nav.append(Q(row["book"]["accounting"]["terminal_nav_usd"]))
            check(len(nav) == 13 and min(nav) > 0 and nav[0] == 100000, "NAV")
            series.append(nav)
            logs.append([ln(y / x) for x, y in zip(nav[:-1], nav[1:], strict=True)])
        for i, (block, a, b, delta) in enumerate((
            (exp["paired"][k], "boosted_market", "history", "boosting_minus_history"),
            (alloc["pairs"][k], "kelly", "equal", "kelly_minus_equal"),
        ), 1):
            for j, entry in enumerate(block["months"]):
                for name, value in ((a, logs[0][j]), (b, logs[i][j]), (delta, logs[0][j] - logs[i][j])):
                    check(abs(entry[name] - value) < TOL, "NAV mismatch " + k + " " + dates[j] + " " + name)
        for j in range(12):
            check(abs(exp["paired"][k]["months"][j]["boosted_market"] -
                      alloc["pairs"][k]["months"][j]["kelly"]) < TOL, "shared monthly return")
        diffs = [[x-y for x, y in zip(logs[0], log, strict=True)] for log in logs[1:]]
        for j, values in enumerate(diffs, 1):
            check(abs(sum(values) - ln(series[0][-1] / series[j][-1])) < D("1e-50"), "aggregation")
        result[k] = dates, series, diffs
    return result


def probe(old, docs, aux, result):
    # A one-cent increase at the first interior boundary, leaving terminal NAV unchanged.
    # Perform the test on parsed records. The on-disk input digests are never changed.
    for also_weight_series in (False, True):
        new = deepcopy(docs)
        v = result["0"][1][0][1]
        increase = ln((v + Q(1, 100))/v)
        fields = [(new[1]["experiments"]["equity_5pct"]["paired"]["0"]["months"],
                   "boosted_market", "boosting_minus_history")]
        if also_weight_series:
            fields.append((new[2]["pairs"]["0"]["months"], "kelly", "kelly_minus_equal"))
        for months, main, delta in fields:
            for n, change in enumerate((increase, -increase)):
                months[n][main] += change
                months[n][delta] += change
        with redirect_stdout(io.StringIO()):
            old.verify(*new)
        try:
            verify(old, new, aux)
        except ValueError as exc:
            check(str(exc).startswith("NAV mismatch"), "wrong rejection")
        else:
            raise ValueError("one-cent mutation accepted")
    try:
        from_budget({"pretrade_budget_usd": "0", "pretrade_equity_share": "1/20",
                     "pretrade_over_cap": False}, Q(1, 20))
    except ValueError as exc:
        check(str(exc) == "NAV not identified by budget", "indeterminate case")
    else:
        raise ValueError("ambiguous zero budget accepted")


def money(x):
    check((x * 1000000).denominator == 1, "output scale")
    return f"{D(x.numerator)/D(x.denominator):.6f}"


def csv_rows(result):
    buf = io.StringIO()
    write = csv.writer(buf, lineterminator="\n").writerow
    names = ("B", "history", "equal", "no_cap", "cap_2_5")
    write(["path", "start", "end"] +
          [name + "_" + suffix + "_usd" for name in names for suffix in ("start", "end")] +
          ["B_minus_" + name + "_log_bp" for name in names[1:]])
    for k, (dates, series, diff) in result.items():
        for j in range(12):
            write([k, dates[j], dates[j+1]] + [money(v) for row in series for v in row[j:j+2]] +
                  [f"{d[j]*10000:.12f}" for d in diff])
    return buf.getvalue().encode("ascii")


def sensitivity(result):
    check(result["0"][0] == result["1"][0] == result["2"][0], "M04 dates")
    for j, name in enumerate(("history", "equal", "no_cap", "cap_2_5")):
        m04 = [sum(w*result[k][2][j][i] for k,w in zip("012", (1,4,4))) / 9 for i in range(12)]
        for label, series in [("M04", m04), ("2021", result["2021"][2][j])]:
            numbers = (sum(series), sum(series[:-1]), series[-1],
                       sum(series)-max(series), sum(series)-min(series))
            print(label, name, "total first11 last min11 max11 (bp)", *(f"{v*10000:+.6f}" for v in numbers))
    # All three scenario probabilities exceed 1%. ES99 is the worst terminal loss.
    losses = [max(100000 - result[k][1][i][-1] for k in "012") for i in range(5)]
    check(losses[0]-losses[2] == Q("10.634111"), "ES99")
    print("M04 ES99, B minus equal in USD", money(losses[0]-losses[2]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--csv", type=Path, help="write a new CSV instead of checking the published copy")
    args = parser.parse_args()
    old, docs, aux = read(args.repo)
    result = verify(old, docs, aux)
    probe(old, docs, aux, result)
    raw = csv_rows(result)
    if args.csv:
        with args.csv.open("xb") as file:
            file.write(raw)
    else:
        check(raw == Path(__file__).with_name("monthly_effects.csv").read_bytes(), "monthly CSV")
    print("monthly CSV", sha256(raw).hexdigest())
    sensitivity(result)
    print("NAV boundaries 192 + 48 + 20 = 260; monthly log returns 240; contrasts 192")
    print("Two coordinated one-cent mutations in memory: accepted by R10, rejected by R11")
    print("Zero budget: not identified. No trading engine or new market outcomes.")
    for k, (dates, series, diffs) in result.items():
        print(k, "B vs history, equal, no cap, 2.5% [bp]",
              *(f"{sum(v)*10000:+.7f}" for v in diffs))


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 70
        main()
