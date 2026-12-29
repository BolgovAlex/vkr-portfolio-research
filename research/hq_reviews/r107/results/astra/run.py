"""Статическая серия R107. Контроль R106 подключается только после фиксации решений"""

import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r107")
INPUT = REVIEW.parent / "r106" / "shared"
CONTROL = REVIEW.parent / "r106" / "results/astra/output/guarantees.csv"
BASE = "41c6a3e63de62241b6c69bc1e7a25a1d239f1636"
MANIFEST = "fc4d09838ed0c02664fb49fcd586efad4776141d0d370ab954c3ab905f3878f1"
MODELS = ("H", "B", "M")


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


def current(package, signals):
    """Формировать один аргумент без контрольных полей и соседних состояний"""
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
    problem = dict(nav=int(package["nav"]), opening=int(package["opening"]), rows=rows)
    return problem, inactive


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


def primary(root):
    solve = module("confirmations").confirmations
    for packet, problem, inactive in packages(root):
        result = solve(problem)
        model, step = packet["model"], int(packet["step"])
        n = result["required"]
        record = dict(model=model, step=step, status=result["status"],
                      required_count=None if n is None else len(n),
                      s80=result["s80"], s10=result["s10"], issue=result["issue"])
        yield record, n, packet, problem, inactive


def calculate(root):
    """Фиксировать все решения и обоснования до чтения контрольной таблицы"""
    evidence = module("evidence")
    answers, proofs, sales = [], [], []
    for item in primary(root):
        certificate, details = evidence.describe(*item)
        answers.append(item[0])
        proofs.append(certificate)
        sales.extend(details)
    return answers, proofs, sales


def compare(root, digest, proofs):
    """Независимые крайние условия I, II сравниваются с R106 после расчета"""
    checked(root, CONTROL, digest)
    expected = {(c["model"], c["step"], mode):
                (c[mode + "80"], c[mode + "10"], c[mode + "_issue"])
                for c in proofs for mode in ("I", "II")}
    total = len(expected)
    with (root / CONTROL).open(encoding="utf-8", newline="") as stream:
        for record in csv.DictReader(stream):
            key = record["model"], int(record["step"]), record["mode"]
            triple = int(record["s80"]), int(record["s10"]), record["issue"]
            if expected.pop(key, None) != triple:
                raise ValueError(f"STOP R106 control/{key}")
    if expected:
        raise ValueError("UNKNOWN R106 coverage")
    return total


def counts(proofs, sales):
    available = [r for r in proofs if r["required"] is not None]
    chosen = [s for s in sales if s["chosen"]]
    all_lines = sum(r["sales"] for r in available)
    return dict(
        packs=len(proofs), feasible=len(available),
        free=sum(r["status"] == "FREE" for r in proofs),
        conditional=sum(r["status"] == "CONDITIONAL" for r in proofs),
        stop=len(proofs) - len(available), fail_II80=sum(r["II80"] < 0 for r in proofs),
        fail_II10=sum(r["II10"] < 0 for r in proofs),
        strict=sum(len(r["required"]) < r["sales"] for r in available),
        strict_positive=sum(0 < len(r["required"]) < r["sales"] for r in available),
        one=sum(len(r["required"]) == 1 for r in available),
        all_positive=sum(0 < r["sales"] == len(r["required"]) for r in available),
        forced10_packs=sum(bool(r["forced10"]) for r in available),
        forced10_sufficient=sum(r["reason"] == "COUNT_BY_10" for r in available),
        additional_packs=sum(bool(r["additional"]) for r in available),
        feasible_sales=all_lines, required_sales=len(chosen),
        saved=all_lines - len(chosen), selected_inactive=sum(1-r["active"] for r in chosen),
        selected_forced10=sum(r["forced10"] for r in chosen),
        selected_fixed80=sum(len(r["fixed80_at_min"]) for r in available),
        selected_replaceable=sum(len(r["replaceable"]) for r in available),
        swap_packs=sum(bool(r["replaceable"]) for r in available),
        substitutions=sum(len(s["substitutes"] or []) for s in chosen),
        reduced_margin10=sum(r["s10"] < r["II10"] for r in available),
        pass_I=sum(min(r["I80"], r["I10"]) >= 0 for r in proofs),
        pass_II=sum(min(r["II80"], r["II10"]) >= 0 for r in proofs))


def summarize(proofs, sales):
    groups, histogram = [], []
    for model in MODELS:
        subset = [p for p in proofs if p["model"] == model]
        lines = [r for r in sales if r["model"] == model]
        group = counts(subset, lines)
        if (group["pass_I"] != group["free"] or group["pass_II"] != group["feasible"]
                or group["strict"] + group["all_positive"] > group["feasible"]
                or group["selected_forced10"] + group["selected_fixed80"]
                + group["selected_replaceable"] != group["required_sales"]):
            raise ValueError(f"STOP partition/{model}")
        groups.append(dict(model=model, **group))
        for n in range(1 + max(p["sales"] for p in subset)):
            histogram.append(dict(model=model, required_count=n,
                                  packs=sum(p["required"] is not None and len(p["required"]) == n
                                            for p in subset)))
    return groups, histogram


def write_csv(out, name, rows):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, sort_keys=True, separators=(",", ":"))
                             if isinstance(v, (tuple, list, dict)) else v for k, v in row.items()})


def main(root, out):
    reference_hash = verify_primary(root)
    answers, proofs, sales = calculate(root)
    groups, histogram = summarize(proofs, sales)
    totals = counts(proofs, sales)
    checked_rows = compare(root, reference_hash, proofs)
    summary = dict(
        role="astra", revision=BASE, manifest_sha256=MANIFEST, runtime="CPython 3.13",
        source="R106 TEST NEXT", status="STATIC_ONLY", market_run="STOP",
        market_effect="UNKNOWN", verified_market_years=0, realized_execution="UNKNOWN",
        inputs_missing="UNKNOWN", inputs_invalid="STOP",
        units=dict(slack="1/10000000 USD", quantity="shares", count="sale lines"),
        matched_R106_rows=checked_rows, control_sha256=reference_hash, sale_lines=len(sales),
        totals=totals, groups=groups)
    section = module("chapter").render(summary, proofs, sales)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (("confirmations", answers), ("certificates", proofs), ("sales", sales),
                       ("groups", groups), ("distribution", histogram)):
        write_csv(out, name, rows)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
