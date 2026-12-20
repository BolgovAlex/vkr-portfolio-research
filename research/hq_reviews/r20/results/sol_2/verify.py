"""Git-входы, проверка штаба и побайтный повтор Sol 2."""
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
HQ = "908fab4ccc6e0c4f2e26636b59968602659f3984"
PREFIX = "433362e8fea0d27babcfe911b8fc1ef291032bb1"
NAMES = {"calendar.csv", "archive_fills.csv", "marks.csv", "expected_cost.csv", "expected_events.csv"}
RESULT = "expected_daily.csv"
R20 = "research/hq_reviews/r20"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args])


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def verify_pins(root):
    lock = json.loads((HERE / "inputs.json").read_bytes())
    require((lock["assignment_commit"], lock["prefix_commit"], lock["role"]) == (HQ, PREFIX, "sol_2"),
            "Ревизии в описи")
    rules = {
        "assignment": f"{R20}/HQ_REVIEW_R20.md", "prefix_definition": f"{R20}/PREFIX.md",
        "role_cli": f"{R20}/role.py", "sources": f"{R20}/prefix_files.csv",
        "source_provenance": f"{R20}/prefix_inputs.json", "ROADMAP": "ROADMAP.md", "AGENTS": "AGENTS.md",
    }
    inputs = lock["inputs"]
    require(set(inputs) == NAMES and set(lock["reference"]) == {RESULT} and set(lock["rules"]) == set(rules),
            "Состав описи")
    files = {**inputs, **lock["reference"]}
    entries = [(p, PREFIX, f"{R20}/prefix/{name}") for name, p in files.items()]
    entries.extend((lock["rules"][name], HQ, path) for name, path in rules.items())
    for pin, revision, path in entries:
        require((pin["revision"], pin["path"]) == (revision, path), f"{path}: источник")
        spec = f"{revision}:{path}"
        source = git(root, "show", spec)
        require(git(root, "rev-parse", spec).strip().decode() == pin["git_blob"], f"{path}: Git blob")
        require(digest(source) == pin["sha256"], f"{path}: SHA-256 Git-байтов")
        require((root / path).read_bytes() == source, f"{path}: байты рабочей копии")
    print("PASS 5 входов, 1 эталон и 7 источников правил из Git", flush=True)


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def command(args, root):
    subprocess.run([sys.executable, *args], cwd=root, check=True)


def main():
    try:
        root = Path(git(HERE, "rev-parse", "--show-toplevel").decode().strip())
        verify_pins(root)
        cli = root / R20 / "role.py"
        with tempfile.TemporaryDirectory() as work:
            input_dir, output_dir = Path(work) / "in", Path(work) / "out"
            command(["-I", "-S", "-B", cli, "prepare", "sol_2", input_dir], root)
            require({p.name for p in input_dir.iterdir()} == NAMES, "Пять разрешенных файлов")
            command(["-I", "-B", HERE / "run.py", input_dir, output_dir], root)
            command(["-I", "-S", "-B", cli, "check", "sol_2", output_dir], root)
            produced = output_dir / RESULT
            require({p.name for p in output_dir.iterdir()} == {RESULT}, "Состав выходных файлов")
            require(produced.read_bytes() == (HERE / "output" / RESULT).read_bytes(), "Отличие от опубликованного CSV")
            fills = Counter(r["model"] for r in read_rows(input_dir / "archive_fills.csv"))
            marks = Counter(r["book"] for r in read_rows(input_dir / "marks.csv"))
            events = Counter(r["type"] for r in read_rows(input_dir / "expected_events.csv"))
            evaluations = Counter(r["book"] for r in read_rows(produced))
            require(fills == {"H": 24, "B": 20, "M": 23} and marks == {"H": 242, "B": 176, "M": 242},
                    "Охват исполнений и отметок")
            require(events == {"dividend_entitlement": 8, "dividend_payment": 5}, "Охват прав")
            require(evaluations == {"H": 23, "B": 23, "M": 23}, "69 дневных ключей")
            print("PASS 67 исполнений, 660 отметок, 8 начислений, 5 выплат и 69 оценок")
            print(f"PASS побайтный повтор {RESULT} {digest(produced.read_bytes())}")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
