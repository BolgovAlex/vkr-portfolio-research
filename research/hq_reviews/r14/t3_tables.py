"""Cross-check T3 tables from its Git sources. No replay of private history."""
import json
from hashlib import sha256
from pathlib import Path
import sys

if not __debug__:
    raise RuntimeError("Run without -O")

here, sources = (Path(s).resolve() for s in sys.argv[1:])
pins = {
    "verify.py": "0ff10052d36c5d1c70c3fd97b14898b41314e20934446e648419c010a028f344",
    "build_reports.py": "f1c12f2ae1e794eae98d0ca28600ed10ba93cba024d2f736e1031e37140c3a38",
    "money.py": "b97518255ff6b769ede0a555b9995946a16f4019737090f2d8c77adb5cfc8ea1",
    "paired.py": "7661bb17ba9907b9cf60b0a15b6ceaa6530ee3e6b0da0b5949b86c0965292b64",
    "history.py": "bc431662f8f866ea795e2e1a641fc38474b99b62794abc253830e31ee59cc400",
    "sources.json": "51f041428225fe84d00f81e009dccd837a2e5f48897ca0b0d1925a445637b59e",
    "release_pins.json": "6bfb80224b8ffc30fa5cbb76e9eb5ca62c534e0f5ae6db25c12a2c5eb64e820c",
    "model.json": "a08959511e9779991a233bd81c139c62a8050e160828422d2358d47df07d1b0e",
    "review/review_t3.py": "599f4dd7e89458771190a345565f60ceb7b977af7d6a9228d91b8e7d4eb80914",
}
def check(where, hashes):
    for rel, expected in hashes.items():
        assert sha256((where / rel).read_bytes()).hexdigest() == expected, rel

check(here, pins)
sys.path.insert(0, str(here))
import build_reports as b
import verify as v

release = json.loads((here / "release_pins.json").read_bytes())
available = {a: h for a, h in release.items() if not a.startswith(("controls/", "history/"))}
check(here, available)
assert sources.name == "sources"
count = v.check_sources(sources.parent, (here / "sources.json").read_bytes())
assert count == 94
base, hq, sol, u4 = (sources / s for s in ("base", "hq13", "sol", "u4"))
state = {
    "model": b.load_json(here / "model.json"),
    "money": b.money.compute(base, hq, sol),
    "paired": b.paired.compute(base, hq, sol, u4),
}
published = b.load_json(here / "results.json")
assert state["model"] == b.MODEL
for k, value in state.items():
    assert json.loads(b.json_bytes(value)) == published[k], k
for name, data in b.reports(state).items():
    if name != "results.json":
        assert (here / name).read_bytes() == data, name
v.check_figure((here / "figure.svg").read_bytes(), b.figure_data(state))
print("T3 94 source files, 42 U4 pins. Model, money, paired, 4 tables, chapter, figure OK")
print("History, private ledgers and ZIP bytes are outside this Git check.")
