"""Повтор изолированных свидетельств и подач R92 Sol 1"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from r92_sol1_inputs import REVISION


def write_json(path: Path, payload) -> None:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    path.write_text(raw + "\n", encoding="utf-8")


def run(root: Path, output: Path) -> int:
    try:
        from experiments import case_requests, evaluate, refusal_examples
        from report import all_tables, section, summary
        requests, hashes, early = case_requests(root)
    except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
        output.mkdir()
        reason = "файл описи недоступен" if isinstance(error, OSError) else str(error)
        write_json(output / "summary.json", dict(status="STOP", input_revision=REVISION, stage="input", reason=reason))
        (output / "section.md").write_text("# R92 Sol 1\n\nРасчет остановлен на проверке входов. [Причина](summary.json)\n",
                                           encoding="utf-8")
        print("STOP при проверке входов R92", file=sys.stderr)
        return 1

    cases = [evaluate(request) for request in requests]
    marked = next((case for case in cases if case.measurements is not None), None)
    refusals = refusal_examples(marked) if marked is not None else {}
    result = summary(cases, hashes, refusals, early)
    text = section(cases, result)
    output.mkdir()
    for name, columns, rows in all_tables(cases):
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as destination:
            writer = csv.writer(destination, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(rows)
    evidence = [dict(year=case.request["year"], signal=case.request["signal"], status=case.status, stage=case.stage,
                     decision=case.answer, verification=case.verification, packet=case.packet) for case in cases]
    write_json(output / "evidence.json", evidence)
    write_json(output / "refusals.json", refusals)
    write_json(output / "summary.json", result)
    (output / "section.md").write_text(text, encoding="utf-8")
    print(f'{result["status"]}, {result["verified_packets"]} изолированных подач, {result["required_exits"]} обязательных выходов')
    return 1 if result["status"] == "STOP" else 0


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.output.is_absolute() or args.output.exists():
        parser.error("выходной каталог должен быть задан абсолютным путем и отсутствовать до запуска")
    return run(args.root.resolve(), args.output)


if __name__ == "__main__":
    raise SystemExit(main())
