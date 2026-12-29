"""Воспроизведение статической проверки R97 Sol 1"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from r97_sol1_evidence import CENT, MODELS, YEARS, Refusal, read_book
from r97_sol1_experiment import (MANIFEST_SHA256, REVISION, forced_refusal_probe, isolated_m_first, load_control,
                                 m_fixed_face, manifest, packet_rows)
from r97_sol1_report import chapter, ranges


def write_rows(output: Path, name: str, rows: list[dict]):
    columns = list(rows[0]) if rows else ("year", "model", "status")
    with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root: Path, output: Path) -> int:
    packets, refusals, face, short, comparison_rows, issues = [], [], [], [], [], []
    inputs = {}
    try:
        hashes = manifest(root)
    except Refusal as error:
        issues.append(dict(stage="manifest", status=error.status, **error.issue))
        hashes = None
    for year in YEARS if hashes is not None else ():
        for model in MODELS:
            scope = dict(year=year, model=model)
            try:
                path, name, digest = load_control(root, hashes, year, model)
                inputs[name] = digest
                book = read_book(path, label=f"{year}/{model}", changed=False)
                packets.extend(packet_rows(book))
            except Refusal as error:
                issues.append(scope | dict(stage="baseline", status=error.status, **error.issue))
                continue
            if model != "M":
                continue
            try:
                refusals.append(forced_refusal_probe(book))
            except Refusal as error:
                issues.append(scope | dict(stage="refusal", status=error.status, **error.issue))
            try:
                proof, loss = isolated_m_first(path)
            except Refusal as error:
                issues.append(scope | dict(stage="first_probe", status=error.status, **error.issue))
                continue
            if proof["status"] != "OK":
                issues.extend(scope | dict(stage="impact", status=proof["status"], **issue) for issue in proof["issues"])
                continue
            row = proof["rows"]
            detail = next(item for item in row if item["changed_filled"] > 0)
            slip = detail["changed_filled"] * (detail["changed_price_cents"] - detail["changed_close_cents"]) * CENT
            short.append(scope | dict(status="OK", through=proof["through"], shares=detail["changed_filled"],
                                      close_cents=detail["changed_close_cents"], price_cents=detail["changed_price_cents"],
                                      loss_micro=loss, slip_micro=slip, extra_fee_micro=loss-slip, **proof["totals"]))
            comparison_rows.extend(scope | row for row in proof["rows"])
            try:
                face.extend(m_fixed_face(book, loss))
            except Refusal as error:
                issues.append(scope | dict(stage="fixed_face", status=error.status, **error.issue))
    extremes = ranges(packets)
    current = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN" if issues else "OK"
    result = dict(status=current, role="sol_1", scope="R93_SYNTHETIC_STATIC_AND_ISOLATED", input_revision=REVISION,
                  declared_manifest_sha256=MANIFEST_SHA256, inputs=inputs, packets=len(packets),
                  packets_with_submitted_buys=sum(row["buy_orders"] != 0 for row in packets),
                  shifted_refusals_on_saved_packets=sum(row["shifted_limit_refusals"] for row in packets),
                  extrema=extremes, isolated_first=short, adaptive_r97="UNKNOWN", real_market="STOP", issues=issues)
    output.mkdir()
    for name, rows in (("packets", packets), ("extrema", extremes), ("refusal_probes", refusals), ("m_face", face),
                       ("isolated_impact", comparison_rows)):
        write_rows(output, name, rows)
    (output / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (output / "section.md").write_text(chapter(packets, extremes, refusals, face, short, result), encoding="utf-8")
    print(f'{current}, {len(packets)} базовых пакетов, {len(short)} изолированных сравнений impact')
    return int(current == "STOP")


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
