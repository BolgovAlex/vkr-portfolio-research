"""Один автономный путь до указанного горизонта. Нет собственного права старта"""
from copy import deepcopy
import json
from frames_common import Layer, Missing, g, require
from frames import Tape


def read(file):
    return json.loads(file.read_bytes())


def identity(model, window):
    # Номер только внутри исходного календаря H, B, M, режим отсутствует
    return 3*(window-1) + "HBM".index(model) + 1


def decision(layer, owner, row, data, account, home):
    model = row["model"]
    fields = dict(path="nominal", slot=identity(model,int(row["window"])),
                  date=row["signal"], model=model)
    request = dict(op="decision",account=deepcopy(account),**fields)
    records = {}
    def save(event):
        kind = event["kind"]
        g.persist(home/(kind+".json"),event)
        records[kind] = event
    def execute(ticket):
        return owner.command(row,ticket,home,fields["slot"])
    response = g.DECISION.process(request,data,home/"decision",execute,save)
    if owner.stop=="TIME_STOP":
        require(response["status"]!="OK" and "decision_stop" in records
                and records["decision_stop"]["phase"]=="execute","INCONSISTENT_CLOCK")
        owner.check_exit()
    require(response["status"]=="OK" and request["account"]==account, "UNCERTIFIED_PACKET")
    require(set(records)=={"decision_ticket","decision_receipt","decision_verified","decision_packet"},
            "DECISION_TRACE")
    layer.account.checked_packet(response,account,row["signal"]+"/PACKET")
    require(records["decision_packet"]["packet"]==response,"PACKET_PROVENANCE")
    owner.attest(row)
    owner.check_exit()
    return dict(kind="decision",signal=row["signal"],date=row["signal"],
                payload=dict(account=deepcopy(account),stage=records["decision_ticket"]["stage"],
                             verification=records["decision_verified"]["verification"],
                             packet=response))


def mismatch(layer, folder, identity, days, rows):
    regime,stage,model = identity
    actual = dict(regime=regime,stage=stage,model=model,rows=rows)
    g.persist(folder/"cut.json",actual)
    if stage=="year":
        other = folder.parent/(regime+"_prefix_"+model)/"cut.json"
        # Этот файл читается только после сохранения своих первых 22 закрытий
        report = layer.call("r75","sol_2",op="compare_prefix",model=model,regime=regime,
                            dates=days[:22],prefix=read(other),year_start=read(folder/"cut.json"))
        require(report["equal"] is True and report["rows"]==24, "PREFIX_MISMATCH")
        g.persist(folder/"comparison.json",report)


def run(owner, identity, group, folder):
    regime,stage,model = identity
    owner.check_path(identity,group)
    layer = Layer()
    tape = Tape(regime,model,stage)
    require([r["signal"] for r in group]==list(tape.splits),"ORDER")
    account = layer.account.empty_account(model,group[0]["signal"])
    folder.mkdir()
    g.persist(folder/"initial.json",account)
    count, audit, closed = 0,[],False
    def store(kind,folder,data):
        g.persist(folder/(kind+".json"),data)
        if not closed:
            audit.append(deepcopy(data))
    def local(reason,evidence):
        if stage=="year" and not closed:
            raise ValueError("PREFIX_LOST")
        report = layer.call("r74","sol_2",op="continuation",stage=stage,completed=count,outcome=reason)
        require(report["action"]=="LOCAL_STOP" and report["skip_year"]==(stage=="prefix")
                and report["retain_complete"] is True,"NOT_LOCAL")
        g.persist(folder/"local.json",dict(status="UNKNOWN", reason=reason, evidence=evidence,
                                         completed=count, last_verified=account["date"],
                                         blocked_at=when, terminal_micro=None))
        owner.abandon(identity,reason)
        return None
    for entry in group:
        owner.deadline()
        signal = when = entry["signal"]
        days = tape.splits[signal]
        require(days[0]==entry["execution"] and days[-1]==entry["end"]
                and len(days)==int(entry["transitions"]) and signal==account["date"],"DATE")
        if entry["window"]=="3":
            require(closed, "PREFIX_UNCHECKED")
        home = folder/("signal_"+signal)
        home.mkdir()
        trace = []
        frame,scale,proj,assumption = tape.frame(signal,signal)
        require(not assumption,"SIGNAL_WITH_PAIR")
        try:
            scoped = layer.before(frame,deepcopy(account),scale,proj,trace.append)
        except Missing as error:
            g.persist(home/"marks.json",trace)
            return local("DEPENDENT_UNKNOWN",error.args[0])
        g.persist(home/"marks.json",trace)
        order = decision(layer,owner,entry,scoped,account,home)
        store("decision_row",home,order)
        package = order["payload"]["packet"]["orders"]
        for when in days:
            owner.deadline()
            orders = deepcopy(package) if when==days[0] else []
            frame,scale,proj,offer = tape.frame(signal,when)
            trace = []
            folder_day = home/when
            folder_day.mkdir()
            try:
                reply = layer.close(frame,(signal,when),deepcopy(account),orders,scale,proj,offer,trace.append)
            except Missing as error:
                g.persist(folder_day/"source.json",trace)
                return local("DEPENDENT_UNKNOWN",error.args[0])
            g.persist(folder_day/"source.json",trace)
            payload = {k:reply[k] for k in ("income","market","advance")}
            record = dict(kind="session",signal=signal,date=when,payload=dict(orders=orders,**payload))
            store("row",folder_day,record)
            count += 1
            account = payload["advance"]["account"]
            blocked = layer.account.blocked_next(payload["advance"],when)
            exits = payload["advance"]["unfilled_exits"]
            require((blocked is not None)==bool(exits),"INCONSISTENT_EXIT")
            if exits:
                actual = [r["security_id"] for r in payload["market"]["fills"]
                          if r["required_exit"] and not r["filled"] and r["change"]<0]
                require(sorted(actual)==exits,"EXIT_EVIDENCE")
                return local("REQUIRED_EXIT",exits)
            if count==22:
                require(len(audit)==24 and when=="2020-02-03","PREFIX_LENGTH")
                mismatch(layer,folder,identity,tape.days,audit)
                closed = True
                audit.clear()
    check = layer.call("r74","sol_2",op="continuation",stage=stage,completed=count,outcome="OK")
    require(check["action"]=="ACCEPT" and closed and count==(22 if stage=="prefix" else 252)
            and account["date"]==tape.limit, "INCOMPLETE")
    owner.deadline()
    g.persist(folder/"end.json",dict(model=model,stage=stage,regime=regime,
                                   completed=count,account=account))
    return account["nav_micro"] if stage=="year" else None
