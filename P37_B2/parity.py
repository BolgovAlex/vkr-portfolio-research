"""Optional integration check. Read two pinned sources, no market files or experiments."""
import ast
import json
import subprocess
import sys
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import ModuleType

import numpy as np
from check import HERE, IDS, PACKS, atom, synthetic

INPUTS = json.loads((HERE / "inputs.json").read_bytes())["inputs"]


def source(name):
    item, = (r for r in INPUTS if r["path"].endswith("/"+name))
    rev, path = item["revision"], item["path"]
    if len(sys.argv) == 1:
        data = subprocess.check_output(["git", "show", rev+":"+path], cwd=HERE.parent)
    else:
        data = (Path(sys.argv[1]) / rev / path).read_bytes()
    if sha256(data).hexdigest() != item["sha256"]:
        raise ValueError("Wrong pinned source: " + name)
    return data


def load_selector():
    # Keep only P27 definitions actually used by selection.py, excluding unrelated imports.
    p27 = ast.parse(source("search.py"))
    p27.body = [node for node in p27.body if
                (isinstance(node, ast.Assign) and node.targets[0].id.isupper()) or
                (isinstance(node, (ast.ClassDef, ast.FunctionDef)) and node.name in ("SearchLimit", "supports"))]
    for name in ("b2", "b2.marked_budget_frontier", "b2.joint_lot_execution"):
        sys.modules[name] = ModuleType(name)
        sys.modules[name].__path__ = []
    package = sys.modules["b2.marked_budget_frontier"]
    package.search = ModuleType("b2.marked_budget_frontier.search")
    exec(compile(p27, "search.py", "exec"), vars(package.search))
    mod = ModuleType("b2.joint_lot_execution.selection")
    sys.modules[mod.__name__] = mod
    mod.__package__ = "b2.joint_lot_execution"
    exec(compile(source("selection.py"), "selection.py", "exec"), vars(mod))
    return mod


def run():
    sel = load_selector()
    names = tuple(f"{k:02d}{i}" for k, i in enumerate(IDS))
    buys = tuple(sel.Buy(name, 10000, Decimal(105), int(k >= 2), 1, int(k < 3))
                 for k, name in enumerate(names))
    def vector(q):
        return tuple(int(i in q) for i in IDS)
    for world, variant, expected in (("+","base","BBA"), ("-","base","BBB"),
                                      ("+","wide","BBZ"), ("-","wide","BBB"), ("+","size","ABB")):
        paths, returns = synthetic(world, variant)
        atoms = [atom(paths[i]) for i in IDS]
        def forecast(rule):
            return sel.Forecast(tuple(float(v["a" if rule == "F" else "b"]) for v in atoms),
                                tuple(float(v[rule]) for v in atoms),
                                tuple(0.0 if rule == "F" else float(1-v["p"]) for v in atoms))
        cov = np.cov(np.asarray(returns, dtype=float), rowvar=False, ddof=1)
        # Second, synthetic-only call supplies H via gated; original ROLES never change.
        for rule in ("J", "H"):
            packs, receipt = sel.select(buys, Decimal(100000), cov, forecast(rule), forecast("F"))
            assert receipt["complete"] and receipt["enumerated_vectors"] == 3
            assert receipt["variance_eligible"] == (1 if variant == "wide" else 2)
            assert receipt["paired_buckets"] == 1
            assert packs["M"] == packs["S"] == vector("CDZ")
            assert packs["F"] == vector("CD"+expected[0])
            assert packs["J"] == vector("CD"+expected["FHJ".index(rule)])
            for row in receipt["packages"].values():
                assert row["total_cents"] == 30000 and Decimal(row["reserve_usd"]) == Decimal("315.0945")
            if world == "-" and variant == "base":
                row = receipt["packages"]["J"]["limit_conditioned"]
                assert row["worst_cancelled_id"] == ("04B" if rule == "J" else "02Z")
                assert row["expected_buys_after_worst_mask_usd"] == (200 if rule == "J" else 252)
            for q in PACKS:
                for v in (rule, "F"):
                    measured = sel.measure(vector(q), vector("CDZ"), forecast(v), names)
                    d = [(int(i in q)-int(i in "CDZ"))*u[v] for i,u in zip(IDS,atoms)]
                    target = min([sum(d)] + [sum(d)-s for s in d])
                    assert abs(measured["worst_gap_usd"]-float(target)) <= 1e-12
        print(variant+world, "F H J", *("CD"+i for i in expected), "variance eligible", receipt["variance_eligible"])
    print("selection.py parity OK, numpy", np.__version__)


if __name__ == "__main__":
    run()
