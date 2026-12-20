"""Запуск только функций A21 из проверенного штабного кода R15."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inputs_a21 import calendar, digest, need, read_inputs


def main():
    need(__debug__, "Нужны включенные проверки штатного кода")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("hq", type=Path)
    args = parser.parse_args()
    raw, _ = read_inputs(args.base.resolve(), args.hq.resolve())
    manifest = json.loads(raw["hq_inputs"])
    source = args.hq / "research/hq_reviews/r15/verify.py"
    need((source.parent / "inputs.json").read_bytes() == raw["hq_inputs"], "Штабный манифест на диске")
    namespace = {"__file__": str(source), "__name__": "a21_hq_control"}
    exec(compile(raw["hq_verify"], str(source), "exec"), namespace)
    _, dates = calendar(raw["sessions"])
    books = json.loads(raw["nominal"])["branches"]
    books = {k: books[k] for k in namespace["NAMES"]}
    data = {"a_res": raw["order2021"], "execution": raw["execution"], "sli20": raw["alternative"]}
    with tempfile.TemporaryDirectory(prefix="a21-hq-source-") as directory:
        for name, pin in manifest["a20_tables"].items():
            file = Path(directory) / pin["path"]
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(raw["a20_" + ("dates" if name == "dates" else name[-4:])])
        limits = namespace["pack_a20"](Path(directory))
    need(limits == raw["limits"], "Срез A20 из штабного pack_a20")
    results = namespace["capacity"](data, books, dates, limits)
    for name, blob in {"limits.csv": limits, **results}.items():
        expected = {"limits.csv": "limits", "capacity.csv": "hq_capacity", "sales_10bp.csv": "hq_sales"}[name]
        need(blob == raw[expected], f"Штабная сверка: {name}")
        print(digest(blob), name)
    print("PASS: три штатных выхода штабного кода A21 совпали побайтно")


if __name__ == "__main__":
    main()
