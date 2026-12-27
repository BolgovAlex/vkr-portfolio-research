"""Два аналитических эталона и контроль stage. Штатная команда не вызывается"""
import csv
import hashlib
import importlib.util
import json
import sys
import tempfile
from copy import deepcopy
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import checks
import design

HQ = Path("research/hq_reviews")
SOURCE = HQ / "r59/results/astra"
REV = "420c1d52d0cd59f5416fecd43e2ba38f07df8ae9"
KIT = "5adf8404e565e898d5f4661719dd5a2906860c5203a051e88c5cd72f59f376bf"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, doc):
    path.write_text(json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)+"\n",
                    encoding="utf-8")


def table(path, data):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def manifest(root, paths, target):
    lines = [f"{digest((root / p).read_bytes())}  {p.as_posix()}\n" for p in sorted(paths, key=str)]
    target.write_text("".join(lines), encoding="utf-8")


def pins(root):
    def index(path, expected):
        blob = (root / path).read_bytes()
        checks.ensure(digest(blob) == expected, path)
        return {Path(p): h for h, p in (line.split("  ", 1) for line in blob.decode().splitlines())}

    kit, prior = HQ / "r60/kit.sha256", HQ / "r59/kit.sha256"
    files = index(kit, KIT)
    previous = index(prior, files[prior])
    used = {HQ / "r60" / name for name in ("HQ_REVIEW_R60.md", "CONTRACT.md", "sparse-replay.txt")}
    used.update([HQ / "r58/PROTOCOL.md", HQ / "r59/CONTRACT.md", SOURCE / "METHOD.md"])
    used.update(SOURCE / p for p in ("adapter.py", "solve.py", "kelly/__init__.py", "kelly/common.py",
                                    "kelly/proof.py", "kelly/scenarios.py", "kelly/search.py",
                                    "kelly/task.py", "kelly/verify.py"))
    for name in used:
        path = root / name
        checks.ensure(not path.is_symlink() and digest(path.read_bytes()) == files.get(name, previous.get(name)),
                      name)
    return used | {kit, prior}


def adapter(root):
    spec = importlib.util.spec_from_file_location("r60_astra_stage", root / SOURCE / "adapter.py")
    if spec is None or spec.loader is None:
        raise ImportError("R59 adapter")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inspect_tree(root, stage, req, work):
    hashes = {p.relative_to(work).as_posix(): digest(p.read_bytes()) for p in work.rglob("*") if p.is_file()}
    checks.ensure(hashes == stage["files"], "work inventory")
    checks.ensure(stage["argv"] == ["-I", "-B", "-S", "solve.py", hashes["plan.json"]]
                  and stage["cwd"] == ".", "command binding")
    plan = read(work / "plan.json")
    checks.ensure(plan["files"] == {p: d for p, d in hashes.items() if p != "plan.json"}, "plan pins")
    source = plan["source"]
    sources = {"state.csv": [req["state"]], "marks.csv": req["quotes"], "holdings.csv": req["holdings"]}
    for name, records in sources.items():
        with (work / "input" / name).open(encoding="utf-8", newline="") as stream:
            checks.ensure(list(csv.DictReader(stream)) == records, name)
    checks.ensure(read(work / "input/forecast.json") == req["forecast"], "forecast")
    checks.ensure(source["matrix_sha256"] == req["matrix_sha256"] and source["ids"] == req["forecast"]["ids"]
                  and source["key"] == [req["model"], req["date"]], "source")
    checks.ensure(source["inputs"] == {p: d for p, d in hashes.items() if p.startswith("input/")},
                  "input digests")
    for p in hashes.keys() - source["inputs"].keys() - {"plan.json"}:
        checks.ensure(hashes[p] == digest((root / SOURCE / p).read_bytes()), p)
    checks.ensure(not (work / "out").exists(), "unexpected solver output")


