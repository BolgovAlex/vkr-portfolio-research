#!/usr/bin/env python3
"""R28 Terra A - базовая котировка и отдельная условная переоценка"""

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
import quote
import test_quote

R25 = "research/hq_reviews/r25/"
R26 = "research/hq_reviews/r26/"
R27 = "research/hq_reviews/r27/"
R28 = "research/hq_reviews/r28/"
HANDOFF = R28 + "inputs/handoff.sha256"
HANDOFF_SHA = "61134279cf31932de731f30dfbe5f8270b40bc38d866ad8743af818cbe2c448f"
EXTRA = {
    R28 + "inputs.json": "d461fcf4de2a7ec119c66e30694dd672a03d856275dca79ffe149df940e17228",
    R26 + "results/terra_a/engine.py": "2990a0aa84bdd4623ae3c520666b0a233efb364e12e786d53f73f2674b1a227b",
    R26 + "results/terra_a/run.py": "cb994343b8195499687a37dba38ab30598c9792a8aeca20f3522074522137100",
}
TRADE = ("model", "signal", "execution", "security_id")
PRICE = ("signal", "date", "security_id")
FILL_FIELDS = (*TRADE, "archived_fill", "fill_price_usd", "commission_usd")
ISSUE_FIELDS = ("model", "signal", "execution", "date", "security_id", "scope", "status", "event_source_status", "dependent_action", "reason")
DISPUTED = {
    ("2020-05-29", "2020-06-12", "CUSIP.58933Y105"),
    ("2020-11-30", "2020-12-14", "CUSIP.58933Y105"),
    ("2020-09-30", "2020-10-08", "CUSIP.00206R102"),
}


class BuildStop(ValueError):
    def __init__(self, reason, *, key=None, action="role_build"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = key or {}
        self.action = action


def require(condition, reason, *, key=None, action="role_build"):
    if not condition:
        raise BuildStop(reason, key=key, action=action)


def rows(raw):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
    require(reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames)), "invalid CSV header")
    result = list(reader)
    require(all(None not in row and all(isinstance(v, str) for v in row.values()) for row in result), "invalid CSV row")
    return result


def csv_bytes(data, fields):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    return buffer.getvalue().encode("utf-8")


def write_csv(path, data, fields):
    path.write_bytes(csv_bytes(data, fields))


def index(data, fields):
    result = {}
    for row in data:
        key = tuple(row.get(name, "") for name in fields)
        context = {name: value for name, value in zip(fields, key) if name in ISSUE_FIELDS and value}
        require(all(key), ("empty key", fields, key), key=context, action="validate_input_keys")
        require(key not in result, ("duplicate key", fields, key), key=context, action="validate_input_keys")
        result[key] = row
    return result


def select(data, signals):
    return [row for row in data if row["signal"] in signals]


class Locked:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.used = {}
        self.expected = dict(EXTRA)
        for line in self._read(HANDOFF, HANDOFF_SHA).decode("utf-8").splitlines():
            digest, rel = line.split("  ", 1)
            require(rel not in self.expected, ("duplicate handoff path", rel))
            self.expected[rel] = digest
        for row in rows(self.read(R28 + "inputs/kit.csv")):
            require(row["path"] not in self.expected, ("duplicate kit path", row["path"]))
            self.expected[row["path"]] = row["sha256"]
        role = json.loads(self.read(R28 + "inputs.json"))["roles"]["terra_a"]
        require(role["commit"] == "b88c863120639ded79d717b2e68fed5751f412fb" and
                role["tree"] == "fdd6495ba148f8c3cc73e798544e00f64005cad1" and
                role["reviewed"] == "9d70f8afd10839c4c7299444f4f2c5a3bc13a9b0", "R27 tree pin differs")

    def _read(self, rel, expected):
        path = (self.root / rel).resolve()
        require(path.is_relative_to(self.root), ("input path outside repository", rel))
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise BuildStop(("input unavailable", rel), action="read_locked_input") from error
        require(hashlib.sha256(raw).hexdigest() == expected, ("input SHA mismatch", rel), action="verify_input_sha")
        self.used[rel] = expected
        return raw

    def read(self, rel):
        require(rel in self.expected, ("missing independent input SHA", rel), action="verify_input_sha")
        return self._read(rel, self.expected[rel])

    def data(self, rel):
        return rows(self.read(rel))


