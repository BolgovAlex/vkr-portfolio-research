"""R108. Проверка полного пакета NEXT при четырех бюджетах подтверждений"""

from collections import Counter
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r108")
INPUT = REVIEW.parent / "r106/shared"
CONTROL = REVIEW.parent / "r107/results/astra/output/confirmations.csv"
BASE = "4ec07aa85de147d61ef600b8871ab3138ecef435"
MANIFEST = "2d8c2a799ba5684b7b4d3bfa444278f2e08440de55e2bbbb955cc7d64ba8a3ce"
MODELS = ("H", "B", "M")
BUDGETS = ("0", "1", "2", "ALL")


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    if spec is None or spec.loader is None:
        raise ValueError(f"STOP module/{name}")
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def checked(root, path, digest):
    if not (root / path).is_file():
        raise ValueError(f"UNKNOWN input/{path}")
    data = (root / path).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"STOP sha256/{path}")
    return data


def verify_primary(root):
    data = checked(root, REVIEW / "astra.sha256", MANIFEST)
    paths = {}
    for entry in data.decode("utf-8").splitlines():
        digest, name = entry.split("  ", 1)
        paths[Path(name)] = digest
    control_digest = paths.pop(CONTROL)
    for path, digest in paths.items():
        checked(root, path, digest)
    return control_digest


def current(package, signals) -> tuple[dict, set[str]]:
    """Один аргумент без контрольных полей, соседних состояний и признака допуска"""
    rows = {}
    inactive = set()
    for item in signals:
        key = item["key"]
        if (item["model"], item["step"]) != (package["model"], package["step"]) or key in rows:
            raise ValueError("STOP signal key")
        if item["active"] not in ("0", "1"):
            raise ValueError("STOP active")
        if item["active"] == "0":
            inactive.add(key)
        rows[key] = {field: int(item[field]) if item[field] else None
                     for field in ("old", "mark", "sent", "limit")}
    return dict(nav=int(package["nav"]), opening=int(package["opening"]), rows=rows), inactive


def packages(root):
    grouped = {}
    with (root / INPUT / "signals.csv").open(encoding="utf-8", newline="") as file:
        for record in csv.DictReader(file):
            grouped.setdefault((record["model"], record["step"]), []).append(record)
    if sum(map(len, grouped.values())) != 19_752:
        raise ValueError("STOP signals size")
    if set(grouped) != {(m, str(t)) for m in MODELS for t in range(600)}:
        raise ValueError("STOP signals coverage")
    with (root / INPUT / "packages.csv").open(encoding="utf-8", newline="") as file:
        for packet in csv.DictReader(file):
            index = packet["model"], packet["step"]
            if index not in grouped:
                raise ValueError("STOP package key")
            problem, inactive = current(packet, grouped.pop(index))
            yield packet, problem, inactive
    if grouped:
        raise ValueError("STOP unmatched signals")


def calculate(root):
    certify = module("certify").certify
    audit = module("audit")
    answers, causes, diagnostics, details = [], [], [], []
    for packet, problem, inactive in packages(root):
        model, step = packet["model"], int(packet["step"])
        n = sum(r["sent"] < 0 for r in problem["rows"].values())
        results = {b: certify(problem, n if b == "ALL" else int(b)) for b in BUDGETS}
        for budget, result in results.items():
            answers.append(dict(model=model, step=step, budget=budget, **result))
        reason, heuristic, rows = audit.inspect(packet, problem, inactive, results)
        causes.extend(reason)
        diagnostics.extend(heuristic)
        details.extend(rows)
    return answers, causes, diagnostics, details


def compare(root, digest, answers):
    """Только после расчета всех бюджетов. При STOP старые запасы не извлекать"""
    checked(root, CONTROL, digest)
    index = {(a["model"], a["step"]): a for a in answers if a["budget"] == "ALL"}
    valid = refused = 0
    with (root / CONTROL).open(encoding="utf-8", newline="") as file:
        for record in csv.DictReader(file):
            key = record["model"], int(record["step"])
            exact = index.pop(key, None)
            if exact is None or exact["status"] != record["status"]:
                raise ValueError(f"STOP R107 key/status/{key}")
            if exact["status"] == "STOP":
                if record["required_count"] or any(exact[k] is not None
                                                   for k in ("required", "s80", "s10", "issue")):
                    raise ValueError("STOP refusal format")
                refused += 1
            else:
                previous = (int(record["required_count"]), int(record["s80"]),
                            int(record["s10"]), record["issue"])
                if (len(exact["required"]), exact["s80"], exact["s10"], exact["issue"]) != previous:
                    raise ValueError(f"STOP R107 solution/{key}")
                valid += 1
    if index:
        raise ValueError("UNKNOWN R107 coverage")
    return dict(matched_solutions=valid, matched_stop_status=refused)


