"""Первый запуск и побайтный повтор закрепленных расчетов R24"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inputs import ASSIGNMENT, HERE, HQ, REPO, pins, require

FILES = ("controls.csv", "ledger.csv", "status.json")


def git(*args):
    return subprocess.check_output(["git", "-C", REPO, *args])


def all_pins():
    spec = pins()
    prepared = {f"{HQ.relative_to(REPO)}/inputs/{name}": sha for name, sha in spec["prepared"].items()}
    prefix = HQ.parent.relative_to(REPO).as_posix()
    sources = {f"{prefix}/{name}": sha for name, sha in spec["sources_relative_to_hq_reviews"].items()}
    for path, want in (spec["protocol_and_manifests"] | prepared | sources).items():
        data = (REPO / path).read_bytes()
        require(sha256(data).hexdigest() == want and data == git("show", f"{ASSIGNMENT}:{path}"), f"pin:{path}")
    return len(prepared), len(sources)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def command(script, *args):
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", script, *args], cwd=REPO,
                          capture_output=True, text=True)
    return {
        "code": proc.returncode,
        "stdout": proc.stdout.replace(str(REPO), "<repo>").strip(),
        "stderr": proc.stderr.replace(str(REPO), "<repo>").strip(),
    }


def first(dest):
    require(not dest.resolve().is_relative_to(REPO), "Нужен новый выход вне Git")
    dest.mkdir(parents=True)
    receipt = {"candidate_commit": git("rev-parse", "HEAD").decode().strip(), "python": sys.version.split()[0],
               "started_at": timestamp(), "status": "STOP"}
    try:
        prepared, sources = all_pins()
        receipt["pins"] = {"prepared": prepared, "sources": sources}
        receipt["prepare"] = command(HQ / "prepare.py")
        receipt["test_prepare"] = command(HQ / "test_prepare.py")
        receipt["probes"] = command(HERE / "probes.py", "-v")
        output = dest / "output"
        run = command(HERE / "run.py", HQ / "inputs", output)
        receipt["run"] = {k: v.replace(str(dest), "<attempt>") if isinstance(v, str) else v for k, v in run.items()}
        if (output / "status.json").is_file():
            receipt["output_status"] = json.loads((output / "status.json").read_bytes())
            receipt["output_sha256"] = {name: sha256((output / name).read_bytes()).hexdigest() for name in FILES}
        require(all(receipt[k]["code"] == 0 for k in ("prepare", "test_prepare", "probes", "run")),
                "failed_check")
        receipt["status"] = "PASS"
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        receipt["failure"] = str(exc).replace(str(REPO), "<repo>").replace(str(dest), "<attempt>")
    receipt["ended_at"] = timestamp()
    (dest / "attempt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                       encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False))
    return receipt["status"] == "PASS"


def repeat(published):
    with tempfile.TemporaryDirectory() as work:
        dest = Path(work) / "attempt"
        passed = first(dest)
        output = dest / "output"
        require({p.name for p in published.iterdir()} == {p.name for p in output.iterdir()} == set(FILES), "file_set")
        require(passed == (json.loads((published / "status.json").read_bytes())["status"] == "PASS"), "run_status")
        for name in FILES:
            data = (output / name).read_bytes()
            require(data == (published / name).read_bytes(), f"output_mismatch:{name}")
            print(f"PASS byte-identical {name} {sha256(data).hexdigest()}")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("first", "repeat"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        passed = first(args.path) if args.mode == "first" else repeat(args.path)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    return int(not passed)


if __name__ == "__main__":
    sys.exit(main())
