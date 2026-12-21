"""Повтор только доказательства, модуль поиска не требуется"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import MODES, TARGET, Reject, encode, read_json, require, table
from scenarios import load, problem
from proof import certify, targets


def verify(folder, out):
    key, ids, positions, nav, matrices, hashes = load(folder)
    for name in ("source.json", "candidate.json", "proof.json", "targets.csv", "status.json"):
        require((out/name).is_file(), key+(name,), "missing file", "UNKNOWN")
    require((out/"source.json").read_bytes() == encode(dict(key=key, ids=ids, sha256=hashes)),
            key, "source binding")
    candidates = read_json(out/"candidate.json")
    proofs = read_json(out/"proof.json")
    for items in (candidates, proofs):
        require(len(items) >= 4, key, "missing proof or candidate", "UNKNOWN")
        require([(v["interp"], v["current"]) for v in items] == list(MODES), key, "modes")
    checked = {}
    for mode, candidate, proof in zip(MODES, candidates, proofs, strict=True):
        row = key+mode
        matrix = matrices[mode[0]]
        require(candidate["matrix_sha256"] == proof["matrix_sha256"] == matrix["sha256"],
                row, "matrix mismatch")
        for field in ("face", "inverse", "center"):
            require(field in candidate and field in proof, row+(field,), "missing evidence", "UNKNOWN")
            require(candidate[field] == proof[field], row+(field,), "inconsistent candidate")
        R, c, e = problem(ids, positions, nav, matrix["rows"], mode[1])
        fresh = certify(row, ids, R, c, e, candidate, matrix["sha256"])
        require(encode(fresh) == encode(proof), row, "certificate mismatch")
        checked[mode] = fresh
    data = targets(key, ids, positions, nav, checked)
    require(table(TARGET, data) == (out/"targets.csv").read_bytes(), key, "target mismatch")
    expected = dict(key=key, status="PASS", errors=[], proofs=4, searches=4,
                    representations=[dict(key=key+mode, status="PASS") for mode in MODES])
    require(encode(expected) == (out/"status.json").read_bytes(), key, "status mismatch")
    return len(data)


if __name__ == "__main__":
    try:
        print("PASS", verify(*map(Path, sys.argv[1:])))
    except Reject as err:
        print(err)
        sys.exit(err.code)
    except (OSError, KeyError) as err:
        print("UNKNOWN", sys.argv[1], type(err).__name__, err)
        sys.exit(3)
    except (TypeError, IndexError, ValueError, ArithmeticError) as err:
        print("STOP", sys.argv[1], type(err).__name__, err)
        sys.exit(2)
