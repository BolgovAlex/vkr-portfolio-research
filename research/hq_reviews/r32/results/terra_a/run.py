#!/usr/bin/env python3
"""R32 Terra A - воспроизводимый расчет условных остатков"""

import csv
import hashlib
import io
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import residual
import short_check

R29 = "research/hq_reviews/r29/"
R30 = "research/hq_reviews/r30/"
R32 = "research/hq_reviews/r32/"
HANDOFF = R32 + "inputs/handoff.sha256"
HANDOFF_SHA = "c76b569774b2c6a8995ba637cb356e23e16c56075122fdeb6739923a028264b4"
EXTRA = {R32 + "inputs.json": "f689a33af1a1cd8a1e1050e16c4bb0499106e9887933e3b79c71369abf318333"}
KEY = ("signal", "date", "security_id")
GRID = (0, 125, 303, 521, 765, 786, 792, 872, 905)
STRESS_FIELDS = ("common_drop_bp", "initial_shares", "fill_fraction", "events", "zero_integer", "positive_integer",
                 "zero_continuous", "no_eligible_price", "lot_effect_positive", "cap_zero_guaranteed", "scope", "authorization")
FRACTION_FIELDS = ("fill_fraction", "scenarios", "positive_integer", "positive_continuous", "no_eligible_price", "positive_integer_with_eligible", "price_effect_positive",
                   "lot_effect_positive", "both_effects_positive", "neither_effect_positive", "cap_zero_not_guaranteed", "scope", "authorization")


class Stop(ValueError):
    def __init__(self, reason, *, key=None, action="role_build"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def require(condition, reason, *, key=None, action="role_build"):
    if not condition:
        raise Stop(reason, key=key, action=action)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), "invalid CSV header")
    values = list(reader)
    require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in values), "malformed CSV")
    return values


def index(values, fields):
    result = {}
    for row in values:
        key = tuple(row[name] for name in fields)
        require(key not in result, "duplicate key", key=dict(zip(fields, key)))
        result[key] = row
    return result


def write_csv(path, values, fields):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(values)
    path.write_bytes(out.getvalue().encode("utf-8"))


