"""Собрать сводку M01-M04 из открытых документов своей роли"""

import argparse
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        raise SystemExit("STOP - укажите корень копии и новый каталог выхода")


def main(argv=None):
    parser = SafeParser(prog="run.py", description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args(argv)
    try:
        root, out = args.root.resolve(), args.out.resolve()
        if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
            raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")

        from api import collect, feed

        role = "sol_1"
        result = collect(feed.sources(role, root))
        result["budget"] = feed.budget({role: result["events"]})
        payload = json.dumps({"result": result}, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    except (FileNotFoundError, PermissionError):
        raise SystemExit("UNKNOWN - обязательный документ недоступен") from None
    except Exception:
        raise SystemExit("STOP - не подтверждены опись или документальная связь опыта") from None

    try:
        out.mkdir(parents=True)
        with (out / "summary.json").open("x", encoding="utf-8") as handle:
            handle.write(payload)
    except Exception:
        raise SystemExit("STOP - не удалось записать новый результат") from None


if __name__ == "__main__":
    main()
