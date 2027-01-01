"""Воспроизвести авторский расчет R185 в новом внешнем каталоге"""

import json
from pathlib import Path
import sys


def main(args):
    status = None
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
            from r185.results.sol_4.api import study

            result = study()
        except ValueError as exc:
            status = "UNKNOWN" if str(exc).startswith("UNKNOWN ") else "STOP"
            result = {"status": status}
        except Exception:
            status = "STOP"
            result = {"status": status}
        payload = json.dumps({"result": result}, indent=2, allow_nan=False)
        (out / "summary.json").write_text(payload + "\n", encoding="utf-8")
    except Exception:
        status = "STOP"
    if status:
        print(status)
    return int(status is not None)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
