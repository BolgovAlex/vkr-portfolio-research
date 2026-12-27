"""Общий календарь архивных стартов без запуска торговой программы"""
import csv
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/"r70"
YEARS = ("2019","2020","2021")
PAIRS = ("B-M","B-H","H-M")


def need(ok,*where):
    if not ok:
        raise ValueError(where)


def read(path):
    with path.open(newline="",encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write(out,filename,rows):
    with (out/filename).open("x",encoding="utf-8",newline="") as file:
        writer=csv.DictWriter(file,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(filename,len(rows))


def calendar():
    daily = read(OLD/"archive/daily.csv")
    intervals = read(OLD/"results/astra/output/segments.csv")
    grid = []
    for year in YEARS:
        dates = {}
        for m in "HBM":
            rows = [r for r in daily if (r["year"],r["model"])==(year,m)]
            labels = [r["date"] for r in rows]
            need(labels==sorted(set(labels)) and labels[0]==f"{int(year)-1}-12-31"
                 and labels[-1]==year+"-12-31",year,m,"dates")
            need(all(date.fromisoformat(day).year==int(year) for day in labels[1:]),"year")
            need(Decimal(rows[0]["nav_usd"])==100000,year,m,"initial")
            dates[m] = labels
        need(dates["H"]==dates["B"]==dates["M"],year,"common")
        order = dates["H"]
        previous = order[0]
        parts = [r for r in intervals if r["year"]==year]
        need(len(parts)==3*13,year,"count")
        for i in range(13):
            rows = [r for r in parts if int(r["i"])==i]
            need(sorted(r["pair"] for r in rows)==sorted(PAIRS),year,i,"pairs")
            cuts={(r["start"],r["end"],r["kind"],int(r["sessions"])) for r in rows}
            need(len(cuts)==1,year,i,"common")
            start,end,kind,n = cuts.pop()
            need(start==previous and order.index(end)-order.index(start)==n>0,year,i,"join")
            need((kind=="complete")==bool(0<i<12),year,i,"inner")
            grid.append(dict(year=year,i=i,kind=kind,start=start,end=end,sessions=n))
            previous = end
        need(previous==order[-1],year,"end")
    return grid


def packages(grid):
    rows = read(OLD/"results/sol_1/output/turnover.csv")
    columns = ("year","model","signal","execution","buy_usd","sell_usd","gross_usd","fees_usd",
               "nav_after_usd","pre_proxy_usd","strict_status")
    rows = [{k:r[k] for k in columns} for r in rows if r["version"]=="ARCHIVE"]
    expected = {(r["year"],m,r["end"]) for r in grid if r["i"]<12 for m in "HBM"}
    need(len(rows)==len(expected)==108 and
         {(r["year"],r["model"],r["execution"]) for r in rows}==expected,"packets")
    for r in rows:
        number = lambda k: Fraction(r[k+"_usd"])
        need(number("gross")==number("buy")+number("sell") and number("gross")>=0,"sum")
        need(number("pre_proxy")==number("nav_after")+number("fees")>0,"denominator")
    return sorted(rows,key=lambda r:(r["year"],r["model"],r["execution"]))


def main(out):
    grid=calendar()
    batch=packages(grid)
    out.mkdir()
    write(out,"periods.csv",grid)
    write(out,"batches.csv",batch)


if __name__=="__main__":
    main(Path(sys.argv[1]))
