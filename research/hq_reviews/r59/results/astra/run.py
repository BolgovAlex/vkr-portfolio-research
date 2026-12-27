"""Проверка доступных входов R59 без запуска команды и переноса счета"""
import csv
import hashlib
import importlib.util
import json
import sys
import tempfile
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from pathlib import Path


HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
PREV = HQ / "r58/results/astra/output"
OLD = HQ / "r22/results/astra"
R59 = HQ / "r59"
KIT = R59 / "kit"
REVISION = "1d7e8fca4d1c0ed89f12509e296e943ff67c216e"
KIT_HASH = "c8cc6a6221f42f938a44846f5f8c404b6372ae31af18eed5d28e8332f999f9e2"
DATES = ("2019-12-31", "2020-02-28", "2020-03-31")


def load_adapter():
    spec = importlib.util.spec_from_file_location("astra_r59", HERE / "adapter.py")
    if spec is None or spec.loader is None:
        raise ImportError("R59 adapter")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check(ok, key):
    if not ok:
        raise ValueError(key)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def get(path):
    return json.loads(path.read_bytes())


def save(path, doc):
    path.write_text(json.dumps(doc, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                    encoding="utf-8")


def table(path, data):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def manifest(root, paths, dest):
    dest.write_text("".join(f"{sha(root / p)}  {p.as_posix()}\n" for p in sorted(paths, key=str)),
                    encoding="utf-8")


def inputs(root, adapter):
    pin = R59 / "kit.sha256"
    check(sha(root / pin) == KIT_HASH, pin)
    expected = {Path(p): d for d, p in (line.split("  ", 1) for line in (root / pin).read_text().splitlines())}
    base = HQ / "r58/inputs/manifest.csv"
    check(sha(root / base) == expected[base], base)
    by_path = {Path(r["path"]): r["sha256"] for r in read(root / base)}
    paths = {base, KIT / "schedule.json", R59 / "inputs/forecasts.csv", R59 / "CONTRACT.md",
             R59 / "HQ_REVIEW_R59.md", HQ / "r58/PROTOCOL.md", HQ / "r58/CONTRACT.md",
             PREV / "certificates.json", PREV / "summary.csv", PREV.parent / "METHOD.md",
             HQ / "r25/PLAN.md", HQ / "r29/ANNUAL_DRAFT.md"}
    paths.update(OLD / f for f in ("PROTOCOL.md", "search.py", "proof.py", "scenarios.py",
                                   "common.py", "run.py", "verify.py"))
    paths.update(KIT / f"{m}_{day}.json" for day in DATES for m in "HB")
    paths.update(PREV / f"forecasts/{day}_{method}/forecast.json"
                 for day in adapter.NEXT for method in adapter.kernel.common.MODELS.values())
    for p in paths:
        check(not (root / p).is_symlink() and sha(root / p) == expected.get(p, by_path.get(p)), p)
    for name in ("proof.py", "search.py"):
        body = (root / OLD / name).read_text(encoding="utf-8")
        local = (HERE / "kelly" / name).read_text(encoding="utf-8")
        check(local == body.replace("from common import", "from .common import")
              .replace("from proof import", "from .proof import"), name)
    return paths | {pin}


def calendar(root, adapter):
    slots = get(root / KIT / "schedule.json")
    check(len(slots) == 72 and all(r["authorization"] == "NOT_GRANTED" for r in slots), "slots")
    forecasts = {(r["signal"], r["model"]): r for r in read(root / R59 / "inputs/forecasts.csv")}
    comparison = {(r["signal"], r["method"], r["interp"]): r for r in read(root / PREV / "summary.csv")}
    k = adapter.kernel
    pins = {}
    for day, next_session in adapter.NEXT.items():
        for model, method in k.common.MODELS.items():
            key = day, model
            row = forecasts[key]
            booked = [s for s in slots if (s["signal"], s["model"]) == key]
            check([s["path"] for s in booked] == ["nominal", "zero"] and
                  all(s["days"][0] == next_session for s in booked), key)
            path = PREV / f"forecasts/{day}_{method}/forecast.json"
            doc = get(root / path)
            check((row["method"], row["active"], row["scenarios"], row["last_exit"]) ==
                  (method, "16", "60", doc["last_train_exit"]), key)
            mats = k.task.forecast((model, day), doc, {m: row[m] for m in ("separate", "once")})
            for mode, matrix in mats.items():
                ref = comparison[day, method, mode]
                check(ref["forecast_sha256"] == sha(root / path) and ref["matrix_sha256"] == matrix["sha256"],
                      (day, model, mode))
                pivots = k.proof.rank([[Q(v) for v in r] for r in matrix["rows"]], (model, day, mode))
                check(len(pivots) == int(ref["affine_rank"]) == 16, key)
            pins[key] = dict(signal=day, model=model, method=method, next_session=next_session,
                             nominal_slot=booked[0]["slot"], zero_slot=booked[1]["slot"],
                             authorization="NOT_GRANTED", ids_sha256=k.common.digest(k.common.encode(doc["ids"])),
                             forecast_sha256=sha(root / path), last_exit=doc["last_train_exit"],
                             separate=row["separate"], once=row["once"], rows=60, active=16,
                             rank_separate=16, rank_once=16, uniqueness="SUFFICIENT_PER_MODE",
                             account="KIT_ONLY" if day in DATES else "UNKNOWN",
                             integer_certificate="UNKNOWN")
    return pins


def dec(q):
    return Decimal(q.numerator) / Decimal(q.denominator)


def limits(task, current, e, c, m, common):
    f, v = common.FEE, common.V
    worst_c = Q(1) if current == "exact" else 1 + Q(1, 2**52)
    actual_c = sum(c, e)
    check(actual_c <= worst_c, task.key)
    L = m * (1-f*worst_c) / (1+v*f)
    fee = f*e
    with localcontext() as ctx:
        ctx.prec = 48
        standalone = dec(1-fee).ln()
        loss = dec(1+fee/L).ln()
    return dict(model=task.key[0], signal=task.key[1], current=current, C=actual_c, e=e,
                mandatory_fee_fraction=fee, fee_usd_equivalent=fee*task.nav,
                log_standalone=standalone, log_loss_upper_approx=loss, log_loss_upper_exact=fee/L,
                remaining_coarse=worst_c+v-e, remaining_global=(worst_c+v)/(1+f*v)-e,
                remaining_account=(actual_c+v)/(1+f*v)-e, no_fee_floor=m, paid_floor=L,
                active_strict_threshold=m/f-e, extra_after_paid_strict_threshold=L/f)


def interior(R, c, e, common):
    """Прямая подстановка фиксированной точки R22, без шага метода"""
    x = Q(1, 40)
    d = [abs(x-v)+Q(1, 10) for v in c]
    A = 1-common.FEE*(e+sum(d))
    smallest = min(x, common.U*A-x, common.V*A-len(c)*x,
                   *(s-abs(x-v) for s, v in zip(d, c)))
    gross = min(A+x*sum(row) for row in R)
    check(min(smallest, gross) > 0, "barrier start")
    return dict(initial_A=A, min_barrier_slack=smallest, min_start_gross=gross)


def report(root, adapter, out, pins):
    k = adapter.kernel
    m = min(Q(r["gross_no_fee"]) for r in get(root / PREV / "certificates.json"))
    systems, reserves, exits, checks = [], [], [], []
    (out / "plans").mkdir()
    with tempfile.TemporaryDirectory() as temp:
        for day in DATES:
            for model in "HB":
                label = f"{model}_{day}"
                file = root / KIT / (label + ".json")
                req, work = get(file), Path(temp) / label
                stage = adapter.process(req, work)
                check(stage["status"] == "OK", stage)
                task = k.task.read_task(work, stage["argv"][-1])
                check(task.key == (model, day) and req == get(file), label)
                ref = pins[day, model]
                check(req["forecast"] == get(root / PREV / f"forecasts/{day}_{ref['method']}/forecast.json"),
                      label)
                check(task.source["matrix_sha256"] == {s: ref[s] for s in task.matrices}, label)
                verify = adapter.process(dict(req, op="verify"), work)
                check(verify["status"] == "STOP" and verify["issues"][0]["reason"] == "NO_EXECUTION", label)
                save(out / "plans" / (label + ".json"),
                     dict(kit_sha256=sha(file), stage=stage, source=task.source, verify_before_run=verify))
                raw = {r["security_id"]: (int(r["held_shares"]), Q(r["mark_usd"])) for r in req["holdings"]}
                check(raw == task.positions and Q(req["state"]["nav_usd"]) == task.nav, label)
                outside = sorted(raw.keys() - set(task.ids))
                for sid in outside:
                    n, p = raw[sid]
                    exits.append(dict(model=model, signal=day, security_id=sid, shares=n, price_usd=p,
                                      value_usd=n*p, fraction=n*p/task.nav, fee_usd=n*p*k.common.FEE))
                checks.append(dict(model=model, signal=day, nav=task.nav, names=len(raw),
                                   exits=len(outside), kit_sha256=sha(file),
                                   request_sha256=task.source["request_sha256"], plan_sha256=stage["argv"][-1],
                                   stage="OK", command="NOT_RUN", verify="STOP", reason="NO_EXECUTION"))
                for interp, current in k.common.MODES:
                    mat = task.matrices[interp]
                    R, c, e = k.scenarios.problem(task.ids, task.positions, task.nav, mat["rows"], current)
                    def share(sid):
                        n, p = raw[sid]
                        q = n*p/task.nav
                        return q if current == "exact" else Q(float(q))
                    check(c == [share(s) for s in task.ids] and e == sum((share(s) for s in outside), Q()),
                          (label, current))
                    systems.append(dict(signal=day, model=model, interp=interp, current=current, nav=task.nav,
                                        variables=2*len(c), log_terms=len(R), barrier_terms=4*len(c)+1,
                                        exits=len(outside), e=e, exit_fee_fraction=k.common.FEE*e,
                                        matrix_sha256=mat["sha256"],
                                        system_sha256=k.common.digest(k.common.encode([task.ids, R, c, e])),
                                        **interior(R, c, e, k.common),
                                        **{f"c_{i:02}": value for i, value in enumerate(c, 1)}))
                    if day == DATES[-1] and interp == "separate":
                        reserves.append(limits(task, current, e, c, m, k.common))
    table(out / "stages.csv", checks)
    table(out / "systems.csv", systems)
    table(out / "mandatory_exits.csv", exits)
    table(out / "turnover.csv", reserves)


def main(root, out):
    adapter = load_adapter()
    used = inputs(root, adapter)
    pins = calendar(root, adapter)
    out.mkdir(parents=True, exist_ok=False)
    manifest(root, used, out / "inputs.sha256")
    table(out / "coverage.csv", list(pins.values()))
    report(root, adapter, out, pins)
    save(out / "status.json", dict(assignment=REVISION, stage="OK", staged=6, systems=24, forecast_inputs=24,
         input_slots="NOT_GRANTED", all_slots=72, kelly_slots=48, searches=0, trades=0,
         command="NOT_RUN", command_validated="UNKNOWN", verify="STOP", reason="NO_EXECUTION",
         first_missing_evidence="H/2019-12-31/out", first_unprovided_account="H/2020-01-31",
         annual_targets="UNKNOWN", realized_execution="UNKNOWN", release_at_utc="UNKNOWN",
         strict="STOP", actual_cash="UNKNOWN", hq_review="PENDING"))
    manifest(out, [f.relative_to(out) for f in out.rglob("*") if f.is_file()], out / "sha256.txt")


if __name__ == "__main__":
    main(*(Path(x).resolve() for x in sys.argv[1:]))
