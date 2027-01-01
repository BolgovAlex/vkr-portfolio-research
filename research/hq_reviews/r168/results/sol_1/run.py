"""Рассчитать и сохранить публичную сводку квантилей R168"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import feed, quantiles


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
        result = quantiles(feed.panel(args.data))
    except (FileNotFoundError, PermissionError):
        raise SystemExit("UNKNOWN - нет доступа к обязательному входу, квантильная проверка не выполнена") from None
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - вход нарушает контракт, квантильная проверка не завершена") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(
        json.dumps({"result": result}, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
