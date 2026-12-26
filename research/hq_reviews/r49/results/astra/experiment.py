"""Применение lead к подготовленным искусственным срезам, без торговли"""

import csv
import hashlib
import json
from fractions import Fraction as F
from pathlib import Path

from run import MODELS, SCOPE, contrast, lead, problem, protection, require, solve

HERE = Path(__file__).resolve().parent
PIN = "8f42cfca4ebac23c9e117a0991c073c4972a539167129769b9b346d5d020f606"
CASES = ("BUY_ONLY", "MARK", "NONE", "SELL_ONLY", "TOUCH")


def load(root):
    data = (HERE / "inputs.json").read_bytes()
    require(hashlib.sha256(data).hexdigest() == PIN, "inputs.json")
    inputs = {}
    for path, digest in json.loads(data)["inputs"].items():
        raw = (root / path).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, path)
        inputs[Path(path).stem] = json.loads(raw)
    return inputs["seed"], inputs["tape"], inputs["examples"]


def snapshot(seed, day, example):
    t = day["t"]
    require(day["scope"] == seed["scope"] == SCOPE, "scope")
    values, fixed, exits = {}, {}, {}
    for m in MODELS:
        book, row = seed["books"][m], example[m]
        require(row["scope"] == SCOPE and row["after"].keys() == book["positions"].keys(), m)
        values[m], exits[m] = {}, []
        for sid, n in sorted(row["after"].items()):
            require(type(n) is int and n >= 0, f"{m}.{sid}.after")
            if n:
                cents = day["marks"].get(sid)
                require(type(cents) is int and cents > 0, f"{m}.{sid}.marks")
                values[m][sid] = 10000 * n * cents
                if book["positions"][sid]["exit"]:
                    exits[m].append(sid)
            else:
                values[m][sid] = 0

        old = sum(r["amount"] for r in book["rights"])
        require(len(row["grant"]) == len(row["pay"]) == 5, f"{m}.events")
        accrued = old + sum(row["grant"][:t+1])
        paid = sum(row["pay"][:t+1])
        net = book["cash"] - row["debit"]
        fixed[m] = net + row["proceeds"] + accrued
        # Смена календаря меняет только место учета выручки
        for calendar in ("REGULAR", "GAP"):
            released = t > seed["settlement_days"][calendar][1]
            cash = net + paid + (row["proceeds"] if released else 0)
            pending = 0 if released else row["proceeds"]
            require(cash + pending + accrued - paid == fixed[m], (m, calendar, t))
    return values, fixed, exits


def separate(gap, vector):
    size = sum(map(abs, vector.values()))
    if gap <= 0:
        return F(0)
    return F(gap, size) if size >= gap else None


def encode(mapping):
    return json.dumps(mapping, sort_keys=True, separators=(",", ":"))


def leadership(key, values, fixed, exits):
    ids, nav = problem(values, fixed)
    answers = lead(values, fixed)["by_model"]
    retained = {j for group in exits.values() for j in group}
    live = [j for j in ids if j not in retained]
    for m in MODELS:
        answer = answers[m]
        a, b = answer["rival_a"], answer["rival_b"]
        d, e = nav[a]-nav[m], nav[b]-nav[m]
        ra = separate(d, contrast(values, ids, m, a))
        rb = separate(e, contrast(values, ids, m, b))
        lower = max(ra, rb) if ra is not None and rb is not None else None
        radius = answer["radius"]
        extra = F(radius)-lower if radius is not None and lower is not None else None
        require(extra is None or extra >= 0, key)
        frozen = solve(contrast(values, live, m, a), contrast(values, live, m, b), d, e)
        yield dict(**key, model=m, status=answer["status"], radius=radius,
                   shifts=encode(answer["shifts"]), nav_micro=nav[m], fixed_micro=fixed[m],
                   failed_exits=len(exits[m]), rival_a=a, rival_b=b, gap_a_micro=d, gap_b_micro=e,
                   pair_a=ra, pair_b=rb, pair_max=lower, excess=extra, weight_a=answer["weight_a"],
                   demand_micro=answer["demand_micro"], support_micro=answer["support_micro"],
                   frozen_status=frozen["status"], frozen_radius=frozen["radius"])


