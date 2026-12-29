"""Разбор уже зафиксированных учебных путей R97. Вызовов торговых операций нет"""

import csv
import json
import sys
from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]
sys.path.insert(0, str(HERE))
from ledger import check, price, project

sys.path.pop(0)
YEARS = ("2019", "2021")
MODELS = "HBM"
ROLES = ("sol_1", "sol_3", "sol_4", "astra")


def read(path):
    return json.loads(path.read_bytes())


def save(path, data):
    path.write_text(
        json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
        encoding="utf-8",
    )


def csvout(out, name, rows):
    if not rows:
        return
    with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
        w = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def bind(role):
    key = "impact_r97_" + role
    folder = HERE.parent / "results" / role
    spec = spec_from_file_location(key, folder / "impact.py")
    mod = module_from_spec(spec)
    sys.modules[key] = mod
    sys.path.insert(0, str(folder))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.pop(0)
    return mod.analyze


def series(folder):
    for line in (HERE / "paths.sha256").read_text().splitlines():
        digest, name = line.split("  ")
        check(sha256((folder / name).read_bytes()).hexdigest() == digest, name, "path")
    with (HQ / "r82/shared/calendar.csv").open(newline="") as src:
        grid = list(csv.DictReader(src))
    paths = {}
    proofs = []
    status = []
    for year in YEARS:
        case = read(HQ / f"r93/shared/control_{year}.json")
        calendar = [r for r in grid if r["year"] == year]
        for model in MODELS:
            path = read(folder / f"{year}_{model}.json")
            check(path["model"] == model, year, model)
            new = project(case, calendar, path, proofs)
            paths[year, model] = new
            status.append(
                dict(
                    year=year,
                    model=model,
                    status=path["status"],
                    transitions=len(new["daily"]),
                    through=new["through"],
                    stop_date=path.get("stop_date"),
                    stop_op=path.get("stop_op"),
                    issues=json.dumps(path["issues"], ensure_ascii=False),
                )
            )
    counts = read(folder / "counts.json")
    check(counts["proofs"] <= 288 and counts["decide"] <= 72 and counts["day"] <= 1512, counts)
    if all(r["status"] == "OK" for r in status):
        check(
            counts == dict(proofs=288, decide=72, packet=72, close=1512, day=1512, rights=1512)
            and len(proofs) == 288,
            counts,
        )
    return paths, proofs, status, counts


def truncate(book, last):
    rows = {
        group: [r.copy() for r in book[group] if r[when] <= last]
        for group, when in (("lots", "date"), ("orders", "date"), ("daily", "date"), ("claims", "origin"))
    }
    for r in rows["claims"]:
        if r["pay_close"] and r["pay_close"] > last:
            r["pay_close"] = None
    return dict(book, through=last, **rows)


def compare(paths):
    modules = {role: bind(role) for role in ROLES}
    for (year, model), new in paths.items():
        old = truncate(read(HERE.parent / f"shared/{year}_{model}.json"), new["through"])
        check([d["date"] for d in old["daily"]] == [d["date"] for d in new["daily"]], year, model, "dates")
        answers = {}
        if new["daily"]:
            for role, analyze in modules.items():
                if role == "astra" and model == "M":
                    continue
                answer = analyze(deepcopy(old), deepcopy(new))
                check(
                    answer["status"] == "OK"
                    and (answer["year"], answer["model"], answer["through"])
                    == (year, model, new["through"])
                    and isinstance(answer["rows"], list),
                    year,
                    model,
                    role,
                    answer.get("issues"),
                )
                answers[role] = answer
        yield year, model, old, new, answers


def cost(book):
    slip = continuous = extra_fee = conflicts = 0
    for o in book["orders"]:
        c, z = o["close_cents"], o["filled"]
        if not z:
            continue
        p = price(c, z)
        conflicts += int(z * (p - o["limit_cents"]) > 0)
        slip += z * (p - c) * 10000
        continuous += abs(z) * c * 10
        extra_fee += 3 * abs(z) * (p - c)
    return slip, continuous, extra_fee, conflicts


