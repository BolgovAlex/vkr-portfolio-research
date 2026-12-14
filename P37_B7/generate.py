"""Produce a complete canonical journal using the fixed J2 synthetic code."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter
import numpy as np
from threadpoolctl import threadpool_limits

from pinned import load, MANIFEST, peak_bytes


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(obj):
    return sha256(encode(obj)).hexdigest()


def contract(api, buys, cash, covariance, models, packages, receipt):
    # Early returns have no "winners". Certify only the two complete
    # empty statuses and only if all decisions actually equal S.
    machine = None
    if receipt.get("complete") is True:
        won = receipt.get("winners")
        if (receipt.get("status") in ("empty_feasible_set", "zero_budget")
                and receipt["variance_eligible"] == 0
                and all(packages[k] == packages["S"] for k in models)):
            won = dict.fromkeys(models, False)
        if won is not None:
            machine = {k: [list(packages[k]), not won[k], receipt["positive_candidates"][k]]
                       for k in models}
    return {
        "inputs": MANIFEST, "threshold": api.base.MIN_GAIN.hex(),
        "names": [b.security_id for b in buys],
        "S": [b.reference_lots for b in buys],
        "orders": [[b.mark_cents, str(b.limit), b.group, b.cap] for b in buys],
        "cash": str(cash), "covariance": [[float(x).hex() for x in r] for r in covariance],
        "models": {k: [[float(v).hex() for v in column]
                       for column in (m.gross, m.net, m.refusal)] for k, m in models.items()},
        "source": {k: receipt.get(k) for k in (
            "canonical_version", "canonical_sha256", "canonical_bytes", "canonical_rows",
            "enumerated_vectors", "variance_eligible", "cash_rejected", "reference_unfunded",
            "matched_controls", "variance_rejected", "complete", "status")},
        "machine": machine,
    }


def run(directory):
    api = load()
    names, s, buys, models = api.large.fixture()
    cash = Decimal("12.123636")
    covariance = np.diag(s)
    root = Path(directory)
    root.mkdir(exist_ok=False)
    start = perf_counter()
    with (root/"rows.jsonl").open("xb") as file, threadpool_limits(limits=1):
        pk, rec = api.j2.evaluate(buys, cash, covariance, models["J"], models["F"],
                                  extra={"H": models["H"]}, journal=file)
    elapsed = perf_counter()-start
    api.large.check(names, s, models, pk, rec)
    spec = contract(api, buys, cash, covariance, models, pk, rec)
    (root/"contract.json").write_bytes(encode(spec))
    print("contract", digest(spec))
    print("canonical", rec["canonical_sha256"], rec["canonical_rows"], rec["canonical_bytes"])
    print("J2", rec["work"], "eligible", rec["variance_eligible"],
          "passed", sorted(rec["positive_candidates"].items()))
    print("resources", round(elapsed, 6), peak_bytes())


if __name__ == "__main__":
    run(sys.argv[1])
