#!/usr/bin/env python3
"""R30 Terra A - проверка передачи сохраненного пакета и исходных цен"""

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
import market
import price_audit

R25 = "research/hq_reviews/r25/"
R26 = "research/hq_reviews/r26/"
R27 = "research/hq_reviews/r27/"
R28 = "research/hq_reviews/r28/"
R29 = "research/hq_reviews/r29/"
R30 = "research/hq_reviews/r30/"
HANDOFF = R30 + "inputs/handoff.sha256"
HANDOFF_SHA = "f1e57357f978a690301b17e930c627850f42e6bcb6ec2d59f38f263276807a2a"
SAMPLE = R30 + "results/terra_a/sample_pins.csv"
EXTRA = {
    R30 + "inputs.json": "d51258d6808fece78a425d577179dbf26495d5195825e966c4143c345535e728",
    SAMPLE: "dd2ddec19ca1bf01b421749f95467cf1e3bbf054d0a95227179d664a95d60678",
    R25 + "results/terra_a/input_hashes.json": "16e2a48970235f608de4985fc3d14c19d00b6f5ce832eb15e5fb9397aa304f96",
    R26 + "results/terra_a/engine.py": "2990a0aa84bdd4623ae3c520666b0a233efb364e12e786d53f73f2674b1a227b",
    "research/data_foundation/s04/development_daily_paths.parquet": "e997e112023fa8bd402d964c39ed833775eb96c6ddcc4ff3c346d2526169574c",
    "research/stage_close/s04_causal/nominal_signal_marks.parquet": "262b3d0b4e4c7d841e4f290315a5fff1f7e18a58cb87854d17dd4f9efa772e4e",
    "research/data_foundation/s04/README.md": "37cd6013ca5b6fb9349900ab809f64a1327cfceeedce934c50b98fd84605309f",
    "research/stage_close/s04_causal/README.md": "529fdb944e53270814777910561811c06a18a72987a3d34be4b2d6bf7c18e35c",
}
DATASETS = {
    "nominal": "45c348c1651ff076880ac4691ba68d822b84a5d6ec6e9d552e7bd6a6bac46a9b",
    "zero": "a41ee23207e82cf6fe39016f43b89132c0d7ac2c27ec19092cb01afd0c3fd465",
}
ORDER_FIELDS = ("model", "signal", "execution", "security_id", "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
PACKET_FIELDS = ("model", "signal", "execution", "order_count", "orders_sha256")
HOLDING_FIELDS = ("model", "signal", "security_id", "held_shares")
TRADE = ("model", "signal", "execution", "security_id")
PACKET_OUT = ("case", "test_scope", "path", "slot", "model", "signal", "execution", "orders", "outcomes", "status", "reason", "last_accepted_date", "price_calls", "authorization")
FILL_OUT = ("path", "test_scope", "slot", *TRADE, "status", "archived_fill", "fill_price_usd", "commission_usd", "authorization")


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
    result = list(reader)
    require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in result), "malformed CSV")
    return result


def encode_csv(fields, items):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(items)
    return out.getvalue().encode("utf-8")


def canonical(item):
    return json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def index(items, fields):
    result = {}
    for row in items:
        key = tuple(row[name] for name in fields)
        require(key not in result, "duplicate key", key=dict(zip(fields, key)))
        result[key] = row
    return result


def write_csv(path, items, fields):
    path.write_bytes(encode_csv(fields, items))


