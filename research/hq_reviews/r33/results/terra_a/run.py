#!/usr/bin/env python3
"""R33 Terra A - условные границы глубины сохраненных заявок"""

import csv
import hashlib
import io
import json
import sys
import types
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import depth

R32 = "research/hq_reviews/r32/"
R33 = "research/hq_reviews/r33/"
HANDOFF = R33 + "inputs/handoff.sha256"
HANDOFF_SHA = "e6c009091715352bb81fa3e74c3220ea08adb58f7c7228aa972456b3cc0a4a2d"
EXTRA = {R33 + "inputs.json": "0585a78229d6d1abc0a2e6f424d2bf0c9af29c92f1471e61626ee18d2491fc6d"}
TRADE = ("model", "signal", "execution", "security_id")
BOOK_FIELDS = ("model", "side", "orders", "min_required_first_shares", "max_required_first_shares",
               "entire_order_at_first_price", "observed_depth", "scope", "authorization")
COMPAT_FIELDS = ("case", "side", "quantity", "first_depth", "total_depth", "modeled_covered_shares",
                 "modeled_uncovered_shares", "full_coverage_status", "partial_worst_average_usd", "partial_worst_bps",
                 "r32_residual_shares", "check", "scope", "authorization")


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
        for row in rows(self.read(R33 + "inputs/kit.csv")):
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


def prior_limits(inputs):
    path = R32 + "results/terra_a/output/summary.json"
    prior = json.loads(inputs.read(path).decode("utf-8"))
    require(prior["source_price_status"] == "UNKNOWN" and prior["source_unknown_prices"] == 43 and
            prior["source_event_stop"] == 14 and prior["schedule_slots"] == 72 and
            prior["schedule_authorization"] == "NOT_GRANTED", "prior source status changed")
    return prior


def verify_and_summarize(values):
    require(len(values) == 64, "saved order coverage differs")
    seen = set()
    groups = defaultdict(list)
    for row in values:
        key = tuple(row[name] for name in TRADE)
        require(key not in seen, "duplicate saved order", key=dict(zip(TRADE, key)))
        seen.add(key)
        quantity, first_depth = int(row["quantity"]), int(row["required_first_shares"])
        price, limit = Fraction(row["first_price_usd"]), Fraction(row["limit_price_usd"])
        side = row["side"]
        gap = limit - price if side == "BUY" else price - limit
        require(side in ("BUY", "SELL") and quantity > 0 and price > 0 and limit > 0 and gap >= 0 and
                0 <= first_depth <= quantity, "invalid conditional depth inputs", key=dict(zip(TRADE, key)))
        worst = Fraction(10000 * (quantity - first_depth), quantity) * gap / price
        require(Fraction(row["worst_bps"]) == worst and worst <= 10, "depth boundary exceeds cap", key=dict(zip(TRADE, key)))
        if first_depth:
            previous = Fraction(10000 * (quantity - first_depth + 1), quantity) * gap / price
            require(Fraction(row["previous_worst_bps"]) == previous and previous > 10,
                    "preceding depth is not minimal", key=dict(zip(TRADE, key)))
        else:
            require(row["previous_worst_bps"] in (None, ""), "previous depth exists before zero", key=dict(zip(TRADE, key)))
        require(row["observed_first_depth"] == row["observed_total_depth"] == row["actual_slippage"] == "UNKNOWN" and
                row["scope"] == "TEST_ONLY" and row["authorization"] == "NOT_GRANTED", "actual evidence or authorization promoted")
        groups[(row["model"], side)].append(row)
    require(set(groups) == {(model, side) for model in ("H", "B", "M") for side in ("BUY", "SELL")}, "book-side coverage differs")
    output = []
    for (model, side), group in sorted(groups.items()):
        depths = [int(row["required_first_shares"]) for row in group]
        output.append(dict(model=model, side=side, orders=len(group), min_required_first_shares=min(depths),
                           max_required_first_shares=max(depths),
                           entire_order_at_first_price=sum(int(row["required_first_shares"]) == int(row["quantity"]) for row in group),
                           observed_depth="UNKNOWN", scope="TEST_ONLY", authorization="NOT_GRANTED"))
    return output


def r32_compatibility(inputs):
    path = R32 + "results/terra_a/residual.py"
    raw = inputs.read(path)
    module = types.ModuleType("r33_pinned_r32_terra_a_residual")
    module.__file__ = str(inputs.root / path)
    exec(compile(raw, path, "exec"), module.__dict__)
    opportunity = {"date": "2020-02-03", "price_usd": "100", "limit_cents": 9500, "price_status": "CONDITIONAL"}
    prior = module.simulate(10, Fraction(2, 5), [opportunity], 0, event_date="2020-02-04")
    result = depth.coverage("SELL", 10, "100", "95", 2, 4)
    require(prior["status"] == "CONDITIONAL" and prior["integer_residual"] == 6 and
            result["modeled_covered_shares"] == 4 and result["modeled_uncovered_shares"] == 6 and
            result["full_coverage_status"] == "NOT_PROVEN" and result["full_worst_average_usd"] is None and
            result["partial_worst_average_usd"] == Fraction(195, 2) and result["partial_worst_bps"] == 250,
            "R32 partial residual compatibility differs")
    return [dict(case="R32_PARTIAL_DEPTH", side="SELL", quantity=10, first_depth=2, total_depth=4,
                 modeled_covered_shares=result["modeled_covered_shares"], modeled_uncovered_shares=result["modeled_uncovered_shares"],
                 full_coverage_status=result["full_coverage_status"], partial_worst_average_usd=result["partial_worst_average_usd"],
                 partial_worst_bps=result["partial_worst_bps"], r32_residual_shares=prior["integer_residual"],
                 check="PASS", scope="TEST_ONLY", authorization="NOT_GRANTED")]


def main(root, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    inputs = None
    try:
        inputs = Locked(root)
        inputs.read(R33 + "inputs.json")
        prior = prior_limits(inputs)
        values = depth.build(inputs.read)
        books = verify_and_summarize(values)
        cases = depth.examples()
        compatibility = r32_compatibility(inputs)
        write_csv(output / "depth.csv", values, depth.FIELDS)
        write_csv(output / "books.csv", books, BOOK_FIELDS)
        write_csv(output / "cases.csv", cases, depth.CASE_FIELDS)
        write_csv(output / "r32_compat.csv", compatibility, COMPAT_FIELDS)
        summary = {"role": "terra_a", "code_status": "PASS", "source_price_status": "UNKNOWN",
                   "source_unknown_prices": prior["source_unknown_prices"], "source_event_stop": prior["source_event_stop"],
                   "schedule_slots": prior["schedule_slots"], "schedule_authorization": "NOT_GRANTED", "saved_orders": len(values),
                   "depth_assumption": "first-price k and sufficient total depth up to limit", "cap_bps": 10,
                   "limitations": ["actual depth and slippage unknown", "saved fills are conditional", "no joint liquidity across books",
                                   "no new trades, search or annual portfolio"]}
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
