"""Два ориентира с отдельными журналами. Запуск только по опубликованному допуску"""
import gzip
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import gate as g


def paths(path,model):
    key = path+"_"+model
    return (g.RECORD/(key+".jsonl"),g.RECORD/(key+".json"))


def audit(rows,model,windows,proof):
    answer = g.via("r69/results/sol_2/journal").verify_two(model, windows,*rows)
    g.need(answer["status"]=="OK" and answer["common_records"]==264 and
           answer["last_common"]=="2020-12-30" and answer["account"]==proof["account"],
           ("JOURNAL",model,answer.get("issues")))
    return answer


def unpack(file):
    import json
    compressed = file.with_suffix(".jsonl.gz")
    g.need(file.is_file()!=compressed.is_file(),"COPY_"+file.name)
    raw = file.read_bytes() if file.is_file() else gzip.decompress(compressed.read_bytes())
    rows = [json.loads(s) for s in raw.splitlines()]
    g.need(raw==b"".join(g.canonical(row) for row in rows),"BYTES_"+file.name)
    return rows


def replay(folder,model):
    api = g.via("r69/results/sol_2/adapter")
    windows = api.calendar(api.pinned_manifest())
    arguments = []
    summaries = []
    for path in ("nominal","zero"):
        file,source = paths(path,model)
        rows = unpack(folder/file.name)
        summary = g.read(folder/source.name)
        g.need(summary["status"]=="OK" and len(rows)==264 and summary["decisions"]==12 and
               summary["transitions"]==252 and summary["model"]==model,"INCOMPLETE_"+file.name)
        deps = [r["response"]["joint"]["dependency"] for r in rows if "joint" in r["response"]]
        g.need(len(deps)==3 and deps==summary["dependencies"],"DEPENDENCIES")
        g.need([r for r in rows if r["kind"]=="session"][-1]["response"]["advance"]["account"]==
               summary["account"],"FINAL_ACCOUNT")
        arguments.extend((rows,summary["journal_sha256"]))
        summaries.append(summary)
    answer = audit(arguments,model,windows,summaries[0])
    g.need(arguments[0]==arguments[2] and summaries[0]==summaries[1],"ZERO")
    return arguments[0],answer


def timed(operation):
    def checked(*args):
        g.enabled()
        value = operation(*args)
        g.enabled()
        return value
    return checked


def persist(file,row):
    if row["kind"]!="stop":
        g.enabled()
    g.append(file,row)


def execute():
    started = g.occupy()
    g.RECORD.mkdir()
    status = dict(trial=g.TRIAL,start=started,attempts=1,optimizer=0,status="STOP",steps=[],
                  decisions=0,transitions=0)
    try:
        for path,model in g.ANNUAL:
            g.enabled()
            item = dict(path=path,model=model,decisions=0,transitions=0,accepted=0)
            status["steps"].append(item)
            feed = g.via("r69/feed").Feed(path)
            s1 = g.via("r67/results/sol_1/adapter")
            s2 = g.via("r69/results/sol_2/adapter")
            s3 = g.via("r69/results/sol_3/adapter")
            s4 = g.via("r69/results/sol_4/adapter")
            journal,receipt = paths(path,model)
            with journal.open("xb") as file:
                def decision(request):
                    g.enabled()
                    i = item["decisions"]
                    g.need(i<12 and status["decisions"]<48 and request["model"]==model and
                           request["signal"]==feed.windows[i]["signal"],"DECISIONS")
                    item["decisions"] += 1
                    status["decisions"] += 1
                    return s1.process(request)

                def inputs(signal,day):
                    g.enabled()
                    i = item["transitions"]
                    g.need(i<252 and status["transitions"]<1008 and item.get("saved")==signal and
                           day==feed.days[i] and feed.signals[day]==signal,"SESSIONS")
                    item["transitions"] += 1
                    status["transitions"] += 1
                    return feed.inputs(signal,day)

                def save(row):
                    persist(file,row)
                    if row["kind"]=="decision":
                        item["saved"] = row["signal"]
                    elif row["kind"]=="session":
                        item["accepted"] += 1
                        item["last_close"] = row["date"]

                g.enabled()
                result = s2.drive(model,feed.windows,timed(feed.at_signal),timed(inputs),timed(decision),
                                  timed(s3.process),timed(s4.process),timed(s3.prepare),timed(s4.prepare),save)
            g.save(receipt,result)
            item["status"] = result["status"]
            g.need(item["status"]=="OK" and (item["decisions"],item["accepted"])==(12,252),
                   (model,path,result.get("issues")))
            # На одном пути проверяем каждую копию до перехода к следующему счету
            rows = unpack(journal)
            tip = result["journal_sha256"]
            timed(audit)((rows,tip,rows,tip),model,feed.windows,result)
            if path=="zero":
                verified = timed(replay)(g.RECORD,model)[1]
                g.save(g.RECORD/("audit_"+model+".json"),verified)
        g.need(status["decisions"]==48 and status["transitions"]==1008,"BUDGET")
        g.enabled()
        status["status"] = "COMPLETE"
    except Exception as exc:
        status["cause"] = [type(exc).__name__,str(exc)[:240]]
        raise
    finally:
        g.save(g.RECORD/"status.json",status)
    print("COMPLETE",status["decisions"],status["transitions"])


if __name__=="__main__":
    if sys.argv[1:]==["--preflight"]:
        g.validate()
        print("MATCH program, 12 signals, 252 sessions, 3 conditional pairs in two paths. 0 decisions")
    elif sys.argv[1:]==["--execute"]:
        execute()
    else:
        raise SystemExit("use --preflight or authorized --execute")
