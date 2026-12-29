"""Проверка гарантий на независимых пакетах NEXT. Один вызов не видит других шагов"""

import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r106")
BASE = "5560732d81101d50be68f4248427688fbb1d0b02"
MANIFEST = "1c1704f4e06c0d71bf46b6aa2898332181741c917386f9ad6fc2b218df9102f5"
MODELS = ("H", "B", "M")


def module(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    if spec is None or spec.loader is None:
        raise ValueError(f"STOP module/{name}")
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def verify_inputs(root):
    def checked(path, expected):
        if not (root / path).is_file():
            raise ValueError(f"UNKNOWN input/{path}")
        data = (root / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"STOP sha256/{path}")
        return data

    entries = checked(REVIEW / "astra.sha256", MANIFEST).decode("utf-8").splitlines()
    for entry in entries:
        digest, name = entry.split("  ", 1)
        checked(name, digest)
    return len(entries)


def read_current(package, signals):
    """Преобразование выделенного среза. Контрольные поля не передаются в guard"""
    rows = {}
    inactive = set()
    for row in signals:
        key = row["key"]
        if (row["model"], row["step"]) != (package["model"], package["step"]) or key in rows:
            raise ValueError("STOP signal key")
        if row["active"] not in ("0", "1"):
            raise ValueError("STOP signal active")
        if row["active"] == "0":
            inactive.add(key)
        rows[key] = {field: int(row[field]) if row[field] else None
                     for field in ("old", "mark", "sent", "limit")}
    return dict(nav=int(package["nav"]), opening=int(package["opening"]), rows=rows), inactive


def packages(root):
    # Индексируем только по ключу, без привязки к соседним шагам
    directory = root / REVIEW / "shared"
    groups = {}
    with (directory / "signals.csv").open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            groups.setdefault((row["model"], row["step"]), []).append(row)
    if sum(map(len, groups.values())) != 19_752:
        raise ValueError("STOP signals size")
    expected = {(m, str(t)) for m in MODELS for t in range(600)}
    if set(groups) != expected:
        raise ValueError("STOP signals coverage")
    with (directory / "packages.csv").open(encoding="utf-8", newline="") as file:
        for line in csv.DictReader(file):
            index = line["model"], line["step"]
            if index not in groups:
                raise ValueError("STOP package key")
            problem, inactive = read_current(line, groups.pop(index))
            yield line, problem, inactive
    if groups:
        raise ValueError("STOP unmatched signals")


def evaluate(problem, fill):
    """Независимая сверка двух запасов свидетеля по лимитам"""
    nav = problem["nav"]
    values = {}
    for key, row in problem["rows"].items():
        n = fill.get(key, 0)
        if n:
            nav -= (n * (row["limit"] - row["mark"]) * 10_000
                    + 3 * abs(n) * row["limit"])
        values[key] = (row["old"] + n) * row["mark"] * 10_000
    return 8 * nav - 10 * sum(values.values()), {k: nav - 10 * v for k, v in values.items()}


def conditional(problem, required, optional):
    """Подмножество I. Продажи вне двух множеств не проходят, все бумаги остаются в оценке"""
    rows = problem["rows"]
    fill = {k: row["sent"] for k, row in rows.items() if row["sent"] > 0 or k in required}
    s80, individual = evaluate(problem, fill)
    costs = {k: -rows[k]["sent"] * (10_000 * rows[k]["mark"] - 9997 * rows[k]["limit"])
             for k in optional}
    total = sum(costs.values())
    minima = {k: slack - total + costs.get(k, 0) for k, slack in individual.items()}
    s10 = min(minima.values())
    worst = sorted(k for k in minima if minima[k] == s10)
    return s80, s10, worst


def check_witness(problem, mode, result):
    for field in ("fill80", "fill10"):
        fill = result[field]
        if not fill.keys() <= problem["rows"].keys() or 0 in fill.values():
            raise ValueError("STOP witness support")
        for key, row in problem["rows"].items():
            sent, qty = row["sent"], fill.get(key, 0)
            if not min(sent, 0) <= qty <= max(sent, 0) or (mode == "II" and sent < 0 and qty != sent):
                raise ValueError(f"STOP {field}/{key}")
    at80, other10 = evaluate(problem, result["fill80"])
    other80, at10 = evaluate(problem, result["fill10"])
    if (at80 != result["s80"] or min(at10.values()) != result["s10"]
            or at10[result["issue"]] != result["s10"]):
        raise ValueError("STOP unattained")
    return min(other10.values()), other80


def inspect_package(guard, line, problem, inactive):
    """Все сравнения в пределах одного пакета, без пересборки его подач"""
    model, step = line["model"], int(line["step"])
    old80, old = evaluate(problem, {})
    old10 = min(old.values())
    rows = problem["rows"]
    reserve = sum(r["sent"] * r["limit"] * 10003 for r in rows.values() if r["sent"] > 0)
    if (reserve, old80, old10) != tuple(int(line[k]) for k in ("reserve", "old80", "old10")):
        raise ValueError(f"STOP pre-trade controls/{model}/{step}")
    sales = {k for k in rows if rows[k]["sent"] < 0}
    exits = sales & inactive
    active_sales = sales - exits
    pairs = []
    for mode in ("I", "II"):
        result = guard(problem, mode)
        s80, s10, issue = result["s80"], result["s10"], result["issue"]
        cross10, cross80 = check_witness(problem, mode, result)
        required = sales if mode == "II" else set()
        check80, check10, worst = conditional(problem, required, sales - required)
        common = mode == "II" or not sales or (len(sales) == 1 and not sales.isdisjoint(worst))
        if ((s80, s10, issue) != (check80, check10, worst[0])
                or common != (cross10 == s10) or cross80 < s80 or cross10 < s10):
            raise ValueError(f"STOP minima/{model}/{step}/{mode}")
        pairs.append(dict(model=model, step=step, mode=mode, **result,
                          old80=old80, old10=old10, sales=len(sales), exits=len(exits),
                          common=int(common), ties=len(worst), issue_out=int(issue in inactive),
                          s10_at80=cross10, s80_at10=cross80))

    # Разрешенные крайние условия исполнения выбывших бумаг внутри режима I
    blocked = conditional(problem, set(), active_sales)
    forced = conditional(problem, exits, active_sales)
    active_only = conditional(problem, active_sales, set())
    ex = dict(model=model, step=step, exits=len(exits),
              exit_loss=sum(-rows[k]["sent"] * (10_000 * rows[k]["mark"] - 9997 * rows[k]["limit"])
                            for k in exits))
    for label, (a, b, issue_set) in (("blocked", blocked), ("forced", forced), ("active", active_only)):
        ex.update({label + "80": a, label + "10": b, label + "_issue": issue_set[0]})
    for mode, pair in zip(("I", "II"), pairs, strict=True):
        ex[mode + "80"] = pair["s80"]
        ex[mode + "10"] = pair["s10"]
    return pairs, ex


def exit_frontier(problem, inactive, ex):
    """Точная граница для случая, когда добавление двух выходов лишает гарантии"""
    rows = problem["rows"]
    keys = sorted(k for k in inactive if rows[k]["sent"] < 0)
    if len(keys) != 2 or ex["active_issue"] in keys:
        raise ValueError("UNKNOWN two-exit example")
    one, two = keys
    costs = [10_000 * rows[k]["mark"] - 9997 * rows[k]["limit"] for k in keys]
    first, second = (-rows[k]["sent"] for k in keys)
    cap = ex["active10"]
    if cap - first * costs[0] - second * costs[1] != ex["II10"]:
        raise ValueError("STOP exit threshold")
    # Все прочие ключи теряют одинаковую сумму, запас продаваемого имени только лучше
    points = []
    for q in range(first + 1):
        left = cap - q * costs[0]
        last = min(second, left // costs[1])
        points.append(dict(model=ex["model"], step=ex["step"], first=one, second=two,
                           qty_first=q, max_second=last if last >= 0 else None,
                           safe_count=max(0, last + 1),
                           s10_last=left - last * costs[1] if last >= 0 else None,
                           s10_next=left - (last + 1) * costs[1] if 0 <= last < second else None))
    example = dict(model=ex["model"], step=ex["step"], issue=ex["active_issue"],
                   first=one, second=two, loss_first=costs[0], loss_second=costs[1],
                   qty_first=first, qty_second=second, allowance=cap,
                   pairs=(first + 1) * (second + 1), safe_pairs=sum(p["safe_count"] for p in points),
                   last=points[-1])
    return example, points


def study(root):
    guard = module("guard").guard
    cases, exits, reversals, points = [], [], [], []
    for line, problem, inactive in packages(root):
        pair, ex = inspect_package(guard, line, problem, inactive)
        cases.extend(pair)
        exits.append(ex)
        if safe(ex, "active") and not safe(ex, "II"):
            example, frontier = exit_frontier(problem, inactive, ex)
            reversals.append(example)
            points.extend(frontier)
    return cases, exits, reversals, points


def safe(row, label="s"):
    return min(row[label + "80"], row[label + "10"]) >= 0


def counts(rows):
    failures = [r for r in rows if not safe(r)]
    old = [r for r in rows if not safe(r, "old")]
    return dict(
        cases=len(rows), pass80=sum(r["s80"] >= 0 for r in rows),
        pass10=sum(r["s10"] >= 0 for r in rows), both=len(rows) - len(failures),
        initial_bad=len(old), failed_from_bad=sum(not safe(r) for r in old),
        failed_from_good=sum(safe(r, "old") for r in failures),
        initial_bad80=sum(r["old80"] < 0 for r in rows),
        initial_bad10=sum(r["old10"] < 0 for r in rows),
        initial_bad_both=sum(max(r["old80"], r["old10"]) < 0 for r in rows),
        new_bad80=sum(r["old80"] >= 0 > r["s80"] for r in rows),
        new_bad10=sum(r["old10"] >= 0 > r["s10"] for r in rows),
        common=sum(r["common"] for r in rows),
        conflict=sum(not r["common"] for r in rows),
        tied_issues=sum(r["ties"] > 1 for r in rows),
        common_no_sales=sum(r["sales"] == 0 for r in rows),
        common_one_sale=sum(r["sales"] == 1 and r["common"] for r in rows),
        missed10_at80=sum(r["s10_at80"] >= 0 > r["s10"] for r in rows),
        missed80_at10=sum(r["s80_at10"] >= 0 > r["s80"] for r in rows),
        false_pass_at10=sum(r["s80_at10"] >= 0 > r["s80"] and r["s10"] >= 0 for r in rows),
        issue_out_bad=sum(r["issue_out"] and r["s10"] < 0 for r in rows),
        max_gap10=max(r["s10_at80"] - r["s10"] for r in rows))


def exit_counts(rows):
    return dict(
        with_exit=sum(r["exits"] > 0 for r in rows), exit_lines=sum(r["exits"] for r in rows),
        forced_pass=sum(safe(r, "forced") for r in rows),
        rescued_by_forcing_exits=sum(not safe(r, "I") and safe(r, "forced") for r in rows),
        blocked_pass=sum(safe(r, "blocked") for r in rows),
        blocked_to_forced_10_up=sum(r["blocked10"] < 0 <= r["forced10"] for r in rows),
        blocked_to_forced_10_down=sum(r["blocked10"] >= 0 > r["forced10"] for r in rows),
        active_pass=sum(safe(r, "active") for r in rows),
        active_to_II_up=sum(not safe(r, "active") and safe(r, "II") for r in rows),
        active_to_II_down=sum(safe(r, "active") and not safe(r, "II") for r in rows),
        active_to_II_10_up=sum(r["active10"] < 0 <= r["II10"] for r in rows),
        active_to_II_10_down=sum(r["active10"] >= 0 > r["II10"] for r in rows))


def summarize(cases, exits):
    groups, margins = [], []
    for model in MODELS:
        for mode in ("I", "II"):
            group = [r for r in cases if (r["model"], r["mode"]) == (model, mode)]
            groups.append(dict(model=model, mode=mode, **counts(group)))
            for field in ("s80", "s10"):
                for sign in ("NEG", "NONNEG"):
                    side = [r for r in group if (r[field] < 0) == (sign == "NEG")]
                    if side:
                        size = min(abs(r[field]) for r in side)
                        margins.extend(dict(boundary=field, side=sign, **r) for r in side
                                       if abs(r[field]) == size)
    by_model = [dict(model=m, **exit_counts([r for r in exits if r["model"] == m]))
                for m in MODELS]
    totals = {mode: counts([r for r in cases if r["mode"] == mode]) for mode in ("I", "II")}
    first = min((r for r in cases if not r["common"]),
                key=lambda r: (r["step"], MODELS.index(r["model"])))
    example = next(r for r in cases if safe(r, "old") and r["s10_at80"] >= 0 > r["s10"]
                   and r["s80_at10"] >= 0 > r["s80"])
    reversal = [r for r in exits if safe(r, "active") and not safe(r, "II")]
    return dict(groups=groups, totals=totals, exit_groups=by_model,
                exit_totals=exit_counts(exits), first_conflict=first,
                opposite_signs_example=example, active_to_II_lost=reversal), margins


def write_csv(out, name, rows, fields=None):
    columns = fields or list(rows[0])
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(row[k], sort_keys=True, separators=(",", ":"))
                             if isinstance(row[k], dict) else row[k] for k in columns})


