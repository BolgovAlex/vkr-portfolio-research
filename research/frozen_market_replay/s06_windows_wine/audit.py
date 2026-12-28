"""Verify a replay with Windows Python against the S06 release receipts."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
from zipfile import ZipFile

from research.frozen_market_replay.s06_numeric_environment.audit import compare_members


HERE = Path(__file__).resolve().parent
RECEIPTS = ("research/stages/s06/scenarios/verification.json", "research/stages/s06/paths/verification.json")
EXPECTED_RECEIPTS = (
    "1f1bce33253884caab6ed3bd1252dec2476d15891e713ea27afff70832b35c13",
    "e325ffd02810c69d4193ada49dc40eb7707051fc51985b1a19ad403028b743e0",
)


def receipt(path, root):
    raw = (root / path).read_bytes()
    return {"path": path, "bytes": len(raw), "sha256": sha256(raw).hexdigest()}


def changes(original, replayed, field=""):
    if isinstance(original, dict) and isinstance(replayed, dict) and original.keys() == replayed.keys():
        return [
            row for key in original
            for row in changes(original[key], replayed[key], f"{field}.{key}" if field else key)
        ]
    if isinstance(original, list) and isinstance(replayed, list) and len(original) == len(replayed):
        return [
            row for index, (left, right) in enumerate(zip(original, replayed))
            for row in changes(left, right, f"{field}[{index}]")
        ]
    if type(original) is type(replayed) and original == replayed:
        return []
    change = {"field": field, "original": original, "replayed": replayed}
    if isinstance(original, float) and isinstance(replayed, float):
        change["absolute_difference"] = abs(original - replayed)
    return [change]


def audit(original_root, replay, baseline, runtime_path):
    original_receipts = [receipt(path, original_root) for path in RECEIPTS]
    if tuple(row["sha256"] for row in original_receipts) != EXPECTED_RECEIPTS:
        raise ValueError("the release receipts differ from the frozen source")
    original = [json.loads((original_root / path).read_bytes()) for path in RECEIPTS]
    replayed = [json.loads((replay / path).read_bytes()) for path in RECEIPTS]
    contracts = []
    for source, output in zip(original, replayed):
        excluded = {"output", "outputs"}
        contracts.append(changes(
            {key: value for key, value in source.items() if key not in excluded},
            {key: value for key, value in output.items() if key not in excluded},
        ))
        if source["reserved_outcomes_read"] is not False or output["reserved_outcomes_read"] is not False:
            raise ValueError("reserved outcomes were not excluded")

    named_inputs = {
        row["path"]: row for source in original for row in (*source["inputs"], source["code"])
    }
    if any(receipt(path, replay) != expected for path, expected in named_inputs.items()):
        raise ValueError("the Windows replay did not use all frozen inputs and code")

    scores, scenarios = original[0]["outputs"]
    score_receipt = receipt(scores["path"], replay)
    score_raw = (replay / scores["path"]).read_bytes()
    normalized = score_raw.replace(b"\r\n", b"\n")
    score_rows = list(csv.reader(io.StringIO(normalized.decode())))
    examples = []
    for expected in (scenarios, original[1]["output"]):
        path = expected["path"]
        replay_receipt = receipt(path, replay)
        with ZipFile(replay / path) as archive, ZipFile(baseline / path) as reference:
            zipped = [
                {
                    "name": file.filename,
                    "platform": file.create_system,
                    "compression": file.compress_type,
                    "matches_macos_npy_bytes": archive.read(file.filename) == reference.read(file.filename),
                }
                for file in archive.infolist()
            ]
        examples.append({
            "original": expected,
            "windows_wine": replay_receipt,
            "matches_original": replay_receipt == expected,
            "members_zip": zipped,
            "macos_x86_openblas": receipt(path, baseline),
            "numeric_comparison_with_macos_x86_openblas": compare_members(replay / path, baseline / path),
        })
    return {
        "runtime": json.loads(runtime_path.read_bytes()),
        "original_receipts": original_receipts,
        "frozen_inputs_and_generators_verified": len(named_inputs),
        "scores": {
            "original": scores, "windows_wine": score_receipt, "matches_original": score_receipt == scores,
            "rows": len(score_rows) - 1, "fields": len(score_rows[0]),
            "crlf": score_raw.count(b"\r\n"),
            "matches_macos_x86_openblas_after_normalizing_crlf": normalized == (baseline / scores["path"]).read_bytes(),
        },
        "receipt_changes_excluding_output_files": contracts,
        "examples": examples,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--original", required=True, type=Path)
    parser.add_argument("--windows-replay", required=True, type=Path)
    parser.add_argument("--macos-x86-openblas", required=True, type=Path)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = audit(args.original, args.windows_replay, args.macos_x86_openblas, args.runtime)
    text = json.dumps(output, indent=2) + "\n"
    if args.check:
        if text.encode() != (HERE / "result.json").read_bytes():
            raise SystemExit("result.json differs from the frozen comparison")
        print("result.json: byte-for-byte match")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
