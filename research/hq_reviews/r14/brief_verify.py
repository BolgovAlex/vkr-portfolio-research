"""Audit selected, already published summaries with the Python standard library."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
MONTH = "research/hq_reviews/r11/monthly_effects.csv"
ALLOC = "research/mop_dynamic_policy/reachable_guard_allocation_control/"
SOURCES = {
    MONTH:"4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac",
    ALLOC+"PROTOCOL.md":"f1ecfdab7000833ee65cc65cb6f9bbc0ff984be08f6d04e83498fd9265c5bb18",
    ALLOC+"result.json":"ecc8986166b4a8b723c867c749f67f1dc7979851f442fab6e5fba1c55dd1b5ad",
    "c4/c4-result.json":"6fe5d5d641b11e2f7dd7e8863a6ba607bb86bb7400510b7274f6138d5612b06b",
    "c4/independent-ledger.json":"1f6fa67e909065e83523921e86c600dae66d1ad0e124b426b2bf6ef46adf1a48",
    "t2_status.csv":"d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36",
}
CONTROLS = {
    "money_review.py":"876aadd12e4dbc3f99d5054478656c828741ea1562546d6e59db8a3bf8b545db",
    "BRIEF.md":"b2b5146aac2f8843e89326bd694c56362b8364a265bcfc849d8c900c84532dd3",
    "money_table.py":"4263e34ab4e68f0e82d9b55a9a85bc2d70b64b0dd270988647757361bf080de2",
    "weights.py":"689d125f94153b0d190285918b9b6b4d599208d4768092a21e0ea374fe870b3d",
    "weights_review.py":"e16ee088c359d431f58421492196f1d14f270f876a61d76d27d9a772ffff3517",
    "check_u5.py":"322d460f854978c6e53b5ff7f9c3458c451ffc39ebf979c286416d2c61dfd10d",
    "money_table.csv":"49c1321e101f1849958531b7bbda3ba38cb43b64f628d5886d581f1cbb564148",
    "weights.txt":"a615126aeb620f17af6fc9dff609783ce63b07804236c1801d489a9d15735949",
    "weights_review.txt":"e579f19ad2c2225378cc0ba74bee0f63c36895cdf6b4195f916c0215407886e0",
    "check_u5.txt":"ef7e3367fc70c96a9dae45145abea6a650b13dca2359fb8f83e501b1d1b5308a",
}


def checked(f,h):
    if not f.is_file() or f.is_symlink():
        raise ValueError(f.name)
    data = f.read_bytes()
    if sha256(data).hexdigest()!=h:
        raise ValueError("SHA-256 "+f.name)
    return data


def main():
    if sys.version_info<(3,10) or not __debug__:
        raise RuntimeError("Use python 3.10+ without -O")
    for rel,digest in {**SOURCES,**CONTROLS}.items():
        if not (ROOT/rel).resolve().is_relative_to(ROOT):
            raise ValueError(rel)
        checked(ROOT/rel,digest)
    runs = [
        ("money_table.py","money_table.csv",[MONTH,"c4","t2_status.csv"]),
        ("check_u5.py","check_u5.txt",["t2_status.csv"]),
        ("weights.py","weights.txt",[".","."]),
        ("weights_review.py","weights_review.txt",[".","."]),
    ]
    for name, result, args in runs:
        output = subprocess.check_output([sys.executable,"-I","-B",name,*args], cwd=ROOT, timeout=120)
        if output.replace(b"\r\n",b"\n") != checked(ROOT/result,CONTROLS[result]):
            raise ValueError("Output "+name)
        print("OK",name)
    subprocess.run([sys.executable,"-I","-B","money_review.py"],cwd=ROOT,timeout=120,check=True)
    print("Fixed development summaries only. No private ledger, holdout or engine replay.")


if __name__=="__main__":
    main()
