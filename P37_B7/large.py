"""Replay the three decisions on the sealed synthetic J2 journal."""
from pathlib import Path
import json
import sys
from time import perf_counter
from audit import audit
from pinned import load, peak_bytes

EXPECTED = "55e6d3ac85c82267eae0c04d5a7e7447930e86ddbf9eebccf5ff32d7788a439c"


def run(root):
    api = load()
    spec = json.loads((root / "contract.json").read_bytes())
    start = perf_counter()
    with (root / "rows.jsonl").open("rb") as f:
        result = audit(spec, f, EXPECTED, api.base.worst_mask)
    elapsed = perf_counter()-start
    if result["status"] != "VERIFIED":
        raise ValueError(result)
    print(json.dumps(result, sort_keys=True))
    print("resources", round(elapsed, 6), peak_bytes())


if __name__ == "__main__":
    run(Path(sys.argv[1]))
