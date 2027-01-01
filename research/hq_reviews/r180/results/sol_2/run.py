"""Общий отчет или сравнение двух книг на заданную дату"""

import json
from pathlib import Path
import sys


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 and (len(args) != 5 or args[2] != "--point"):
        print("STOP")
        return 2
    try:
        here = Path(__file__).resolve()
        root = Path(args[0]).resolve(strict=True)
        out = Path(args[1]).resolve()
        if root != here.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("Нужны корень копии и новый внешний каталог")
        sys.path[:0] = [str(here.parents[3]), str(here.parent)]
        from api import point, study
        from r180 import feed

        result = study() if len(args) == 2 else point(feed.pair(args[3]), args[4])
        payload = json.dumps({"result": result}, ensure_ascii=False, indent=2) + "\n"
        out.mkdir(parents=True)
        # Имя summary.json появляется только после полной записи
        pending = out / ".summary.tmp"
        try:
            pending.write_text(payload, encoding="utf-8")
            pending.replace(out / "summary.json")
        finally:
            pending.unlink(missing_ok=True)
    except Exception:
        print("STOP")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
