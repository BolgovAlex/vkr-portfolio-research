"""Воспроизводимая проверка R75 Сол 3 на стандартной библиотеке CPython 3.13"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from chapter import section
from study import LOSS_LIMIT, price_study, year_study
from synthetic import (CAPITAL_MICRO, PAIR_FILE, RIGHTS_FILE, SCOPE, Bridge, bridge_checks, load_source, require)


BASE_SHA = "c775398b8cc80eb66cf5989ccf9cc7e0fdd14615"
HQ = Path("research/hq_reviews")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        require(sha(root / relative) == digest, relative)


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def analyze(root):
    hq = root / HQ
    pair, rights = hq / PAIR_FILE, hq / RIGHTS_FILE
    with load_source(pair, "r75_sol3_pinned_pair") as paired_use, load_source(rights, "r75_sol3_pinned_rights") as earned:
        bridge = Bridge(paired_use, earned)
        cases, example = bridge_checks(bridge)
        thresholds, prices = price_study(bridge)
        components, pairs, risks = year_study(bridge)
    report = dict(scope=SCOPE, assignment_sha=BASE_SHA, sources={PAIR_FILE: sha(pair), RIGHTS_FILE: sha(rights)},
                  bridge_cases=len(cases), bridge_stop=sum(r["status"] == "STOP" for r in cases),
                  bridge_unknown=sum(r["status"] == "UNKNOWN" for r in cases), initial_capital_micro=CAPITAL_MICRO,
                  loss_limit_micro=LOSS_LIMIT, annual_examples=len(pairs),
                  sign_reversals_due_to_recognition=sum(r["comparison_sign_reversed"] for r in pairs),
                  annual_admission="NOT_GRANTED", actual_payment="UNKNOWN", actual_spendability="UNKNOWN",
                  real_annual_risk="UNKNOWN", optimization_calls=0, trading_path_calls=0)
    tables = dict(bridge_cases=cases, price_thresholds=thresholds, price_comparison=prices,
                  year_components=components, year_comparison=pairs, year_risk=risks)
    return report, tables, example


def run(root, out):
    verify_inputs(root)
    report, tables, example = analyze(root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_rows(out / f"{name}.csv", rows)
    write_json(out / "summary.json", report)
    write_json(out / "example.json", example)
    (out / "section.md").write_text(section(report, tables), encoding="utf-8")
    checksums = [f"{sha(path)}  {path.name}" for path in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("\n".join(checksums) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
