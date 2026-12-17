"""Offline integrity tests for paired_review.py. Run with the same three paths."""
from pathlib import Path
import tempfile
import shutil
import subprocess
import sys
import hashlib

BASE, SOL, U4 = map(Path, sys.argv[1:])
script = Path(__file__).with_name("paired_review.py")
if hashlib.sha256(script.read_bytes()).hexdigest() != "172f526e168bffb3354ab00d8ee66f4a7a0b91353d806aad26b82a8208723ab8":
    raise ValueError("Script digest mismatch")
cap = "research/algorithm_growth/annual_joint_caps/"
sol = "research/algorithm_growth/m05_t2_r12/evidence/"
files = [*( (BASE,cap+p) for p in ("protocol.json","paths.json.gz","transfer/protocol.json","transfer/paths.json.gz")),
         (SOL,sol+"t2_status.csv"), (SOL,sol+"independent-review.json"),
         (SOL,"research/algorithm_growth/m05_t1_r10/evidence/independent-review.json"),
         (U4,"M05_U4/nine.json")]
with tempfile.TemporaryDirectory(dir=".") as scratch:
    dest = Path(scratch)
    for src, name in files:
        target = dest/name
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src/name,target)
    for _, name in files:
        target = dest/name
        good = target.read_bytes()
        target.write_bytes(bytes([good[0]^1])+good[1:])
        res = subprocess.run([sys.executable,"-I","-B",str(script),dest,dest,dest],capture_output=True,timeout=30)
        if res.returncode == 0 or res.stdout or b'ValueError: SHA-256' not in res.stderr:
            raise ValueError(name)
        target.write_bytes(good)
        print("rejected", name)
    out = subprocess.check_output([sys.executable,"-I","-B",str(script),dest,dest,dest],timeout=30)
    if hashlib.sha256(out.replace(b"\r\n",b"\n")).hexdigest() != "260d786fb9576d9a5de05907406c34e43f7504bae172d8f4dcc4038a0bd29f79":
        raise ValueError("Reference output mismatch")
    print("PASS 8 rejected mutations, clean output matched")