class Locked:
    """Проверить handoff и SHA каждого прочитанного входа"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.used = {}
        self.expected = {HANDOFF: HANDOFF_SHA, **EXTRA}
        for line in self.read(HANDOFF).decode("utf-8").splitlines():
            digest, path = line.split("  ", 1)
            require(path not in self.expected, "duplicate handoff entry", key={"path": path}, action="verify_handoff")
            self.expected[path] = digest
        for row in rows(self.read(R32 + "inputs/kit.csv")):
            path, digest = row["path"], row["sha256"]
            if path in self.expected:
                require(self.expected[path] == digest, "conflicting input SHA", key={"path": path}, action="verify_kit")
            self.expected[path] = digest

    def read(self, rel):
        require(isinstance(rel, str) and rel in self.expected, "missing independent input SHA", key={"path": str(rel)}, action="verify_input")
        path = (self.root / rel).resolve()
        require(path.is_relative_to(self.root), "input path escapes root", key={"path": rel}, action="verify_input")
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise Stop("input unavailable", key={"path": rel}, action="verify_input") from error
        digest = sha(raw)
        require(digest == self.expected[rel], "input SHA mismatch", key={"path": rel}, action="verify_input")
        self.used[rel] = digest
        return raw

    def data(self, rel):
        return rows(self.read(rel))


def verify_sources(inputs):
    schedule = inputs.data(R29 + "inputs/slots.csv")
    require(len(schedule) == 72 and len({row["slot"] for row in schedule}) == 72 and
            all(row["authorization"] == "NOT_GRANTED" for row in schedule), "schedule coverage or authorization changed")
    source = index(inputs.data(R30 + "results/terra_a/output/prices.csv"), KEY)
    require(len(source) == 43 and all(row["price_status"] == "UNKNOWN" and row["authorization"] == "NONE" for row in source.values()),
            "source price UNKNOWN changed")
    require(Counter(row["event_status"] for row in source.values()) == {"STOP": 14, "NO_SOURCE_ROW": 29}, "source event status changed")
    events = index(inputs.data(R32 + "inputs/events.csv"), KEY)
    require(len(events) == 14 and Counter(row["group"] for row in events.values()) == {"EXIT_CASH": 10, "ACTIVE": 3, "BASIS": 1},
            "HQ event coverage changed")
    require(all(row["source"] == "STOP" and row["available"] == "UNKNOWN" and row["scope"] == "TEST_ONLY" and
                row["authorization"] == "NOT_GRANTED" for row in events.values()), "HQ event status changed")
    require(set(events).issubset(source) and all(source[key]["event_status"] == "STOP" for key in events), "event and source keys differ")
    budgets = index(inputs.data(R32 + "inputs/budgets.csv"), ("common_drop_bp",))
    require(tuple(sorted(int(key[0]) for key in budgets)) == GRID and all(row["scope"] == "TEST_ONLY" and
            row["authorization"] == "NOT_GRANTED" for row in budgets.values()), "budget grid or authorization changed")
    return source, events, budgets


def summaries(values, budgets, events):
    require(len(values) == 810, "scenario coverage differs")
    groups = defaultdict(list)
    by_fraction = defaultdict(list)
    for row in values:
        require(row["scope"] == "TEST_ONLY" and row["authorization"] == "NOT_GRANTED" and
                row["source_price_status"] == "UNKNOWN" and row["source_event_status"] == "STOP", "scenario source or scope changed")
        bp, quantity, fraction = int(row["common_drop_bp"]), int(row["initial_shares"]), Fraction(row["fill_fraction"])
        require(bp in GRID and quantity in (1, 10, 100) and fraction in (Fraction(1), Fraction(9, 10), Fraction(1, 2)),
                "scenario outside fixed grid")
        integer = Fraction(row["integer_residual"])
        continuous = Fraction(row["continuous_residual"])
        all_prices = Fraction(row["continuous_all_prices_pass"])
        price_effect = Fraction(row["price_effect_continuous"])
        lot_effect = Fraction(row["lot_effect"])
        require(integer == continuous + lot_effect == all_prices + price_effect + lot_effect and
                price_effect >= 0 and lot_effect >= 0, "scenario decomposition differs")
        require(row["cap_guaranteed_zero"] == "NO", "upper-cap guarantee promoted")
        groups[(bp, quantity, fraction)].append(row)
        by_fraction[fraction].append(row)
    expected_cash = {key for key, event in events.items() if event["group"] == "EXIT_CASH"}
    require(len(expected_cash) == 10 and len(groups) == 81 and all(
        len(group) == 10 and {(row["event_signal"], row["event_date"], row["security_id"]) for row in group} == expected_cash
        for group in groups.values()), "scenario group coverage differs")
    stress = []
    for (bp, quantity, fraction), group in sorted(groups.items()):
        result = dict(common_drop_bp=bp, initial_shares=quantity, fill_fraction=str(fraction), events=len(group),
                      zero_integer=sum(Fraction(row["integer_residual"]) == 0 for row in group),
                      positive_integer=sum(Fraction(row["integer_residual"]) > 0 for row in group),
                      zero_continuous=sum(Fraction(row["continuous_residual"]) == 0 for row in group),
                      no_eligible_price=sum(int(row["eligible_opportunities"]) == 0 for row in group),
                      lot_effect_positive=sum(Fraction(row["lot_effect"]) > 0 for row in group), cap_zero_guaranteed=0,
                      scope="TEST_ONLY", authorization="NOT_GRANTED")
        if fraction == 1:
            require(result["zero_integer"] == int(budgets[(str(bp),)]["conditional_zero"]), "full-fill HQ control differs")
        stress.append(result)
    fraction_summary = []
    for fraction, group in sorted(by_fraction.items()):
        require(len(group) == 270, "fraction scenario coverage differs")
        price = [Fraction(row["price_effect_continuous"]) > 0 for row in group]
        lot = [Fraction(row["lot_effect"]) > 0 for row in group]
        fraction_summary.append(dict(fill_fraction=str(fraction), scenarios=len(group),
            positive_integer=sum(Fraction(row["integer_residual"]) > 0 for row in group),
            positive_continuous=sum(Fraction(row["continuous_residual"]) > 0 for row in group),
            no_eligible_price=sum(int(row["eligible_opportunities"]) == 0 for row in group),
            positive_integer_with_eligible=sum(int(row["eligible_opportunities"]) > 0 and Fraction(row["integer_residual"]) > 0 for row in group),
            price_effect_positive=sum(price), lot_effect_positive=sum(lot), both_effects_positive=sum(a and b for a, b in zip(price, lot)),
            neither_effect_positive=sum(not a and not b for a, b in zip(price, lot)), cap_zero_not_guaranteed=len(group),
            scope="TEST_ONLY", authorization="NOT_GRANTED"))
    return stress, fraction_summary


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = Locked(root)
        inputs.read(R32 + "inputs.json")
        source, events, budgets = verify_sources(inputs)
        study = residual.build(inputs.read)
        values, excluded = study["residuals"], study["excluded"]
        excluded_keys = {(row["event_signal"], row["event_date"], row["security_id"]) for row in excluded}
        expected_excluded = {key for key, event in events.items() if event["group"] != "EXIT_CASH"}
        require(len(excluded) == 4 and excluded_keys == expected_excluded and all(
            row["source_price_status"] == "UNKNOWN" and row["source_event_status"] == "STOP" and
            row["scope"] == "TEST_ONLY" and row["authorization"] == "NOT_GRANTED" and
            int(row["excluded_opportunities"]) == (5 if row["group"] == "BASIS" else 0)
            for row in excluded), "excluded event coverage or status differs")
        stress, fractions = summaries(values, budgets, events)
        short = short_check.build(inputs.read)
        require(len(short) == 14, "saved-sale control coverage differs")
        write_csv(output / "residuals.csv", values, residual.FIELDS)
        write_csv(output / "excluded.csv", excluded, residual.EXCLUDED_FIELDS)
        write_csv(output / "stress_summary.csv", stress, STRESS_FIELDS)
        write_csv(output / "fraction_summary.csv", fractions, FRACTION_FIELDS)
        write_csv(output / "short.csv", short, short_check.FIELDS)
        summary = {"role": "terra_a", "code_status": "PASS", "source_price_status": "UNKNOWN", "source_unknown_prices": len(source),
                   "source_event_stop": len(events), "schedule_slots": 72, "schedule_authorization": "NOT_GRANTED",
                   "cash_events": 10, "excluded_events": 4, "shock_levels": 9, "scenarios": len(values), "saved_sales_checked": len(short),
                   "limitations": ["scenario counts are not observed execution frequencies", "share fractions are conditional assumptions",
                                   "upper cap permits zero execution", "no new trades, search or annual portfolio", "no order-book or actual execution evidence"]}
        (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as error:
        reason = "input/output unavailable" if isinstance(error, OSError) else getattr(error, "reason", str(error))
        key = getattr(error, "key", {})
        issue = {name: key.get(name, "") for name in ("path", "model", "signal", "date", "security_id")} if isinstance(key, dict) else {}
        if isinstance(key, dict):
            issue["date"] = key.get("date") or key.get("execution", "")
        issue.update(status="STOP", action=getattr(error, "action", "role_build"), reason=reason, last_accepted_date="UNKNOWN")
        write_csv(output / "issues.csv", [issue], ("path", "model", "signal", "date", "security_id", "status", "action", "reason", "last_accepted_date"))
        (output / "summary.json").write_text(json.dumps({"role": "terra_a", "code_status": "STOP", "source_price_status": "UNKNOWN", "reason": reason}, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        raise
    finally:
        if inputs:
            write_csv(output / "input_hashes.csv", [{"path": path, "sha256": digest} for path, digest in sorted(inputs.used.items())], ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
