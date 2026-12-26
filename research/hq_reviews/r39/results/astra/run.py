"""R39 Astra - контрольный портфель на двух распределениях прогноза"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r39.results.astra import compare, source
from research.hq_reviews.r39.results.astra.source import ROOT, SIGNAL, digest, require


def build(work):
    calls = source.checked(work/"prepared")
    distributions, restored = {}, []
    for model,call in calls.items():
        distributions[model], metadata = source.forecasts(call)
        restored.extend(metadata)
    tables = {"matrices":restored, "summary":[], "scenarios":[], "comparison":[], "leave_one_out":[]}
    for mode in source.MODES:
        result = compare.compare(distributions["H"][mode], distributions["B"][mode], mode)
        universe = result.pop("universe")
        require(tables.setdefault("universe", universe) == universe, "different active sets by interpolation")
        for name, rows in result.items():
            tables[name].extend(dict(signal=SIGNAL, **row) for row in rows)
    keys = {(r["model"],r["interpolation"],r["local_scenario"]) for r in tables["scenarios"]}
    require(len(keys) == len(tables["scenarios"]) == 240, "scenario coverage")
    common = sum(row["common"] for row in tables["universe"])
    require(len(tables["leave_one_out"]) == 2*common, "exclusion coverage")
    return tables


def run(root, out):
    out.mkdir()
    status = dict(signal=SIGNAL, authorization="NOT_GRANTED", searches=0, new_decisions=0, new_trades=0,
                  annual_paths=0, submission="STOP", fe_progression="STOP", observed_execution="UNKNOWN",
                  depth="UNKNOWN", actual_credit="UNKNOWN", cash_available="UNKNOWN", ml_benefit="UNKNOWN")
    try:
        require(root == ROOT, "repository root")
        with tempfile.TemporaryDirectory() as name:
            tables = build(Path(name))
        for key,rows in tables.items():
            fields = list(rows[0]) if rows else ["signal","interpolation","security_id","other_weight","fee",
                                                "cash","mean_ln_h","mean_ln_b","b_minus_h_bp","change_bp","rank_abs_change"]
            with (out/(key+".csv")).open("x", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
        status.update(status="PASS", rows={k:len(v) for k,v in tables.items()},
                      b_minus_h_bp={r["interpolation"]:r["b_minus_h_bp"] for r in tables["comparison"]})
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, ArithmeticError, csv.Error,
            subprocess.CalledProcessError) as exc:
        missing = "UNKNOWN" if isinstance(exc,FileNotFoundError) else "STOP"
        status.update(status=getattr(exc, "status", missing), reason=getattr(exc, "reason", type(exc).__name__))
    status["sha256"] = {p.name:digest(p.read_bytes()) for p in out.glob("*.csv")}
    (out/"result.json").write_text(json.dumps(status, sort_keys=True, indent=2, ensure_ascii=False)+"\n",
                                    encoding="utf-8")
    print(status["status"], status.get("reason", ""), status.get("b_minus_h_bp"))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[status["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
