"""Зафиксировать версии сводок и проверить совместимость трех оснований"""

import argparse, json, sys
from pathlib import Path
from hashlib import sha256

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r220 import feed as f


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.write:
        path = f.HERE / "shared" / "identity.json"
        path.parent.mkdir(exist_ok=True)
        hashes = {p: sha256((f.ROOT / p).read_bytes()).hexdigest() for p in f.INPUTS}
        with path.open("x", encoding="utf-8") as out:
            json.dump(dict(sha256=hashes), out, indent=2)
            out.write("\n")
    paths = f.cases()
    for c in paths:
        f.validate_path(c)
    f.validate_context(paths, f.reference())
    print(
        "coverage 270 / 300 months, 12 signals per whole-share account, 6 public inputs"
    )


if __name__ == "__main__":
    main()
