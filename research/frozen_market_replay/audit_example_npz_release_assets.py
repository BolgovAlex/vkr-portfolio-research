"""Look for the two pinned S06 example files in the exact GitHub release assets."""

from argparse import ArgumentParser
from hashlib import file_digest
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
INVENTORY = HERE / "example_npz_git_history.json"
RESULT = HERE / "example_npz_release_assets.json"


def list_npz(archive, expected_by_digest, prefix=""):
    entries = len(archive.infolist())
    nested = 0
    candidates = []
    for item in archive.infolist():
        if item.is_dir():
            continue
        name = PurePosixPath(item.filename)
        full_name = prefix + item.filename
        if name.suffix.lower() == ".zip":
            nested += 1
            with ZipFile(BytesIO(archive.read(item))) as child:
                child_entries, child_nested, child_candidates = list_npz(
                    child, expected_by_digest, full_name + "!/"
                )
            entries += child_entries
            nested += child_nested
            candidates.extend(child_candidates)
        if name.suffix.lower() == ".npz":
            with archive.open(item) as source:
                digest = file_digest(source, "sha256").hexdigest()
            candidates.append({
                "path": full_name,
                "sha256": digest,
                "matches_expected_example": expected_by_digest.get(digest),
            })
    return entries, nested, candidates


def scan(directory_list):
    audit = json.loads(INVENTORY.read_text())
    expected = {
        PurePosixPath(row["path"]).name: row["expected_archived_sha256"]
        for row in audit["paths"]
    }
    expected_by_digest = {digest: name for name, digest in expected.items()}
    releases = audit["release_assets"]
    assets = releases["checked_local_central_directories"] + releases["unchecked_assets"]
    reports = []
    for asset in assets:
        name = asset["name"]
        expected_sha = asset.get("sha256") or asset["sha256_from_github_metadata"]
        path = next((folder / name for folder in directory_list if (folder / name).is_file()), None)
        if path is None:
            raise FileNotFoundError(f"Missing release asset: {name}")
        with path.open("rb") as source:
            digest = file_digest(source, "sha256").hexdigest()
        if path.stat().st_size != asset["size_bytes"] or digest != expected_sha:
            raise ValueError(f"Length or SHA-256 differs for release asset: {name}")
        with ZipFile(path) as archive:
            root_entries = len(archive.infolist())
            total_entries, nested, candidates = list_npz(archive, expected_by_digest)
        reports.append({
            "release": asset["tag"],
            "name": name,
            "download_url": asset["download_url"],
            "bytes": path.stat().st_size,
            "sha256": digest,
            "root_entries": root_entries,
            "entries_including_nested_zips": total_entries,
            "nested_zip_count": nested,
            "npz_entries": candidates,
        })
    return {
        "scope": "Exact listed release assets, including nested .zip central directories and .npz entries",
        "expected_examples": expected,
        "assets": reports,
        "matched_pinned_files": sorted({
            item["sha256"] for report in reports for item in report["npz_entries"]
            if item["matches_expected_example"]
        }),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--asset-dir", type=Path, nargs="+", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = json.dumps(scan(args.asset_dir), indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if RESULT.read_bytes() != body.encode():
            raise SystemExit("Stored NPZ release asset report differs")
        print("Exact release asset and nested ZIP scan passed")
    else:
        print(body, end="")


if __name__ == "__main__":
    main()
