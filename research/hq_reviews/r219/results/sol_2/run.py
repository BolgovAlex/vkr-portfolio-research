"""Выпуск публичных счетчиков в новый каталог вне рабочей копии."""

import json
import sys
from pathlib import Path


HERE = Path(__file__).resolve()


def main(argv):
    try:
        if len(argv) != 2:
            raise ValueError("STOP")
        root, out = (Path(arg).resolve() for arg in argv)
        if root != HERE.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("STOP")
        sys.path.insert(0, str(HERE.parent))
        from api import study

        payload = json.dumps({"result": study()}, ensure_ascii=False, indent=2, sort_keys=True)
        out.mkdir()
        temporary = out / ".summary.tmp"
        temporary.write_text(payload + "\n", encoding="utf-8")
        temporary.replace(out / "summary.json")
    except (FileNotFoundError, KeyError):
        print("UNKNOWN - нет входа или каталога", file=sys.stderr)
        return 2
    except Exception:
        print("STOP - выпуск сводки", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
