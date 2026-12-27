"""Вход опыта М04. Статическая проверка доступна отдельно от однократного старта"""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]
sys.path.insert(0,str(HQ/"r76/m04"))
from frames_common import g, require, checked, service
import controller
import preflight
import permission


def checklist():
    report = preflight.static()
    report["versions"] = preflight.files()
    report["environment"] = g.probe.environment()
    report["project"] = permission.ID
    report["source_lock"] = g.digest(permission.HERE/"lock.sha256")
    report["runtime"] = g.ENGINE
    require(not permission.START.exists() and not permission.GRANT.exists(),"NOT_PREPARATION")
    return report


def risk(totals):
    terminal = totals["terminal_micro"]
    reason = totals["reason"]
    require(reason in ("DONE","TIME_STOP","GLOBAL_STOP"),"STATUS")
    require(len(totals["entries"])==126,"GRID")
    granted = reason!="GLOBAL_STOP"
    if not granted:
        require(all(v==[None]*3 for v in terminal.values()),"EXCLUDED")
    summary = checked(service("r75","astra"),dict(op="annual_risk",
                      terminal_micro=terminal,valid_common=granted),"OK" if granted else "STOP")
    if granted:
        prior = service("r74","astra")
        for model in "HBM":
            ref = checked(prior,dict(op="loss_limit",terminal_micro=terminal[model]))
            for name in ("var95_micro","es95_micro","verdict","missing_mass"):
                require(summary["books"][model][name]==ref[name],"RISK/"+model+"/"+name)
    return summary


def main(args):
    require(sys.flags.isolated==1 and sys.dont_write_bytecode,"PYTHON_FLAGS")
    if args==["--check"]:
        print(json.dumps(checklist(),sort_keys=True,ensure_ascii=False))
        return 0
    require(len(args)==2 and args[0]=="--consume","CHECK_OR_CONSUME")
    target = Path(args[1])
    require(permission.GRANT.is_file(),"NOT_GRANTED")
    result = controller.launch(target)
    totals = json.loads((target/"totals.json").read_bytes())
    require(totals["reason"]==result,"OUTCOME")
    summary = risk(totals)
    g.persist(target/"risk.json",summary)
    print(json.dumps(dict(status=result,detail=totals["detail"],usage=totals["usage"],
                          risk=summary["status"]),sort_keys=True,ensure_ascii=False))
    return 0 if result=="DONE" else 1


if __name__=="__main__":
    sys.exit(main(sys.argv[1:]))
