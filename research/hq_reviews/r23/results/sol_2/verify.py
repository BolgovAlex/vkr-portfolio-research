"""Штатная подготовка R23 и воспроизводимость по закрепленным байтам."""
import argparse
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
HQ = REPO / "research/hq_reviews/r23"
EXPECTED = {"fills.csv","ledger.csv","visible_ledger.csv","coverage.csv","status.json"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", "-C", REPO, *args])


def csv_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def lock_inputs():
    lock = json.loads((HERE / "inputs.json").read_bytes())
    require(lock["assignment_commit"] == "be13b4ece1eb43c83cd3712e0da86ad506f9b538" and lock["role"] == "sol_2",
            "assignment pin")
    for path, pin in lock["rules"].items():
        revision = lock["assignment_commit"]
        spec = f"{revision}:{path}"
        require((pin["revision"], pin["path"]) == (revision, path), f"input path {path}")
        require(git("rev-parse", spec).strip().decode() == pin["git_blob"], f"Git blob {path}")
        raw = git("show", spec)
        require(sha256(raw).hexdigest() == pin["sha256"] and raw == (REPO/path).read_bytes(), f"SHA-256 {path}")
    require(lock["archives"] == csv_rows(HQ/"sources.csv") and lock["prepared"] == csv_rows(HQ/"kit.csv"), "kit and source pins")
    require({r["symbol"] for r in lock["archives"]} == {r["symbol"] for r in lock["prepared"]} == {"AMZN","INTC","MSFT"},
            "three symbols")
    print("PASS R23 sources, kit and Git provenance", flush=True)
    return lock


def command(*args):
    return subprocess.run([sys.executable, "-I", "-S", "-B", *args], cwd=REPO, capture_output=True, text=True)


def report(proc, replacements):
    def strip_paths(value):
        for old, new in replacements:
            value = value.replace(str(old), new)
        return value.strip()
    return {"code":proc.returncode,"stdout":strip_paths(proc.stdout),"stderr":strip_paths(proc.stderr)}


def checked_symbol(source, kit, cache, directory):
    symbol = source["symbol"]
    archive = cache/f"{symbol}.zip"
    require(archive.is_file() and archive.stat().st_size == int(source["bytes"]) and sha(archive)==source["sha256"],
            f"{symbol}: archive pin")
    require({p.name for p in directory.iterdir()} == {"orders.csv","snapshots.jsonl"}, f"{symbol}: prepared files")
    require(sha(directory/"orders.csv")==kit["orders_sha256"] and sha(directory/"snapshots.jsonl")==kit["snapshots_sha256"],
            f"{symbol}: prepared SHA-256")


def stamp():
    return datetime.now(timezone.utc).isoformat()


def first(cache, destination, download):
    require(not destination.resolve().is_relative_to(REPO), "Нужна новая папка вне Git")
    destination.mkdir(parents=True)
    receipt = {"candidate_commit":git("rev-parse","HEAD").decode().strip(),"python":sys.version.split()[0],
               "started_at":stamp()}
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work)
        combined, prepared = scratch/"input", scratch/"full"
        combined.mkdir()
        redact = ((REPO,"<repo>"),(scratch,"<work>"),(cache,"<cache>"),(destination,"<attempt>"))
        try:
            lock = lock_inputs()
            prep_test = command(HQ/"test_prepare.py")
            receipt["test_prepare"] = report(prep_test, redact)
            require(prep_test.returncode == 0, "STOP штатного теста подготовки")
            flag = ["--download"] if download else []
            proc = command(HQ/"prepare.py", cache, prepared, *flag)
            receipt["prepare"] = report(proc, redact)
            kit = {r["symbol"]:r for r in lock["prepared"]}
            missing, attempts = [], []
            for src in lock["archives"]:
                symbol = src["symbol"]
                folder = prepared / symbol
                if not folder.is_dir():
                    dest = scratch / f"one_{symbol}"
                    one = command(HQ/"prepare.py", cache, dest, "--symbol", symbol, *flag)
                    attempts.append({"symbol":symbol, **report(one, redact)})
                    if one.returncode:
                        missing.append(symbol)
                        continue
                    folder = dest/symbol
                checked_symbol(src, kit[symbol], cache, folder)
                shutil.copytree(folder, combined/symbol)
            receipt["per_symbol_retries"] = attempts
            receipt["missing_symbols"] = missing
            run = command(HERE/"run.py", combined, destination/"output")
            receipt["run"] = report(run, redact)
            if (destination/"output/status.json").is_file():
                receipt["output_status"] = json.loads((destination/"output/status.json").read_bytes())
            receipt["status"] = "PASS" if not missing and run.returncode == 0 else "STOP"
        except (OSError,ValueError,TypeError,KeyError,subprocess.CalledProcessError) as exc:
            what = str(exc)
            for path, label in redact:
                what = what.replace(str(path), label)
            receipt.update(status="STOP",failure=what)
    receipt["ended_at"] = stamp()
    (destination/"attempt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True)+"\n",
                                           encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False))
    return receipt["status"] == "PASS"


def repeat(cache, published):
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work) / "attempt"
        passed = first(cache, scratch, False)
        reproduced = scratch/"output"
        require({p.name for p in reproduced.iterdir()} == {p.name for p in published.iterdir()} == EXPECTED,
                "Состав выхода")
        expected_status = json.loads((published/"status.json").read_bytes())["status"]
        require(passed == (expected_status == "PASS"), "Статус повтора")
        for path in sorted(reproduced.iterdir()):
            require(path.read_bytes() == (published/path.name).read_bytes(), f"Побайтный повтор {path.name}")
            print(f"PASS byte-identical {path.name} {sha(path)}")
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("first","repeat"))
    parser.add_argument("cache", type=Path)
    parser.add_argument("path", type=Path, help="Снаружи Git для first, каталог опубликованного вывода для repeat")
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    require(not args.download or args.mode == "first", "repeat использует уже закрепленный кеш")
    try:
        success = (first(args.cache.resolve(), args.path.resolve(), args.download) if args.mode=="first"
                   else repeat(args.cache.resolve(), args.path.resolve()))
    except (OSError,ValueError,KeyError) as exc:
        print(f"STOP: {exc}",file=sys.stderr)
        return 1
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
