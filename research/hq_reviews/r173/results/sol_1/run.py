"""Сохранить защищенную сводку точности прогнозов R173"""

import argparse
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        raise SystemExit("STOP - укажите корень копии, новый каталог выхода и корень входа")


def main(argv=None):
    parser = SafeParser(prog="run.py", description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve()
        out = args.out.resolve()
        if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
            raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")

        from api import accuracy, feed

        result = accuracy(feed.panel(args.data))
        payload = json.dumps({"result": result}, indent=2, allow_nan=False) + "\n"
    except (FileNotFoundError, PermissionError):
        raise SystemExit("UNKNOWN - нет доступа к обязательному входу") from None
    except ValueError as error:
        if str(error).startswith("UNKNOWN - "):
            raise SystemExit("UNKNOWN - пропущен обязательный исход") from None
        raise SystemExit("STOP - нарушен контракт входа или оценки точности") from None
    except Exception:
        raise SystemExit("STOP - вход или оценку точности обработать не удалось") from None

    try:
        out.mkdir(parents=True)
        with (out / "summary.json").open("x", encoding="utf-8") as handle:
            handle.write(payload)
    except Exception:
        raise SystemExit("STOP - не удалось записать новый результат") from None


if __name__ == "__main__":
    main()
