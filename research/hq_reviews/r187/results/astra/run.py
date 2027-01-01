"""Защита цены до исполнения и сводка количества на прежних исходах R23"""

import json
import sys
from pathlib import Path


def main(args):
    root, out = map(Path, args)
    if root.resolve() != Path(__file__).resolve().parents[5]:
        raise ValueError("Корень копии")
    if out.exists() or out.resolve().is_relative_to(root.resolve()):
        raise ValueError("Каталог результата")

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from r187.results.astra.api import study

    text = json.dumps({"result": study()}, indent=2, ensure_ascii=False, allow_nan=False)
    out.mkdir(parents=True, exist_ok=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")


def cli(args):
    try:
        main(args)
    except Exception as exc:
        unknown = isinstance(exc, ValueError) and str(exc).startswith("UNKNOWN")
        print("UNKNOWN" if unknown else "STOP", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
