"""Одна открытая сводка R221 во внешнем каталоге"""

import json
from pathlib import Path
import sys


def main():
    try:
        _, root, out = sys.argv
        here = Path(__file__).resolve()
        target = Path(out).resolve()
        if Path(root).resolve() != here.parents[5] or target.is_relative_to(here.parents[5]):
            raise ValueError
        sys.path.insert(0, str(here.parent))
        from api import study

        data = json.dumps({"result": study()}, ensure_ascii=False, indent=2, allow_nan=False)
        target.mkdir(parents=True, exist_ok=False)
        (target / "summary.json").write_text(data + "\n", encoding="utf-8")
    except (FileNotFoundError, KeyError):
        print("UNKNOWN")
        return 2
    except Exception:
        print("STOP")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
