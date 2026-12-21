"""R25 США, подготовка матриц из двух зафиксированных лент"""
import csv
from datetime import date
import hashlib
import io
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
R21, R22, R25 = (HQ/name for name in ("r21", "r22", "r25"))
GRID = R25/"inputs"
PILOT = R25/"pilot/nominal"
CODE = R22/"results/astra"
FCAST, RANK = (Path("research/mop_dynamic_policy")/name/"result.json"
               for name in ("nominal_forecast_tape", "monthly_rank_tape"))
FIRST, JAN, LAST = "2019-12-31", "2020-01-31", "2020-12-30"
METHODS = {"history": "HM", "boosted_market": "B"}
MODES = ("separate", "once")
INDEX = {(i+.5)/60: i+1 for i in range(60)}
ERRORS = (ValueError, KeyError, TypeError, IndexError, OSError, ArithmeticError, csv.Error)
HEADERS = {
    "forecasts": "signal method books ordinal security_id q05 q50 q95 training_rows training_start training_end last_train_exit cutoff_days order_ok rank_grid_ok quantiles_ok release_at_utc status",
    "intervals": "signal scenario origin entry exit weight days_before_signal ordered complete status " +
                 " ".join(f"rank_{i:02}" for i in range(1, 17)),
    "matrices": "signal method books interp rows columns weight file matrix_sha256 file_sha256 status",
    "balances": "signal model method forecast_sha256 ranks_sha256 archive_state_sha256 own_state_sha256 archive_holdings_sha256 own_holdings_sha256 state_changed holdings_changed forecast_same status",
    "checks": "signal model method interp matrix_sha256 r22_exact r22_binary64 nominal_exact nominal_binary64 status",
    "issues": "signal key source status reason",
}


def check(test, reason):
    if not test:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True,
                       allow_nan=False, separators=(",", ":"))+"\n").encode()


def table(rows, fields):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def load(path):
    return json.loads(path.read_bytes())


def month(s):
    d = date.fromisoformat(s)
    check(d.isoformat() == s, "ISO date")
    return 12*d.year+d.month


def gaps(start, end):
    return (date.fromisoformat(end)-date.fromisoformat(start)).days


def valid(x):
    return type(x) in (float, int) and math.isfinite(x)


def validate_grid(windows, sessions, universe):
    dates = [r["signal"] for r in windows]
    check(len(dates) == 12 and dates[:2] == [FIRST, JAN] and dates[-1] == "2020-11-30"
          and [month(t)-month(FIRST) for t in dates] == list(range(12)), "signal grid")
    check(len(sessions) == 252 and len({r["date"] for r in sessions}) == 252
          and len(universe) == len({(r["signal"], r["security_id"]) for r in universe}) == 490,
          "grid keys")
    active = {}
    for w, end in zip(windows, dates[1:]+[LAST], strict=True):
        t = w["signal"]
        days = [r["date"] for r in sessions if r["signal"] == t]
        members = [r for r in universe if r["signal"] == t]
        check(len(days) == int(w["sessions"]) and t < days[0] == w["execution"]
              and days == sorted(days) and days[-1] == end == w["end"], t+" sessions")
        columns = sorted((int(r["ordinal"]), r["security_id"]) for r in members if r["active"] == "1")
        check(len(members) == int(w["known"]) and int(w["active"]) == 16
              and [i for i, _ in columns] == list(range(1, 17)), t+" active order")
        active[t] = [sid for _, sid in columns]
    return active


