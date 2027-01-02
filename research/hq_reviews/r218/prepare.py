"""Контроль полноты и равенства сумм на двух календарях"""

from pathlib import Path
import sys, json, argparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r218 import feed as f


def prepare(local):
    result = {}
    for name, (n, copies) in f.SCHEMES.items():
        sets = f.design(name)
        f.validate(name, sets)
        result[name] = dict(n=n, copies=copies, windows=f.WINDOWS, size=f.SIZE)
    if local:
        for c in f.cases():
            for book in f.BOOKS:
                for k in ("loss", "log", "turn", "dd", "drag"):
                    v = c["books"][book][k]
                    f.require(
                        len(v) == f.WINDOWS and all(type(x) is int for x in v), "размер"
                    )
                    f.require(
                        sum(v[i] for s in c["sets"] for i in s) == c["copies"] * sum(v),
                        "сумма по наборам",
                    )
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    p.add_argument("--full", action="store_true")
    args = p.parse_args()
    res = prepare(args.full)
    data = (json.dumps(res, indent=2) + "\n").encode()
    file = f.HERE / "shared/calendar.json"
    if args.write:
        file.write_bytes(data)
    else:
        f.require(file.read_bytes() == data, "календарь")
    print(
        "MATCH R218 259 windows, 37 and 259 sets of 21",
        "local sums" if args.full else "calendar only",
    )