def main(root, out):
    inputs = verify_inputs(root)
    cases, exits, reversals, points = study(root)
    results, margins = summarize(cases, exits)
    results["exit_frontiers"] = reversals
    section = module("chapter").render(results, margins)
    summary = dict(
        role="astra", revision=BASE, manifest_sha256=MANIFEST, inputs=inputs,
        runtime="CPython 3.13", model="R106 TEST NEXT", status="STATIC_ONLY",
        market_run="STOP", market_effect="UNKNOWN", verified_market_years=0,
        realized_execution="UNKNOWN", invalid_input="STOP", missing_input="UNKNOWN",
        units=dict(slack="1/10000000 USD", exit_loss="1/1000000 USD",
                   fills="signed shares at limit", step="artificial index 0..599"),
        packages=len(exits), cases=len(cases), common=sum(r["common"] for r in cases),
        **results)
    out.mkdir(parents=True, exist_ok=False)
    write_csv(out, "guarantees", cases, ["model", "step", "mode", "s80", "s10", "issue"])
    write_csv(out, "witnesses", cases)
    write_csv(out, "boundaries", margins)
    write_csv(out, "groups", results["groups"])
    write_csv(out, "exits", exits)
    write_csv(out, "exit_threshold", points)
    write_csv(out, "exit_groups", results["exit_groups"])
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
