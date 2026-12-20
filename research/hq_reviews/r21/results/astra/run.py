"""R21 Kelly module. Exactly one book on one signal per invocation."""
import argparse
import csv
import json
import sys
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c
import scenarios
import proof


def compute(folder):
    key, balance = scenarios.binding(folder)
    try:
        c.require((folder/"witness.json").is_file(), key, "missing witness", "UNKNOWN")
        witness = c.read_json(folder/"witness.json")
        positions, nav = scenarios.state(folder, key, balance, witness)
        forecast = c.read_json(folder/"forecast.json")
        ids, outside = forecast["ids"], witness["state"]["outside"]
        modes = {}
        for case in witness["cases"]:
            variant = case["rounding"], case["current"]
            c.require(variant not in modes, key+variant, "duplicate representation")
            modes[variant] = case
        c.same_keys(key, modes, c.MODES, "representation", "UNKNOWN")
        matrices = scenarios.matrices(key, forecast, witness)
        cases, results = {}, []
        for method, obj in matrices.items():
            r = [[Q(value) for value in row] for row in obj["rows"]]
            obj["rank_pivots"] = proof.rank(r, key+(method,))
            for mode in (v for v in c.MODES if v[0] == method):
                result = proof.certify(key+mode, ids, outside, positions, nav, r, modes[mode])
                result["matrix_sha256"] = obj["sha256"]
                cases[mode] = result
        for sec, (held, price) in sorted(positions.items()):
            coordinate = {mode: obj["positions"][sec] for mode, obj in cases.items()}
            status, quantity = proof.cell(key+(sec,), held, price, nav, coordinate)
            results.append(dict(model=key[0], signal=key[1], security_id=sec,
                                rule_status=status, target_shares=quantity))
        report = dict(model=key[0], signal=key[1], nav_usd=nav, forecast=witness["state"]["forecast"],
                      ids=ids, outside=outside, weight="1/60", checks={"/".join(k): v for k, v in cases.items()})
        return {"targets.csv": c.table(c.TARGET, results), "matrices.json": c.encode(matrices),
                "proof.json": c.encode(report)}
    except (KeyError, TypeError, IndexError, AttributeError) as err:
        raise c.Reject(key, "missing or malformed evidence: "+str(err), "UNKNOWN") from err
    except c.Reject:
        raise
    except (ValueError, ArithmeticError, csv.Error, OSError) as err:
        raise c.Reject(key, str(err)) from err


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        c.require(not args.destination.exists(), ("destination",), "output must be new")
        files = compute(args.inputs)
        args.destination.mkdir()
        for name in ("matrices.json", "proof.json", "targets.csv"):
            dest = args.destination/name
            tmp = dest.with_suffix(".part")
            tmp.write_bytes(files[name])
            tmp.rename(dest)
        print(json.dumps(dict(status="PASS", targets_sha256=c.digest(files["targets.csv"]))))
        return 0
    except c.Reject as err:
        print(json.dumps(err.body), file=sys.stderr)
        return err.code
    except (ValueError, ArithmeticError, OSError, csv.Error) as err:
        print(json.dumps(dict(status="STOP", key=[getattr(err, "filename", None) or "state.csv"],
                              reason=str(err))), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