def timeline(t, f, r, ids):
    check(f["ids"] == r["ids"] == ids and len(set(ids)) == len(ids) == 16, "ID order")
    check(type(f["training_rows"]) is int and f["training_rows"] > 0, "training rows")
    first, last = f["training_dates"]
    end = f["last_train_exit"]
    check(first < last < end < t and month(t)-month(last) == 2, "training cutoff")
    spans, ranks = r["complete_intervals"], r["ranks"]
    check(len(spans) == r["matched"] == len(ranks) == 60 and r["incomplete_intervals"] == [],
          "incomplete rank history")
    check(r["probability_per_row"] == 1/60, "row mass")
    check((spans[0][0], spans[-1][0], spans[-1][2]) == (first, last, end), "training endpoints")
    rows = []
    for i, ((origin, entry, exit_day), values) in enumerate(zip(spans, ranks, strict=True)):
        check(origin < entry < exit_day < t and month(origin) == month(first)+i
              and month(entry) == month(origin)+1 and month(exit_day) == month(entry)+1
              and (i == 0 or spans[i-1][2] == entry), f"interval {i+1}")
        check(len(values) == 16 and all(valid(u) and u in INDEX for u in values), f"ranks {i+1}")
        rows.append([t, i+1, origin, entry, exit_day, "1/60", gaps(exit_day, t), 1, 1, "PASS",
                     *(INDEX[u] for u in values)])
    for sid, column in zip(ids, zip(*ranks), strict=True):
        check(set(column) == INDEX.keys(), sid+" rank permutation")
    return rows


def triples(day, method, f):
    params = f["forecasts"][method]
    check(len(params) == 16, method+" dimension")
    for sid, q in zip(f["ids"], params, strict=True):
        check(len(q) == 3 and all(valid(x) for x in q) and -1 <= q[0] <= q[1] <= q[2],
              sid+" quantiles")
    return [[day, method, METHODS[method], j, sid, *q, f["training_rows"], *f["training_dates"],
             f["last_train_exit"], gaps(f["last_train_exit"], day), 1, 1, 1, "UNKNOWN", "PASS"]
            for j, (sid, q) in enumerate(zip(f["ids"], params, strict=True), 1)]


def document(day, f, r):
    # Ровно поля среза R21. Счет и позиции здесь недоступны
    return dict(signal=day, ids=f["ids"], forecasts=f["forecasts"], training_dates=f["training_dates"],
                last_train_exit=f["last_train_exit"], ranks=r["ranks"],
                intervals=r["complete_intervals"], weight="1/60")


def export(out, day, method, mode, ids, matrix):
    values = matrix["rows"]
    check(len(values) == 60 and all(len(row) == len(ids) == 16 for row in values), "shape")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(ids)
    writer.writerows(values)
    raw = buf.getvalue().encode()
    file = f"matrices/{day}_{method}_{mode}.csv"
    (out/file).write_bytes(raw)
    return [day, method, METHODS[method], mode, 60, 16, "1/60", file, matrix["sha256"], digest(raw), "PASS"]


def proof_hashes(data, day, model, mode):
    if model == "M":
        check((data["signal"], data["model"], data["status"], data["issues"]) ==
              (day, model, "PASS", []), "M proof")
        cases = data["cases"]
    else:
        cases = {r["interp"]+"/"+r["current"]: r for r in data}
        check(len(cases) == len(data), "duplicate proof")
    check(set(cases) == {m+"/"+v for m in MODES for v in ("exact", "binary64")}, "proof coverage")
    return [cases[mode+"/"+v]["matrix_sha256"] for v in ("exact", "binary64")]


def compare_proofs(day, model, method, mode, sha, archive, nominal):
    proofs = [*proof_hashes(archive, day, model, mode), *proof_hashes(nominal, day, model, mode)]
    check(proofs == [sha]*4, "matrix SHA-256 differs from R22 or nominal")
    return [day, model, method, mode, sha, *proofs, "PASS"]


