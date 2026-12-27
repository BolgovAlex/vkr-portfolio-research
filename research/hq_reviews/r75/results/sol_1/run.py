"""Воспроизвести испытания передачи оценок и точных границ долей"""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from types import ModuleType


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import process
from chapter import section
from examples import HELD, NEW, RETURNING, UNUSED, make_case, mark_unknown
from weights import crossing_examples, rounding_examples


BASE = "c775398b8cc80eb66cf5989ccf9cc7e0fdd14615"
HQ = Path("research/hq_reviews")
SOURCES = {
    "r59": HQ / "r59/results/sol_4/adapter.py",
    "r74": HQ / "r74/results/sol_1/adapter.py",
    "r58": HQ / "r58/results/sol_1/adapter.py",
}
INPUTS = (
    *SOURCES.values(),
    HQ / "r74/M04_PROTOCOL.md",
    HQ / "r74/M04_PREPARATION.md",
    HQ / "r75/HQ_REVIEW_R75.md",
    HQ / "r75/CONTRACT.md",
)


def load_sources(root):
    entries = [line.split(maxsplit=1) for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines()]
    expected = {Path(path): digest for digest, path in entries}
    if expected.keys() != set(INPUTS) or len(entries) != len(INPUTS):
        raise ValueError("Набор описи не совпадает с закрепленными входами R75")
    issues, verified, payloads = [], {}, {}
    for path in INPUTS:
        try:
            data = (root / path).read_bytes()
        except FileNotFoundError:
            issues.append(dict(status="UNKNOWN", key=path.as_posix(), reason="Нет закрепленного входа"))
            continue
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected[path]:
            issues.append(dict(status="STOP", key=path.as_posix(), reason="Хеш входа изменился", observed=digest))
        else:
            verified[path.as_posix()] = digest
            payloads[path] = data
    sources = {}
    if not issues:
        for name, path in SOURCES.items():
            module = ModuleType("r75_sol1_input_" + name)
            sys.modules[module.__name__] = module
            exec(compile(payloads[path], path.as_posix(), "exec"), vars(module))
            sources[name] = module
    return sources, verified, issues


def run_chain(sources, source_request, projected, account):
    source = sources["r59"].process(source_request)
    stages = {"source": source, "handoff": None, "r74": None, "r58": None}
    if source["status"] != "OK":
        return stages, None
    request = dict(op="handoff", model=account["model"], signal=source_request["signal"],
                   marks=source["marks"], projected=projected, account=account)
    handoff = process(request)
    stages["handoff"] = handoff
    if handoff["status"] != "OK":
        return stages, request
    r74 = sources["r74"].process(handoff["check_request"])
    stages["r74"] = r74
    if r74["status"] != "OK":
        return stages, request
    stages["r58"] = sources["r58"].process(
        dict(op="prepare", model=request["model"], date=request["signal"], account=account,
             universe=source_request["universe"], marks=handoff["working_marks"]),
    )
    return stages, request


def stage_statuses(stages):
    return {key: value["status"] if value is not None else None for key, value in stages.items()}


def check_examples(sources):
    cases, example, errors = {}, None, []
    specifications = {
        "exit": ("OK", "OK", "OK", "OK"),
        "reentry": ("OK", "OK", "OK", "OK"),
        "missing_active": ("OK", "UNKNOWN", None, None),
        "missing_exit": ("OK", "UNKNOWN", None, None),
        "nominal_conflict": ("OK", "STOP", None, None),
        "held_conflict": ("OK", "STOP", None, None),
        "nav_conflict_with_gap": ("OK", "STOP", None, None),
    }
    for case, expected in specifications.items():
        source, projected, account = make_case(returning=case == "reentry")
        if case in ("missing_active", "nav_conflict_with_gap"):
            mark_unknown(source, projected, NEW)
        if case == "missing_exit":
            mark_unknown(source, projected, RETURNING)
        if case == "nominal_conflict":
            projected[NEW]["nominal_cents"] += 1
        if case == "held_conflict":
            projected[HELD]["cents"] += 1
        if case == "nav_conflict_with_gap":
            account["nav_micro"] += 1
        stages, request = run_chain(sources, source, projected, account)
        statuses = stage_statuses(stages)
        item = {"statuses": statuses, "source_diagnostics": stages["source"].get("diagnostics", [])}
        if tuple(statuses.values()) != expected:
            errors.append(case)
        if statuses["handoff"] in ("STOP", "UNKNOWN"):
            item["reason"] = stages["handoff"]["reason"]
        if statuses["r58"] == "OK":
            r74, r58 = stages["r74"], stages["r58"]
            checked = stages["handoff"]["check_request"]
            item.update(
                rows=[row for row in checked["rows"] if row["security_id"] in (HELD, NEW, RETURNING, UNUSED)],
                equity_micro=r74["equity_micro"], exits=r74["exits"], active_ids=r74["active_ids"],
                state=r58["state"], unused=r58["diagnostics"], zero_rights=sum(row["amount_micro"] == 0
                                                                            for row in account["rights"]),
            )
        cases[case] = item
        if case == "exit":
            example = {"request": request, "response": stages["handoff"]}
    return cases, example, errors


def build(root):
    sources, hashes, issues = load_sources(root)
    receipt = {"base": BASE, "scope": "SYNTHETIC_ONLY", "market_admission": "NOT_GRANTED",
               "year_outcome": "UNKNOWN", "inputs_sha256": hashes}
    if issues:
        receipt.update(status="STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN", issues=issues)
        return {"receipt.json": receipt}

    cases, example, errors = check_examples(sources)
    receipt.update(status="STOP" if errors else "OK", unexpected_cases=errors, examples=len(cases), issues=[])
    crossings, rounding = crossing_examples(), rounding_examples()
    files = {
        "receipt.json": receipt,
        "example.json": example,
        "handoff_checks.json": cases,
        "measurements.json": {
            "crossings": crossings, "rounding": {"_".join(key): value for key, value in rounding.items()},
        },
    }
    if not errors:
        files["section.md"] = section(cases, crossings, rounding)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    files = build(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, value in files.items():
        body = value if name.endswith(".md") else json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n"
        (args.output / name).write_text(body, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