def guarantee(key, values, fixed, exits):
    frozen = sorted({s for group in exits.values() for s in group})
    actual = protection(values, fixed)
    limited = protection(values, fixed, frozen)
    ids, nav = problem(values, fixed)
    m, challenger = actual["model"], actual["challenger"]
    gap = total = exposure = None
    if challenger:
        gap = nav[m] - nav[challenger]
        delta = contrast(values, ids, m, challenger)
        total = sum(map(abs, delta.values()))
        exposure = sum(abs(delta[s]) for s in frozen)
    return dict(**key, model=m, status=actual["status"], radius=actual["radius"],
                closed=int(actual["closed"]), challenger=challenger, gap_micro=gap,
                sensitivity_micro=total, tie_shifts=encode(actual["shifts"]),
                strict_pass_example=actual["pass_at"], failed_exits=sum(map(len, exits.values())),
                retained_ids="|".join(frozen), retained_sensitivity_micro=exposure,
                frozen_radius=limited["radius"], frozen_closed=int(limited["closed"]),
                frozen_challenger=limited["challenger"])


def calculate(seed, tape, examples):
    require(set(tape) == set(examples) == set(CASES), "case")
    rows, protected = [], []
    for case in CASES:
        require(len(tape[case]) == 5, case)
        for t, day in enumerate(tape[case]):
            require(day["case"] == case and day["t"] == t, (case, t))
            key = dict(case=case, t=t)
            values, fixed, exits = snapshot(seed, day, examples[case])
            rows.extend(leadership(key, values, fixed, exits))
            protected.append(guarantee(key, values, fixed, exits))
    return rows, protected


def explain(seed, tape, examples, record):
    case, t, m = record["case"], record["t"], record["model"]
    a, b = record["rival_a"], record["rival_b"]
    values, fixed, _ = snapshot(seed, tape[case][t], examples[case])
    ids, _ = problem(values, fixed)
    u, v = contrast(values, ids, m, a), contrast(values, ids, m, b)
    weight = F(record["weight_a"])
    shifts = json.loads(record["shifts"])
    for sid in ids:
        if not (u[sid] or v[sid]):
            continue
        z = F(shifts.get(sid, "0"))
        quantities = {f"{book}_qty": examples[case][book]["after"].get(sid, 0)
                      for book in MODELS}
        yield dict(case=case, t=t, model=m, security_id=sid, rival_a=a, rival_b=b,
                   **quantities, price_cents=tape[case][t]["marks"][sid],
                   diff_a_micro=u[sid], diff_b_micro=v[sid], conflict=int(u[sid]*v[sid] < 0),
                   combined_micro=weight*u[sid] + (1-weight)*v[sid], shift=z,
                   gain_a_micro=z*u[sid], gain_b_micro=z*v[sid])


def run(root, out):
    seed, tape, examples = load(root)
    rows, protected = calculate(seed, tape, examples)
    worst = max((r for r in rows if r["excess"] is not None), key=lambda r: r["excess"])
    tables = {"leadership": rows, "protection": protected,
              "worst": list(explain(seed, tape, examples, worst))}
    out.mkdir(parents=True, exist_ok=False)
    for name, items in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=[*items[0], "scope"], lineterminator="\n")
            writer.writeheader()
            for item in items:
                writer.writerow(dict(**item, scope=SCOPE))
    result = dict(scope=SCOPE, market="US", calendars=sorted(seed["settlement_days"]),
                  rows={name: len(items) for name, items in tables.items()},
                  weak_lead_attained=sum(r["status"] == "ATTAINED" for r in rows),
                  pair_underestimates=sum(bool(r["excess"]) for r in rows),
                  joint_changed_when_frozen=sum(r["radius"] != r["frozen_radius"] for r in rows),
                  protection_changed_when_frozen=sum(r["radius"] != r["frozen_radius"] for r in protected),
                  max_excess={k: worst[k] for k in ("case", "t", "model", "radius", "pair_max", "excess")},
                  policy="STRICT", transition="STOP", reason="FE_NONSESSION", submission="STOP",
                  coverage="UNKNOWN", actual_credit="UNKNOWN", actual_available="UNKNOWN",
                  execution="UNKNOWN", annual_M_risk="UNKNOWN", authorization="NOT_GRANTED",
                  slots_not_granted=72, S09_M2="STOP", new_observations=0)
    (out / "result.json").write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    hashes = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
              for p in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(hashes), encoding="utf-8")
