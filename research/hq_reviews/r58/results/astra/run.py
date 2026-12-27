"""Статическая сборка R58 Astra из корня закрепленной рабочей копии"""
import csv
import hashlib
import importlib.util
import json
import sys
from fractions import Fraction as Q
from pathlib import Path


HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
R58 = HQ / "r58"
R25 = HQ / "r25"
SOURCE = R25 / "results/astra"
REV = "a244ab27e77a31bbaf8646dca5916e8eb1e9ed59"
HANDOFF = "8b7db1fe8b33b1a4351e5ee70daf10dd315189bd78703338ccb98dc2c10e3834"
CONTROL = "2020-03-31"


def load(path):
    spec = importlib.util.spec_from_file_location("r58_astra_" + path.stem, path)
    if spec is None or spec.loader is None:
        raise ImportError(path.name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(condition, key):
    if not condition:
        raise ValueError(key)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def hashes(root, paths, target):
    lines = [f"{sha(root / p)}  {p.as_posix()}\n" for p in sorted(paths, key=str)]
    target.write_text("".join(lines), encoding="utf-8")


def checksums(path):
    return {Path(name): digest for digest, name in
            (line.split("  ", 1) for line in path.read_text(encoding="utf-8").splitlines())}


def inputs(root):
    handoff = R58 / "inputs/handoff.sha256"
    require(sha(root / handoff) == HANDOFF, handoff)
    used = {handoff, R58 / "HQ_REVIEW_R58.md", R58 / "sparse.txt", R58 / "ADMISSION.md"}
    for path, digest in checksums(root / handoff).items():
        if "record" in path.parts or path.name in ("START.json", "RELEASE.json"):
            continue
        require(sha(root / path) == digest, path)
        used.add(path)
    c = load(root / R58 / "common.py")
    c.pins("calendar", "scenarios")
    grid = c.calendar()
    windows = c.read(root / R58 / "inputs/annual/windows.csv")
    require(list(grid) == [r["signal"] for r in windows], "annual/signals")
    for row in windows:
        days, ids = grid[row["signal"]]
        require((days[0], days[-1], len(days), len(ids), 16) ==
                (row["execution"], row["end"], int(row["sessions"]), int(row["known"]), int(row["active"])),
                row["signal"])
    readers = {HQ / "r22/results/astra" / name for name in ("common.py", "scenarios.py", "PROTOCOL.md")}
    readers.update([R25 / "PLAN.md", HQ / "r22/results/sol_1/PROTOCOL.md"])
    for row in c.read(root / R58 / "inputs/manifest.csv"):
        path = Path(row["path"])
        if row["group"] in ("calendar", "scenarios"):
            used.add(path)
        if path in readers:
            require(sha(root / path) == row["sha256"], path)
            used.add(path)
    require(readers <= used, "reader pins")
    lib = HQ / "r21/results/sol_1/scenarios.py"
    require(sha(root / lib) == checksums(root / R58 / "inputs/libraries.sha256")[lib], lib)
    used.add(lib)
    data = {field: c.read(root / path) for field, path in (
        ("universe", R25 / "inputs/universe.csv"),
        ("forecasts", SOURCE / "forecasts.csv"), ("intervals", SOURCE / "intervals.csv"))}
    require([len(x) for x in data.values()] == [490, 384, 720], "input counts")
    return c, used, grid, data


def request(data, model, method, signal) -> dict:
    return dict(op="forecast", model=model, date=signal,
                **{name: [r for r in rows if r["signal"] == signal and r.get("method", method) == method]
                   for name, rows in data.items()})


def forecasts(out, grid, data, adapter):
    docs = {}
    for signal, (_, ids) in grid.items():
        for model in ("H", "M", "B"):
            method = adapter.METHOD[model]
            req = request(data, model, method, signal)
            require(sorted(r["security_id"] for r in req["universe"]) == ids, (signal, "universe"))
            response = adapter.process(req)
            if response["status"] != "OK":
                raise ValueError((signal, model, response))
            if model == "M":
                require(response == docs[signal, method], (signal, "H/M"))
                continue
            docs[signal, method] = response
            if (signal, model) == (CONTROL, "H"):
                write_json(out / "example.json", dict(request=req, response=response))
            path = out / "forecasts" / f"{signal}_{method}" / "forecast.json"
            write_json(path, response["forecast"])
    return docs


def analyze(out, docs, adapter, bounds):
    summary, certificates, comparisons = [], [], []
    (out / "matrices").mkdir()
    for (signal, method), response in docs.items():
        folder = f"{signal}_{method}"
        file = Path("forecasts") / folder / "forecast.json"
        doc = json.loads((out / file).read_bytes())
        matrices, certs = {}, {}
        for mode in adapter.MODES:
            rows = adapter.matrix(doc, mode)
            digest = adapter.digest(rows)
            key = dict(signal=signal, method=method, books=adapter.BOOKS[method], interp=mode)
            require(digest == response["matrix_sha256"][mode], key)
            dest = Path("matrices") / f"{folder}_{mode}.csv"
            with (out / dest).open("w", encoding="utf-8", newline="") as stream:
                csv.writer(stream, lineterminator="\n").writerows([doc["ids"], *rows])
            cert = bounds.certificate(rows, doc["ids"])
            rank = cert["minor"]["rank"]
            origin, entry, end = doc["intervals"][cert["scenario"] - 1]
            matrices[mode], certs[mode] = rows, cert
            certificates.append({**key, **cert})
            summary.append(dict(**key, rows=60, columns=16, weight=doc["weight"],
                                training_start=doc["training_dates"][0], training_end=doc["training_dates"][1],
                                last_train_exit=doc["last_train_exit"], release_at_utc="UNKNOWN",
                                forecast=str(file), forecast_sha256=sha(out / file),
                                file=str(dest), file_sha256=sha(out / dest), matrix_sha256=digest,
                                affine_rank=rank, sufficient="YES" if rank == 16 else "INCONCLUSIVE",
                                scenario=cert["scenario"], origin=origin, entry=entry, exit=end,
                                gross_no_fee=bounds.floor18(Q(cert["gross_no_fee"])),
                                lower_exact_current=bounds.floor18(Q(cert["lower_exact_current"])),
                                lower_binary64_current=bounds.floor18(Q(cert["lower_binary64_current"]))))
        comparisons.append(dict(signal=signal, method=method, **bounds.sensitivity(matrices, certs)))
    return summary, certificates, comparisons


def external_check(root, c, summary):
    reference = c.index(c.read(root / SOURCE / "matrices.csv"), "signal", "method", "interp")
    require(len(reference) == len(summary) == 48, "matrix count")
    for row in summary:
        key = row["signal"], row["method"], row["interp"]
        ref = reference[key]
        require(ref["status"] == "PASS" and all(str(row[k]) == v for k, v in ref.items() if k != "status"), key)
        row["r25_control"] = "PASS"


def controls(root, docs, certificates, adapter, bounds):
    """Только статическая оценка старой доли, не вход прогноза"""
    for model in "HBM":
        account = json.loads((root / R58 / f"inputs/annual/{model}.json").read_bytes())
        require((account["date"], account["model"]) == (CONTROL, model), "control key")
        method = adapter.METHOD[model]
        active = docs[CONTROL, method]["forecast"]["ids"]
        fractions = {sid: Q(n * account["marks_cents"][sid] * 10000, account["nav_micro"])
                     for sid, n in account["stock"].items()}
        current = sum(fractions.values(), Q())
        rounded = sum((Q(float(q)) for q in fractions.values()), Q())
        require(0 <= current <= 1 and rounded <= bounds.ROUNDED, "control exposure")
        exits = sum((v for sid, v in fractions.items() if sid not in active), Q())
        for cert in certificates:
            if (cert["signal"], cert["method"]) == (CONTROL, method):
                m = Q(cert["gross_no_fee"])
                yield dict(signal=CONTROL, model=model, method=method, interp=cert["interp"],
                           current_exact=str(current), current_binary64=str(rounded), exits_exact=str(exits),
                           lower_exact=str(bounds.lower(m, current)), lower_binary64=str(bounds.lower(m, rounded)),
                           lower_both_floor=bounds.floor18(bounds.lower(m, max(current, rounded))))


def result(certificates, comparisons, grid, docs):
    signal, method = next(iter(docs))
    first = docs[signal, method]["diagnostics"][0]["key"]
    weakest = min(certificates, key=lambda x: Q(x["gross_no_fee"]))
    max_change = max(abs(Q(r["delta_no_fee"])) for r in comparisons)
    return dict(revision=REV, scope="US_STATIC_FORECAST_R58.1", status="OK",
                signals=len(grid), calendar_transitions=sum(len(x[0]) for x in grid.values()),
                forecasts=len(comparisons), matrices=len(certificates), r25_control="PASS",
                full_affine_rank=sum(c["minor"]["rank"] == 16 for c in certificates),
                least_bound={k: v for k, v in weakest.items() if k != "minor"},
                cells_changed=sum(r["cells_changed"] for r in comparisons),
                minima_changed=sum(Q(r["delta_no_fee"]) != 0 for r in comparisons),
                max_abs_delta_no_fee=str(max_change), fee="3/10000",
                inputs_ready="H/B/M forecast", example="INTERFACE_ONLY",
                release_at_utc="UNKNOWN", first_unknown=f"{signal}/{method}/{first}",
                strict="STOP", strict_key="2020-03-02/FE", actual_cash="UNKNOWN",
                annual_slots="NOT_GRANTED", annual_calls=0, trades=0, annual_return="UNKNOWN")


def main(root, out):
    c, paths, grid, data = inputs(root)
    adapter, bounds = load(HERE / "adapter.py"), load(HERE / "bounds.py")
    out.mkdir(parents=True, exist_ok=False)
    hashes(root, paths, out / "inputs.sha256")
    docs = forecasts(out, grid, data, adapter)
    summary, certs, comparisons = analyze(out, docs, adapter, bounds)
    external_check(root, c, summary)
    table(out / "summary.csv", summary)
    table(out / "interpolation.csv", comparisons)
    table(out / "control_0331.csv", list(controls(root, docs, certs, adapter, bounds)))
    write_json(out / "certificates.json", certs)
    write_json(out / "status.json", result(certs, comparisons, grid, docs))
    hashes(out, [f.relative_to(out) for f in out.rglob("*") if f.is_file()], out / "sha256.txt")


if __name__ == "__main__":
    main(*(Path(x).resolve() for x in sys.argv[1:]))
