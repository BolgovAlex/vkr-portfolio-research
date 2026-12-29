"""Воспроизведение изолированных свидетельств, подач и интервалов R93 Sol 1"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from r93_sol1_inputs import REVISION


def write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def run(root: Path, output: Path) -> int:
    output.mkdir()
    try:
        from experiments import case_requests, evaluate
        from report import section, summary, tables
        requests, hashes, failures = case_requests(root)
    except (ImportError, OSError, ValueError, TypeError, KeyError) as error:
        result = dict(status="STOP", input_revision=REVISION, market="STOP", execution="UNKNOWN",
                      issues=[dict(key="input", reason=str(error))])
        write_json(output / "summary.json", result)
        (output / "section.md").write_text("# R93 Sol 1\n\nРасчет остановлен на проверке входов. [Причина](summary.json)\n",
                                          encoding="utf-8")
        print("STOP при проверке входов R93", file=sys.stderr)
        return 1
    cases = [evaluate(request) for request in requests]
    result, refusals = summary(cases, hashes, failures)
    write_json(output / "summary.json", result)
    write_json(output / "refusals.json", refusals)
    write_json(output / "intervals.json",
               [dict(year=case.request["year"], signal=case.request["signal"], **case.interval)
                for case in cases if case.interval])
    write_json(output / "evidence.json",
               [dict(year=case.request["year"], signal=case.request["signal"], stage=case.stage, status=case.response["status"],
                     decision=case.answer, verification=case.verification, packet=case.packet) for case in cases])
    for name, columns, rows in tables(cases):
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as destination:
            writer = csv.writer(destination, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(rows)
    (output / "section.md").write_text(section(cases, result), encoding="utf-8")
    print(f'{result["status"]}, {result["verified_packets"]} изолированных подач, '
          f'{len(result["gamma_by_start"])} начальных интервала гаммы')
    return int(result["status"] == "STOP")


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
