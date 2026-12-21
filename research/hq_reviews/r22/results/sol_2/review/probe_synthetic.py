"""Independent assertions on the committed synthetic R22 intake."""
from fractions import Fraction as Q
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROLE = "research/hq_reviews/r22/results/sol_2"
JAN, FEB = "2020-01-31", "2020-02-03"


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def choose(rows, **terms):
    row, = (r for r in rows if all(r[x] == v for x,v in terms.items()))
    return row


def main():
    repo = Path(sys.argv[1]).resolve()
    sys.path[:0] = [str(repo/ROLE), str(repo)]
    # Uses the author's frozen input generator, not its checks or the ledger for the oracle
    import probes
    import packet_gate as gate
    seed = probes.frozen()
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        def trial(case, cash, **options):
            inp, out = root/(case+"-in"), root/(case+"-out")
            probes.prepare(inp, seed, cash=Q(cash), **options)
            p = subprocess.run([sys.executable,"-I","-B",repo/ROLE/"run.py",inp,out],
                               capture_output=True,text=True,cwd=repo)
            return inp, out, p
        for cash in ("50","105.031499"):
            _, out, proc = trial("cash-"+cash,cash)
            assert proc.returncode != 0
            d = json.loads((out/"diagnostic.json").read_bytes())
            assert d["status"] == "STOP"
            proof = [item for item in d["diagnostics"] if
                     item["key"].get("signal")==JAN and item.get("model")=="H"]
            assert len(proof)==1, d
            assert proof[0]["phase"]=="signal_reserve" and proof[0]["reason"]=="insufficient_cash_at_signal", proof
            assert Q(proof[0]["key"]["reserve_usd"])==Q("105.0315")
            assert Q(proof[0]["key"]["settled_usd"])==Q(cash)
            daily = read(out/"expected_daily.csv")
            assert len(daily)==68 and not any((r["book"],r["date"])==("H",FEB) for r in daily)
            print("PASS independent reserve STOP before payment",cash)
        endings = {}
        for pay in ("2020-02-02",FEB):
            inp,out,proc = trial(pay,"105.0315",pay_day=pay)
            assert proc.returncode==0, proc.stdout+proc.stderr
            row = choose(read(out/"expected_daily.csv"),book="H",date=FEB)
            cols = ("settled","unsettled","rights","equity","nav")
            values = tuple(Q(row[f"archive_{f}_usd"]) for f in cols)
            assert values == tuple(map(Q,("70","90.222925","7.25","105","272.472925"))), values
            endings[pay]=values
            checks = read(out/"packet_checks.csv")
            s = choose(checks,model="H",signal=JAN,phase="signal")
            e = choose(checks,model="H",execution=FEB,phase="execution")
            assert Q(s["settled_usd"]) == Q(s["reserve_usd"]) == Q("105.0315")
            assert Q(e["buy_spent_usd"]) == Q("105.0315")
            assert Q(e["sale_pending_usd"]) == Q("90.222925")
            assert Q(e["settled_usd"])==Q("105.0315")+(70 if pay != FEB else 0)
            print("PASS independent exact reserve and payment timing",pay)
        assert len(set(endings.values()))==1
        # The second cash guard should reject the same two legs if available execution cash
        # is below the buy debit, despite a sale accepted in the same execution packet.
        pack = ("H", JAN, FEB)
        def leg(name):
            return [r for r in read(inp/name) if tuple(r[c] for c in ("model","signal","execution"))==pack]
        quotes = {r["security_id"]:(r["active"]=="1",Q(r["mark_usd"]))
                  for r in read(inp/"marks.csv") if r["signal"]==JAN}
        closes = {r["security_id"]:(r["close_usd"],r["status"])
                  for r in read(inp/"closes.csv") if r["date"]==FEB}
        held = {r["security_id"]:int(r["held_at_signal"]) for r in leg("orders.csv") if int(r["held_at_signal"])>0}
        approved = gate.certify(pack,leg("packets.csv"),leg("orders.csv"),held,quotes,Q("105.0315"))
        try:
            gate.execution(approved,leg("fills.csv"),leg("expected_cost.csv"),closes,Q("105.031499"),held)
        except gate.ledger.Rejected as exc:
            assert exc.detail["reason"] == "insufficient_cash_before_execution", exc.detail
        else:
            raise AssertionError("current sale appeared to fund execution")
        print("PASS independent execution cash excludes same-session sale even at one microdollar shortage")


if __name__ == "__main__":
    main()
