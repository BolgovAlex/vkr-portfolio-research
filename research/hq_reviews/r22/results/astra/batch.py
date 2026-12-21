"""Подготовленные входы, четыре изолированных запуска, без чтения контроля"""
import sys
import subprocess
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import GROUPS, HERE, TARGET, digest, encode, read_json, require, rows, table


def batch(source, out):
    out.mkdir()
    kit = read_json(HERE/"inputs.json")["kit_sha256"]
    received = {p.relative_to(source).as_posix(): digest(p.read_bytes())
                for p in sorted(source.rglob("*")) if p.is_file()}
    require(received == kit, ("astra",), "kit")
    (out/"kit.json").write_bytes(encode(received))
    results, codes, data = {}, [], []
    for group in GROUPS:
        name = "_".join(group)
        dest = out/name
        cmd = [sys.executable, "-I", "-B", str(HERE/"isolate.py"), str(source/name), str(dest)]
        child = subprocess.run(cmd, capture_output=True, text=True)
        print(child.stdout, end="", flush=True)
        if child.stderr:
            print(child.stderr, file=sys.stderr, end="")
        results[name] = dict(exit=child.returncode, log=child.stdout.splitlines(),
                             stderr=child.stderr.splitlines())
        codes.append(child.returncode)
        (out/"batch.json").write_bytes(encode(results))
        if not child.returncode:
            data.extend(rows(dest/"targets.csv", TARGET))
    if any(codes):
        return 2 if 2 in codes else 3
    keys = {(r["model"], r["signal"], r["security_id"]) for r in data}
    require(len(keys) == len(data), ("astra",), "duplicate target")
    (out/"targets.csv").write_bytes(table(TARGET, data))
    return 0


if __name__ == "__main__":
    sys.exit(batch(*map(Path, sys.argv[1:])))
