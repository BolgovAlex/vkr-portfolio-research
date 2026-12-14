"""Reproduce the exact and machine comparisons. Only synthetic inputs."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import band
from pinned import checked, HERE


def run(script, *args):
    data = subprocess.check_output([sys.executable, "-B", str(script.resolve()), *args])
    return data.replace(b"\r\n", b"\n")


def separate(output):
    content, resources = output.rsplit(b"resources ", 1)
    seconds, peak = resources.split()
    assert float(seconds) > 0 and int(peak) > 0
    return content, (seconds.decode(), peak.decode())


def main(quick):
    if not __debug__:
        raise RuntimeError("Run without -O")
    if (HERE / "SHA256SUMS").is_file():
        for line in (HERE / "SHA256SUMS").read_text().splitlines():
            h, name = line.split()
            assert sha256((HERE.parent / name).read_bytes()).hexdigest() == h, name
        print("B7 SHA256SUMS OK")
    raw = checked()
    print("12 input hashes and Git blobs OK")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        hq = root / "probe_b7.py"
        hq.write_bytes(raw["../hq/probe_b7.py"])
        assert run(hq) == (HERE / "hq.log").read_bytes()
        assert band.check() == json.loads((HERE / "band.json").read_bytes())
        run(HERE / "test_radius.py")
        for stem in ("small", "multiple"):
            assert run(HERE / (stem+".py")) == (HERE / (stem+".log")).read_bytes()
        print("HQ, band, radius, small packages and multiple buckets OK")
        if quick:
            return
        target = root / "large"
        content, generation = separate(run(HERE / "generate.py", str(target)))
        assert content == (HERE / "generate.log").read_bytes()
        content, evaluation = separate(run(HERE / "large.py", str(target)))
        result = json.loads(content)
        expected = json.loads((HERE / "large.json").read_bytes())
        assert type(result["unit"]) is type(expected["unit"]) is int
        # Private pickle size can differ across Python versions.
        assert result.pop("spool_bytes") > 0 and expected.pop("spool_bytes") > 0
        assert result == expected
        print("complete large audit OK", result["rows"])
        print("resources (seconds, peak bytes)", generation, evaluation)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="skip the large calculation")
    main(parser.parse_args().quick)
