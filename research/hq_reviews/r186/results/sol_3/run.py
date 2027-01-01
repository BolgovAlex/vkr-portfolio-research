"""Сформировать открытую сводку из подготовленных исполнений R23"""

import json
from pathlib import Path
import sys


def main():
    try:
        root, out = (Path(arg).resolve() for arg in sys.argv[1:])
        if root != Path(__file__).resolve().parents[5] or out.is_relative_to(root):
            raise ValueError("STOP")
        sys.path.insert(0, str(root / "research" / "hq_reviews"))
        from r186.results.sol_3.api import study

        payload = json.dumps({"result": study()}, indent=2, allow_nan=False)
        out.mkdir()
        (out / "summary.json").write_text(payload + "\n", encoding="utf-8")
    except ValueError as exc:
        status = str(exc).split(" ", 1)[0]
        print("UNKNOWN" if status == "UNKNOWN" else "STOP", file=sys.stderr)
        return 1
    except Exception:
        print("STOP", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
