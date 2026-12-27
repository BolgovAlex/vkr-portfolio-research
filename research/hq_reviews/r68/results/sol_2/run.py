import csv
import json
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import report


BASE = "25d76b8e8e760ef5231ff916e05be01f41d5e37e"
HERE = Path(__file__).resolve().parent
R68 = Path("research/hq_reviews/r68")
MEASURES = Path("research/hq_reviews/r67/year3/record/record/measures.json")
SCOPE = "US_DEVELOPMENT_CONDITIONAL_FIXED_EXECUTIONS"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        try:
            actual = digest(root / file)
        except FileNotFoundError:
            return pins, {"key": file, "reason": "Отсутствует закрепленный вход", "status": "UNKNOWN"}
        if actual != expected:
            return pins, {"key": file, "reason": "Не совпадает SHA-256", "status": "STOP"}
        pins[file] = actual
    return pins, None


def normalized(data):
    if isinstance(data, Fraction):
        return format(data, ".15f")
    if isinstance(data, dict):
        return {k: normalized(v) for k, v in data.items()}
    if isinstance(data, (tuple, list)):
        return [normalized(v) for v in data]
    return data


def write_json(path, data):
    path.write_text(json.dumps(normalized(data), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    rows = list(rows)
    if not rows:
        return
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(normalized(rows))


def validate_scope(data):
    counts = (len(data["dates"]), len(data["batches"]), len(data["orders"]),
              sum(r["filled"] != 0 for r in data["orders"]))
    adapter.need(counts == (253, 36, 431, 409) and (data["dates"][0], data["dates"][-1]) ==
                 ("2019-12-31", "2020-12-30"), "shared/coverage", "Покрытие не совпало с закрепленным годом")


def calculate(root, out, status):
    data = adapter.analyze(root / R68 / "shared")
    if data["status"] != "OK":
        status.update(data)
        return
    validate_scope(data)
    limits = report.endpoints(data)
    fees = list(report.fees_output(data))
    pairs = list(report.pair_output(data, limits, fees))
    published = json.loads((root / MEASURES).read_text(encoding="utf-8"))
    report.verify_control(data, published, pairs)
    capacity = report.capacity_summary(data, limits)
    sample = report.example(data, report.shared_bound(limits))
    write_csv(out / "cash_affine.csv", report.cash_output(data))
    write_csv(out / "order_fees.csv", report.order_output(data))
    write_csv(out / "capacity.csv", report.capacity_output(data))
    write_csv(out / "fees.csv", fees)
    write_csv(out / "pairs.csv", pairs)
    write_json(out / "capacity_limits.json", capacity)
    write_json(out / "funding_example.json", sample)
    (out / "section.md").write_text(report.chapter(limits, fees, pairs, sample), encoding="utf-8")
    status.update(status="OK", priced_submissions=431, saved_executions=409, evaluated_packages=36,
                  daily_cash_reconciliations=756, first_date=data["dates"][0], last_date=data["dates"][-1],
                  common_capacity_bp_exact=capacity["common"]["upper_bp_exact"],
                  tested_rates_bp=adapter.RATES, fee10_reserve_status={r["model"]: r["reserve_status"]
                                                                     for r in fees if r["rate_bp"] == 10})


def run(root, out):
    pins, error = verify_inputs(root)
    out.mkdir(parents=True, exist_ok=False)
    status = {
        "base_sha": BASE, "scope": SCOPE, "reference_fee_bp": 3, "adaptive_path_other_rates": "UNKNOWN",
        "yearly_risk": "UNKNOWN", "market_runs": 0, "optimizer_runs": 0, "inputs_sha256": pins,
    }
    if error:
        status.update(status=error["status"], issues=[error])
    else:
        manifest = json.loads((root / R68 / "shared/manifest.json").read_text(encoding="utf-8"))
        status["annual_source_sha"] = manifest["annual"]
        try:
            calculate(root, out, status)
        except adapter.EvidenceError as issue:
            status.update(status=issue.issue["status"], issues=[issue.issue])
    write_json(out / "status.json", status)
    pins = "".join(f"{digest(path)}  {path.name}\n" for path in sorted(out.iterdir()))
    (out / "output.sha256").write_text(pins, encoding="utf-8")
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT_DIRECTORY")
    state = run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(state["status"], SCOPE)
    raise SystemExit(0 if state["status"] == "OK" else 1)
