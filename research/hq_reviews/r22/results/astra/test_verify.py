"""Проверки на временных копиях, без вызова поиска"""
import json
import struct
from fractions import Fraction as Q
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import HERE, Reject, digest, encode, read_json, require
from scenarios import load, problem
from proof import certify


def checks(source, out):
    cases = []
    for case in ("missing_file", "missing_mode", "matrix", "face", "negative_lambda",
                 "missing_marks", "rank_order", "other_date", "wrong_total"):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)/"input"
            dst = Path(tmp)/"result"
            shutil.copytree(source, src)
            shutil.copytree(out, dst)
            p = read_json(dst/"proof.json")
            if case == "missing_file":
                (dst/"proof.json").unlink()
            elif case == "missing_mode":
                p.pop()
            elif case == "matrix":
                p[0]["matrix_sha256"] = "0"*64
            elif case == "face":
                p[0]["face"][p[0]["face"].index("hold")] = "buy"
            elif case == "negative_lambda":
                p[0]["lambda"] = ["-1", "-1"]
            elif case == "missing_marks":
                (src/"marks.csv").unlink()
            elif case == "rank_order":
                f = read_json(src/"forecast.json")
                f["ranks"][0], f["ranks"][1] = f["ranks"][1], f["ranks"][0]
                (src/"forecast.json").write_bytes(encode(f))
            elif case == "other_date":
                shutil.copyfile(source.parent/"H_2019-12-31"/"marks.csv", src/"marks.csv")
            elif case == "wrong_total":
                state = (src/"state.csv").read_text().splitlines()
                fields = state[1].split(",")
                fields[2] = "1"
                (src/"state.csv").write_text(state[0]+"\n"+",".join(fields)+"\n")
            if case != "missing_file":
                (dst/"proof.json").write_bytes(encode(p))
            r = subprocess.run([sys.executable, "-I", "-B", HERE/"verify.py", src, dst],
                               capture_output=True, text=True)
            expected = 3 if case.startswith("missing") else 2
            require(r.returncode == expected and ("UNKNOWN" if expected == 3 else "STOP") in r.stdout,
                    (case,), (r.stdout, r.stderr))
            cases.append(dict(case=case, code=r.returncode, result=r.stdout.strip()))
    # Меняем и матрицу, и соответствующий хеш. Проверяем само доказательство
    key, ids, positions, nav, matrices, _ = load(source)
    mode = "separate", "exact"
    R, c, e = problem(ids, positions, nav, matrices[mode[0]]["rows"], mode[1])
    i = read_json(out/"candidate.json")[0]
    j = i["face"].index("buy")
    R[0][j] = Q(float(R[0][j]+1))
    sha = digest(struct.pack("<960d", *(float(v) for row in R for v in row)))
    i["matrix_sha256"] = sha
    try:
        certify(key+mode, ids, R, c, e, i, sha)
    except Reject as err:
        require(err.body["reason"] == "contraction not proved", key, err.body)
        cases.append(dict(case="different_returns_with_new_hash", code=err.code, result=err.body))
    else:
        raise RuntimeError("altered matrix accepted")
    return cases


if __name__ == "__main__":
    print(json.dumps(checks(*map(Path, sys.argv[1:])), sort_keys=True, indent=2))
