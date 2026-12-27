"""Перенос и проверка записей второй версии без численного вызова"""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import annual
import audit_annual as verified
import evidence
from annual import prefix_check, require, g, auth


def audit(pack):
    require(verified.annual is annual and verified.g is g and verified.auth is auth, "VERIFIER")
    verified.audit(pack)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/"restored"
        evidence.restore(pack,root)
        status = verified.read(root/"attempt.json")
        pins = verified.read(HERE/"annual_inputs.json")
        for name,value in pins["code"].items():
            require(g.digest(HERE/name)==value,"CODE/"+name)
        for path,last in status["last_common"].items():
            if last:
                check = prefix_check.compare(root/path,last)
                require(verified.read(root/(path+"_prefix.json"))==check,"PREFIX")
                print(path,check)
        for entry in root.glob("*_commands/*/before.json"):
            ticket = json.loads(entry.read_bytes())["ticket"]
            work = root/ticket["path"]/"tasks"/f'{ticket["slot"]:02d}-{ticket["model"]}-{ticket["date"]}'
            lock = g.lock_program(ticket["model"])
            require(set(lock)==set(ticket["files"]),"FILES")
            for name,dig in ticket["files"].items():
                require(lock[name] in (None,dig) and g.digest(work/name)==dig,"INPUT/"+name)


if __name__=="__main__":
    audit(Path(sys.argv[1]))
