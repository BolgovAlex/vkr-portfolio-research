"""Воспроизвести авторский расчет R183 в новом внешнем каталоге"""

import json
from pathlib import Path
import sys


def main(args):
    status = 0
    try:
        root_arg, out_arg = args
        root = Path(root_arg).resolve(strict=True)
        out = Path(out_arg)
        here = Path(__file__).resolve()
        if root != here.parents[5] or out.resolve().is_relative_to(root):
            raise ValueError
        out.mkdir()
        sys.path.insert(0, str(here.parents[3]))
        try:
            from r183.results.sol_4.api import study

            result = study()
        except Exception:
            result = {"status": "STOP"}
            status = 1

        payload = json.dumps({"result": result}, indent=2, allow_nan=False)
        (out / "summary.json").write_text(payload + "\n", encoding="utf-8")
    except Exception:
        status = 1
    if status:
        print("STOP")
    return status


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