class Locked:
    """Проверить handoff и хеш каждого действительно прочитанного входа"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.used = {}
        self.expected = {HANDOFF: HANDOFF_SHA, **EXTRA}
        raw = self.read(HANDOFF)
        for line in raw.decode("utf-8").splitlines():
            digest, path = line.split("  ", 1)
            require(path not in self.expected, "duplicate handoff entry", key={"path": path}, action="verify_handoff")
            self.expected[path] = digest
        kit = rows(self.read(R30 + "inputs/kit.csv"))
        for row in kit:
            path, digest = row["path"], row["sha256"]
            if path in self.expected:
                require(self.expected[path] == digest, "conflicting input SHA", key={"path": path}, action="verify_kit")
            self.expected[path] = digest

    def read(self, rel):
        require(isinstance(rel, str) and rel in self.expected, "missing independent input SHA", key={"path": str(rel)}, action="verify_input")
        path = (self.root / rel).resolve()
        require(path.is_relative_to(self.root), "input path escapes root", key={"path": rel}, action="verify_input")
        raw = path.read_bytes()
        digest = sha(raw)
        require(digest == self.expected[rel], "input SHA mismatch", key={"path": rel}, action="verify_input")
        self.used[rel] = digest
        return raw

    def data(self, rel):
        return rows(self.read(rel))


def load_access(inputs):
    module = R29 + "results/terra_a/access.py"
    dependencies = (R29 + "results/terra_a/prices.py", R28 + "results/terra_a/quote.py", R26 + "results/terra_a/engine.py",
                    R27 + "results/terra_a/bridge.py", R27 + "results/terra_a/conditional.py",
                    "research/hq_reviews/r22/packets.py")
    for path in (module, *dependencies):
        inputs.read(path)
    spec = importlib.util.spec_from_file_location("r30_pinned_r29_terra_a_access", inputs.root / module)
    require(spec is not None and spec.loader is not None, "R29 access unavailable")
    access = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(access)
    return access


def schedule(inputs):
    raw = inputs.read(R29 + "inputs/slots.csv")
    data = rows(raw)
    result = index(data, ("path", "model", "signal"))
    require(len(data) == 72 and len({row["slot"] for row in data}) == 72, "schedule coverage")
    require(all(row["authorization"] == "NOT_GRANTED" for row in data), "schedule authorization")
    return raw, result


def make_submission(slot, pin, orders, packets, holdings):
    path, model, signal, execution = (slot[x] for x in ("path", "model", "signal", "execution"))
    decision = sha(b"R30_TERRA_A_TEST_BINDING\0" + canonical([path, model, signal, execution]))
    require(decision == pin["decision_sha256"], "test decision differs", key={"path": path, "model": model, "signal": signal})
    doc = {"slot": slot, "decision_sha256": decision, "orders_sha256": sha(orders), "packets_sha256": sha(packets),
           "holdings_sha256": sha(holdings), "packet_commitment": pin["packet_commitment"], "holdings_commitment": pin["holdings_commitment"]}
    raw = canonical(doc)
    require(sha(raw) == pin["submission_sha256"], "submission differs from test pin", key={"path": path, "model": model, "signal": signal})
    return doc, raw


def compare_fill(got, expected):
    require(all(got[name] == expected[name] for name in TRADE), "fill key differs")
    require(int(got["archived_fill"]) == int(expected["archived_fill"]), "fill quantity differs")
    for name in ("fill_price_usd", "commission_usd"):
        a, b = str(got[name]), expected[name]
        require((not a and not b) or (a and b and Fraction(a) == Fraction(b)), "fill value differs: " + name)


class NoPrice:
    """Отрицательный тест запрещает открытие цены при неверной подаче"""

    def __init__(self, reader):
        self.reader = reader
        self.price_calls = 0

    def prepare(self, *args, **kwargs):
        return self.reader.prepare(*args, **kwargs)

    def open_day(self, *args, **kwargs):
        self.price_calls += 1
        raise AssertionError("price opened during rejected preparation")

    def __getattr__(self, name):
        return getattr(self.reader, name)


def reject_case(case, reader, slot, pin, submission, orders, packets, holdings):
    guarded = NoPrice(reader)
    try:
        market.prepare(guarded, slot, pin["decision_sha256"], submission, sha(submission), orders, packets, holdings)
    except ValueError as error:
        require(guarded.price_calls == 0, "price read before rejection")
        return dict(case=case, test_scope="SYNTHETIC_TAMPER", path=slot["path"], slot=slot["slot"], model=slot["model"],
                    signal=slot["signal"], execution=slot["execution"], orders="", outcomes="", status="STOP",
                    reason=getattr(error, "reason", str(error)), last_accepted_date="UNKNOWN", price_calls="0", authorization="NOT_GRANTED")
    raise Stop("tampered submission accepted", key={"case": case}, action="verify_rejection")


def replay(inputs, access, slots_raw, slots, pins, short):
    sessions = inputs.read(R25 + "inputs/sessions.csv")
    conditions = inputs.read(R27 + "inputs/conditions.csv")
    base = R25 + "pilot/nominal/full/"
    reports, outcomes, negative = [], [], []
    for path in ("nominal", "zero"):
        inputs.read(access.prices.MARKS_PATH)
        inputs.read(access.prices.CLOSES_PATH)
        dataset = access.prices.build(inputs.root, path, trusted_marks_sha256=inputs.expected[access.prices.MARKS_PATH],
                                      trusted_closes_sha256=inputs.expected[access.prices.CLOSES_PATH])
        require(dataset.receipt["commitment_sha256"] == DATASETS[path], "dataset path commitment differs")
        reader = access.Access(inputs.root, dataset, DATASETS[path], slots_raw, inputs.expected[R29 + "inputs/slots.csv"],
                               sessions, inputs.expected[R25 + "inputs/sessions.csv"], conditions, inputs.expected[R27 + "inputs/conditions.csv"])
        saved_orders = inputs.data(base + "orders.csv")
        saved_packets = inputs.data(base + "packets.csv")
        saved_holdings = inputs.data(base + "holdings.csv")
        actual = []
        for signal in ("2019-12-31", "2020-01-31"):
            for model in ("H", "B", "M"):
                slot = slots[(path, model, signal)]
                pin = pins[(path, model, signal, slot["execution"])]
                group = (model, signal, slot["execution"])
                order_rows = [r for r in saved_orders if tuple(r[name] for name in ("model", "signal", "execution")) == group]
                packet_rows = [r for r in saved_packets if tuple(r[name] for name in ("model", "signal", "execution")) == group]
                holding_rows = sorted(({name: r[name] for name in HOLDING_FIELDS} for r in saved_holdings
                                       if r["model"] == model and r["signal"] == signal), key=lambda r: r["security_id"])
                order_bytes, packet_bytes, holding_bytes = (encode_csv(ORDER_FIELDS, order_rows), encode_csv(PACKET_FIELDS, packet_rows),
                                                            encode_csv(HOLDING_FIELDS, holding_rows))
                require((sha(order_bytes), sha(packet_bytes), sha(holding_bytes)) ==
                        tuple(pin[name] for name in ("orders_sha256", "packets_sha256", "holdings_sha256")), "archive slice differs from pin")
                require(pin["slot"] == slot["slot"] and len(packet_rows) == 1, "slot or packet differs from pin")
                doc, submission = make_submission(slot, pin, order_bytes, packet_bytes, holding_bytes)
                open_day = market.prepare(reader, slot, pin["decision_sha256"], submission, pin["submission_sha256"],
                                          order_bytes, packet_bytes, holding_bytes)
                day = open_day(slot["execution"])
                got = day.fills()
                require(len(got) == len(order_rows) == int(short[(path, model, signal)]["outcomes"]), "short packet coverage differs")
                require(all(r["authorization"] == "NOT_GRANTED" and r["status"] in ("FULL", "REJECT") for r in got), "saved packet is unresolved")
                for item in got:
                    actual.append(item)
                    outcomes.append({name: (pin["test_scope"] if name == "test_scope" else slot["slot"] if name == "slot" else item[name]) for name in FILL_OUT})
                reports.append(dict(case="saved_packet", test_scope=pin["test_scope"], path=path, slot=slot["slot"], model=model,
                                    signal=signal, execution=slot["execution"], orders=len(order_rows), outcomes=len(got),
                                    status="PASS", reason="CONDITIONAL_ONLY", last_accepted_date="UNKNOWN", price_calls="", authorization="NOT_GRANTED"))
                if path == "nominal" and model == "H" and signal == "2019-12-31":
                    require(b",0\n" in holding_bytes, "test position unavailable")
                    corrupt = holding_bytes.replace(b",0\n", b",1\n", 1)
                    negative.append(reject_case("changed_holdings", reader, slot, pin, submission, order_bytes, packet_bytes, corrupt))
                if path == "zero" and model == "H" and signal == "2019-12-31":
                    altered = dict(doc, slot=dict(doc["slot"], path="nominal"))
                    negative.append(reject_case("changed_path", reader, slot, pin, canonical(altered), order_bytes, packet_bytes, holding_bytes))
        reference = index(inputs.data(R27 + "results/terra_a/output/fills.csv"), TRADE)
        actual_by_key = index(actual, TRADE)
        require(len(actual_by_key) == 64 and actual_by_key.keys() == reference.keys(), "saved fill coverage differs")
        for key in sorted(reference):
            compare_fill(actual_by_key[key], reference[key])
    require(len(reports) == 12 and len(outcomes) == 128 and len(negative) == 2, "short replay coverage differs")
    return reports + negative, outcomes


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = Locked(root)
        inputs.read(R30 + "inputs.json")
        access = load_access(inputs)
        slots_raw, slots = schedule(inputs)
        pins = index(inputs.data(SAMPLE), ("path", "model", "signal", "execution"))
        require(len(pins) == 12, "test commitment coverage")
        short = index(inputs.data(R30 + "inputs/short.csv"), ("path", "model", "signal"))
        require(all(row["search"] == "NOT_RUN" for row in short.values()), "short input contains search")
        packet_rows, fills = replay(inputs, access, slots_raw, slots, pins, short)
        price_rows = price_audit.build(inputs.read)
        require(len(price_rows) == 43, "source gaps coverage differs")
        write_csv(output / "packets.csv", packet_rows, PACKET_OUT)
        write_csv(output / "outcomes.csv", fills, FILL_OUT)
        write_csv(output / "prices.csv", price_rows, price_audit.FIELDS)
        summary = {"role": "terra_a", "code_status": "PASS", "source_price_status": "UNKNOWN", "schedule_authorization": "NOT_GRANTED",
                   "paths": ["nominal", "zero"], "saved_packets_per_path": 6, "saved_outcomes_per_path": 64,
                   "negative_cases": 2, "cash_flag_prices": 13, "pfe_missing_prices": 30,
                   "limits": ["zero is fixed packet test only", "no new trades, search or annual portfolio", "caller attests path and chronology", "conditional close is not actual execution"]}
        (output / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    except Exception as error:
        reason = "input/output unavailable" if isinstance(error, OSError) else getattr(error, "reason", str(error))
        key = getattr(error, "key", {})
        issue = {name: key.get(name, "") for name in ("path", "model", "signal", "execution", "date", "security_id")} if isinstance(key, dict) else {}
        issue.update(status="STOP", action=getattr(error, "action", "role_build"), reason=reason, last_accepted_date="UNKNOWN")
        write_csv(output / "issues.csv", [issue], ("path", "model", "signal", "execution", "date", "security_id", "status", "action", "reason", "last_accepted_date"))
        (output / "summary.json").write_text(json.dumps({"role": "terra_a", "code_status": "STOP", "source_price_status": "UNKNOWN", "reason": reason}, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        raise
    finally:
        if inputs:
            write_csv(output / "input_hashes.csv", [{"path": path, "sha256": digest} for path, digest in sorted(inputs.used.items())], ("path", "sha256"))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT NEW_OUTPUT_DIRECTORY")
    main(sys.argv[1], sys.argv[2])