def locked_r26(inputs):
    for rel in (R26 + "results/terra_a/engine.py", R26 + "results/terra_a/run.py", R27 + "results/terra_a/bridge.py",
                R27 + "results/terra_a/conditional.py", "research/hq_reviews/r22/packets.py"):
        inputs.read(rel)
    path = inputs.root / R26 / "results/terra_a/run.py"
    spec = importlib.util.spec_from_file_location("r28_pinned_r26_runner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    require(Path(module.engine.__file__).resolve() == (inputs.root / R26 / "results/terra_a/engine.py").resolve(), "unexpected R26 engine import")
    return module


def prepare_packets(inputs):
    bridge = quote.bridge(inputs.root)
    packets = {}
    for kind in ("prefix", "full"):
        base = R25 + "pilot/nominal/" + kind + "/"
        order_path, manifest_path = base + "orders.csv", base + "packets.csv"
        packets[kind] = bridge.prepare(inputs.root, inputs.read(order_path), inputs.expected[order_path],
                                       inputs.read(manifest_path), inputs.expected[manifest_path], legacy=True)
    zero_path = R27 + "results/terra_a/output/zero_states.csv"
    zero = [row for row in inputs.data(zero_path) if row["model"] == "H"]
    require(len(zero) == 10 and len({row["signal"] for row in zero}) == 10, "synthetic package coverage")
    for row in zero:
        signal, execution = row["signal"], row["execution_date"]
        require(row["origin"] == "SYNTHETIC_ISOLATED" and row["orders"] == "none" and row["check"] == "PASS", ("untrusted synthetic package", signal))
        order_bytes = csv_bytes([], bridge.ORDER_FIELDS)
        group = ("H", signal, execution)
        commitment = hashlib.sha256(json.dumps([group, []], ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()
        manifest_bytes = csv_bytes([dict(zip(bridge.PACKET_FIELDS[:3], group), order_count="0", orders_sha256=commitment)], bridge.PACKET_FIELDS)
        packets[signal] = bridge.prepare(inputs.root, order_bytes, row["orders_sha256"], manifest_bytes, row["manifest_sha256"])
        require(packets[signal].orders == [], ("unexpected synthetic order", signal))
    return packets


def compare_fill(got, expected):
    for field in TRADE:
        require(got[field] == expected[field], ("fill key differs", field))
    require(int(got["archived_fill"]) == int(expected["archived_fill"]), ("fill quantity differs", tuple(got[f] for f in TRADE)))
    for field in ("fill_price_usd", "commission_usd"):
        a, b = str(got[field]), expected[field]
        require((not a and not b) or (a and b and Fraction(a) == Fraction(b)), ("fill value differs", field, tuple(got[f] for f in TRADE)))


def open_quote(inputs, packet, signal, session_bytes, price_bytes, condition_bytes):
    return quote.open_window(inputs.root, packet, signal, session_bytes, inputs.expected[R25 + "inputs/sessions.csv"],
                             price_bytes, inputs.expected[R25 + "results/terra_a/closes.csv"],
                             condition_bytes, inputs.expected[R27 + "inputs/conditions.csv"])


def short_example(inputs, runner, packets, session_bytes, price_bytes, condition_bytes, output):
    checks = []
    for kind, signals, expected_count in (("prefix", ("2019-12-31",), 30), ("full", ("2019-12-31", "2020-01-31"), 64)):
        base = R25 + "pilot/nominal/" + kind + "/"
        holdings = select(inputs.data(base + "holdings.csv"), signals)
        states = select(inputs.data(base + "state.csv"), signals)
        universe = select(inputs.data(R25 + "inputs/universe.csv"), signals)
        marks = select(inputs.data(R25 + "results/sol_1/output/marks.csv"), signals)
        runner.validate_inventory(holdings, states, universe, marks, signals)
        calculated = []
        for signal in signals:
            window = open_quote(inputs, packets[kind], signal, session_bytes, price_bytes, condition_bytes)
            calculated.extend(window.fills(select(holdings, (signal,)), select(marks, (signal,)), inventory_complete=True))
        require(len(calculated) == expected_count, ("saved outcome count differs", kind), action="compare_saved_fill")
        for row in calculated:
            require(row["status"] in ("FULL", "REJECT"), ("saved outcome unresolved", row["status"], row["reason"]), key={field: row[field] for field in TRADE}, action="compare_saved_fill")
        # Эталон читается после ответа базового пути для всего примера
        reference_path = R27 + "results/terra_a/output/" + ("prefix_fills.csv" if kind == "prefix" else "fills.csv")
        reference = index(inputs.data(reference_path), TRADE)
        actual = index(calculated, TRADE)
        orders = index(packets[kind].orders, TRADE)
        require(reference.keys() == actual.keys(), ("saved fill keys differ", kind))
        for key in sorted(actual):
            try:
                runner.engine.validate_observed(orders[key], reference[key])
                compare_fill(actual[key], reference[key])
            except ValueError as error:
                raise BuildStop(str(error), key=dict(zip(TRADE, key)), action="compare_saved_fill") from error
        checks.append(dict(example=kind, source="R27_BASE", orders=expected_count, matched=len(reference), status="PASS"))
    write_csv(output / "short_checks.csv", checks, ("example", "source", "orders", "matched", "status"))
    return {row["example"]: row["matched"] for row in checks}


def actual_quotes(inputs, packets, session_bytes, price_bytes, condition_bytes, output):
    conditions = index(rows(condition_bytes), PRICE)
    source = index(rows(price_bytes), PRICE)
    previous = index(inputs.data(R27 + "results/terra_a/output/prices.csv"), PRICE)
    unknown = {key for key, row in source.items() if row["admissible"] == "UNKNOWN"}
    require(len(source) == 10319 and len(conditions) == 43 and set(conditions) == unknown == set(previous), "43 source keys differ")
    require({key[0] for key in conditions} == set(packets) - {"prefix", "full"}, "ten signal packets differ")
    windows = {signal: open_quote(inputs, packets[signal], signal, session_bytes, price_bytes, condition_bytes)
               for signal in sorted({key[0] for key in conditions})}
    output_rows, issues, disputed = [], [], []
    for key in sorted(conditions):
        signal, day, security_id = key
        condition, original, old = conditions[key], source[key], previous[key]
        key_fields = dict(zip(PRICE, key))
        require("2019-12-31" <= signal <= "2020-12-30" and "2020-01-02" <= day <= "2020-12-30", ("outside period", key), key=key_fields, action="quote_price")
        require(condition["price"] == "UNKNOWN" and condition["cause"] == original["reason"] and old["original_price_status"] == "UNKNOWN", ("source condition differs", key), key=key_fields, action="quote_price")
        window = windows[signal]
        base = window.quote(day, security_id)
        require(base["status"] == "UNKNOWN" and base["value_usd"] is None, ("base price changed", key), key=key_fields, action="quote_price")
        zero = window.valuation("H", day, security_id, held_after=0, pending_order=0, position_verified=True)
        positive = window.valuation("H", day, security_id, held_after=1, pending_order=0, position_verified=True)
        unknown_position = window.valuation("H", day, security_id, held_after=None, pending_order=0, position_verified=False)
        open_order = window.valuation("H", day, security_id, held_after=0, pending_order=1, position_verified=True)
        unverified = window.valuation("H", day, security_id, held_after=0, pending_order=0, position_verified=False)
        no_approval = window.valuation("H", day, security_id, held_after=1, pending_order=0, position_verified=True, allow_conditional=True)
        forbidden = [window.valuation("H", day, security_id, held_after=1, pending_order=0, position_verified=True,
                                      allow_conditional=True, action=action) for action in ("EXECUTION", "SIGNAL_MARK", "LIMIT")]
        values = (zero, positive, unknown_position, open_order, unverified, no_approval, *forbidden)
        require(all(value["base_status"] == "UNKNOWN" and value["base_price_usd"] is None and value["value_usd"] is None for value in values), ("real price promoted", key), key=key_fields, action="valuation")
        require(all(value["base_reason"] == base["reason"] == original["reason"] and value["base_source_status"] == base["source_status"] for value in values), ("base diagnostics lost", key), key=key_fields, action="valuation")
        require(zero["status"] == "NOT_REQUIRED" and all(value["status"] == "UNKNOWN" for value in (positive, unknown_position, open_order, unverified, no_approval)) and all(value["status"] == "NOT_PERMITTED" for value in forbidden), ("action gate differs", key), key=key_fields, action="valuation")
        require(all(value["rights_status"] == "NOT_ASSESSED" for value in values), ("rights changed", key), key=key_fields, action="valuation")
        output_rows.append(dict(zip(PRICE, key), symbol=condition["symbol"], scenario_model="H", position_stage="POST_TRADE", origin="REAL_SOURCE_SYNTHETIC_POSITIONS", base_status=base["status"],
                           base_price_usd="", base_source_status=zero["base_source_status"], source_reason=zero["base_reason"], event_source_status=condition["event"],
                           zero_action=zero["status"], zero_base_status=zero["base_status"], positive_action=positive["status"],
                           unknown_position_action=unknown_position["status"], open_order_action=open_order["status"],
                           unverified_zero_action=unverified["status"], optin_without_approval=no_approval["status"],
                           no_approval_reason=no_approval["reason"], execution_conditional=forbidden[0]["status"],
                           signal_mark_conditional=forbidden[1]["status"], limit_conditional=forbidden[2]["status"],
                           rights_status="NOT_ASSESSED", real_approval="NONE"))
        issues.append(dict(zip(PRICE, key), model="", execution="", scope="price", status="UNKNOWN", event_source_status=condition["event"],
                           dependent_action="valuation_if_position;execution_if_order;rights_separate", reason=condition["cause"]))
        if key in DISPUTED:
            disputed.append(dict(zip(PRICE, key), symbol=condition["symbol"], scenario_model="H", raw_source_price_not_admitted=original["source_close_usd"],
                                 event_amount_candidate=condition["candidate_usd"], event_unit="USD/share", date_status=condition["date_status"],
                                 alternative_date=condition["alternative"], planned_date=condition["planned"], base_status=base["status"],
                                 base_source_status=no_approval["base_source_status"], base_reason=no_approval["base_reason"],
                                 conditional_status=no_approval["status"], conditional_price_usd="", action_reason=no_approval["reason"], real_approval="NONE"))
    require({tuple(row[field] for field in PRICE) for row in disputed} == DISPUTED, "disputed cases missing")
    write_csv(output / "quotes.csv", output_rows, (*PRICE, "symbol", "scenario_model", "position_stage", "origin", "base_status", "base_price_usd", "base_source_status", "source_reason", "event_source_status",
              "zero_action", "zero_base_status", "positive_action", "unknown_position_action", "open_order_action", "unverified_zero_action",
              "optin_without_approval", "no_approval_reason", "execution_conditional", "signal_mark_conditional", "limit_conditional", "rights_status", "real_approval"))
    write_csv(output / "disputed.csv", disputed, (*PRICE, "symbol", "scenario_model", "raw_source_price_not_admitted", "event_amount_candidate", "event_unit", "date_status",
              "alternative_date", "planned_date", "base_status", "base_source_status", "base_reason", "conditional_status", "conditional_price_usd", "action_reason", "real_approval"))
    write_csv(output / "issues.csv", issues, ISSUE_FIELDS)
    return {"total": len(source), "unknown": len(conditions), "event_status": dict(sorted(Counter(row["event"] for row in conditions.values()).items())), "disputed": len(disputed), "real_approvals": 0}


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = Locked(root)
        runner = locked_r26(inputs)
        # Пакеты короткого примера и десяти независимых окон фиксируются до чтения цен
        packets = prepare_packets(inputs)
        session_bytes = inputs.read(R25 + "inputs/sessions.csv")
        price_bytes = inputs.read(R25 + "results/terra_a/closes.csv")
        condition_bytes = inputs.read(R27 + "inputs/conditions.csv")
        short = short_example(inputs, runner, packets, session_bytes, price_bytes, condition_bytes, output)
        coverage = actual_quotes(inputs, packets, session_bytes, price_bytes, condition_bytes, output)
        cases = test_quote.synthetic_cases()
        require(cases and all(row["origin"] == "SYNTHETIC" and row["check"] == "PASS" and row["real_approval"] == "NONE" for row in cases), "conditional synthetic test failed")
        write_csv(output / "synthetic_cases.csv", cases, tuple(cases[0]))
        summary = {"role": "terra_a", "code_status": "PASS", "source_price_status": "UNKNOWN", "short": short,
                   "price_coverage": coverage, "synthetic_conditional_cases": len(cases),
                   "limitations": ["no real cash evidence or authorizations", "conditional price for synthetic valuation only",
                                   "event STOP and price UNKNOWN remain", "caller verifies own post-trade position"]}
        (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as error:
        reason = "input/output unavailable" if isinstance(error, OSError) else getattr(error, "reason", str(error))
        key = getattr(error, "key", {})
        key = key if isinstance(key, dict) else {}
        action = getattr(error, "action", "role_build") or "role_build"
        issue = {field: key.get(field, "") for field in ("model", "signal", "execution", "date", "security_id")}
        issue.update(scope=action, status="STOP", event_source_status="", dependent_action=action, reason=reason)
        write_csv(output / "issues.csv", [issue], ISSUE_FIELDS)
        (output / "summary.json").write_text(json.dumps({"role": "terra_a", "code_status": "STOP", "source_price_status": "UNKNOWN", "reason": reason}, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        raise
    finally:
        if inputs:
            write_csv(output / "input_hashes.csv", [{"path": path, "sha256": digest} for path, digest in sorted(inputs.used.items())], ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
