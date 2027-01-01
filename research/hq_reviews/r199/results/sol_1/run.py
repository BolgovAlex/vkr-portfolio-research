"""Запись результатов роли во внешний каталог."""

import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3]))


def main(args):
    if len(args) != 2:
        print("STOP arguments", file=sys.stderr)
        return 2
    try:
        root, out = (Path(arg).resolve() for arg in args)
        if root != HERE.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("STOP paths")

        from r199.results.sol_1.api import study

        result = json.dumps({"result": study()}, ensure_ascii=False, indent=2, allow_nan=False)
        out.mkdir(parents=True)
        (out / "summary.json").write_text(result + "\n", encoding="utf-8")
    except FileNotFoundError:
        print("UNKNOWN input", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("UNKNOWN interrupted", file=sys.stderr)
        return 1
    except ValueError as exc:
        print("UNKNOWN input" if str(exc).startswith("UNKNOWN ") else "STOP", file=sys.stderr)
        return 1
    except (OSError, ImportError, KeyError, TypeError, ArithmeticError, RuntimeError):
        print("STOP", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
