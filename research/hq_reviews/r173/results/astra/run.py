"""Один расчет по подготовленным прогнозам R173"""

import json
import sys
from pathlib import Path


def main(args):
    root, out, data = map(Path, args)
    if root.resolve() != Path(__file__).resolve().parents[5]:
        raise ValueError("Корень копии")
    if out.exists() or out.resolve().is_relative_to(root.resolve()):
        raise ValueError("Каталог результата")

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from r173 import feed
    from r173.results.astra.api import decompose

    rows = feed.panel(Path(data))
    text = json.dumps({"result": decompose(rows)}, indent=2, allow_nan=False)
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")


def cli(args):
    try:
        main(args)
    except Exception as error:
        print("UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