def summarize(answers, causes, diagnostics):
    counts, largest, steps = [], [], []
    minimum = {(a["model"], a["step"]): a for a in answers if a["budget"] == "ALL"}
    for answer in answers:
        full = minimum[answer["model"], answer["step"]]
        within = full["required"] is not None and (
            answer["budget"] == "ALL" or len(full["required"]) <= int(answer["budget"]))
        if within != (answer["status"] != "STOP") or (within and any(
                answer[k] != full[k] for k in ("required", "s80", "s10", "issue"))):
            raise ValueError("STOP inconsistent budget frontier")
    max_sales = max(r["sales"] for r in causes)
    for model in (*MODELS, "TOTAL"):
        previous = 0
        group = [r for r in causes if model == "TOTAL" or r["model"] == model]
        for budget in BUDGETS:
            rows = [r for r in group if r["budget"] == budget]
            c = Counter(r["reason"] for r in rows)
            counts.append(dict(model=model, budget=budget, cases=len(rows),
                               admitted=c["PASS"], added=c["PASS"] - previous,
                               limit10=c["LIMIT10"], limit80=c["LIMIT80"],
                               impossible=c["IMPOSSIBLE"],
                               fail_all10=sum(r["fail_all10"] for r in rows),
                               fail_all80=sum(r["fail_all80"] for r in rows)))
            previous = c["PASS"]
            if budget not in ("1", "2"):
                continue
            subset = [r for r in diagnostics if r["budget"] == budget and
                      (model == "TOTAL" or r["model"] == model)]
            feasible = [r for r in subset if r["required"] is not None]
            top_ok = [r for r in subset if r["top_pass"]]
            labels = Counter(r["label"] for r in subset)
            largest.append(dict(
                model=model, budget=budget, cases=len(subset), exact_pass=len(feasible),
                top_pass=len(top_ok), lost=labels["LOST"], identical=labels["EXACT"],
                excess=labels["EXCESS"], lower80=labels["LOWER80"], tie=labels["TIE"],
                early_exact=sum(r["early_exact"] for r in feasible),
                extra_rows=sum(r["extra_rows"] for r in top_ok),
                displaced_rows=sum(r["displaced_rows"] for r in top_ok),
                extra_value_micro=sum(r["extra_value_micro"] for r in top_ok),
                min_top80=min((r["top80"] for r in feasible), default=None),
                min_top10=min((r["top10"] for r in feasible), default=None)))
        distribution = Counter()
        for case in group:
            if case["budget"] == "2":
                keys = minimum[case["model"], case["step"]]["required"]
                if keys is not None:
                    distribution[len(keys), case["reason"]] += 1
        cumulative = 0
        for k in range(max_sales + 1):
            from10 = distribution[k, "LIMIT10"]
            from80 = distribution[k, "LIMIT80"]
            added = from10 + from80 + distribution[k, "PASS"]
            cumulative += added
            steps.append(dict(model=model, k=k, added=added, cumulative=cumulative,
                              from_limit10_at_2=from10, from_limit80_at_2=from80))
        if cumulative != previous:
            raise ValueError("STOP budget counts")
    return counts, largest, steps


def write_csv(out, name, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, sort_keys=True, separators=(",", ":"))
                             if isinstance(v, (tuple, list, dict)) else v for k, v in row.items()})


def main(root, out):
    reference_hash = verify_primary(root)
    answers, causes, diagnostic, details = calculate(root)
    groups, largest, steps = summarize(answers, causes, diagnostic)
    examples = module("audit").small_examples(module("certify").certify)
    comparison = compare(root, reference_hash, answers)
    summary = dict(
        role="astra", revision=BASE, manifest_sha256=MANIFEST, runtime="CPython 3.13",
        source="R106 TEST NEXT", status="STATIC_ONLY", market_run="STOP",
        market_effect="UNKNOWN", verified_market_years=0, realized_execution="UNKNOWN",
        inputs_missing="UNKNOWN", inputs_invalid="STOP",
        units=dict(slack="1/10000000 USD", micro="1/1000000 USD", budget="sale lines"),
        control_R107=comparison, control_sha256=reference_hash, cases=len(answers),
        groups=groups, largest=largest)
    section = module("chapter").render(summary, steps, diagnostic, details, examples)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (("confirmations", answers), ("causes", causes), ("groups", groups),
                       ("frontier", steps), ("largest", largest), ("comparison", diagnostic),
                       ("witnesses", details), ("synthetic", examples)):
        write_csv(out, name, rows)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
