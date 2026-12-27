import csv
import json
import sys
from decimal import Decimal
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import attribution
import presentation


BASE = "85557f0cc3d5abcc589ed5a80bad921c8706eb90"
HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
PUBLISHED_BP = {"B-M": Decimal("505.96"), "B-H": Decimal("519.04"), "H-M": Decimal("-13.08")}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        try:
            actual = digest(root / file)
        except FileNotFoundError:
            return pins, {"key": file, "status": "UNKNOWN", "reason": "Отсутствует закрепленный файл"}
        if actual != expected:
            return pins, {"key": file, "status": "STOP", "reason": "Не совпадает SHA-256 входа"}
        pins[file] = actual
    return pins, None


def json_output(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def cell(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Decimal):
        return attribution.bp(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return value


def csv_output(path, data):
    if not data:
        return
    fields = list(dict.fromkeys(key for row in data for key in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in data:
            writer.writerow({k: ("" if k == "coupled_micro" and not row["coupled_members"] else cell(v))
                             for k, v in row.items()})


def verify_published(root, data, numbers):
    source = adapter.indexed(root / HQ / "r25/inputs/windows.csv", "signal")
    for row in data["rows"]:
        signal = row["signal"]
        window = source[signal,]
        # Историческая сетка хранит и следующие окна. Сверяем только четыре разрешенных
        if (row["execution"], row["end"], row["transitions"]) != (
                window["execution"], window["end"], int(window["sessions"])):
            raise ValueError(f"Даты сохраненного окна расходятся с календарем {signal}")
    complete = [r for r in numbers["cumulative"] if r["end"] == "2020-04-30"]
    control = {r["pair"]: r["net"].quantize(Decimal("0.01")) for r in complete}
    if control != PUBLISHED_BP:
        raise ValueError("Разности не совпали с опубликованным контролем")
    return complete


def output_reports(out, numbers, data, complete):
    for section in ("monthly", "cumulative", "by_asset", "combined_assets"):
        csv_output(out / (section + ".csv"), [attribution.log_row(row) for row in numbers[section]])
    csv_output(out / "omit_month.csv", numbers["omission"])
    largest = []
    for pair in PUBLISHED_BP:
        for section in ("by_asset", "combined_assets"):
            record = attribution.top_preserved(numbers[section], pair)
            if record:
                largest.append({"scope": section, **attribution.log_row(record)})
    csv_output(out / "largest_issues.csv", largest)
    if complete:
        (out / "section.md").write_text(presentation.chapter(numbers, data["assets"]), encoding="utf-8")
        (out / "figure.svg").write_text(presentation.figure(numbers["monthly"]), encoding="utf-8")


def run(root, out):
    pins, error = verify_inputs(root)
    out.mkdir(parents=True, exist_ok=False)
    status = {
        "base_sha": BASE, "scope": "US_DEVELOPMENT_CONDITIONAL_FIXED",
        "annual_attempt": "STOP", "annual_risk": "UNKNOWN", "new_market_runs": 0, "new_optimizer_runs": 0,
        "inputs_sha256": pins, "completed": False,
    }
    if error:
        data = {"status": error["status"], "issues": [error], "rows": [], "assets": []}
    else:
        data = adapter.analyze(root / HQ / "r65/analysis", root / HQ / "r63/fixed")
    csv_output(out / "account_months.csv", data["rows"])
    csv_output(out / "asset_money.csv", data["assets"])
    exact = [row for row in data["rows"] if row["net_micro"] == row["observed_net_micro"]]
    transitions = {m: sum(r["transitions"] for r in data["rows"] if r["model"] == m) for m in adapter.BOOKS}
    status.update(status=data["status"], account_months=len(data["rows"]), asset_rows=len(data["assets"]),
                  transitions=transitions, reconciled_micro=len(exact),
                  source_limitations=data["issues"], log_decimal_precision=75, log_export_decimals=12)
    if data["rows"]:
        try:
            numbers = attribution.complete_pairs(data)
            closed = len(exact) == len(data["rows"]) == 12 and len(data["assets"]) == 224
            complete = verify_published(root, data, numbers) if closed else []
            if complete:
                status["completed"] = True
                status["published_control_bp"] = {r["pair"]: attribution.bp(r["net"]) for r in complete}
            output_reports(out, numbers, data, complete)
        except (adapter.EvidenceError, ArithmeticError, AssertionError, KeyError, ValueError) as fault:
            status.update(status="STOP", completed=False)
            status["source_limitations"].append({"key": "log/closure", "status": "STOP", "reason": str(fault)})
    json_output(out / "status.json", status)
    pins = "".join(f"{digest(path)}  {path.name}\n" for path in sorted(out.iterdir()))
    (out / "output.sha256").write_text(pins, encoding="utf-8")
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT_DIRECTORY")
    result = run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(result["status"], result["reconciled_micro"], result["scope"])
    raise SystemExit(0 if result["completed"] else 1)
