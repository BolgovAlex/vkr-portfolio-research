"""Сводка и просмотр отдельного сигнала R181"""

import json
from pathlib import Path
import sys


def _on_day(rows, day):
    for row in rows:
        if row["day"] == day:
            return row
    raise ValueError("Нет сигнала на эту дату")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 and (len(args) != 5 or args[2] not in ("--signal", "--month")):
        print("STOP")
        return 2
    try:
        here = Path(__file__).resolve()
        root = Path(args[0]).resolve(strict=True)
        out = Path(args[1]).resolve()
        if root != here.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("Нужны корень копии и новый внешний каталог")
        sys.path[:0] = [str(here.parents[3]), str(here.parent)]
        from api import month_view, signal_view, study
        from r181 import feed

        if len(args) == 2:
            result = study()
        else:
            mode, group, day = args[2:]
            if mode == "--signal":
                result = signal_view(_on_day(feed.signals(), day), group)
            else:
                result = month_view(_on_day(feed.cases(), day), group)
        payload = json.dumps({"result": result}, ensure_ascii=False, indent=2) + "\n"
        out.mkdir(parents=True)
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
