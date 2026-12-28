"""Offline transfer checks; no fitting, signals or portfolio evaluation."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HANDOFF = ROOT / "research/received/2026-11-17_data_handoff/extracted/VKR_Handoff_2026"


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--components", action="store_true", help="Replay A/B tests in temporary copies")
    parser.add_argument("--snapshot", action="store_true", help="Verify the unchanged initial GitHub snapshot")
    parser.add_argument("--external-required", action="store_true", help="Require both large release archives locally")
    parser.add_argument("--output", type=Path, help="Optional JSON report destination")
    args = parser.parse_args()
    errors, checks = [], []

    def check(path: Path, size: int, sha256: str, label: str):
        if not path.is_file():
            errors.append({"path": label, "reason": "missing"})
        elif path.stat().st_size != size or digest(path) != sha256:
            errors.append({"path": label, "reason": "size or SHA-256 mismatch"})
        else:
            checks.append(label)

    pilot = ROOT / "data/pilot_us_stocks"
    for entry in read_json(pilot / "manifest.json")["files"]:
        check(pilot / entry["file"], entry["bytes"], entry["sha256"], "pilot/" + entry["file"])

    handoff = read_json(HANDOFF / "FILE_MANIFEST.json")
    for entry in handoff["package_files"]:
        rel = Path(entry["path"])
        if rel.is_absolute() or ".." in rel.parts:
            errors.append({"path": str(rel), "reason": "unsafe manifest path"})
        else:
            check(HANDOFF / rel, entry["bytes"], entry["sha256"], "handoff/" + rel.as_posix())

    external_absent = []
    for entry in read_json(ROOT / "research/contracts/external_assets.json")["assets"]:
        path = ROOT / entry["local_path"]
        if not path.is_file() and not args.external_required:
            external_absent.append(entry["name"])
        else:
            check(path, entry["bytes"], entry["sha256"], "external/" + entry["name"])

    if args.snapshot:
        for entry in read_json(ROOT / "archive/history/github_snapshot_manifest.json")["files"]:
            path = ROOT / entry["path"]
            if (not path.exists() and path.parent == ROOT
                    and path.name.startswith("VKR_") and path.suffix == ".html"):
                path = ROOT / "archive/origins/html_20261112_13" / path.name
            check(path, entry["bytes"], entry["sha256"], "snapshot/" + entry["path"])

    components = []
    if args.components:
        for label in ("A", "B"):
            source = ROOT / "archive/components" / label
            with tempfile.TemporaryDirectory(prefix="vkr-component-") as temp:
                work = Path(temp) / label
                shutil.copytree(source, work, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
                result = subprocess.run(
                    [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                    cwd=work, capture_output=True, text=True, encoding="utf8", errors="replace",
                )
                match = re.search(r"Ran (\d+) tests?", result.stderr)
                components.append({"component": label, "tests": int(match[1]) if match else None,
                                   "exit_code": result.returncode})
                if result.returncode:
                    errors.append({"component": label, "reason": "test failure", "log": result.stdout + result.stderr})

    report = {
        "status": "passed" if not errors else "failed", "verified_files": len(checks),
        "external_archives_not_downloaded": external_absent,
        "components": components, "errors": errors,
        "scope": "Transfer integrity and optional existing synthetic component tests; not a market backtest or research admission",
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
