"""Independent R19 admission audit. Run from repository root without dependencies."""
import csv
import hashlib
import io
import json
import re
import subprocess
import sys
from copy import deepcopy
from datetime import date
from fractions import Fraction as Q
from pathlib import Path

R19 = Path("research/hq_reviews/r19")
OUT = R19/"results/astra"
M04 = "research/mop_dynamic_policy/annual_replay/"
SNAPSHOT = "727361fafa4d591a7cccd5f6d6c50b38ee9994e1"
NAMES = dict(H="historical_standard", B="boosted_standard", M="markowitz_standard")
FIELDS = ("signals", "submitted", "fills", "daily")
MASS = {"0": "1/9", "1": "4/9", "2": "4/9"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def csv_rows(file):
    return list(csv.DictReader(io.StringIO(file.read_text(encoding="utf-8"))))


def read_sources():
    require(hashlib.sha256((R19/"sources.csv").read_bytes()).hexdigest() ==
            "087cc0b96467efd3980941ad20ef2b473d25e5bd4147e19d4b1cf2ce150d1d84", "HQ source list")
    paths = {base+name for base in (M04, "S09_M2/") for name in ("PROTOCOL.md", "result.json")}
    paths.add("S09_M2/inputs.json")
    pins, raw = {}, {}
    for entry in csv_rows(R19/"sources.csv"):
        if entry["chat"] != "Astra":
            continue
        path = entry["path"]
        require(entry["revision"] == SNAPSHOT and path in paths and path not in pins, path)
        data = Path(path).read_bytes()
        pins[path] = hashlib.sha256(data).hexdigest()
        require(pins[path] == entry["sha256"], "sha "+path)
        if path.endswith(".json"):
            raw[path] = json.loads(data)
    require(set(pins) == paths, "incomplete manifest")
    inp, result = raw["S09_M2/inputs.json"], raw["S09_M2/result.json"]
    require(result["status"]["inputs_sha256"] == pins["S09_M2/inputs.json"], "M2 source link")
    require(inp["code"]["PROTOCOL.md"] == pins["S09_M2/PROTOCOL.md"], "M2 protocol link")
    for path in (M04+"PROTOCOL.md", M04+"result.json"):
        require(inp["base"][path] == pins[path], "M2 reference to M04")
    return inp, result, raw[M04+"result.json"]


def check_fields(ledger):
    require(set(ledger) == set(FIELDS) and
            all(re.fullmatch("[0-9a-f]{64}", ledger[f]) for f in FIELDS), "ledger fields")


def counters(book, terminal, from_m04):
    stats, accounting = book["summary"], book["accounting"]
    require(accounting["independent_daily_nav_marks"] == stats["sessions"] == 253 and
            accounting["independent_signal_batches"] == 12, "book lengths")
    require(Q(accounting["maximum_nav_error_usd"]) == 0, "NAV disagreement")
    check_fields(book["ledger_sha256"])
    refusals = book["execution_refusals" if from_m04 else "refusals"]
    require(sum(refusals.values())+accounting["independent_fills"] == stats["submitted_lines"] and
            stats["filled_lines"] == accounting["independent_fills"], "line reconciliation")
    nav = Q(stats["terminal_nav_usd"])
    require(nav > 0 and nav == Q(accounting["terminal_nav_usd"]) and
            nav == 100000*(1+Q(accounting["net_return"])), "ending value")
    if from_m04:
        require(book["status"] == "complete" and book["sessions"] == 253 and
                book["last_reconciled_date"] == terminal and book["decisions"] == 12 and
                book["missing_input"] is None and Q(book["terminal_loss_usd"]) == 100000-nav,
                "incomplete M04 summary")
    return nav


def audit_sources():
    meta, m2, saved = read_sources()
    days = meta["calendar"]
    require(len(days) == 253 and days == sorted(set(days)) and
            (days[0], days[-1]) == ("2019-12-31", "2020-12-30") and
            all(date.fromisoformat(d).weekday() < 5 for d in days), "M2 grid")
    require(saved["calendar"] == dict(marks=len(days), origin=days[0], terminal=days[-1],
                                      transitions=len(days)-1), "M04 calendar description")
    # Last date before the month changes. December 2020 is an incomplete month.
    signals = [d for d, e in zip(days, days[1:]) if d[:7] != e[:7]]
    require(len(signals) == 12 and signals[-1] == "2020-11-30" and
            signals[0] == days[0] and days[22] == "2020-02-03", "expected decisions")
    require(list(saved["books"]) == list(MASS) and saved["market_weights"] == MASS,
            "M04 scenarios")
    for scenario, weight in MASS.items():
        full, prefix = [meta["cases"][name+scenario] for name in ("full", "prefix")]
        require((full["weight"], full["days"], full["signals"]) == (weight, 253, 12) and
                (prefix["weight"], prefix["days"], prefix["signals"]) == ("0", 23, 2),
                "input counts, not runs")
    require(meta["cases"]["identity"]["weight"] == "0", "M zero input")
    controls, weighted = {}, {}
    for policy, name in NAMES.items():
        expected = meta["controls"][name]
        check_fields(expected)
        kinds = ("identity",) if policy == "M" else ("nominal_prefix", "zero_price_replacement")
        for kind in kinds:
            item = m2["identity"] if policy == "M" else saved[kind][name]
            counters(item, days[-1], policy != "M")
            if kind == "zero_price_replacement":
                require(item["matches_direct_own_price_replay"] is True and
                        item["first_difference_from_nominal_control"] == {} and
                        item["summary"] == saved["nominal_prefix"][name]["summary"] and
                        item["accounting"] == saved["nominal_prefix"][name]["accounting"],
                        "null replacement")
            for f in FIELDS:
                value = item["ledger_sha256"][f]
                require((value != expected[f]) == (policy == "M"), "control "+policy+" "+f)
                controls[policy, kind, f] = (expected[f], value, "STOP" if policy == "M" else "PASS")
        if policy == "M":
            continue
        require(len(m2["books"][policy]) == 3, "missing replica")
        for number, replica in enumerate(m2["books"][policy]):
            scenario = str(number)
            original = saved["books"][scenario][name]
            amount = counters(original, days[-1], True)
            require(replica["weight"] == MASS[scenario] and
                    all(original[k] == replica[k] for k in ("accounting", "summary", "ledger_sha256"))
                    and original["execution_refusals"] == replica["refusals"], "M2 path identity")
            require(original["causal_prefix"]["through"] == days[22], "prefix end")
            check_fields(original["causal_prefix"]["ledger_sha256"])
            require(all(original["ledger_sha256"][f] != expected[f] for f in FIELDS),
                    "weighted book confused with null control")
            weighted[policy, scenario] = amount, original
    status, diff = m2["status"], m2["identity"]["first_differences"]
    require(status["identity_mismatches"] == list(FIELDS) and status["status"] == "UNKNOWN" and
            status["attempts"] == ["identity"] and status["accepted"] == [] and
            status["solves"] == status["returned"] == 12 and
            status["reason"] == "identity "+",".join(FIELDS) and Q(status["unknown_mass"]) == 1 and
            m2["prefixes"] == {} and m2["books"]["M"] == [] and m2["identity"]["weight"] == "0",
            "identity gate")
    require(m2["risk"]["primary_H_minus_M_USD"] is None and
            m2["risk"]["standalone"]["M"] is None and
            all(m2["risk"]["pairs"][p] is None for p in ("H-M", "B-M")), "unknown M risk")
    require(diff["signals"]["path"] == ["2019-12-31","targets","CUSIP.018802108"] and
            Q(diff["signals"]["expected"]) > 0 == Q(diff["signals"]["observed"]) and
            diff["daily"]["path"] == [22, "drawdown"] and
            Q(diff["daily"]["expected"]) != Q(diff["daily"]["observed"]), "difference locations")
    for key, path in (("submitted", [1, 2]), ("fills", [])):
        digests = tuple(diff[key][f+"_sha256"] for f in ("expected", "observed"))
        require(diff[key]["path"] == path and digests[0] != digests[1] and
                (digests == controls["M", "identity", key][:2]) == (not path), "hash scope")
    return days, signals, controls, weighted, diff


def verify_projection(data, days, controls, weighted):
    require(data["calendar"] == days, "calendar projection")
    require([(r["policy"], r["scenario"]) for r in data["paths"]] ==
            [(p, s) for p in NAMES for s in MASS], "weighted order")
    require([(r["policy"], r["kind"]) for r in data["controls"]] ==
            list(dict.fromkeys((p, k) for p, k, _ in controls)), "control order")
    for r in data["controls"]:
        require(r["weight"] == "0", "control weight")
        for f in FIELDS:
            _, sha, state = controls[r["policy"], r["kind"], f]
            require(r["ledger_sha256"][f] == sha and r["status"] == state, "control identity")
    for r in data["paths"]:
        p, s = r["policy"], r["scenario"]
        require(r["kind"] == "weighted" and r["weight"] == MASS[s], "weight projection")
        if p == "M":
            require(r["status"] == "UNKNOWN" and all(r[k] is None for k in
                    ("ledger_sha256", "prefix_sha256", "sessions", "decisions", "nav_usd", "terminal")),
                    "M evidence invented")
            continue
        nav, ref = weighted[p, s]
        require(r["ledger_sha256"] == ref["ledger_sha256"] and
                r["prefix_sha256"] == ref["causal_prefix"]["ledger_sha256"] and
                r["status"] == "PASS" and Q(r["nav_usd"]) == nav and
                (r["sessions"], r["decisions"], r["terminal"]) == (253, 12, days[-1]),
                "mismatched weighted projection")


def verify_output(days, signals, controls, weighted, diff):
    cases = json.loads(Path("S09_M2/inputs.json").read_bytes())["cases"]
    checks = csv_rows(OUT/"controls.csv")
    require(len(checks) == len(controls) == 20 and
            {(r["policy"], r["kind"], r["field"]):
             (r["expected"], r["observed"], r["status"]) for r in checks} == controls,
            "control matrix")
    for r in checks:
        require(r["weight"] == "0" and (r["sessions"], r["decisions"]) == ("253","12") and
                json.loads(r["first_difference"] or "null") ==
                (diff[r["field"]] if r["policy"] == "M" else None), "identity location")
    paths = csv_rows(OUT/"paths.csv")
    names = [(p, s) for p in NAMES for s in MASS]
    require([(r["policy"], r["scenario"]) for r in paths] == names, "ordered path matrix")
    for r in paths:
        key = r["policy"], r["scenario"]
        require(r["weight"] == MASS[key[1]] and
                r["input_sha256"] == cases["full"+key[1]]["sha256"] and
                r["daily_status"] == "UNKNOWN" and r["daily_rows_observed"] == "0" and
                (r["expected_origin"],r["expected_terminal"]) == (days[0], days[-1]), "path metadata")
        if key[0] == "M":
            require(r["status"] == "UNKNOWN" and
                    all(r[k] == "" for k in ("nav_usd", "loss_usd", "tail_mass", "last_reconciled",
                                             "decisions","marks","transitions")), "invented M")
        else:
            require(r["status"] == "PASS" and
                    (r["marks"], r["transitions"], r["decisions"], r["last_reconciled"]) ==
                    ("253", "252", "12", days[-1]) and
                    Q(r["nav_usd"]) == weighted[key][0] == 100000-Q(r["loss_usd"]), "path NAV")
    prefixes = csv_rows(OUT/"prefixes.csv")
    require([(r["policy"], r["scenario"]) for r in prefixes] == names, "prefix order")
    for record in prefixes:
        p, s = record["policy"], record["scenario"]
        sha = weighted[p,s][1]["causal_prefix"]["ledger_sha256"] if p != "M" else {}
        require((record["through"], record["expected_days"], record["expected_signals"]) ==
                (days[22], "23", "2") and record["raw_prefix_check"] == "UNKNOWN" and
                record["input_sha256"] == cases["prefix"+s]["sha256"] and
                record["status"] == ("PASS" if sha else "UNKNOWN") and
                all(record[k] == sha.get(k, "") for k in FIELDS), "prefix evidence")
    keys = csv_rows(OUT/"signals.csv")
    require(len(keys) == 36 and {(r["policy"], r["signal"]) for r in keys} ==
            {(p, d) for p in NAMES for d in signals} and
            all(r["status"] == "UNKNOWN" and r["decision_rows"] == "0" and
                r["scenario_count"] == ("0" if r["policy"] == "M" else "3") and
                int(r["ordinal"]) == signals.index(r["signal"])+1 for r in keys),
            "expected signals vs observed")
    dates = csv_rows(OUT/"calendar.csv")
    require(len(dates) == 9*253 and
            {(r["policy"], r["scenario"], r["date"]) for r in dates} ==
            {(p, s, d) for p, s in names for d in days} and
            all(r["status"] == "UNKNOWN" and int(r["index"]) == days.index(r["date"]) and
                int(r["expected_signal"]) == int(r["date"] in signals) for r in dates),
            "date support vs actual ledger")
    for table in (checks, paths, prefixes, keys, dates):
        require(all(r["reason"] and r["source"] and 0 <= int(r["numerator"]) <= int(r["denominator"])
                    and int(r["denominator"]) > 0 for r in table), "source or counts")


def probe(raw, valid=False):
    cmd = [sys.executable, "-I", "-S", "-B", str(OUT/"gate.py"), "-"]
    p = subprocess.run(cmd, input=raw, capture_output=True)
    require(p.returncode == (0 if valid else 2), "unexpected gate exit "+str(p.returncode)+
            " output "+p.stdout.decode(errors="replace")[:200]+" "+p.stderr.decode(errors="replace")[:200])
    response = json.loads(p.stdout)
    require(response["status"] == ("PASS" if valid else "STOP"), "wrong status")
    if not valid:
        require(response.get("first_difference"), "missing difference")
        return response["first_difference"]


def errors(evidence):
    x = deepcopy(evidence)
    x["paths"][1], x["paths"][2] = x["paths"][2], x["paths"][1]
    yield "equal_mass_order", x
    x = deepcopy(evidence)
    x["paths"][4], x["paths"][5] = x["paths"][5], x["paths"][4]
    x["paths"][4]["scenario"], x["paths"][5]["scenario"] = "1", "2"
    yield "same_labels_different_payloads", x
    x = deepcopy(evidence)
    x["paths"][0]["sessions"] -= 1
    yield "one_missing_mark", x
    x = deepcopy(evidence)
    x["paths"][5]["decisions"] -= 1
    yield "one_missing_decision", x
    x = deepcopy(evidence)
    x["calendar"][12] = x["calendar"][11]
    yield "missing_day_same_length", x
    x = deepcopy(evidence)
    x["paths"][5]["terminal"] = "2020-12-31"
    yield "terminal_shift", x
    x = deepcopy(evidence)
    x["paths"][0] = x["controls"][1]
    yield "unweighted_for_weighted", x
    x = deepcopy(evidence)
    x["paths"][3]["ledger_sha256"] = x["controls"][3]["ledger_sha256"]
    yield "zero_ledger_with_scenario_label", x
    x = deepcopy(evidence)
    x["paths"].pop(0)
    x["paths"][0]["weight"] = x["paths"][1]["weight"] = "1/2"
    yield "renormalized_survivors", x
    x = deepcopy(evidence)
    x["paths"][0]["weight"] = "0"
    x["paths"][1]["weight"] = x["paths"][2]["weight"] = "1/2"
    yield "renormalized_with_placeholder", x
    x = deepcopy(evidence)
    x["paths"][7] = dict(x["paths"][1], policy="M")
    yield "H_as_M", x
    x = deepcopy(evidence)
    x["paths"][4]["ledger_sha256"] = x["paths"][4]["prefix_sha256"]
    yield "prefix_as_full", x
    x = deepcopy(evidence)
    x["controls"][4]["status"] = "PASS"
    yield "authorize_failed_identity", x
    x = deepcopy(evidence)
    x["paths"][0]["sessions"] = float(x["paths"][0]["sessions"])
    yield "count_as_float", x


def main():
    days, signals, controls, weighted, diff = audit_sources()
    verify_output(days, signals, controls, weighted, diff)
    raw = (OUT/"evidence.json").read_bytes()
    probe(raw, valid=True)
    data = json.loads(raw)
    verify_projection(data, days, controls, weighted)
    rejected = {}
    for key, x in errors(data):
        rejected[key] = probe(json.dumps(x).encode())
    duplicate = b'{"calendar":[],' + raw.lstrip()[1:]
    rejected["duplicate_calendar"] = probe(duplicate)
    print(json.dumps(dict(status="PASS", controls=dict(H="8/8", B="8/8", M="0/4"),
                          M2_identity_differences=diff, observed_paths=dict(H="3/3",B="3/3",M="0/3"),
                          valid_projection="PASS", expected_dates=len(days), transitions=len(days)-1,
                          expected_signals=signals, primary_date_rows="0/2277",
                          primary_decisions="0/108", rejected=rejected),
                     indent=2, sort_keys=True, ensure_ascii=True))


if __name__ == "__main__":
    main()
