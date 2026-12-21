"""Small independent black-box probes for the R22 ledger candidate."""
import csv
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROLE = "research/hq_reviews/r22/results/sol_2"
PACKAGE = ("model", "signal", "execution")
TRADE = (*PACKAGE, "security_id")
JAN, FEB = "2020-01-31", "2020-02-03"


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream)
        return r.fieldnames, list(r)


def mutate(folder, filename, edit):
    path = folder / filename
    fields, rows = read(path)
    changed = edit(rows)
    with path.open("w", encoding="utf-8", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(changed)


def run(repo, source, output):
    return subprocess.run([sys.executable,"-I","-B",repo/ROLE/"run.py",source,output],
                          capture_output=True,text=True,cwd=repo)


def item(row, fields):
    return tuple(row[c] for c in fields)


def keyed(path, fields):
    return {item(r,fields):r for r in read(path)[1]}


def prior(path, full):
    if not (path/"expected_daily.csv").exists():
        raise AssertionError("independent rows not published")
    before = keyed(path/"expected_daily.csv",("book","date"))
    want = keyed(full/"expected_daily.csv",("book","date"))
    before = {k:v for k,v in before.items() if k[1] <= JAN}
    want = {k:v for k,v in want.items() if k[1] <= JAN}
    assert before == want and len(before) == 66
    for name in ("state.csv", "holdings.csv", "planned_open_rights.csv"):
        assert (path/name).read_bytes() == (full/name).read_bytes(), name


def required_diagnostic(out, proc):
    assert proc.returncode != 0, proc.stdout
    report = json.loads((out/"diagnostic.json").read_bytes())
    assert report["status"] in ("STOP","UNKNOWN"), report
    diagnostics = report.get("diagnostics", [report])
    assert diagnostics and all("source" in d and "reason" in d for d in diagnostics)
    return report["status"], diagnostics


def check_reads(repo, prepared, out):
    # The candidate can load Python code and output but only the nine CSV from this input.
    script = """import json, os, runpy, sys
from pathlib import Path
import_roots = [Path(p).resolve() for p in (sys.base_prefix, sys.exec_prefix)]
target, src, dest = map(lambda x: Path(x).resolve(), sys.argv[1:])
allow = {"calendar.csv", "closes.csv", "events.csv", "expected_cost.csv", "fills.csv",
         "marks.csv", "orders.csv", "packets.csv", "planned_dates.csv"}
seen = set()
def hook(event,args):
    if event=="open":
        name, mode, flags = args
        if not isinstance(name,(str,bytes,Path)): return
        path = Path(os.fsdecode(name)).resolve()
        read = flags & os.O_ACCMODE != os.O_WRONLY
        if not read: return
        if path.parent == src and path.name in allow:
            seen.add(path.name)
        elif path.suffix not in (".py", ".pyc", ".so", ".dylib") and not any(
            root in path.parents for root in import_roots):
            raise PermissionError(f"unapproved read: {path.name}")
    elif event.startswith(("socket.", "subprocess.")):
        raise PermissionError(event)
sys.addaudithook(hook)
sys.argv = [str(target),str(src),str(dest)]
try:
    runpy.run_path(str(target),run_name="__main__")
except SystemExit as exc:
    if exc.code: raise
assert seen == allow, (allow-seen,seen-allow)
print("PASS nine input reads only")
"""
    proc = subprocess.run([sys.executable,"-I","-B","-c",script,repo/ROLE/"run.py",prepared,out],
                          capture_output=True,text=True,cwd=repo)
    assert proc.returncode == 0, proc.stdout+proc.stderr
    assert "PASS nine input reads only" in proc.stdout
    print("PASS isolated prefix reads exactly nine approved CSV and no control/full inputs")


def probe(repo, prepared, baseline):
    original = prepared/"full"
    full, prefix = baseline/"full", baseline/"prefix"
    pick = next(r for r in read(original/"fills.csv")[1]
                if r["model"]=="H" and r["execution"] == FEB and int(r["archived_fill"]) != 0)
    late = item(pick,TRADE)
    tgt = ("B",JAN,FEB)
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work)
        def scenario(name, edit, ok=False, check_prior=True):
            inp, out = scratch/(name+"-in"), scratch/(name+"-out")
            shutil.copytree(original,inp)
            edit(inp)
            proc = run(repo,inp,out)
            if ok:
                assert proc.returncode == 0, proc.stdout+proc.stderr
                for n in ("expected_daily.csv","state.csv","holdings.csv","planned_open_rights.csv","open_rights.csv"):
                    assert (out/n).read_bytes() == (full/n).read_bytes(), n
            else:
                status, diag = required_diagnostic(out,proc)
                print("PASS reject", name, status, diag[0]["reason"], flush=True)
                if check_prior: prior(out,full)
            return out
        def independent_final(out, failed_model):
            observed = keyed(out/"expected_daily.csv",("book","date"))
            want = keyed(full/"expected_daily.csv",("book","date"))
            assert observed == {k:v for k,v in want.items() if k != (failed_model,FEB)}
        def reverse(inp):
            for file in sorted(inp.glob("*.csv")):
                mutate(inp,file.name,lambda rows: rows[::-1])
        scenario("free_order", reverse, ok=True)
        print("PASS all nine CSV in reverse row order")
        def drop_all(inp):
            for name in ("packets.csv","orders.csv","fills.csv","expected_cost.csv"):
                mutate(inp,name,lambda rows: [r for r in rows if item(r,PACKAGE)!=tgt])
        independent_final(scenario("whole_package", drop_all), "B")
        def drop_pair(inp):
            for name in ("fills.csv","expected_cost.csv"):
                mutate(inp,name,lambda rows: [r for r in rows if item(r,TRADE)!=late])
        independent_final(scenario("coordinated_pair_loss", drop_pair), "H")
        def duplicate(inp):
            mutate(inp,"fills.csv",lambda rows: [*rows,next(r for r in rows if item(r,TRADE)==late)])
        independent_final(scenario("duplicate_late_fill",duplicate), "H")
        def wrong_key(inp):
            def rekey(rows):
                row=next(r for r in rows if item(r,TRADE)==late)
                row["security_id"] = "ZZ_SYN_EXTRA"
                return rows
            mutate(inp,"fills.csv",rekey)
        out = scenario("late_fill_bad_key",wrong_key)
        independent_final(out,"H")
        record = json.loads((out/"diagnostic.json").read_bytes())
        assert record["status"]=="STOP" and any(
            d["key"].get("security_id")=="ZZ_SYN_EXTRA" for d in record["diagnostics"]), record
        def wrong_amount(inp):
            def add_one(rows):
                row=next(r for r in rows if item(r,TRADE)==late)
                row["archived_fill"] = str(int(row["archived_fill"])+1)
                return rows
            mutate(inp,"fills.csv",add_one)
        independent_final(scenario("wrong_fill_same_key",wrong_amount), "H")
        def micro_fee(inp):
            def increment(rows):
                row=next(r for r in rows if item(r,TRADE)==late)
                row["commission_usd"] = str(Fraction(row["commission_usd"])+Fraction(1,10**6))
                return rows
            mutate(inp,"expected_cost.csv",increment)
        independent_final(scenario("micro_commission",micro_fee), "H")
        # Неведомая цена неактивного выхода затрагивает лишь книги с этим лотом
        exit_oid = "CUSIP.209115104"
        has_lot = {r["model"] for r in read(full/"holdings.csv")[1]
                   if r["signal"]==JAN and r["security_id"]==exit_oid and int(r["held_shares"])>0}
        assert has_lot == {"H","M"}, has_lot
        def erase_idle_quote(folder):
            def erase(rows):
                row=next(r for r in rows if r["signal"]==JAN and r["security_id"]==exit_oid)
                assert row["active"] == "0"
                row["mark_usd"] = ""
                return rows
            mutate(folder,"marks.csv",erase)
        affected = scenario("exit_price_book_scope", erase_idle_quote, check_prior=False)
        after = keyed(affected/"state.csv",("model","signal"))
        assert set(k[0] for k in after if k[1]==JAN)=={"B"}, after.keys()
        completed = keyed(affected/"expected_daily.csv",("book","date"))
        want = keyed(full/"expected_daily.csv",("book","date"))
        assert ("B",FEB) in completed and completed["B",FEB]==want["B",FEB]
        print("PASS unknown inactive exit price does not stop independent B")
        decoy = scratch/"prefix-decoy"
        shutil.copytree(prepared/"prefix",decoy)
        for name in ("changes.csv","holdings.csv","state.csv","expected_daily.csv","control.csv"):
            (decoy/name).write_text("deliberately unauthorised\n",encoding="utf-8")
        check_reads(repo,decoy,scratch/"audit-out")
        assert (scratch/"audit-out"/"state.csv").read_bytes() == (prefix/"state.csv").read_bytes()


if __name__ == "__main__":
    if len(sys.argv)!=4:
        raise SystemExit("Usage: probe_cli.py REPO PREPARED OUTPUT")
    probe(*(Path(s).resolve() for s in sys.argv[1:]))
