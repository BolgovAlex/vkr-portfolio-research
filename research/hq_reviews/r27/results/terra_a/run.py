#!/usr/bin/env python3
"""R27 Terra A: сохраненный короткий пример и изолированные проверки цен."""

import csv
import hashlib
import importlib.util
import io
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bridge
import conditional
import test_conditional

R25 = "research/hq_reviews/r25/"
R26 = "research/hq_reviews/r26/"
R27 = "research/hq_reviews/r27/"
HANDOFF = R27 + "inputs/handoff.sha256"
HANDOFF_SHA = "599684859b22049b76c40d5d22c0c2a9520230b4b3cb46f68cdc4acc08bc81a3"
INPUTS_JSON = R27 + "inputs.json"
INPUTS_SHA = "37b3bb3ae198656f104bf025ce145357d47bffa9216049e5f5a73b2098181825"
EXTRA = {
    INPUTS_JSON: INPUTS_SHA,
    R26 + "results/terra_a/engine.py": "2990a0aa84bdd4623ae3c520666b0a233efb364e12e786d53f73f2674b1a227b",
    R26 + "results/terra_a/run.py": "cb994343b8195499687a37dba38ab30598c9792a8aeca20f3522074522137100",
}
TRADE = ("model", "signal", "execution", "security_id")
PRICE = ("signal", "date", "security_id")
POSITION = ("model", "signal", "security_id")
FILL_FIELDS = (*TRADE, "archived_fill", "fill_price_usd", "commission_usd")
MARK_FIELDS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
SIGNALS = {"prefix": ("2019-12-31",), "full": ("2019-12-31", "2020-01-31")}


def require(condition, reason):
    if not condition:
        raise ValueError(str(reason))


def rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    require(reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames)), "invalid CSV header")
    result = list(reader)
    require(all(None not in row and all(isinstance(v, str) for v in row.values()) for row in result), "invalid CSV row")
    return result


def index(data, fields):
    result = {}
    for row in data:
        key = tuple(row[name] for name in fields)
        require(all(key), ("empty key", fields, key))
        require(key not in result, ("duplicate key", fields, key))
        result[key] = row
    return result


def select(data, signals):
    return [row for row in data if row["signal"] in signals]


def write_csv(path, data, fields):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


class Locked:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.used = {}
        self.expected = dict(EXTRA)
        handoff = self._read(HANDOFF, HANDOFF_SHA)
        for line in handoff.decode("utf-8").splitlines():
            digest, rel = line.split("  ", 1)
            require(rel not in self.expected, ("duplicate handoff path", rel))
            self.expected[rel] = digest
        kit = rows(self.read(R27 + "inputs/kit.csv"))
        for row in kit:
            require(row["path"] not in self.expected, ("duplicate kit path", row["path"]))
            self.expected[row["path"]] = row["sha256"]
        tree = json.loads(self.read(INPUTS_JSON))["roles"]["terra_a"]
        require(tree["commit"] == "136a08dac2d2a6666bfc865fed851c63072210ce" and
                tree["tree"] == "70d64eab2c9ee9764b920a6d21c7318b7d19790b" and
                tree["reviewed"] == "b3673ca80d0029e7be508649f8ce5491ed3de740", "R26 tree pin differs")

    def _read(self, rel, expected):
        path = (self.root / rel).resolve()
        require(path.is_relative_to(self.root), ("input path outside repository", rel))
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise ValueError(str(("input unavailable", rel))) from error
        actual = hashlib.sha256(raw).hexdigest()
        require(actual == expected, ("input SHA mismatch", rel))
        self.used[rel] = actual
        return raw

    def read(self, rel):
        require(rel in self.expected, ("missing independent input SHA", rel))
        return self._read(rel, self.expected[rel])

    def data(self, rel):
        return rows(self.read(rel))