def measure(old, new):
    a, b = old["daily"], new["daily"]

    def delta(k):
        return sum(y[k] - x[k] for x, y in zip(a, b, strict=True))

    def first(k):
        return next((x["date"] for x, y in zip(a, b, strict=True) if x[k] != y[k]), None)

    base, c0, fee, conflicts = cost(old)
    direct, c1, _, new_conflicts = cost(new)
    check(new_conflicts == 0 and direct == delta("slip_micro") and 0 <= c1 <= direct, "cost")
    earned = delta("earned_micro")
    paid = delta("paid_micro")
    unpaid = b[-1]["rights_micro"] - a[-1]["rights_micro"]
    move = delta("price_move_micro")
    fees = delta("fees_micro")
    effect = b[-1]["nav_micro"] - a[-1]["nav_micro"]
    check(effect == move + earned - fees - direct and earned - paid == unpaid, "bridge")
    return dict(
        base_nav_micro=a[-1]["nav_micro"],
        nav_micro=b[-1]["nav_micro"],
        effect_micro=effect,
        mechanical_effect_micro=-base - fee,
        residual_micro=effect + base + fee,
        base_slip_micro=base,
        base_fee_delta_micro=fee,
        base_continuous_slip_micro=c0,
        limit_conflicts=conflicts,
        slip_micro=direct,
        continuous_slip_micro=c1,
        tick_extra_micro=direct - c1,
        move_diff_micro=move,
        earned_diff_micro=earned,
        fee_diff_micro=fees,
        paid_diff_micro=paid,
        open_diff_micro=unpaid,
        first_earned_date=first("earned_micro"),
        first_paid_date=first("paid_micro"),
        first_open_date=first("rights_micro"),
        first_nav_date=first("nav_micro"),
        first_cash_date=first("cash_micro"),
    )


def trace(old, new):
    def group(book):
        idx = {(r["signal"], r["security_id"]): r for r in book["lots"]}
        check(len(idx) == len(book["lots"]), "duplicate")
        return idx

    left, right = group(old), group(new)
    rows = []
    for s, i in sorted(left.keys() | right.keys()):
        x, y = left.get((s, i)), right.get((s, i))
        common = x is not None and y is not None
        row = dict(
            signal=s,
            date=(x or y)["date"],
            security_id=i,
            mark_cents=(x or y)["mark_cents"],
            common=int(common),
        )
        for f in ("nav_micro", "held", "target", "desired", "submitted", "filled"):
            row["base_" + f] = x[f] if x else None
            row[f] = y[f] if y else None
            row["delta_" + f] = y[f] - x[f] if common else None
        if common:
            check(x["date"] == y["date"] and x["mark_cents"] == y["mark_cents"], s, i)
            check(row["delta_desired"] == row["delta_target"] - row["delta_held"], s, i)
        rows.append(row)
    totals = {}
    for field, out, label, when in (
        ("target", "targets", "target", "signal"),
        ("submitted", "submissions", "submission", "signal"),
        ("filled", "fills", "fill", "date"),
    ):
        changes = [
            r[when]
            for r in rows
            if (
                r["base_target"] != r["target"]
                if field == "target"
                else (r["base_" + field] or 0) != (r[field] or 0)
            )
        ]
        totals["changed_" + out] = len(changes)
        totals[f"first_{label}_{when}"] = min(changes, default=None)
    different = {r["signal"] for r in rows if r["delta_nav_micro"]}
    totals["first_nav_signal"] = min(different, default=None)
    totals["nav_changed_same_targets"] = len(
        different - {r["signal"] for r in rows if r["target"] != r["base_target"]}
    )
    common = [r for r in rows if r["common"]]
    totals["unmatched_keys"] = len(rows) - len(common)
    totals["target_only"] = sum(bool(r["delta_target"]) and not r["delta_submitted"] for r in common)
    totals["submission_only"] = sum(bool(r["delta_submitted"]) and not r["delta_target"] for r in common)
    totals["both"] = sum(bool(r["delta_submitted"]) and bool(r["delta_target"]) for r in common)
    totals["cash_cut_keys"] = sum(
        r["desired"] != r["submitted"] or r["base_desired"] != r["base_submitted"] for r in rows
    )
    totals["common_changed_targets"] = sum(bool(r["delta_target"]) for r in common)
    totals["first_common_target_signal"] = min(
        (r["signal"] for r in common if r["delta_target"]), default=None
    )

    def slack(day):
        return day["reserve_micro"] - sum(
            z["filled"] * z["price_cents"] * 10003
            for z in new["orders"]
            if z["date"] == day["date"] and z["filled"] > 0
        )

    totals["min_buy_slack_micro"] = min(
        (slack(day) for day in new["daily"] if day["reserve_micro"] > 0), default=None
    )
    return rows, totals


