"""Проверка сертификатов Келли и отказов на копиях результатов, без поиска"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

inputs, output = map(Path, sys.argv[1:])
def invoke(src, dst, code):
    cmd = [sys.executable, "-I", "-B", str(Path(__file__).with_name("audit_math.py")), str(src), str(dst)]
    result = subprocess.run(cmd, capture_output=True, check=False, text=True)
    if result.returncode != code:
        raise RuntimeError((str(src), result.returncode, result.stdout, result.stderr))
    return json.loads(result.stdout)

ok, rejected = [], []
for group in ("H_2019-12-31","B_2019-12-31","H_2020-01-31","B_2020-01-31"):
    src = inputs / group
    good = invoke(src, output / group, 0)
    ok.extend(good["systems"])
    proof = (output / group / 'proof.json').read_text(encoding="utf-8")
    keys = ['missing','matrix','face','lambda','alpha','beta','inverse' if group.startswith('H') else 'dual_window']
    for key in keys:
        certs = json.loads(proof)
        p = certs[0]
        if key == 'missing':
            del certs[0]
        elif key == 'matrix':
            p["matrix_sha256"] = "0"*64
        elif key == 'face':
            p["face"][p["face"].index('zero')] = 'cap+'
        elif key == 'lambda':
            p[key] = ['-1','-1']
        elif key in ('alpha','beta'):
            idx = next(i for i, pair in enumerate(p[key]) if pair[0] != '0' and pair[0] != 0)
            p[key][idx] = ['-1','-1']
        elif key == 'inverse':
            p[key][0] = ['0'] * len(p[key][0])
        else:
            p[key] = ['-1','1']
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'proof.json').write_text(json.dumps(certs), encoding="utf-8")
            status = invoke(src, Path(tmp), 3 if key == 'missing' else 2)
            rejected.append(dict(group=group, change=key, **status))
print(json.dumps(dict(systems=len(ok), reasons=rejected,
                      min_G_lower=min(float(v["min_G_lower"]) for v in ok),
                      min_margin_lower=min(float(v["min_margin_lower"]) for v in ok),
                      max_inclusion_ratio_upper=max(float(v["inclusion_ratio_upper"]) for v in ok)),
                 sort_keys=True, indent=2))
