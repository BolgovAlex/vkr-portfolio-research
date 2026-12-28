"""Verify or restore research input archives without using vendor APIs."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
REGISTER = ROOT / "research/contracts/portable_inputs.json"
ARCHIVES = ROOT / "data/external_archives"


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return digest(stream)


def destination(name):
    path = PurePosixPath(name)
    eligibility = "research/stage_close/s02/local/eligibility.parquet"
    if (not path.parts or path.is_absolute()
            or (path.parts[0] != ".research_work" and name != eligibility)):
        raise ValueError(f"Unexpected archive member: {name}")
    if any(part in (".", "..") or ":" in part or "\\" in part for part in path.parts):
        raise ValueError(f"Unsafe archive member: {name}")
    result = ROOT.joinpath(*path.parts)
    if not result.resolve().is_relative_to(ROOT):
        raise ValueError(f"Archive path leaves checkout: {name}")
    return result


def check_or_restore(asset, archive_dir, restore):
    path = archive_dir / asset["name"]
    if not path.is_file():
        raise FileNotFoundError(f"{path.name}: {asset['url']}")
    if path.stat().st_size != asset["bytes"] or file_digest(path) != asset["sha256"]:
        raise ValueError(f"Archive integrity mismatch: {path.name}")
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) != asset["members"] or len({item.filename.casefold() for item in entries}) != len(entries):
            raise ValueError(f"Unexpected member count or duplicate names: {path.name}")
        paths = [(entry, destination(entry.filename)) for entry in entries]
        conflicts = []
        for entry, target in paths:
            if target.exists():
                with archive.open(entry) as stream:
                    if not target.is_file() or file_digest(target) != digest(stream):
                        conflicts.append(entry.filename)
        if conflicts:
            raise ValueError(f"Existing files differ: {', '.join(conflicts)}")
        if restore:
            for entry, target in paths:
                if target.is_file():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=target.parent) as temp:
                    scratch = Path(temp) / "member"
                    with archive.open(entry) as source, scratch.open("wb") as output:
                        shutil.copyfileobj(source, output)
                    scratch.rename(target)
        print(f"{path.name}: verified {len(paths)} files" + (" and restored" if restore else ""))


def check_long_history():
    receipt = json.loads((ROOT / "research/data_coverage_1990/manifest.json").read_text(encoding="utf-8"))
    for item in receipt["inputs"]:
        if item["path"].startswith(".research_work/"):
            path = ROOT / item["path"]
            if not path.is_file():
                raise FileNotFoundError(item["path"])
            if path.stat().st_size != item["bytes"] or file_digest(path) != item["sha256"]:
                raise ValueError(f"Long-history input mismatch: {item['path']}")
            print(f"{item['path']}: verified")


def assemble_parts(asset, archive_dir):
    target = archive_dir / asset["name"]
    if target.exists():
        return
    with tempfile.TemporaryDirectory(dir=archive_dir) as temp:
        assembled = Path(temp) / target.name
        with assembled.open("wb") as output:
            for part in asset["parts"]:
                source = archive_dir / part["name"]
                if not source.is_file():
                    raise FileNotFoundError(f"{part['name']}: {asset['url']}")
                if source.stat().st_size != part["bytes"] or file_digest(source) != part["sha256"]:
                    raise ValueError(f"Archive part integrity mismatch: {source.name}")
                with source.open("rb") as stream:
                    shutil.copyfileobj(stream, output)
        if assembled.stat().st_size != asset["bytes"] or file_digest(assembled) != asset["sha256"]:
            raise ValueError(f"Combined archive integrity mismatch: {target.name}")
        assembled.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=ARCHIVES)
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--long-history", action="store_true")
    args = parser.parse_args()
    receipt = json.loads(REGISTER.read_text(encoding="utf-8"))
    if args.long_history:
        if args.restore:
            assemble_parts(receipt["long_history"], args.archive_dir)
            check_or_restore(receipt["long_history"], args.archive_dir, restore=True)
        check_long_history()
        return
    for asset in receipt["assets"]:
        check_or_restore(asset, args.archive_dir, args.restore)


if __name__ == "__main__":
    main()
