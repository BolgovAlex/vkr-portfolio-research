"""Перенос и проверка записей третьей версии без численного вызова"""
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


def exports(folder, path, result):
    # Отчетные таблицы сверяются с журналом каждого пути, в том числе при одинаковой ошибке
    ledger = annual.p.role("sol_2")
    tables = ledger.components().journal
    with TemporaryDirectory() as tmp:
        target = Path(tmp)/path
        copy = tables.Journal(target,path)
        copy.file.write_bytes((folder/"journal.jsonl").read_bytes())
        ledger.write_custody(copy,tables)
        copy.finish(result)
        for file in sorted(target.rglob("*")):
            if file.is_file() and file.name not in ("status.json","journal.jsonl"):
                name = str(file.relative_to(target))
                require((folder/name).read_bytes()==file.read_bytes(),path+"/EXPORT/"+name)
    if result["status"]=="OK":
        for name,count in (("rights",756),("settlement",756),("packets",36)):
            require(len(verified.read(folder/(name+".json")))==count,path+"/SIZE/"+name)


def prefix_status(record, errors):
    bad = record.get("blocked",{})
    if errors:
        path,error = errors[0]
        require(len(errors)==1 and record["status"]=="STOP" and
                bad==dict(kind="ValueError",detail=error) and
                (path=="zero" or "zero" not in record["last_common"]),"PREFIX_STOP")
    else:
        require(not bad.get("detail","").startswith("PREFIX/"),"PREFIX_FALSE_STOP")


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
        errors = []
        paths = {path for path in ("nominal","zero") if (root/(path+"_result.json")).exists()}
        require(set(status["last_common"])==paths,"PATHS")
        for path,last in status["last_common"].items():
            exports(root/path,path,verified.read(root/(path+"_result.json")))
            if last:
                check = prefix_check.compare(root/path,last)
                require(verified.read(root/(path+"_prefix.json"))==check,"PREFIX")
                error = prefix_check.failure(path,check)
                if error:
                    errors.append((path,error))
                    if path=="nominal":
                        require(not (root/"zero").exists() and not (root/"zero_commands").exists(),
                                "PREFIX_AFTER_STOP")
                print(path,check)
        prefix_status(status,errors)
        for entry in root.glob("*_commands/*/before.json"):
            ticket = json.loads(entry.read_bytes())["ticket"]
            work = root/ticket["path"]/"tasks"/f'{ticket["slot"]:02d}-{ticket["model"]}-{ticket["date"]}'
            lock = g.lock_program(ticket["model"])
            require(set(lock)==set(ticket["files"]),"FILES")
            for name,dig in ticket["files"].items():
                require(lock[name] in (None,dig) and g.digest(work/name)==dig,"INPUT/"+name)


if __name__=="__main__":
    audit(Path(sys.argv[1]))
