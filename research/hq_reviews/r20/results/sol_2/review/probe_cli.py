"""Независимые пробы CLI на копиях пяти входов Sol 2."""
import csv
from fractions import Fraction as F
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile


sys.path.insert(0,str(Path(__file__).resolve().parent))
from independent import MODULE, NAMES, OUTPUTS, TRADE, reconstruct, rows, sources


END = "2020-02-03"
LAST_SIGNAL = "2020-01-31"
EXPECTED_DAILY = "expected_daily.csv"
C, U = 0, 1


def encode(table):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=table[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(table)
    return stream.getvalue().encode()


def with_table(original, name, mutate):
    changed = rows(original[name])
    mutate(changed)
    return original | {name: encode(changed)}


def read_result(file):
    return {(r["book"],r["date"]):tuple(F(r[x]) for x in OUTPUTS) for r in rows(file.read_bytes())}


def cli(repo, inputs, decoy=False, audit=False):
    """Проверяем публичную точку входа с произвольными путями и без эталона."""
    with tempfile.TemporaryDirectory() as d:
        scratch = Path(d)
        given = scratch / "входные строки"
        given.mkdir()
        for name,value in inputs.items():
            (given / name).write_bytes(value)
        if decoy:
            (given / EXPECTED_DAILY).write_text("decoy reference - deliberately invalid")
        out = scratch / "пробный выход"
        path = str(repo / MODULE / "run.py")
        if audit:
            wrapper = """import json, os, runpy, sys
entry, given, out = sys.argv[1:]
seen = set()
def note(event, args):
    if event == 'open':
        path, mode, flags = args
        if isinstance(path, str) and path.endswith('.csv') and (flags & os.O_ACCMODE)==os.O_RDONLY:
            seen.add(os.path.realpath(path))
sys.addaudithook(note)
sys.argv = [entry, given, out]
try:
    runpy.run_path(entry, run_name='__main__')
finally:
    print('READS', json.dumps(sorted(seen)))
"""
            args = ["-c", wrapper, path, str(given), str(out)]
        else:
            args = [path, str(given), str(out)]
        run = subprocess.run([sys.executable,"-I","-B",*args],cwd=scratch,capture_output=True,text=True)
        proof = run.stdout+"\n"+run.stderr
        if audit:
            accessed = next(s[6:] for s in run.stdout.splitlines() if s.startswith("READS "))
            assert set(json.loads(accessed)) == {str((given / n).resolve()) for n in NAMES}, proof
        result = out / EXPECTED_DAILY
        diagnoses = ""
        if out.is_dir():
            for child in out.iterdir():
                if child.suffix in (".json",".csv",".txt",".log") and child.name != EXPECTED_DAILY:
                    diagnoses += child.read_text() + "\n"
        return run.returncode, read_result(result) if result.is_file() else None, proof + diagnoses


def accepted(repo, files):
    code, table, diagnostic = cli(repo, files)
    assert code == 0 and table is not None, diagnostic
    return table


def rejected(repo, files, status, *tokens):
    code, table, diagnostic = cli(repo, files)
    assert code != 0 and table is None, (code, diagnostic)
    assert status in diagnostic, diagnostic
    assert all(t in diagnostic for t in tokens), (tokens, diagnostic)


def only_delta(baseline, new, change):
    assert baseline.keys() == new.keys()
    for key in baseline:
        effect = tuple(a-b for a,b in zip(new[key],baseline[key]))
        assert effect == change(*key), (key, effect, change(*key))


def first_h_cost(row):
    return row["model"]=="H" and row["execution"]=="2020-01-02" and row["security_id"]=="CUSIP.209115104"


def first_h_dividend(row):
    return row["model"]=="H" and row["origin"]=="2020-01-06" and row["security_id"]=="CUSIP.256677105"


def main(repo):
    raw = sources(repo, NAMES)
    baseline, _ = reconstruct(raw)
    code, actual, diagnostic = cli(repo, raw, decoy=True, audit=True)
    assert code==0 and actual==baseline, diagnostic
    print("PASS 5 exact CSV reads, decoy expected_daily ignored, 69 valuations")

    x=F(1,3)
    fee_up = with_table(raw, "expected_cost.csv", lambda tbl:[
        r.update(commission_usd=str(F(r["commission_usd"])+x)) for r in tbl if first_h_cost(r)])
    only_delta(baseline,accepted(repo,fee_up),lambda book,day:
               (-x,0,0,0,-x) if book=="H" and day>="2020-01-02" else (0,0,0,0,0))
    print("PASS substitute Terra A positive fraction: cash and NAV, no changes to other books")

    sell = next(r for r in rows(raw["archive_fills.csv"]) if r["model"]=="H"
                and r["execution"]==END and int(r["archived_fill"])<0)
    fee_sale = with_table(raw, "expected_cost.csv", lambda tbl:[
        r.update(commission_usd=str(F(r["commission_usd"])+x)) for r in tbl
        if all(r[k]==sell[k] for k in TRADE)])
    only_delta(baseline,accepted(repo,fee_sale),lambda book,day:
               (0,-x,0,0,-x) if (book,day)==("H",END) else (0,0,0,0,0))
    print("PASS substitute positive sale fee: unsettled and NAV only")

    x=F(1,7)
    ex,pay="2020-01-06","2020-01-21"
    right_up = with_table(raw,"expected_events.csv",lambda tbl:[
        r.update(amount_usd=str(F(r["amount_usd"])+x)) for r in tbl if first_h_dividend(r)])
    only_delta(baseline,accepted(repo,right_up),lambda book,day:(
        x if day>=pay else 0,0,x if ex<=day<pay else 0,0,x if day>=ex else 0)
        if book=="H" else (0,0,0,0,0))
    print("PASS substitute Terra B exact fraction: entitlement then cash, NAV changes once")

    missing_cost = with_table(raw,"expected_cost.csv",lambda tbl:tbl.__setitem__(slice(None),
                              [r for r in tbl if not first_h_cost(r)]))
    rejected(repo,missing_cost,"UNKNOWN","expected_cost.csv","CUSIP.209115104","2020-01-02")
    print("PASS missing full-key fee is UNKNOWN")

    negative_cost = with_table(raw,"expected_cost.csv",lambda tbl:[
        r.update(commission_usd="-0.001") for r in tbl if first_h_cost(r)])
    rejected(repo,negative_cost,"STOP","expected_cost.csv","CUSIP.209115104")
    print("PASS rejects negative fee")

    dup_cost = with_table(raw,"expected_cost.csv",lambda tbl:tbl.append(tbl[0].copy()))
    rejected(repo,dup_cost,"STOP","expected_cost.csv",rows(raw["expected_cost.csv"])[0]["security_id"])
    print("PASS rejects duplicate full-key fee")

    sid = next(r for r in rows(raw["marks.csv"]) if r["book"]=="H" and r["date"]==END)["security_id"]
    def last_mark(row):
        return (row["book"],row["date"],row["security_id"]) == ("H",END,sid)
    no_mark = with_table(raw,"marks.csv",lambda tbl:tbl.__setitem__(slice(None),
                          [r for r in tbl if not last_mark(r)]))
    rejected(repo,no_mark,"UNKNOWN","marks.csv",END,sid)
    print("PASS held mark missing at final date, no carry-forward")

    up_mark = with_table(raw,"marks.csv",lambda tbl:[
        r.update(mark_usd=str(F(r["mark_usd"])+x)) for r in tbl if last_mark(r)])
    quantity = sum(F(r["archived_fill"]) for r in rows(raw["archive_fills.csv"])
                   if r["model"]=="H" and r["security_id"]==sid)
    assert quantity>0
    only_delta(baseline,accepted(repo,up_mark),lambda book,day:
               (0,0,0,x*quantity,x*quantity) if (book,day)==("H",END) else (0,0,0,0,0))
    print("PASS final price revision changes one date of one book only")

    event_file="expected_events.csv"
    missing_right = with_table(raw,event_file,lambda tbl:tbl.__setitem__(slice(None),[
        r for r in tbl if not (first_h_dividend(r) and r["type"]=="dividend_entitlement")]))
    rejected(repo,missing_right,"STOP",event_file,"CUSIP.256677105",pay)
    print("PASS payout without original claim rejected")

    repeated = with_table(raw,event_file,lambda tbl:tbl.append(dict(
        next(r for r in tbl if first_h_dividend(r) and r["type"]=="dividend_payment"),date="2020-01-22")))
    rejected(repo,repeated,"STOP",event_file,"CUSIP.256677105","2020-01-22")
    print("PASS second payout for same claim rejected across dates")

    def buy_can_only_spend(extra):
        book="H"
        buys = [r for r in rows(raw["archive_fills.csv"]) if r["model"]==book and r["execution"]==END
                and int(r["archived_fill"])>0]
        fees = {tuple(r[k] for k in TRADE):F(r["commission_usd"]) for r in rows(raw["expected_cost.csv"])}
        base = sum(F(r["archived_fill"])*F(r["fill_price_usd"])+fees[tuple(r[k] for k in TRADE)] for r in buys)
        available = baseline[book,LAST_SIGNAL][C]
        assert available >= base > 0
        first = buys[0]
        size = F(first["archived_fill"])
        new_price = F(first["fill_price_usd"])+(available+extra-base)/size
        assert new_price>0
        return with_table(raw,"archive_fills.csv",lambda tbl:[
            r.update(fill_price_usd=str(new_price)) for r in tbl if all(r[k]==first[k] for k in TRADE)])

    assert 0 < F("78.72") < baseline["H",END][U]
    rejected(repo,buy_can_only_spend(F("78.72")/2),"STOP",END,"H")
    print("PASS same-day dividend payout unavailable before purchases")
    rejected(repo,buy_can_only_spend(baseline["H",END][U]/2),"STOP",END,"H")
    print("PASS unsettled sale proceeds unavailable before purchases")

    ex2,pay2="2020-01-07","2020-01-23"
    reopened = with_table(raw,event_file,lambda tbl:tbl.extend(dict(model="H",date=day,
        security_id="CUSIP.256677105",type=kind,origin=ex2,amount_usd=str(x))
        for day,kind in ((ex2,"dividend_entitlement"),(pay2,"dividend_payment"))))
    only_delta(baseline,accepted(repo,reopened),lambda book,day:(
        x if day>=pay2 else 0,0,x if ex2<=day<pay2 else 0,0,x if day>=ex2 else 0)
        if book=="H" else (0,0,0,0,0))
    print("PASS two overlapping rights for one CUSIP distinguished by origin")

    pre_ex = sum(F(r["archived_fill"]) for r in rows(raw["archive_fills.csv"])
                 if r["model"]==sell["model"] and r["security_id"]==sell["security_id"] and r["execution"]<END)
    assert pre_ex>0 and pre_ex+F(sell["archived_fill"])==0
    sold_ex = with_table(raw,event_file,lambda tbl:tbl.append(dict(model="H",date=END,
        security_id=sell["security_id"],type="dividend_entitlement",origin=END,amount_usd=str(x))))
    only_delta(baseline,accepted(repo,sold_ex),lambda book,day:
               (0,0,x,0,x) if (book,day)==("H",END) else (0,0,0,0,0))
    print("PASS entitlement on full liquidation date based on previously held shares")
    missing_pair=("H",LAST_SIGNAL,END,"CUSIP.704326107")
    def remove_pair(table):
        table[:] = [r for r in table if tuple(r[k] for k in TRADE)!=missing_pair]
    pair_removed = with_table(with_table(raw,"archive_fills.csv",remove_pair),"expected_cost.csv",remove_pair)
    pair_output = accepted(repo,pair_removed)
    only_delta(baseline,pair_output,lambda book,day:
               (0,F("-86.534032"),0,F("86.56"),F("0.025968"))
               if (book,day)==("H",END) else (0,0,0,0,0))
    with tempfile.TemporaryDirectory() as d:
        folder=Path(d)
        table=[{"book":book,"date":day,**dict(zip(OUTPUTS,map(str,values)))}
               for (book,day),values in pair_output.items()]
        (folder / EXPECTED_DAILY).write_bytes(encode(table))
        role=repo / MODULE.parents[1] / "role.py"
        gate=subprocess.run([sys.executable,"-I","-S","-B",str(role),
                             "check","sol_2",str(folder)],capture_output=True,text=True,cwd=folder)
        assert gate.returncode!=0 and "2020-02-03" in gate.stderr, gate.stdout+gate.stderr
    print("PASS coherent omitted partial fill/fee pair is detected by separate reference check")
    print("PASS 16 independent CLI probes")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
