"""Воспроизведение профилей семи готовых дневных путей"""

import json
from pathlib import Path
import sys


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("STOP")
        return 2
    try:
        here = Path(__file__).resolve()
        root = Path(args[0]).resolve(strict=True)
        out = Path(args[1]).resolve()
        if root != here.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("STOP нужны корень копии и новый внешний каталог")
        sys.path[:0] = [str(here.parents[3]), str(here.parent)]
        from api import study

        payload = json.dumps({"result": study()}, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        out.mkdir(parents=True)
        pending = out / ".summary.tmp"
        try:
            pending.write_text(payload, encoding="utf-8")
            pending.replace(out / "summary.json")
        finally:
            pending.unlink(missing_ok=True)
    except FileNotFoundError:
        print("UNKNOWN")
        return 1
    except ValueError as exc:
        print("UNKNOWN" if str(exc).startswith("UNKNOWN ") else "STOP")
        return 1
    except Exception:
        print("STOP")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