def balance(day, model, method, one, kit, journal, prefix):
    label = model+"_"+day
    role = "sol_1" if model == "M" else "astra"
    archived = {r["file"]: r["sha256"] for r in kit if r["role"] == role}
    runs = [r for r in journal if r["label"] == label]
    check([r["event"] for r in runs] == ["begin", "verified"] and runs[0]["inputs"] == runs[1]["inputs"],
          "nominal journal")
    own = runs[1]["inputs"]
    forecast = digest(encode(one))
    name = label+"/forecast.json"
    check(archived[name] == own[name] == forecast, "forecast with ranks changed")
    hashes, changed = [], []
    for filename in ("state.csv", "holdings.csv"):
        key = label+"/"+filename
        items = [r for r in prefix[filename] if (r["signal"], r["model"]) == (day, model)]
        check(len(items) == 1 if filename == "state.csv" else len(items) >= 16, filename+" coverage")
        current = digest(table(items, list(items[0])))
        check(current == own[key], filename+" differs from nominal input")
        hashes.extend([archived[key], current])
        changed.append(int(archived[key] != current))
    check(day != FIRST or not any(changed), "initial book differs")
    return [day, model, method, forecast, digest(encode(one["ranks"])), *hashes, *changed, 1, "PASS"]


def verify_inputs(root, pins, issues):
    bad = set()
    for name, expected in pins.items():
        path = root/name
        if not path.is_file() or digest(path.read_bytes()) != expected:
            bad.add(Path(name))
            issues.append(["", name, "inputs.json", "STOP" if path.is_file() else "UNKNOWN",
                           "SHA-256 mismatch" if path.is_file() else "missing input"])
    return bad


def sources(root, pins):
    def manifest(path, key):
        return {r[key]: r["sha256"] for r in read_csv(root/path)}

    kit = manifest(GRID/"kit.csv", "file")
    for name in ("sources.csv", "windows.csv", "sessions.csv", "universe.csv"):
        check(kit[name] == pins[str(GRID/name)], name+" kit")
    listed = manifest(GRID/"sources.csv", "file")
    original = load(root/R21/"market_inputs.json")["sha256"]
    for path in (FCAST, RANK, R21/"market_inputs.json"):
        check(listed[str(path)] == pins[str(path)], str(path)+" sources")
    for path in (FCAST, RANK):
        check(original[str(path)] == listed[str(path)], str(path)+" R21")
    frozen = manifest(R25/"source_lock.csv", "path")
    for name in (CODE/"common.py", CODE/"scenarios.py", R22/"kit.csv",
                 *(R21/"market"/d/"forecast.json" for d in (FIRST, JAN))):
        check(frozen[str(name)] == pins[str(name)], str(name)+" source lock")
    forecast = load(root/FCAST)
    check(forecast["input_sha256"]["result.json"] == pins[str(RANK)], "rank tape lineage")
    return forecast["signals"], load(root/RANK)["signals"]


def compare_short(root, day, one, method, matrices, bad, data):
    def permitted(path):
        if path in bad:
            raise KeyError(str(path)+" unavailable")
        return root/path

    for model in METHODS[method]:
        label = f"{model}_{day}"
        try:
            kit = read_csv(permitted(R22/"kit.csv"))
            journal = [json.loads(row) for row in permitted(PILOT/"journal.jsonl").read_bytes().splitlines()]
            prefix = {n: read_csv(permitted(PILOT/"prefix"/n)) for n in ("state.csv", "holdings.csv")}
            data["balances"].append(balance(day, model, method, one, kit, journal, prefix))
        except ERRORS as err:
            data["issues"].append([day, model, "nominal inputs", "UNKNOWN" if isinstance(err, KeyError) else "STOP", str(err)])
        role, proof = (("sol_1/output", "certificates.json") if model == "M" else ("astra/first", "proof.json"))
        try:
            archive = load(permitted(R22/"results"/role/label/proof))
            nominal = load(permitted(PILOT/"decisions"/label/proof))
        except ERRORS as err:
            data["issues"].append([day, model, proof, "UNKNOWN" if isinstance(err, KeyError) else "STOP", str(err)])
            continue
        for mode in MODES:
            try:
                data["checks"].append(compare_proofs(day, model, method, mode, matrices[mode]["sha256"],
                                                     archive, nominal))
            except ERRORS as err:
                data["issues"].append([day, model+"/"+mode, proof, "UNKNOWN" if isinstance(err, KeyError) else "STOP", str(err)])


