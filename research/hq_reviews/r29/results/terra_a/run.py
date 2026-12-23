#!/usr/bin/env python3
"""R29 Terra A - независимые входы цен и короткий контроль"""

import csv
import hashlib
import importlib.util
import io
import json
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import access
import needs
prices = access.prices

R25 = "research/hq_reviews/r25/"
R26 = "research/hq_reviews/r26/"
R27 = "research/hq_reviews/r27/"
R28 = "research/hq_reviews/r28/"
R29 = "research/hq_reviews/r29/"
HANDOFF = R29 + "inputs/handoff.sha256"
HANDOFF_SHA = "b597201d0266ebdeae7ab86e6bfbb68ef3e90669f6a39d13968f8d4679927317"
SAMPLE_PINS = R29 + "results/terra_a/sample_pins.csv"
PACKET_PINS = R29 + "results/terra_a/packet_pins.csv"
EXTRA = {
    R29 + "inputs.json": "edefa26c9b4da16c1043f8cb32873b37b1a5f6deb3dbfee4998f1608b3aa6598",
    SAMPLE_PINS: "6e5fe6b8a211a6d68b62e51bbe741f9197fdf8f01846b78697875ca8950c92f5",
    PACKET_PINS: "1efa5eee1e3f5fb7a031e8de1200cc50887df2577699d808310907d1fa7324de",
    R26 + "results/terra_a/engine.py": "2990a0aa84bdd4623ae3c520666b0a233efb364e12e786d53f73f2674b1a227b",
    R26 + "results/terra_a/run.py": "cb994343b8195499687a37dba38ab30598c9792a8aeca20f3522074522137100",
}
DATASET_PINS = {"nominal": "45c348c1651ff076880ac4691ba68d822b84a5d6ec6e9d552e7bd6a6bac46a9b",
                "zero": "a41ee23207e82cf6fe39016f43b89132c0d7ac2c27ec19092cb01afd0c3fd465"}
