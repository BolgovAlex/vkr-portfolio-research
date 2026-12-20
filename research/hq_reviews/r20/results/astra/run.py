"""R20 Astra. Produce a complete target file or reject the batch before publication."""
import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kelly
import markowitz
from rules import (DATES, HEADER, OUTPUT, SCHEMAS, Rejected, choice, document,
                   need, same_keys, state_rows, table)


def targets(directory):
    data = {stem: table(directory, stem) for stem in SCHEMAS}
    certs = document(directory, "m_certificates.json")
    same_keys(("M",), certs, DATES, "M evidence")
    rows = []
    histories = {}
    for key, nav, cash, positions in state_rows(data):
        model, day = key
        try:
            if model == "M":
                proof = markowitz.verify(key, nav, cash, positions, certs[day],
                                         data["markowitz_evidence"], histories[day])
            else:
                doc = document(directory, f"{model}_{day}.json")
                proof, ids, matrices = kelly.verify(key, nav, cash, positions, doc,
                                                    data["kelly_evidence"])
                if model == "H":
                    histories[day] = ids, matrices, positions
            for k in sorted(positions):
                row = key+(k,)
                n, price = positions[k]
                status, target, info = choice(row, n, price, nav, proof[k])
                if model != "M":
                    kelly.check_projection(row, data["kelly_evidence"], info)
                rows.append(row+(status, target))
        except (KeyError, IndexError, TypeError, AttributeError) as err:
            raise Rejected(key, "missing or malformed certificate field: "+str(err), "UNKNOWN") from err
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        need(not args.output.exists(), (str(args.output),), "output must be new")
        rows = targets(args.inputs)
        args.output.mkdir()
        staging = args.output/(OUTPUT+".part")
        with staging.open("x", encoding="utf-8", newline="") as stream:
            out = csv.writer(stream, lineterminator="\n")
            out.writerow(HEADER)
            out.writerows(rows)
        staging.rename(args.output/OUTPUT)
    except Rejected as err:
        print(json.dumps(err.detail, ensure_ascii=True), file=sys.stderr)
        return 3 if err.detail["status"] == "UNKNOWN" else 2
    except (OSError, ValueError, TypeError, ArithmeticError, AttributeError, csv.Error, KeyError) as err:
        print(json.dumps(dict(status="STOP", key=[getattr(err, "filename", None) or "input"],
                              reason=str(err))), file=sys.stderr)
        return 2
    print(json.dumps(dict(status="PASS", rows=len(rows), HOLD=sum(r[3] == "HOLD" for r in rows),
                          CELL=sum(r[3] == "CELL" for r in rows))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
