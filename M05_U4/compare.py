"""Repeat only the risk-related controls from R12 after the U4 derivation."""
from pathlib import Path
import subprocess
import sys
import tempfile
from solve import pinned, check, ROOT, HERE, FOLDERS, U3, BASE, T1, HQ, archive, derive, render

def repeat():
    data = pinned()
    rows, fixed = archive(data)
    result = derive(rows, fixed)
    from solve import zero_checks
    result["minimum"] = zero_checks(rows, result)
    check(render(result) == (HERE / "result.json").read_bytes(), "run U4 first")
    with tempfile.TemporaryDirectory() as work:
        paths = {rev: Path(work) / name for rev, name in FOLDERS.items()}
        for (rev, path), blob in data.items():
            dest = paths[rev] / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob)
        base, u3, t1, hq = (paths[r] for r in (BASE, U3, T1, HQ))
        h, r = (hq / "research/hq_reviews" / name for name in ("r12", "r11"))
        jobs = [
            (h/"sign_probe.py", u3, t1), (h/"independent.py", base, u3, t1),
            (r/"t1_update.py", base, u3, t1), (r/"review/post.py", base, u3, t1),
            (u3/"M05_U3/solve.py", "--check"), (u3/"M05_U3/reviewer.py",),
            (u3/"M05_U3/mutations.py",),
        ]
        for n, job in enumerate(jobs):
            out = subprocess.check_output([sys.executable, "-B", *job], cwd=u3).replace(b"\r\n", b"\n")
            if n == 0:
                check((h/"controls.txt").read_bytes().startswith(out) and
                      out.endswith(b"PASS conditional boxes only\n"), "U4 part of controls.txt")
            elif n >= 3:
                name = ("hq.txt", "author.txt", "reviewer.txt", "negative.txt")[n-3]
                expect = (u3/"M05_U3"/name).read_bytes()
                if n == 5:
                    check(out.splitlines()[1:] == expect.splitlines()[1:], name)
                else:
                    check(out == expect, name)
            print(job[0].name, len(out.splitlines()), "lines", "OK")
            if n < 2:
                print(out.decode().strip())
    print("PASS R12 / U4, R11 / T1, U3")

if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    repeat()
