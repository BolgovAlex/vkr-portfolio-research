"""Изолированное восстановление прогнозов из папки R38 тем же способом, что в reference.py"""
import json
from pathlib import Path
import sys


def restore():
    sys.path.insert(0, str(Path("code").resolve()))
    from scenarios import load

    key, ids, _, _, matrices, hashes = load(Path("input"))
    return dict(model=key[0], signal=key[1], ids=ids, matrices=matrices, hashes=hashes)


if __name__ == "__main__":
    print(json.dumps(restore(), allow_nan=False))