def build(root, out, data):
    issues = data["issues"]
    pins = load(HERE/"inputs.json")["sha256"]
    bad = verify_inputs(root, pins, issues)
    if any(p.parent == GRID or p in (FCAST, RANK, R21/"market_inputs.json", R25/"source_lock.csv",
                                     CODE/"common.py", CODE/"scenarios.py") for p in bad):
        return
    forecasts, ranks = sources(root, pins)
    active = validate_grid(*(read_csv(root/GRID/name) for name in ("windows.csv", "sessions.csv", "universe.csv")))
    # Импорт только после проверки двух модулей R22, без поиска и без чтения счета
    sys.path.insert(0, str(root/CODE))
    from scenarios import matrices
    for name, tape in (("forecasts", forecasts), ("ranks", ranks)):
        for t in sorted(k for k in tape if FIRST <= k <= LAST and k not in active):
            issues.append([t, "signal", name, "STOP", "unexpected signal in window"])
    previous = None
    for day, ids in active.items():
        try:
            f, r = forecasts[day], ranks[day]
            intervals = timeline(day, f, r, ids)
            spans = r["complete_intervals"]
            check(previous is None or previous[1:] == spans[:-1], "prior 59 intervals")
            previous = spans
            data["intervals"].extend(intervals)
        except ERRORS as err:
            previous = None
            issues.append([day, "timeline", "tapes", "UNKNOWN" if isinstance(err, KeyError) else "STOP", str(err)])
            continue
        doc = document(day, f, r)
        if day in (FIRST, JAN):
            cut = R21/"market"/day/"forecast.json"
            if cut not in bad and encode(load(root/cut)) != encode(doc):
                issues.append([day, "forecast", str(cut), "STOP", "R21 cut differs"])
        for method, models in METHODS.items():
            try:
                diagnostic = triples(day, method, f)
                one = dict(doc, forecasts={method: f["forecasts"][method]})
                # Одна история для H и M, отдельная лента бустинга для B
                result = matrices((models[0], day), one)
                data["forecasts"].extend(diagnostic)
                for mode in MODES:
                    data["matrices"].append(export(out, day, method, mode, ids, result[mode]))
                if day in (FIRST, JAN):
                    compare_short(root, day, one, method, result, bad, data)
            except ERRORS as err:
                issues.append([day, method, "forecast or matrix", "UNKNOWN" if isinstance(err, KeyError) else "STOP", str(err)])
    if not issues:
        for name, n in (("forecasts",384), ("intervals",720), ("matrices",48), ("checks",12), ("balances",6)):
            check(len(data[name]) == n, name+" coverage")


def run(root, out):
    out.mkdir()
    (out/"matrices").mkdir()
    data = {k: [] for k in HEADERS}
    try:
        build(root, out, data)
    except ERRORS as err:
        data["issues"].append(["", "inputs", "package", "UNKNOWN" if isinstance(err, KeyError) else "STOP", str(err)])
    for name, rows in data.items():
        fields = HEADERS[name].split()
        content = [dict(zip(fields, r, strict=True)) for r in rows]
        (out/(name+".csv")).write_bytes(table(content, fields))
    status = "STOP" if any(r[3] == "STOP" for r in data["issues"]) else "UNKNOWN" if data["issues"] else "PASS"
    info = dict(status=status, base=load(HERE/"inputs.json")["base"],
                rows={k: len(v) for k,v in data.items()},
                sha256={p.name:digest(p.read_bytes()) for p in sorted(out.glob("*.csv"))})
    (out/"result.json").write_text(json.dumps(info, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(status, info["rows"])
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[status]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