def confirm(info, answers):
    fields = dict(
        astra="changed_targets first_target_signal first_nav_signal nav_changed_same_targets",
        sol_1="changed_targets changed_submissions changed_fills first_target_signal first_submission_signal first_fill_date min_buy_slack_micro",
        sol_3="earned_diff_micro paid_diff_micro open_diff_micro first_earned_date first_paid_date first_open_date",
        sol_4="base_slip_micro base_fee_delta_micro mechanical_effect_micro limit_conflicts slip_micro tick_extra_micro",
    )
    for role, ans in answers.items():
        for key in fields[role].split():
            ref = (
                {
                    "changed_targets": "common_changed_targets",
                    "first_target_signal": "first_common_target_signal",
                }.get(key, key)
                if role == "astra"
                else key
            )
            check(ans["totals"][key] == info[ref], role, key, ans["totals"][key], info[ref])


def pairs(year, books):
    last = min(v["through"] for pair in books.values() for v in pair)
    components = (
        "base_nav",
        "nav",
        "effect",
        "mechanical_effect",
        "residual",
        "move_diff",
        "earned_diff",
        "fee_diff",
        "slip",
        "continuous_slip",
        "tick_extra",
    )
    prefix = {m: [truncate(v, last) for v in pair] for m, pair in books.items()}
    if not all(v["daily"] for pair in prefix.values() for v in pair):
        return [
            dict(
                year=year,
                pair=pair,
                through=last,
                transitions=0,
                status="UNKNOWN",
                **{k + "_micro": None for k in components},
            )
            for pair in ("B-M", "B-H", "H-M")
        ]
    result = {m: measure(*v) for m, v in prefix.items()}
    n = len(prefix["H"][0]["daily"])
    rows = []
    for u, v in ("BM", "BH", "HM"):
        gap = {f + "_micro": result[u][f + "_micro"] - result[v][f + "_micro"] for f in components}
        check(
            gap["nav_micro"] - gap["base_nav_micro"]
            == gap["effect_micro"]
            == gap["mechanical_effect_micro"] + gap["residual_micro"],
            year,
            u,
            v,
        )
        rows.append(
            dict(
                year=year,
                pair=u + "-" + v,
                through=last,
                transitions=n,
                status="FULL" if n == 252 else "PREFIX",
                **gap,
            )
        )
    return rows


def assemble(folder, out):
    paths, proofs, status, counts = series(folder)
    out.mkdir()
    tables = dict(
        proofs=proofs,
        horizons=status,
        daily=[],
        lots=[],
        orders=[],
        claims=[],
        trace=[],
        books=[],
        pairs=[],
    )
    totals = {}
    paired = {y: {} for y in YEARS}
    for y, m, old, new, answers in compare(paths):
        paired[y][m] = old, new
        if not new["daily"]:
            continue
        key = dict(year=y, model=m)
        rows, changes = trace(old, new)
        info = dict(
            **key,
            through=new["through"],
            transitions=len(new["daily"]),
            base_orders=len(old["orders"]),
            orders=len(new["orders"]),
            fills=sum(bool(r["filled"]) for r in new["orders"]),
            **measure(old, new),
            **changes,
        )
        confirm(info, answers)
        tables["books"].append(info)
        for group in ("daily", "lots", "orders", "claims", "trace"):
            tables[group].extend(dict(**key, **r) for r in (rows if group == "trace" else new[group]))
        totals[y + "_" + m] = {role: ans["totals"].copy() for role, ans in answers.items()}
        for role, answer in answers.items():
            raw = json.dumps(
                answer, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")
            ).encode()
            totals[y + "_" + m][role]["answer_sha256"] = sha256(raw).hexdigest()
    for year in YEARS:
        tables["pairs"].extend(pairs(year, paired[year]))
    for name, rows in tables.items():
        csvout(out, name, rows)
    save(out / "totals.json", totals)
    save(out / "counts.json", counts)
    print("R97", {k: len(v) for k, v in tables.items()})


if __name__ == "__main__":
    assemble(Path(sys.argv[1]), Path(sys.argv[2]))