TRADE = ("model", "signal", "execution", "security_id")
PRICE = ("signal", "date", "security_id")
ISSUE_FIELDS = ("path", "model", "signal", "execution", "date", "security_id", "scope", "status", "event_source_status", "dependent_action", "reason")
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
        for row in rows(self.read(R29 + "inputs/kit.csv")):
            require(row["path"] not in self.expected, ("duplicate kit path", row["path"]))
            self.expected[row["path"]] = row["sha256"]
        role = json.loads(self.read(R29 + "inputs.json"))["roles"]["terra_a"]
        require(role["commit"] == "cdeaa0d5ac35e527744ef9781b79ac4eec259a83" and
                role["tree"] == "f75855bcc9b9c333da602d8f1d9e7fbe5afce0ea" and
                role["reviewed"] == "047e34514e5167ce097767564378ba4d828a9a19", "R28 tree pin differs")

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
                R27 + "results/terra_a/conditional.py", R28 + "results/terra_a/quote.py", "research/hq_reviews/r22/packets.py"):
        inputs.read(rel)
    path = inputs.root / R26 / "results/terra_a/run.py"
    spec = importlib.util.spec_from_file_location("r29_pinned_r26_runner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    require(Path(module.engine.__file__).resolve() == (inputs.root / R26 / "results/terra_a/engine.py").resolve(), "unexpected R26 engine import")
    return module


def verify_schedule(inputs):
    slot_path = R29 + "inputs/slots.csv"
    slot_bytes = inputs.read(slot_path)
    slots = rows(slot_bytes)
    windows = index(inputs.data(R25 + "inputs/windows.csv"), ("signal",))
    keyed = index(slots, ("path", "model", "signal"))
    require(len(slots) == 72 and len({row["slot"] for row in slots}) == 72 and len(windows) == 12, "schedule coverage")
    require(all(row["authorization"] == "NOT_GRANTED" for row in slots), "schedule has authorization")
    for path in ("nominal", "zero"):
        for model in ("H", "B", "M"):
            group = [row for row in slots if row["path"] == path and row["model"] == model]
            require(len(group) == 12 and {row["signal"] for row in group} == {key[0] for key in windows}, ("schedule book coverage", path, model))
            for row in group:
                window = windows[(row["signal"],)]
                require(all(row[field] == window[field] for field in ("execution", "end", "sessions")), ("slot window differs", path, model, row["signal"]))
    return slot_bytes, keyed, windows


def compare_fill(got, expected):
    for field in TRADE:
        require(got[field] == expected[field], ("fill key differs", field))
    require(int(got["archived_fill"]) == int(expected["archived_fill"]), ("fill quantity differs", tuple(got[f] for f in TRADE)))
    for field in ("fill_price_usd", "commission_usd"):
        a, b = str(got[field]), expected[field]
        require((not a and not b) or (a and b and Fraction(a) == Fraction(b)), ("fill value differs", field, tuple(got[f] for f in TRADE)))


def short_example(inputs, runner, reader, dataset, slots, pins, packet_pins):
    path = dataset.path
    base = R25 + "pilot/nominal/full/"
    # Каждый проход повторно читает закрепленные архивные входы, не исходы другого прохода
    orders = inputs.data(base + "orders.csv")
    packets = inputs.data(base + "packets.csv")
    holdings = inputs.data(base + "holdings.csv")
    states = inputs.data(base + "state.csv")
    universe = inputs.data(R25 + "inputs/universe.csv")
    mark_rows = rows(dataset.marks_bytes)
    packet_index = index(packets, ("model", "signal", "execution"))
    order_fields = ("model", "signal", "execution", "security_id", "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
    packet_fields = ("model", "signal", "execution", "order_count", "orders_sha256")
    holding_fields = ("model", "signal", "security_id", "held_shares")
    actual = []
    prefix_count = 0
    for signal in ("2019-12-31", "2020-01-31"):
        runner.validate_inventory(select(holdings, (signal,)), select(states, (signal,)), select(universe, (signal,)), select(mark_rows, (signal,)), (signal,))
        for model in ("B", "H", "M"):
            slot = slots[(path, model, signal)]
            group = (model, signal, slot["execution"])
            pin = pins[group]
            packet_pin = packet_pins[(path, *group)]
            require((packet_pin["orders_sha256"], packet_pin["packets_sha256"]) ==
                    (pin["orders_sha256"], pin["packets_sha256"]),
                    ("packet commitments disagree", path, group),
                    key={"path": path, "model": model, "signal": signal}, action="verify_packet_commitment")
            selected = [row for row in orders if (row["model"], row["signal"], row["execution"]) == group]
            holdings_group = [{name: row[name] for name in holding_fields} for row in holdings if row["model"] == model and row["signal"] == signal]
            order_bytes = csv_bytes(selected, order_fields)
            packet_bytes = csv_bytes([packet_index[group]], packet_fields)
            holding_bytes = csv_bytes(holdings_group, holding_fields)
            # Сигнальная отметка доступна до подтверждения пакета
            mark = reader.mark(slot, selected[0]["security_id"])
            require(mark["status"] == "CONDITIONAL" and Fraction(mark["mark_usd"]) == Fraction(selected[0]["signal_mark_usd"]), ("signal mark differs", group), key={"path": path, "model": model, "signal": signal}, action="signal_mark")
            packet = reader.prepare(slot, order_bytes, pin["orders_sha256"], packet_bytes,
                                    pin["packets_sha256"], packet_pin["commitment_sha256"])
            day = reader.open_day(packet, slot["execution"])
            result = day.fills(holding_bytes, pin["holdings_sha256"], pin[path + "_holdings_commitment"])
            for row in result:
                require(row["status"] in ("FULL", "REJECT"), ("saved outcome unresolved", row["status"], row["reason"]), key={"path": path, **{field: row[field] for field in TRADE}}, action="compare_saved_fill")
            actual.extend(result)
        if signal == "2019-12-31":
            prefix_path = R27 + "results/terra_a/output/prefix_fills.csv"
            reference = index(inputs.data(prefix_path), TRADE)
            current = index(actual, TRADE)
            require(current.keys() == reference.keys() and len(current) == 30, ("prefix keys differ", path))
            for key in sorted(current):
                try:
                    compare_fill(current[key], reference[key])
                except ValueError as error:
                    raise BuildStop(str(error), key={"path": path, **dict(zip(TRADE, key))}, action="compare_saved_fill") from error
            prefix_count = len(current)
    # Каждый путь читает внешний R27 эталон после собственных 64 ответов
    full_path = R27 + "results/terra_a/output/fills.csv"
    reference = index(inputs.data(full_path), TRADE)
    current = index(actual, TRADE)
    require(current.keys() == reference.keys() and len(current) == 64, ("full keys differ", path))
    for key in sorted(current):
        try:
            compare_fill(current[key], reference[key])
        except ValueError as error:
            raise BuildStop(str(error), key={"path": path, **dict(zip(TRADE, key))}, action="compare_saved_fill") from error
    return dict(path=path, prefix=prefix_count, full=len(current), status="PASS", authorization="NOT_GRANTED")


def coverage_rows(dataset, windows):
    receipt = dataset.receipt
    require(receipt["commitment_sha256"] == DATASET_PINS[dataset.path], ("dataset commitment differs", dataset.path))
    result = []
    for row in dataset.coverage:
        signal = row["signal"]
        window = windows[(signal,)]
        require(row["marks_count"] == int(window["known"]) and row["closes_count"] == int(window["daily_keys"]), ("window coverage differs", dataset.path, signal))
        result.append(dict(row, execution=window["execution"], end=window["end"], sessions=window["sessions"],
                           dataset_commitment=receipt["commitment_sha256"], authorization="NOT_GRANTED"))
    require(len(result) == 12 and sum(row["closes_count"] for row in result) == 10319 and sum(row["close_unknown"] for row in result) == 43, ("dataset coverage differs", dataset.path))
    return result


def disputed_rows(inputs, dataset):
    source = index(rows(dataset.closes_bytes), PRICE)
    dependencies = index(inputs.data(R29 + "inputs/dependencies.csv"), PRICE)
    require(len(dependencies) == 43, "dependency coverage")
    output = []
    for key in sorted(DISPUTED):
        row, dep = source[key], dependencies[key]
        context = {"path": dataset.path, **dict(zip(PRICE, key))}
        require(row["admissible"] == "UNKNOWN" and row["admissible_close_usd"] == "" and dep["authorization"] == "NONE", ("disputed price promoted", key), key=context, action="report_disputed")
        require(Fraction(row["source_close_usd"]) == Fraction(dep["candidate_close_not_admitted"]), ("raw close differs", key), key=context, action="report_disputed")
        output.append(dict(path=dataset.path, **dict(zip(PRICE, key)), symbol=dep["symbol"], raw_close_not_admitted=row["source_close_usd"],
                           dividend_per_share_not_admitted=dep["candidate_per_share_not_admitted"], alternative_date=dep["alternative"],
                           planned_date=dep["plan"], price_status=row["admissible"], event_status=dep["event"], authorization="NONE"))
    return output


def issue_rows(inputs, dataset):
    closes = index(rows(dataset.closes_bytes), PRICE)
    dependencies = index(inputs.data(R29 + "inputs/dependencies.csv"), PRICE)
    missing = {key for key, row in closes.items() if row["admissible"] == "UNKNOWN"}
    require(len(missing) == 43 and missing == set(dependencies), ("source issue keys differ", dataset.path))
    result = []
    for key in sorted(missing):
        source, dep = closes[key], dependencies[key]
        require(dep["price"] == "UNKNOWN" and dep["authorization"] == "NONE", ("source issue status differs", key), key={"path": dataset.path, **dict(zip(PRICE, key))}, action="report_source_issue")
        result.append(dict(path=dataset.path, model="", execution="", **dict(zip(PRICE, key)), scope="price",
                           status="UNKNOWN", event_source_status=dep["event"],
                           dependent_action="valuation_if_position;execution_if_order", reason=source["reason"]))
    unknown_marks = [row for row in rows(dataset.marks_bytes) if row["nominal_mark_admitted"] == "0"]
    require(len(unknown_marks) == 1, ("unknown mark count differs", dataset.path))
    mark = unknown_marks[0]
    result.append(dict(path=dataset.path, model="", signal=mark["signal"], execution=mark["next_session"], date="",
                       security_id=mark["security_id"], scope="signal_mark", status="UNKNOWN", event_source_status="",
                       dependent_action="signal_if_required", reason=mark["mark_status"]))
    return result


def cases(output):
    fixtures = [
        ("signal_active_zero", "SIGNAL", 0, None, True, True, "REQUIRED"),
        ("signal_inactive_zero", "SIGNAL", 0, None, False, True, "NOT_REQUIRED"),
        ("signal_inactive_positive", "SIGNAL", 1, None, False, True, "REQUIRED"),
        ("signal_inactive_unknown", "SIGNAL", None, None, False, True, "UNKNOWN"),
        ("execution_zero_no_order", "EXECUTION", 0, 0, None, True, "NOT_REQUIRED"),
        ("execution_zero_buy", "EXECUTION", 0, 1, None, True, "REQUIRED"),
        ("execution_positive_sell", "EXECUTION", 1, -1, None, True, "REQUIRED"),
        ("execution_unknown_order", "EXECUTION", 1, None, None, True, "UNKNOWN"),
        ("valuation_zero_no_order", "VALUATION", 0, 0, None, True, "NOT_REQUIRED"),
        ("valuation_positive", "VALUATION", 1, 0, None, True, "REQUIRED"),
        ("valuation_unknown_position", "VALUATION", None, 0, None, True, "UNKNOWN"),
        ("valuation_pending_order", "VALUATION", 0, 1, None, True, "UNKNOWN"),
    ]
    result = []
    for case, phase, position, order, active, signal_needed, expected in fixtures:
        item = needs.price_need(phase, source_status="UNKNOWN", position=position, order=order, active=active, signal_needed=signal_needed)
        require(item["action_status"] == expected and item["source_status"] == "UNKNOWN" and item["rights_status"] == "SEPARATE", ("need case differs", case))
        result.append(dict(case=case, origin="SYNTHETIC", position="UNKNOWN" if position is None else position,
                           order="UNKNOWN" if order is None else order, active="UNKNOWN" if active is None else str(active).lower(),
                           expected=expected, check="PASS", **item))
    write_csv(output / "cases.csv", result, ("case", "origin", "phase", "position", "order", "active", "source_status", "action_status", "reason", "rights_status", "expected", "check"))
    original = dict(signal="2020-05-29", date="2020-06-12", security_id="CUSIP.SYNTH", source_rows="1", source_status="conditional_nominal_vendor_close",
                    source_close_usd="100.005", share_factor_from_anchor="1.0", cash_failure="false", basis_failure="false", unit="USD",
                    admissible="OK", admissible_close_usd="100.005", reason="")
    adjusted = prices.synthetic_transform(original, kind="closes", bps=1, origin="SYNTHETIC")
    exact = Fraction("100.005") * (Fraction(1) + Fraction(1, 10000))
    require(Fraction(adjusted["source_close_usd"]) == exact and Fraction(adjusted["admissible_close_usd"]) == exact and adjusted["admissible"] == "OK", "synthetic nonzero adjustment differs")
    write_csv(output / "synthetic_adjustments.csv", [dict(origin="SYNTHETIC", adjustment_bps="1", source_price="100.005", adjusted_price=str(exact),
              price_status=adjusted["admissible"], rounded="NO", check="PASS")], ("origin", "adjustment_bps", "source_price", "adjusted_price", "price_status", "rounded", "check"))
    return len(result)


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = Locked(root)
        runner = locked_r26(inputs)
        slot_bytes, slots, windows = verify_schedule(inputs)
        session_bytes = inputs.read(R25 + "inputs/sessions.csv")
        condition_bytes = inputs.read(R27 + "inputs/conditions.csv")
        pins = index(inputs.data(SAMPLE_PINS), ("model", "signal", "execution"))
        require(len(pins) == 6, "six independent sample commitments required")
        packet_pins = index(inputs.data(PACKET_PINS), ("path", "model", "signal", "execution"))
        require(set(packet_pins) == {(path, *group) for path in ("nominal", "zero") for group in pins},
                "twelve path-specific packet commitments required")
        all_coverage, all_disputed, all_issues, replay, receipts = [], [], [], [], []
        for path in ("nominal", "zero"):
            # Повторное чтение и построение выполняются внутри каждого прохода
            inputs.read(prices.MARKS_PATH)
            inputs.read(prices.CLOSES_PATH)
            dataset = prices.build(inputs.root, path, trusted_marks_sha256=inputs.expected[prices.MARKS_PATH],
                                   trusted_closes_sha256=inputs.expected[prices.CLOSES_PATH])
            require(dataset.path == path and dataset.receipt["commitment_sha256"] == DATASET_PINS[path], ("wrong dataset path", path))
            reader = access.Access(inputs.root, dataset, DATASET_PINS[path], slot_bytes, inputs.expected[R29 + "inputs/slots.csv"],
                                   session_bytes, inputs.expected[R25 + "inputs/sessions.csv"], condition_bytes, inputs.expected[R27 + "inputs/conditions.csv"])
            all_coverage.extend(coverage_rows(dataset, windows))
            all_disputed.extend(disputed_rows(inputs, dataset))
            all_issues.extend(issue_rows(inputs, dataset))
            replay.append(short_example(inputs, runner, reader, dataset, slots, pins, packet_pins))
            receipts.append(dataset.receipt)
        coverage_fields = ("path", "signal", "execution", "end", "sessions", "marks_count", "mark_ok", "mark_unknown", "mark_available", "closes_count",
                           "close_ok", "close_unknown", "close_raw_available", "close_admissible_available", "marks_sha256", "closes_sha256", "dataset_commitment", "authorization")
        write_csv(output / "prices.csv", all_coverage, coverage_fields)
        write_csv(output / "disputed.csv", all_disputed, ("path", *PRICE, "symbol", "raw_close_not_admitted", "dividend_per_share_not_admitted", "alternative_date", "planned_date", "price_status", "event_status", "authorization"))
        write_csv(output / "issues.csv", all_issues, ISSUE_FIELDS)
        write_csv(output / "replay_checks.csv", replay, ("path", "prefix", "full", "status", "authorization"))
        write_csv(output / "dataset_receipts.csv", receipts, tuple(receipts[0]))
        case_count = cases(output)
        summary = {"role": "terra_a", "code_status": "PASS", "source_price_status": "UNKNOWN", "schedule_slots": 72,
                   "schedule_authorization": "NOT_GRANTED", "paths": ["nominal", "zero"], "windows_per_path": 12,
                   "closes_per_path": 10319, "unknown_closes_per_path": 43, "unknown_marks_per_path": 1,
                   "saved_fills_per_path": 64, "saved_prefix_per_path": 30, "synthetic_need_cases": case_count,
                   "limitations": ["no new trades, search or annual portfolio", "no real cash evidence or authorizations",
                                   "conditional close is not actual execution", "path provenance is externally attested"]}
        (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as error:
        reason = "input/output unavailable" if isinstance(error, OSError) else getattr(error, "reason", str(error))
        key = getattr(error, "key", {})
        key = key if isinstance(key, dict) else {}
        action = getattr(error, "action", "role_build") or "role_build"
        issue = {field: key.get(field, "") for field in ("path", "model", "signal", "execution", "date", "security_id")}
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