def packaging(root, api, req, work) -> dict:
    original = deepcopy(req)
    stage = api.process(req, work)
    checks.ensure(req == original, "input mutation")
    if stage["status"] == "OK":
        inspect_tree(root, stage, req, work)
        task = api.kernel.task.read_task(work, stage["files"]["plan.json"])
        checks.ensure(task.source["request_sha256"] == digest(api.kernel.common.encode(req)), "request hash")
        reason = "NO_EXECUTION"
    else:
        reason = "initial balance"
        checks.ensure((req["model"], req["date"]) == ("H", design.DAY)
                      and stage["status"] == "STOP" and stage["issues"][0]["reason"] == reason
                      and not work.exists(), stage)
    verify = api.process(dict(req, op="verify"), work)
    checks.ensure(verify["status"] == "STOP" and verify["issues"][0]["reason"] == reason
                  and "targets" not in verify and not (work / "out").exists(), verify)
    return dict(model=req["model"], date=req["date"], stage=stage, verify=verify,
                inventory="PASS" if stage["status"] == "OK" else "NOT_CREATED",
                request_sha256=digest(api.kernel.common.encode(req)))


def off_by_one(model, oracle):
    records = []
    for sid, target in oracle.items():
        for delta in (-1, 1):
            n = target["shares"] + delta
            if n < 0:
                continue
            changed = deepcopy(oracle)
            changed[sid]["shares"] = n
            try:
                checks.compare(changed, oracle)
            except ValueError as exc:
                checks.ensure(exc.args == (sid,), sid)
            else:
                raise ArithmeticError("undetected share error")
            records.append(dict(model=model, security_id=sid, rule=target["rule"],
                                expected=target["shares"], submitted=n, delta=delta, check="REJECTED"))
    return records


def main(root, out):
    inputs = pins(root)
    api = adapter(root)
    out.mkdir(parents=True, exist_ok=False)
    manifest(root, inputs, out / "inputs.sha256")
    metrics, lots, mutations, pack = [], [], [], {}
    with tempfile.TemporaryDirectory() as temp:
        for model in design.METHODS:
            file = out / (model + ".json")
            save(file, design.request(model))
            req = read(file)
            pack[model] = packaging(root, api, req, Path(temp) / model)
            targets, results, detail = checks.certify_case(req, api.kernel)
            expected = out / (model+"_expected.json")
            save(expected, dict(targets=targets))
            checks.compare(read(expected)["targets"], targets)
            metrics.extend(results)
            lots.extend(detail)
            mutations.extend(off_by_one(model, targets))
        control = design.date_control(read(out / "H.json"))
        pack["H_date_control"] = packaging(root, api, control, Path(temp) / "date_control")
        checks.ensure(pack["H"]["stage"]["status"] == "STOP" and
                      pack["B"]["stage"]["status"] == pack["H_date_control"]["stage"]["status"] == "OK",
                      "unexpected admission")
    checks.ensure(api.kernel.__name__+".search" not in sys.modules, "unexpected solver import")
    save(out / "packing.json", pack)
    table(out / "conditions.csv", metrics)
    table(out / "lots.csv", lots)
    table(out / "one_share.csv", mutations)
    save(out / "summary.json", dict(assignment=REV, scope="SYNTHETIC_ONLY", analytic="PASS",
         representations=len(metrics), target_checks=len(lots), one_share_errors_detected=len(mutations),
         H_stage="STOP", H_issue="H/2019-12-31: initial balance", B_stage="OK",
         H_date_control="OK", H_date_control_scope="PACKAGING_ONLY", without_response="STOP",
         annual_slots="NOT_GRANTED", searches=0, trades=0, solver_execution="UNKNOWN",
         strict="STOP", actual_execution="UNKNOWN", annual_result="UNKNOWN"))
    from section import render
    (out / "section.md").write_text(render(metrics, lots, len(mutations)), encoding="utf-8")
    manifest(out, [p.relative_to(out) for p in out.iterdir()], out / "sha256.txt")


if __name__ == "__main__":
    main(*(Path(x).resolve() for x in sys.argv[1:]))
