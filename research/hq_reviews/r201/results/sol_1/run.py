"""Запись результатов роли во внешний каталог"""

import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3]))


def main(args):
    if len(args) != 2:
        print("STOP", file=sys.stderr)
        return 2
    try:
        root, out = (Path(arg).resolve() for arg in args)
        if root != HERE.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("STOP")
        from r201.results.sol_1.api import study

        doc = json.dumps({"result": study()}, ensure_ascii=False, indent=2, allow_nan=False)
        out.mkdir(parents=True)
        (out / "summary.json").write_text(doc + "\n", encoding="utf-8")
    except (FileNotFoundError, KeyboardInterrupt):
        print("UNKNOWN", file=sys.stderr)
        return 1
    except ValueError as exc:
        print("UNKNOWN" if str(exc).split()[:1] == ["UNKNOWN"] else "STOP", file=sys.stderr)
        return 1
    except (OSError, ImportError, KeyError, TypeError, ArithmeticError, RuntimeError):
        print("STOP", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
