"""Публичная сводка исполнения в учебном счете R175"""

import json
from pathlib import Path
import sys


def main(root, out):
    try:
        out.mkdir(parents=True, exist_ok=False)
    except Exception:
        print("STOP")
        return 1

    try:
        sys.path[:0] = [str(root.resolve() / "research/hq_reviews"), str(Path(__file__).resolve().parent)]
        from api import study

        result = study()
    except Exception:
        result = {"status": "STOP", "reason": "Ошибка учебного входа или исполнения"}

    try:
        with (out / "summary.json").open("x", encoding="utf-8") as handle:
            json.dump({"result": result}, handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
    except Exception:
        print("STOP")
        return 1

    if "status" in result:
        print(result["status"])
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("STOP")
        sys.exit(1)
    sys.exit(main(*map(Path, sys.argv[1:])))
