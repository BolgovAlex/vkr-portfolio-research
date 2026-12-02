"""Extend the 2019 Form 990-PF scan with non-repeated records from 2018 ZIPs."""

from argparse import ArgumentParser
import csv
import hashlib
import json
from pathlib import Path, PurePosixPath
import struct
from zipfile import ZipFile
from zlib import crc32

from .corpus import scan_archive
from .corpus_2019 import ARCHIVES, WINDOW_DAYS, matching_rows, summarize, verify


HERE = Path(__file__).resolve().parent
PRIOR_RESULT_SHA = "5eec953f62726e477f55bd5e95693e0dae88135fc181b0dd3332e7e5cf19705e"
SUPPLEMENT = ["2018_TEOS_XML_CT1.zip", *(f"download990xml_2018_{part}.zip" for part in range(1, 8))]


def filing_index(directory, name, receipt, *, return_types=("990PF", "990-PF")):
    path = directory / name
    verify(path, receipt)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {
            row["OBJECT_ID"]: row for row in csv.DictReader(stream)
            if row["RETURN_TYPE"] in return_types
        }


def prior_filing_ids(directory, index, sources):
    seen = set()
    for file in ARCHIVES:
        path = directory / file
        verify(path, sources["parts"][file])
        with ZipFile(path) as archive:
            for name in archive.namelist():
                member = PurePosixPath(name).name
                if member.endswith("_public.xml"):
                    object_id = member.removesuffix("_public.xml")
                    if object_id in index:
                        seen.add(object_id)
    return seen


def read_deflate64(raw, member):
    from inflate64 import Inflater

    raw.seek(member.header_offset)
    header = raw.read(30)
    if len(header) != 30:
        raise ValueError(f"{member.filename}: incomplete ZIP local header")
    signature, _, flags, method, *_, name_len, extra_len = struct.unpack("<4s5H3I2H", header)
    if signature != b"PK\x03\x04" or method != 9 or member.compress_type != 9 or flags & 1:
        raise ValueError(f"{member.filename}: expected an unencrypted Deflate64 member")
    raw.seek(name_len + extra_len, 1)
    packed = raw.read(member.compress_size)
    decoder = Inflater()
    data = decoder.inflate(packed)
    if len(packed) != member.compress_size or not decoder.eof or len(data) != member.file_size or crc32(data) != member.CRC:
        raise ValueError(f"{member.filename}: compressed size, EOF, size or CRC differs")
    return data


def scan(directory):
    prior_raw = (HERE / "corpus_2019_result.json").read_bytes()
    if hashlib.sha256(prior_raw).hexdigest() != PRIOR_RESULT_SHA:
        raise ValueError("the prior corpus differs from the frozen result")
    prior = json.loads(prior_raw)
    prior_sources = json.loads((HERE / "corpus_2019_sources.json").read_bytes())
    sources = json.loads((HERE / "supplement_2018_sources.json").read_bytes())
    index_2018 = filing_index(directory, "index_2018.csv", sources["index"])
    index_2019 = filing_index(directory, "index_2019.csv", prior_sources["index"])
    seen_2019 = prior_filing_ids(directory, index_2019, prior_sources)
    if len(seen_2019) != prior["coverage"]["scanned_indexed_990pf"]:
        raise ValueError("the prior archive membership differs from the frozen scope")
    for object_id in index_2018.keys() & index_2019.keys():
        if any(index_2018[object_id][field] != index_2019[object_id][field] for field in ("EIN", "TAX_PERIOD")):
            raise ValueError(f"conflicting index metadata for {object_id}")
    combined_index = index_2018 | index_2019
    candidates = {obj: row for obj, row in combined_index.items() if obj not in seen_2019}

    supplement_rows, members, parts = [], {}, {}
    seen = set()
    repeat_checks = {}
    for file in SUPPLEMENT:
        path = directory / file
        verify(path, sources["parts"][file])
        if file == SUPPLEMENT[0]:
            with path.open("rb") as raw:
                rows, evidence, counts = scan_archive(
                    path, candidates, seen, matching_rows,
                    read_member=lambda member: read_deflate64(raw, member), repeat_checks=repeat_checks,
                )
        else:
            rows, evidence, counts = scan_archive(path, candidates, seen, matching_rows, repeat_checks=repeat_checks)
        parts[file] = dict(counts)
        supplement_rows.extend(rows)
        for object_id, details in evidence.items():
            members.setdefault(object_id, []).append({"zip": file, **details})
    for row in supplement_rows:
        row["filing_tax_period"] = candidates[row["object_id"]]["TAX_PERIOD"]
    supplement_rows.sort(key=lambda row: (row["symbol"], row["date_sold"], row["object_id"], row["description"]))
    near = [row for row in supplement_rows if 0 <= row["days_from_distribution"] <= WINDOW_DAYS]
    prior_near = [row for row in prior["rows"] if 0 <= row["days_from_distribution"] <= WINDOW_DAYS]
    recovered_2019 = seen & index_2019.keys()
    recovered_tax_2018 = {obj for obj in recovered_2019 if index_2019[obj]["TAX_PERIOD"].startswith("2018")}
    return {
        "prior_result_sha256": PRIOR_RESULT_SHA,
        "source_archive_year": 2018, "eligible_sale_date_year": 2018,
        "max_days_after_distribution_inclusive": WINDOW_DAYS,
        "parts": parts,
        "coverage": {
            "indexed_990pf_2018": len(index_2018), "indexed_990pf_2019": len(index_2019),
            "scanned_unique_in_2019_archives": len(seen_2019),
            "additional_indexed_990pf_in_2018_archives": len(seen),
            "from_2018_index_in_additional": len(seen & index_2018.keys()),
            "from_2019_index_in_additional": len(recovered_2019),
            "from_2019_index_2018_tax_period_in_additional": len(recovered_tax_2018),
        },
        "additional_rows_in_window": len(near),
        "additional_explicit_cash_rows_in_window": sum(row["cash_in_lieu_label"] for row in near),
        "additional_rows_outside_window": len(supplement_rows) - len(near),
        "combined_2018_and_2019_events": summarize(prior_near + near, combined_index),
        "new_primary_xml_members": members, "additional_rows": supplement_rows,
        "model_cash_credit_inferred": False,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = (json.dumps(scan(args.sources), indent=2, ensure_ascii=False) + "\n").encode()
    if args.check:
        if output != (HERE / "supplement_2018_result.json").read_bytes():
            raise SystemExit("supplement_2018_result.json differs")
        print("supplement_2018_result.json: byte-for-byte match")
    else:
        print(output.decode(), end="")


if __name__ == "__main__":
    main()
