"""Публичная часть реестра S01 для Sol 4"""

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
        from r174 import feed
        from api import collect

        docs = feed.sources("sol_4", root)
        result = collect(docs)
        result["budget"] = feed.budget({"sol_4": result["events"]})
    except Exception:
        result = {"status": "STOP", "reason": "Публичная опись недоступна или проверка опоры не прошла"}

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
