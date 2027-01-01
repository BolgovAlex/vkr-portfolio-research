"""Запись сводки R196 Sol 4 в новый внешний каталог"""

import json
from pathlib import Path
import sys


def main(args):
    if len(args) != 2:
        print("STOP")
        return 2

    script = Path(__file__).resolve()
    try:
        repo = Path(args[0]).resolve(strict=True)
        out = Path(args[1]).resolve()
        if repo != script.parents[5] or out.is_relative_to(repo):
            raise ValueError
        out.mkdir(parents=True)
    except (OSError, RuntimeError, ValueError):
        print("STOP")
        return 2

    try:
        sys.path.insert(0, str(script.parents[3]))
        from r196.results.sol_4.api import study

        result = study()
        status = "UNKNOWN" if result["summary"]["overall"]["unknown"] else "PASS"
    except FileNotFoundError:
        result, status = {"status": "UNKNOWN"}, "UNKNOWN"
    except ValueError as exc:
        status = "UNKNOWN" if str(exc).startswith("UNKNOWN") else "STOP"
        result = {"status": status}
    except Exception:
        result, status = {"status": "STOP"}, "STOP"

    try:
        (out / "summary.json").write_text(
            json.dumps({"result": result}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except (OSError, TypeError, ValueError):
        print("STOP")
        return 2

    if status != "PASS":
        print(status)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
