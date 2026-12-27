"""Воспроизведение R75 Astra в новом каталоге средствами CPython 3.13"""

import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import process
from analysis_m04 import GRIDS, K, check_r74, examples, grid, support_rows

MATERIALS = "26acda19b5b91e5b03b6f49048ed1f0bba9bc26d9f11c5780c1fea33e71c14ea"
BASE = "c775398b8cc80eb66cf5989ccf9cc7e0fdd14615"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reference(root):
    manifest = HERE / "inputs.sha256"
    if digest(manifest) != MATERIALS:
        raise ValueError("изменена опись входов")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        sha, name = line.split("  ", 1)
        if digest(root / name) != sha:
            raise ValueError(f"изменен вход {name}")
    path = root / "research/hq_reviews/r74/results/astra/adapter.py"
    spec = importlib.util.spec_from_file_location("astra_limit_r74", path)
    if not spec or not spec.loader:
        raise ImportError(path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.process


def write_json(path, obj):
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
    path.write_text(text+"\n", encoding="utf-8", newline="\n")


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def rejected():
    tests = {
        "common_error": dict(examples()["opposite"], valid_common=False),
        "no_observations": {"op": "annual_risk", "valid_common": True},
        "boolean": dict(examples()["upper"], valid_common=1),
        "negative": dict(examples()["upper"], terminal_micro=dict(H=[-1, K, K], B=[K]*3, M=[K]*3))
    }
    out = {}
    for case, req in tests.items():
        response = process(req)
        target = "UNKNOWN" if case == "no_observations" else "STOP"
        if response["status"] != target or not response["reason"] or "books" in response:
            raise AssertionError(response)
        out[case] = dict(request=req, response=response)
    return out


def evaluate(root, dest):
    previous = reference(root)
    cases, supports, grids, pairs = {}, [], [], []
    for case, req in examples().items():
        response = process(req)
        check_r74(previous, req, response)
        cases[case] = dict(request=req, response=response)
        supports.extend(support_rows(case, req))
    for name, values in GRIDS.items():
        counts, rows = grid(name, values, previous)
        grids.append(counts)
        pairs.extend(rows)
    summary = dict(source_commit=BASE, input_manifest_sha256=MATERIALS,
                   scope="SYNTHETIC_ONLY", experiment="US_2020_M04_JOINT_01",
                   admission="NOT_GRANTED", market_runs=0, decision_calls=0,
                   observed_annual_risk="UNKNOWN", invalid_common="STOP",
                   grid=grids, examples=len(cases), example_support_rows=len(supports),
                   r74_book_checks=sum(c["r74_checks"] for c in grids)+3*len(cases))
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest/"example.json", cases["opposite"])
    write_json(dest/"cases.json", cases)
    write_json(dest/"rejected.json", rejected())
    write_json(dest/"summary.json", summary)
    table(dest/"joint.csv", supports)
    table(dest/"grid.csv", grids)
    table(dest/"pairs.csv", pairs)
    return cases, summary


def main(root, dest):
    from report import figure, section

    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise FileExistsError("нужен новый либо пустой каталог")
    cases, summary = evaluate(root, dest)
    for name, text in [("section.md", section(cases, summary)), ("figure.svg", figure(cases))]:
        (dest/name).write_text(text.rstrip()+"\n", encoding="utf-8", newline="\n")
    lines = [f"{digest(path)}  {path.name}\n" for path in sorted(dest.iterdir())]
    (dest/"sha256.txt").write_text("".join(lines), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