def r26_runner(inputs):
    # Код и его импорт проверяются по SHA стартовой ревизии до загрузки
    inputs.read(R26 + "results/terra_a/engine.py")
    inputs.read(R26 + "results/terra_a/run.py")
    inputs.read("research/hq_reviews/r22/packets.py")
    spec = importlib.util.spec_from_file_location("r26_terra_a_checked_runner", inputs.root / R26 / "results/terra_a/run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    require(Path(module.engine.__file__).resolve() == (inputs.root / R26 / "results/terra_a/engine.py").resolve(), "unexpected R26 engine import")
    return module


def verified_state(inputs, runner, signals):
    """Проверить зафиксированные собственные позиции и каждую отметку Sol 1."""
    holdings = select(inputs.data(R26 + "results/sol_1/output/holdings.csv"), signals)
    states = select(inputs.data(R26 + "results/sol_1/output/state.csv"), signals)
    universe = select(inputs.data(R25 + "inputs/universe.csv"), signals)
    expanded = select(inputs.data(R25 + "results/sol_1/output/marks.csv"), signals)
    marks = select(inputs.data(R26 + "results/sol_1/output/marks.csv"), signals)
    runner.validate_inventory(holdings, states, universe, expanded, signals)
    h = index(holdings, POSITION)
    m = index(marks, ("signal", "security_id"))
    full = index(expanded, ("signal", "security_id"))
    expected_marks = {(row["signal"], row["security_id"]) for row in holdings}
    require(set(m) == expected_marks, "six-field marks do not cover the given books")
    for key, mark in m.items():
        original = full[key]
        for field in MARK_FIELDS:
            if field == "mark_usd":
                require(Fraction(mark[field]) == Fraction(original[field]), ("mark differs", key, field))
            else:
                require(mark[field] == original[field], ("mark differs", key, field))
        require(original["admission"] == "CONDITIONAL" and original["nominal_mark_admitted"] == "1" and
                original["mark_status"] == "conditional_nominal_close", ("unadmitted mark", key))
    return holdings, marks, h


def compare_fill(got, expected):
    for field in TRADE:
        require(got[field] == expected[field], ("fill key differs", field))
    require(int(got["archived_fill"]) == int(expected["archived_fill"]), ("fill quantity differs", tuple(got[f] for f in TRADE)))
    for field in ("fill_price_usd", "commission_usd"):
        a, b = str(got[field]), expected[field]
        require((not a and not b) or (a and b and Fraction(a) == Fraction(b)),
                ("fill value differs", field, tuple(got[f] for f in TRADE)))


def sample(inputs, runner, kind, output):
    signals = SIGNALS[kind]
    order_path = R26 + "results/sol_1/output/orders.csv"
    packet_path = R25 + "pilot/nominal/" + kind + "/packets.csv"
    # Никаких цен до принятия сырых заявок и независимой описи
    original_bytes = inputs.read(order_path)
    manifest_bytes = inputs.read(packet_path)
    packet = bridge.prepare(inputs.root, original_bytes, inputs.expected[order_path], manifest_bytes,
                            inputs.expected[packet_path], legacy=True,
                            signal_filter=signals[0] if kind == "prefix" else None)
    expected_count = 30 if kind == "prefix" else 64
    require(len(packet.orders) == expected_count and {r["signal"] for r in packet.orders} == set(signals), ("packet coverage", kind))
    original = index(select(rows(original_bytes), signals), TRADE)
    normalized = index(packet.orders, TRADE)
    require(original.keys() == normalized.keys(), ("normalized keys differ", kind))
    changes = []
    for key in sorted(normalized):
        before, after = original[key], normalized[key]
        require(all(before[field] == after[field] for field in before if field != "signal_mark_usd"), ("non-mark changed", key))
        require(Fraction(before["signal_mark_usd"]) == Fraction(after["signal_mark_usd"]), ("mark value changed", key))
        if before["signal_mark_usd"] != after["signal_mark_usd"]:
            changes.append(dict(zip(TRADE, key), before=before["signal_mark_usd"], after=after["signal_mark_usd"], limit_unchanged=after["order_limit_usd"]))
    holdings, marks, _ = verified_state(inputs, runner, signals)
    session_path = R25 + "inputs/sessions.csv"
    price_path = R25 + "results/terra_a/closes.csv"
    session_bytes = inputs.read(session_path)
    price_bytes = inputs.read(price_path)
    results = []
    for signal in signals:
        window = bridge.open_window(packet, signal, session_bytes, inputs.expected[session_path],
                                    price_bytes, inputs.expected[price_path])
        got = window.fills(select(holdings, (signal,)), select(marks, (signal,)),
                           inventory_complete=True, mark_verified=True)
        require(all(row["status"] in ("FULL", "REJECT") for row in got), ("saved outcome unresolved", signal))
        results.extend(got)
    # Эталонные исходы доступны только после ответа модуля для всего примера
    reference = index(inputs.data(R25 + "pilot/nominal/" + kind + "/fills.csv"), TRADE)
    calculated = index(results, TRADE)
    require(reference.keys() == calculated.keys(), ("saved fill keys differ", kind))
    fills = []
    for key in sorted(calculated):
        got = calculated[key]
        runner.engine.validate_observed(normalized[key], reference[key])
        compare_fill(got, reference[key])
        fills.append({field: got[field] for field in FILL_FIELDS})
    write_csv(output / ("prefix_fills.csv" if kind == "prefix" else "fills.csv"), fills, FILL_FIELDS)
    return Counter(row["status"] for row in results), changes


def gap_prices(inputs, runner, output):
    cond_path = R27 + "inputs/conditions.csv"
    price_path = R25 + "results/terra_a/closes.csv"
    conditions_bytes = inputs.read(cond_path)
    prices_bytes = inputs.read(price_path)
    conditions = index(rows(conditions_bytes), PRICE)
    closes = index(rows(prices_bytes), PRICE)
    missing = {key for key, row in closes.items() if row["admissible"] == "UNKNOWN"}
    require(len(closes) == 10319 and len(conditions) == 43 and set(conditions) == missing, "43 source keys differ")
    book = runner.engine.PriceBook([closes[key] for key in sorted(missing)])
    variants = conditional.ConditionalBook(prices_bytes, inputs.expected[price_path], conditions_bytes, inputs.expected[cond_path])
    scenarios = {"zero_no_order": (0, 0, True), "positive_no_order": (1, 0, True),
                 "unknown_no_order": (None, 0, None), "zero_open_order": (0, 1, True),
                 "positive_open_order": (1, -1, True)}
    dimensions = ("submission", "execution", "valuation", "old_rights")
    result = []
    issues = []
    for key in sorted(missing):
        original, condition = closes[key], conditions[key]
        require(condition["price"] == "UNKNOWN" and condition["cause"] == original["reason"], ("condition differs", key))
        require("2019-12-31" <= key[0] <= "2020-12-30" and "2020-01-02" <= key[1] <= "2020-12-30", ("outside period", key))
        q = book.quote(*key)
        variant = variants.assess(*key)
        require(q["status"] == "UNKNOWN" and q["value_usd"] is None and q["candidate_usd"] is None, ("base promoted", key))
        require(variant["base_status"] == "UNKNOWN" and variant["conditional_candidate_usd"] is None, ("unconfirmed variant promoted", key))
        row = dict(zip(PRICE, key), symbol=condition["symbol"], original_price_status=condition["price"],
                   event_source_status=condition["event"], reason=condition["cause"],
                   possible_stock_context=condition["possible_stock"], raw_source_price_not_admitted=original["source_close_usd"],
                   event_amount_candidate=condition["candidate_usd"], alternative_date=condition["alternative"],
                   base_price_usd="", conditional_status=variant["conditional_status"],
                   conditional_price_usd="", conditional_reason=variant["reason"])
        for name, args in scenarios.items():
            gate = runner.engine.gate(q, *args)
            row.update({name + "_" + dimension: gate[dimension] for dimension in dimensions})
        result.append(row)
        issues.append(dict(zip(PRICE, key), price_status="UNKNOWN", event_source_status=condition["event"],
                           dependent_action="valuation_if_position;execution_if_order;rights_separate", reason=condition["cause"]))
    fields = (*PRICE, "symbol", "original_price_status", "event_source_status", "reason", "possible_stock_context",
              "raw_source_price_not_admitted", "event_amount_candidate", "alternative_date", "base_price_usd",
              "conditional_status", "conditional_price_usd", "conditional_reason",
              *(name + "_" + dim for name in scenarios for dim in dimensions))
    write_csv(output / "prices.csv", result, fields)
    write_csv(output / "issues.csv", issues, (*PRICE, "price_status", "event_source_status", "dependent_action", "reason"))
    return {"total": len(closes), "unknown": len(missing), "event_status": dict(sorted(Counter(x["event"] for x in conditions.values()).items())),
            "conditional_reasons": dict(sorted(Counter(x["conditional_reason"] for x in result).items()))}


def independent_zero_states(inputs, runner, output):
    windows = inputs.data(R25 + "inputs/windows.csv")
    universe = inputs.data(R25 + "inputs/universe.csv")
    index(universe, ("signal", "security_id"))
    require(len(windows) == 12, "expected 12 windows")
    ordered = sorted(row["signal"] for row in windows)
    require(len(set(ordered)) == 12, "duplicate windows")
    zero_gate = runner.engine.gate({"status": "UNKNOWN"}, 0, 0, False)
    result = []
    for signal in ordered[2:]:
        securities = {row["security_id"] for row in universe if row["signal"] == signal}
        require(securities, ("no artificial inventory coverage", signal))
        for model in ("B", "H", "M"):
            result.append(dict(signal=signal, model=model, origin="SYNTHETIC_ISOLATED", cash_usd="100000",
                               explicit_complete_inventory="1", securities=len(securities), positions="all_zero",
                               orders="none", queues="empty", valuation=zero_gate["valuation"],
                               execution=zero_gate["execution"], old_rights=zero_gate["old_rights"]))
    write_csv(output / "zero_states.csv", result, ("signal", "model", "origin", "cash_usd", "explicit_complete_inventory",
                                                   "securities", "positions", "orders", "queues", "valuation", "execution", "old_rights"))
    return len(result)


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = Locked(root)
        runner = r26_runner(inputs)
        prefix, prefix_changes = sample(inputs, runner, "prefix", output)
        full, full_changes = sample(inputs, runner, "full", output)
        require(len(prefix_changes) == 0 and len(full_changes) == 2, "unexpected legacy normalization")
        write_csv(output / "normalization.csv", full_changes, (*TRADE, "before", "after", "limit_unchanged"))
        gaps = gap_prices(inputs, runner, output)
        zero = independent_zero_states(inputs, runner, output)
        cases = test_conditional.synthetic_cases()
        require(all(row["origin"] == "SYNTHETIC" and row["check"] == "PASS" for row in cases), "conditional synthetic test failed")
        write_csv(output / "synthetic_conditions.csv", cases,
                  ("case", "origin", "signal", "date", "security_id", "base_status", "status", "candidate", "expected", "expected_candidate", "reason", "check"))
        summary = {"role": "terra_a", "code_status": "PASS", "source_price_status": "UNKNOWN",
                   "prefix": dict(sorted(prefix.items())), "full": dict(sorted(full.items())),
                   "legacy_normalized_rows": len(full_changes), "price_coverage": gaps,
                   "independent_synthetic_zero_states": zero, "synthetic_conditional_cases": len(cases),
                   "limitations": ["conditional source closes are not actual fills", "no real cash evidence was created",
                                   "event STOP and price UNKNOWN remain", "caller verifies mark and complete inventory"]}
        (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as error:
        reason = str(error)
        write_csv(output / "issues.csv", [{"signal": "", "date": "", "security_id": "", "price_status": "STOP",
                  "event_source_status": "", "dependent_action": "role_build", "reason": reason}],
                  (*PRICE, "price_status", "event_source_status", "dependent_action", "reason"))
        (output / "summary.json").write_text(json.dumps({"role": "terra_a", "code_status": "STOP", "source_price_status": "UNKNOWN", "reason": reason}, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        raise
    finally:
        if inputs:
            write_csv(output / "input_hashes.csv", [{"path": path, "sha256": digest} for path, digest in sorted(inputs.used.items())], ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
