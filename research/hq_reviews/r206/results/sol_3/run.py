"""Сохраняет сводку денежного обеспечения в новом внешнем каталоге"""

import json
from pathlib import Path
import sys


def main():
    try:
        here = Path(__file__).resolve()
        root, out = (Path(arg).resolve() for arg in sys.argv[1:])
        if root != here.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("STOP")
        sys.path.insert(0, str(here.parents[3]))
        from r206.results.sol_3.api import study

        payload = json.dumps({"result": study()}, indent=2, allow_nan=False)
        out.mkdir()
        (out / "summary.json").write_text(payload + "\n", encoding="utf-8")
    except ValueError as exc:
        print("UNKNOWN" if str(exc).partition(" ")[0] == "UNKNOWN" else "STOP", file=sys.stderr)
        return 1
    except Exception:
        print("STOP", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
