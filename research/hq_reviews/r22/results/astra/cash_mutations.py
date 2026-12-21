"""Подмены только копий выходов Astra R22, входы неизменны"""

import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def main(source, first):
    exe = Path(__file__).with_name("audit_cash.py")
    results = []
    for folder in sorted(source.iterdir()):
        original = first / folder.name
        data = (original / "proof.json").read_bytes()
        with (original / "targets.csv").open(encoding="utf-8", newline="") as stream:
            header, *targets = csv.reader(stream)

        def trial(case, code, proof=data, rows=targets):
            with tempfile.TemporaryDirectory() as work:
                tmp = Path(work)
                if proof is not None:
                    (tmp / "proof.json").write_bytes(proof)
                with (tmp / "targets.csv").open("w", encoding="utf-8", newline="") as out:
                    csv.writer(out).writerows([header, *rows])
                run = subprocess.run([sys.executable, "-I", "-B", exe, folder, tmp],
                                     capture_output=True, text=True)
                record = json.loads(run.stdout)
                if run.returncode != code or record["status"] != {0: "PASS", 2: "STOP", 3: "UNKNOWN"}[code]:
                    raise RuntimeError((folder.name, case, run.returncode, record))
                results.append(dict(key=folder.name, case=case, code=code, status=record["status"]))

        trial("reordered", 0, rows=targets[::-1])
        trial("duplicate", 2, rows=targets + targets[:1])
        trial("missing_key", 2, rows=targets[1:])
        trial("wrong_quantity", 2, rows=[[*targets[0][:-1], str(int(targets[0][-1])+1)], *targets[1:]])
        trial("missing_proof", 3, None)
        trial("missing_mode", 3, json.dumps(json.loads(data)[1:]).encode())
        for field in ("T", "A", "lambda"):
            proofs = json.loads(data)
            proofs[0][field] = ["-1", "-1"] if field == "lambda" else "0"
            trial("invalid_" + field, 2, json.dumps(proofs).encode())
        if any(row[-2] == "HOLD" for row in targets):
            trial("hold_as_cell", 2, rows=[[*r[:-2], "CELL", r[-1]] for r in targets])
            proofs = json.loads(data)
            k = proofs[0]["face"].index("hold")
            proofs[0]["hold_margin"][k] = "0"
            trial("hold_sign", 2, json.dumps(proofs).encode())
        if json.loads(data)[0]["e"] != "0":
            proofs = json.loads(data)
            proofs[0]["e"] = "0"
            trial("exit_omitted", 2, json.dumps(proofs).encode())
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
