"""Совместная проверка принятых входов, без запусков численного поиска"""
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import join_cases as cases
from join_cases import b, probe, require, read, encode, R60


def load():
    spec = spec_from_file_location("r60_hq_account",R60/"sol_2/adapter.py")
    adapter = module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter


def start_checks(mod):
    slots = read(R60.parent.parent/"r59/kit/schedule.json")
    require(slots == b.kit.schedule() and len(slots)==72 and
            {s["authorization"] for s in slots} == {"NOT_GRANTED"}, "SCHEDULE")
    rows = []
    for path in ("nominal","zero"):
        data = b.Data(path)
        for slot in [s for s in slots if s["path"] == path][:3]:
            model = slot["model"]
            request = dict(op="decision",path=path,slot=slot["slot"],date=slot["signal"],
                           model=model,account=b.kit.start(model))
            original = deepcopy(request)
            saved = []
            with TemporaryDirectory() as tmp:
                result = mod.process(request,data,Path(tmp)/"work",None,saved.append)
            require(result["status"]=="STOP" and original==request and
                    [s["kind"] for s in saved]==["decision_ticket","decision_stop"] and
                    saved[1]["phase"]=="execute" and saved[0]["request"]==original and
                    "NOT_GRANTED" in result["issues"][0]["reason"],"EARLY_STOP")
            ticket = saved[0]["ticket"]
            require(ticket["decision_sha256"]==mod.digest(original) and ticket["request_sha256"]==
                    mod.digest(read(R60.parent.parent/"r59/kit"/(model+"_2019-12-31.json"))),"FIRST_INPUT")
            rows.append(dict(path=path,slot=slot["slot"],model=model,stage=ticket["request_sha256"],
                             files=ticket["manifest_sha256"],ticket=ticket["task_id"],
                             decision="STOP",authorization=slot["authorization"],commands=0))
    require(len({r["ticket"] for r in rows})==6 and len({r["stage"] for r in rows})==3 and
            len({r["files"] for r in rows})==3,"INDEPENDENT_KEYS")
    return rows


class SyntheticData:
    path = "nominal"

    def __init__(self, model):
        self.job,self.expected,_ = probe.case(model)
        self.packet = cases.packet_input(self.job,self.expected)
        self.services = b.Services()

    def inputs(self, account):
        require(account == self.packet["account"],"SYN_ACCOUNT")
        return deepcopy(self.job)

    def portfolio(self, account, targets):
        require(account == self.packet["account"],"SYN_ACCOUNT")
        return self.services.call(dict(self.packet,targets=targets))


def replay_case(mod, model, number, plan, success):
    data = SyntheticData(model)
    call = dict(op="decision",path=data.path,slot=100+number,model=model,
                date=data.job["date"],account=data.packet["account"])
    saved = []
    with TemporaryDirectory() as tmp:
        work = Path(tmp)/"work"
        def restore(ticket):
            require(success and saved[0]["ticket"]==ticket and ticket["files"]==plan["files"] and
                    ticket["argv"]==plan["argv"] and ticket["cwd"]==str(work.resolve()),"REPLAY_TICKET")
            name = "evidence" if model=="M" else "out"
            shutil.copytree(probe.RECORD/model/name,work/name)
            return dict(status="OK",**{k:ticket[k] for k in mod.RECEIPT_FIELDS})
        result = mod.process(call,data,work,restore if success else None,saved.append)
        require(saved[0]["kind"] == "decision_ticket" and saved[0]["stage"]==data.job and
                saved[0]["ticket"]["files"]==plan["files"],"SYN_INPUT")
        if success:
            require(result["status"]=="OK" and encode(result["targets"])==encode(data.expected)
                    and [r["kind"] for r in saved] == ["decision_"+s for s in
                        ("ticket","receipt","verified","packet")],"SYN_PIPELINE")
            b.load("sol_2").checked_packet(result,call["account"],"SYNTHETIC/"+model)
            control = data.services.call(data.packet)
            require(all(result[field]==control[field] for field in ("orders","reserve_micro")), "CASH")
        else:
            require(result["status"]=="STOP" and saved[-1]["phase"]=="execute","NOT_GRANTED")
    return dict(model=model,scope="SYNTHETIC_ONLY",route="SAVED_PROOF" if success else "UP_TO_TICKET",
                ticket=saved[0]["ticket"]["task_id"],status=result["status"],
                orders=len(result["orders"]) if success else "UNKNOWN",
                reserve_micro=result.get("reserve_micro","UNKNOWN"),new_searches=0)


def main(out):
    require(probe.MANIFEST.read_text()==encode(probe.seal()),"INPUTS")
    b.c.pins()
    out.mkdir()
    cases.write_common(out)
    mod = load()
    cases.save(out,"first_inputs",start_checks(mod))
    states = {}
    if probe.RECORD.exists():
        probe.verify_saved()
        states = read(probe.RECORD/"summary.json")["states"]
    jobs = read(probe.MANIFEST)["jobs"]
    rows = [replay_case(mod,m,i,jobs[m],states.get(m)=="OK") for i,m in enumerate(probe.ROLES,1)]
    cases.save(out,"synthetic_route",rows)
    print("MATCH 6 initial tickets, 3 artificial jobs, 3 dated conditions, searches 0")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
