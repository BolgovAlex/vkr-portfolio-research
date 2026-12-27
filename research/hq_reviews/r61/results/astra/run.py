"""Статическая проверка двух прогнозов США на подготовленных таблицах"""
import csv
import hashlib
import json
import sys
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel
import report
import scores

BASE = "8edb55807aa2eab9f58d904fee6d134ae29f5af6"
METHOD = "d2dc91546d79c83c180021e969fbbc301b14dac0"


def formatted(key, value):
    if not isinstance(value, Q):
        return value
    if key.endswith("_bp"):
        return format(value, ".10f")
    if key.endswith("_usd"):
        return format(value, ".6f")
    return format(value, ".20f")


def save_csv(path, rows, exact=()):
    fields = [*rows[0], *(k + "_exact" for k in exact)]
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            flat = {k: formatted(k, v) for k, v in row.items()}
            flat.update({k + "_exact": row[k] for k in exact})
            writer.writerow(flat)


def describe(rows, issues, keys, comparison, excluded):
    full = comparison[0]
    dated = [r for r in rows if r["exit"]]
    missing = [k for k in keys if k["lower"] is not None and k["delta"] is None]
    known = sum((k["delta"] for k in keys if k["delta"] is not None), Q())
    return {
        "version": "R61-astra-1", "source_sha": BASE, "method_sha": METHOD,
        "inputs_sha256": hashlib.sha256((panel.HERE / "inputs.sha256").read_bytes()).hexdigest(),
        "scope": "US_STATIC_DEVELOPMENT", "status": "OK", "issues": [],
        "ready": "PAIRED_LOSS_AND_SHARP_BOUNDS",
        "direction": "boosted_market - history", "unit": "bp of pinball loss",
        "result": {k: formatted(k, v) for k, v in full.items() if k not in ("name", "group")},
        "exact": {
            "unit": "return fraction", "known_delta_sum": str(known),
            "missing_delta_min_sum": str(sum(k["lower"] for k in missing)),
            "missing_delta_max_sum": str(sum(k["upper"] for k in missing)),
            **{name: str(full[name + "_bp"] / scores.BP) for name in
               ("history", "boosted", "delta", "lower", "upper")},
        },
        "calendar_keys": {
            "distinct_securities": len({r["security_id"] for r in dated}),
            "inactive_at_exit": sum(not r["active_at_exit"] for r in dated),
            "checked_days_by_issue": sum(r["checked_days"] for r in dated),
            "events": sum(r["event_rows"] for r in dated),
            "unobserved": [k["signal"] + "/" + k["security_id"] for k in missing],
        },
        "deletions": {
            "count": len(excluded),
            "different_sign": [r["removed"] for r in excluded if r["sign"] != full["sign"]],
        },
        "unresolved": {"status": "UNKNOWN", "keys": len({r["key"] for r in issues}), "issues": issues},
        "limits": {
            "release_at_utc": "UNKNOWN", "market_event_completeness": "UNKNOWN",
            "strict": {"status": "STOP", "issues": [{"key": "STRICT", "reason": "NO_MARKET_ADMISSION"}]},
            "annual_slots": 72, "permission": "NOT_GRANTED", "used": 0, "market_path": "NOT_RUN",
            "portfolio_effect": "UNKNOWN", "significance": "NOT_TESTED",
        },
    }


def run(root, out):
    if out.exists():
        raise FileExistsError(out)
    rows, issues, events = panel.load(root)
    keys, levels, nodes = scores.evaluate(rows)
    comparison, excluded, quantiles = scores.aggregate(keys, levels)
    section, figure = report.chapter(rows, keys, comparison, excluded, quantiles)
    summary = describe(rows, issues, keys, comparison, excluded)
    out.mkdir(parents=True)
    save_csv(out / "panel.csv", rows, ("y",))
    save_csv(out / "events.csv", events)
    save_csv(out / "issues.csv", issues)
    save_csv(out / "losses.csv", keys, ("history", "boosted", "delta", "lower", "upper"))
    save_csv(out / "levels.csv", levels)
    save_csv(out / "nodes.csv", nodes, ("y_test", "delta"))
    save_csv(out / "comparison.csv", comparison)
    save_csv(out / "quantiles.csv", quantiles)
    save_csv(out / "exclusions.csv", excluded)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")
    (out / "figure.svg").write_text(figure, encoding="utf-8")
    hashes = [hashlib.sha256(f.read_bytes()).hexdigest() + "  " + f.name for f in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("\n".join(hashes) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT OUT")
    try:
        result = run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({"status": "STOP", "issues": [{"key": "static", "reason": str(error)}]}))
        raise SystemExit(1)
    print(json.dumps({"status": result["status"], "result": result["result"]}, sort_keys=True))
