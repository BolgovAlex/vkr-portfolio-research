"""Временная копия рядом с модулями R22. Никогда не импортирует поиск"""
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import common
from scenarios import load, problem


def inspect(folder):
    key, ids, positions, nav, matrices, hashes = load(folder)
    binding = common.binding
    common.require(list(key) == binding["key"] and ids == binding["ids"],key,"book or order")
    common.require(tuple(common.MODES) == (("separate","exact"),("separate","binary64"),
                   ("once","exact"),("once","binary64")),key,"modes")
    for mode, current in common.MODES:
        matrix = matrices[mode]
        common.require(matrix["sha256"] == binding["matrices"][mode],key+(mode,),"matrix hash")
        rows, active, outside = problem(ids,positions,nav,matrix["rows"],current)
        common.require(len(rows) == 60 and len(active) == 16 and outside >= 0,key,"problem shape")
    summary = dict(key=key,positions=len(positions),modes=common.MODES,
                   matrices={m:v["sha256"] for m,v in matrices.items()},hashes=hashes)
    return summary, (key,ids,positions,nav)


def main():
    folder = Path("input")
    result, account = inspect(folder)
    if sys.argv[1] == "verify":
        from verify import verify
        from proof import targets
        evidence = Path("evidence")
        count = verify(folder,evidence)
        # verify уже подтвердил каждый байт свидетельства. В JSON границы и запас HOLD записаны дробями
        verified = {}
        for item in common.read_json(evidence/"proof.json"):
            verified[item["interp"],item["current"]] = dict(
                face=item["face"],
                x=[[Fraction(x) for x in bounds] for bounds in item["x"]],
                hold_margin=[Fraction(x) if x is not None else None for x in item["hold_margin"]])
        quantities = targets(*account,verified)
        raw = common.table(common.TARGET,quantities)
        common.require(len(quantities) == count and raw == (evidence/"targets.csv").read_bytes(),
                       account[0],"verified targets")
        Path("confirmed.csv").write_bytes(raw)
        result["certificates"] = len(verified)
    print(json.dumps(result,sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except common.Reject as exc:
        print(str(exc))
        sys.exit(exc.code)
    except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
        print(str(exc))
        sys.exit(3 if isinstance(exc,(FileNotFoundError,KeyError)) else 2)
