"""Test the recorded S06 hashes by packing unchanged replayed NPY members."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import zipfile
import zlib


ROOT = Path(__file__).resolve().parents[2]
HISTORICAL = "a3bd1ec4bee7ec287fdae4e4d67590d4c9fd5c11"
HISTORICAL_SIZES = {
    "research/stages/s06/scenarios/example_joint_scenarios.npz": 2666403,
    "research/stages/s06/paths/example_paths.npz": 13258736,
}


@dataclass
class Compressor:
    binary: Path
    data: bytearray

    def compress(self, chunk):
        self.data.extend(chunk)
        return b""

    def flush(self):
        return subprocess.run(
            [str(self.binary)], input=self.data, check=True, stdout=subprocess.PIPE
        ).stdout


def packed(members, platform, binary=None):
    def inject(_type, _level):
        if binary is None:
            return zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
        return Compressor(binary, bytearray())

    container = BytesIO()
    with patch.object(zipfile, "_get_compressor", inject), ZipFile(container, "w") as archive:
        for filename, payload in members:
            info = ZipInfo(filename)
            info.compress_type = ZIP_DEFLATED
            info.create_system = platform
            with archive.open(info, "w", force_zip64=True) as member:
                member.write(payload)
    return container.getvalue()


def examine(item, source, binary, historical_size):
    data = source.read_bytes()
    digest = sha256(data).hexdigest()
    assert digest == item["matching_repeated_sha256"], source
    with ZipFile(BytesIO(data)) as archive:
        members = [(info.filename, archive.read(info)) for info in archive.infolist()]
    alternate_version = subprocess.check_output([binary, "--version"], text=True).strip()
    repacks = []
    for label, compressor in ((zlib.ZLIB_RUNTIME_VERSION, None), (alternate_version, binary)):
        for platform in (3, 0):
            candidate = packed(members, platform, compressor)
            checksum = sha256(candidate).hexdigest()
            if compressor is None and platform == 3:
                assert candidate == data, "Default round trip did not reproduce the replay archive"
            with ZipFile(BytesIO(candidate)) as archive:
                assert [(info.filename, archive.read(info)) for info in archive.infolist()] == members
            repacks.append({
                "zlib": label,
                "zip_create_system": platform,
                "bytes": len(candidate),
                "sha256": checksum,
                "matches_historical_sha256": checksum == item["expected_archived_sha256"],
            })
    return {
        "path": item["path"],
        "original": {"bytes": historical_size, "sha256": item["expected_archived_sha256"]},
        "members": [
            {"name": name, "npy_bytes": len(payload), "npy_sha256": sha256(payload).hexdigest()}
            for name, payload in members
        ],
        "repacks": repacks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=ROOT)
    parser.add_argument("--compressor", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    evidence = json.loads((args.repo / "research/frozen_market_replay/example_npz_availability.json").read_bytes())
    assert {item["path"] for item in evidence["paths"]} == set(HISTORICAL_SIZES)
    result = {
        "historical_receipts_ref": HISTORICAL,
        "default_deflate_settings": {"level": 6, "window_bits": -15, "memory_level": 8},
        "same_npy_payloads_used_for_all_repacks": True,
        "archives": [
            examine(item, args.repo / item["path"], args.compressor.resolve(), HISTORICAL_SIZES[item["path"]])
            for item in evidence["paths"]
        ],
    }
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
