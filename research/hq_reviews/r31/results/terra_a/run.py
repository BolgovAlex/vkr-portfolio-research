#!/usr/bin/env python3
"""R31 Terra A - воспроизводимый расчет границ условных выходов"""

import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import archive_check
import sensitivity

R29 = "research/hq_reviews/r29/"
R30 = "research/hq_reviews/r30/"
R31 = "research/hq_reviews/r31/"
HANDOFF = R31 + "inputs/handoff.sha256"
HANDOFF_SHA = "73ca0e889c876fa0aef321aada6b7b651fa779b351fda84981caf149b4843bc9"
EXTRA = {
    R31 + "inputs.json": "e258c99408cd911bbf4815847f20ab64c947917deaf3241f43bd2acf4c2d403b",
}
KEY = ("signal", "date", "security_id")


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
        for row in rows(self.read(R31 + "inputs/kit.csv")):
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
    event_counts = Counter(row["event_status"] for row in source.values())
    require(event_counts == {"STOP": 14, "NO_SOURCE_ROW": 29}, "source event status changed")
    events = index(inputs.data(R31 + "inputs/events.csv"), KEY)
    require(len(events) == 14 and all(row["source_price"] == "UNKNOWN" and row["source_event"] == "STOP" and row["authorization"] == "NONE"
                                     for row in events.values()), "HQ event status changed")
    require(set(events).issubset(source) and all(source[key]["event_status"] == "STOP" for key in events), "event and source keys differ")
    return source, events


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = Locked(root)
        inputs.read(R31 + "inputs.json")
        source, events = verify_sources(inputs)
        bounds = sensitivity.build(inputs.read)
        cases = sensitivity.examples()
        short = archive_check.build(inputs.read)
        require(len(short) == 14, "saved-sale control coverage differs")
        write_csv(output / "bounds.csv", bounds, sensitivity.FIELDS)
        write_csv(output / "cases.csv", cases, sensitivity.CASE_FIELDS)
        write_csv(output / "short.csv", short, archive_check.FIELDS)
        summary = {"role": "terra_a", "code_status": "PASS", "source_price_status": "UNKNOWN", "source_unknown_prices": len(source),
                   "source_event_stop": len(events), "schedule_slots": 72, "schedule_authorization": "NOT_GRANTED",
                   "stress_bps": [0, 10000], "bounds_rows": len(bounds), "synthetic_cases": len(cases), "saved_sales_checked": len(short),
                   "limitations": ["full-or-reject model only", "zero position not observed", "no new trades, search or annual portfolio",
                                   "no actual execution or order-book evidence"]}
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
