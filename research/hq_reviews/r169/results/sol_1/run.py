"""Сохранить сводные счетчики допустимых масштабов R169"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import feed, frontiers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
        raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")
    try:
        result = frontiers(feed.panel(args.data))
    except (FileNotFoundError, PermissionError):
        raise SystemExit("UNKNOWN - нет доступа к обязательному входу, границы не проверены") from None
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - нарушен контракт входа или допуска, сводка не сформирована") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(
        json.dumps({"result": result}, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
