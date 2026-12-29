"""R97. Один проход без доступа к контрольным результатам"""

import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]


def need(ok, *info):
    if not ok:
        raise ValueError(info)


ROOT = HQ.parents[1]
PINS = {
    ROOT / f: d
    for line in (HERE / "program.sha256").read_text().splitlines()
    for d, f in [line.split("  ", 1)]
}
for source, digest in PINS.items():
    need(sha256(source.read_bytes()).hexdigest() == digest, source)


def guard(event, args):
    if event == "import" and str(args[0]).split(".")[-1] in ("search", "solve"):
        raise RuntimeError(args[0])
    if event == "exec" and Path(args[0].co_filename).stem in ("search", "solve"):
        raise RuntimeError("Поиск закрыт")
    if event in ("subprocess.Popen", "os.system", "socket.connect"):
        raise RuntimeError(event)
    if event == "open" and isinstance(args[0], str):
        file = Path(args[0]).absolute()
        if file.is_relative_to(ROOT) and file not in PINS:
            if file.suffix == ".pyc":
                raise FileNotFoundError(file)
            if args[1] and "x" in args[1] and file.parent == DEST:
                return
            raise RuntimeError("Вне описи", file)


DEST = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
sys.addaudithook(guard)


def load(number, role, name):
    folder = HQ / f"r{number}/results" / role
    key = f"_joint_{number}_{role}_{name}"
    spec = spec_from_file_location(key, folder / f"{name}.py")
    module = module_from_spec(spec)
    sys.modules[key] = module
    sys.path.insert(0, str(folder))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(folder))
    return module


kelly = load(93, "astra", "decision")
markowitz = load(93, "sol_1", "decision")
driver = load(97, "sol_2", "driver")
steps = dict(
    packet=load(83, "sol_1", "adapter"),
    rights=load(83, "sol_3", "adapter"),
    close=load(97, "sol_4", "close"),
    day=load(97, "sol_2", "day"),
)
budget = Counter()


def dispatch(request):
    need(request["synthetic"] is True, "только учебный счет")
    op = request["op"]
    budget[op] += 1
    need(budget[op] <= (72 if op in ("decide", "packet") else 1512), op, "budget")
    if op != "decide":
        return steps[op].process(request)
    api = markowitz if request["model"] == "M" else kelly
    answer = api.process(request)
    if answer["status"] != "OK":
        return answer
    verified = api.verify(request, answer)
    if verified["status"] != "OK":
        return verified
    budget["proofs"] += len(answer["proof"])
    need(len(answer["proof"]) == 4 and budget["proofs"] <= 288, "proofs")
    return answer


def digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def freeze(name, value):
    with (DEST / name).open("x", encoding="utf-8") as file:
        json.dump(value, file, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        file.write("\n")


def run():
    DEST.mkdir()
    for year in ("2019", "2021"):
        case = json.loads((HQ / f"r93/shared/control_{year}.json").read_bytes())
        with (HQ / "r82/shared/calendar.csv").open(newline="") as src:
            grid = [r for r in csv.DictReader(src) if r["year"] == year]
        need(case["year"] == year and case["label"] == "SYNTHETIC", year)
        before = digest((case, grid))
        for model in "HBM":
            path = driver.drive(case, grid, model, dispatch)
            need(before == digest((case, grid)), year, model, "mutation")
            need(path["model"] == model and path["year"] == year, year, model)
            freeze(year + "_" + model + ".json", path)
            print(year, model, path["status"], len(path["days"]), path["issues"][:1], flush=True)
    freeze("counts.json", dict(budget))
    print(dict(budget))


if __name__ == "__main__":
    run()
