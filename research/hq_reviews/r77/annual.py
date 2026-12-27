"""Сопоставление завершенных исходов М04 без восстановления отсутствующих наблюдений"""
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
START = 100_000 * 10**6
MISSING = "UNKNOWN"


def usd(micro):
    return format(D(micro)/10**6, ".6f")


def log_bp(num,den):
    with localcontext() as ctx:
        ctx.prec = 65
        return format((D(num)/den).ln()*10_000, ".6f")


def close(row):
    if row["status"] == "REQUIRED_EXIT" and not row["terminal_micro"]:
        return None
    if (row["status"] != "COMPLETE" or row["last_verified"] != "2020-12-30"
            or row["signals"] != "12" or row["sessions"] != "252"
            or row["last_nav_micro"] != row["terminal_micro"]):
        raise ValueError((row["regime"],row["model"]))
    return int(row["terminal_micro"])


def write(path,rows):
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def next_close(row,calendar):
    count = int(row["sessions"])
    if not 0 < count <= len(calendar) or calendar[count-1]["date"] != row["last_verified"]:
        raise ValueError("coverage")
    if row["status"] == "COMPLETE":
        return "NONE",""
    if count == len(calendar) or calendar[count]["signal"] != calendar[count-1]["signal"]:
        raise ValueError("no following session in current signal")
    return "NEXT_DAILY_CLOSE",calendar[count]["date"]


def main(out):
    with (HERE.parent/"r71/layout/sessions.csv").open(newline="", encoding="utf-8") as stream:
        calendar = list(csv.DictReader(stream))
    if len(calendar)!=252 or sorted(set(r["date"] for r in calendar)) != [r["date"] for r in calendar]:
        raise ValueError("calendar")
    with (HERE/"m04/paths.csv").open(newline="", encoding="utf-8") as stream:
        rows = [r for r in csv.DictReader(stream) if r["stage"]=="year"]
    end = {(r["regime"],r["model"]):close(r) for r in rows}
    if len(end)!=9 or len(rows)!=9:
        raise ValueError("coverage")
    books,pairs = [],[]
    for r in rows:
        mode,m = r["regime"],r["model"]
        value = end[mode,m]
        operation,day = next_close(r,calendar)
        dd = Fraction(r["observed_drawdown_bp"])
        books.append(dict(regime=mode,weight=r["weight"],model=m,status=r["status"],
                          last_verified=r["last_verified"],sessions=r["sessions"],
                          first_unverified_operation=operation,first_unverified_date=day,
                          start_usd=usd(START),
                          terminal_usd=usd(value) if value is not None else MISSING,
                          gain_usd=usd(value-START) if value is not None else MISSING,
                          log_growth_bp=log_bp(value,START) if value is not None else MISSING,
                          loss_usd=usd(START-value) if value is not None else MISSING,
                          observed_drawdown_bp=format(D(dd.numerator)/dd.denominator,".6f")))
    for mode in "012":
        for name in ("B-M","H-M","B-H"):
            a,b = (end[mode,m] for m in name.split("-"))
            both = a is not None and b is not None
            pairs.append(dict(regime=mode,pair=name,
                              gain_difference_usd=usd(a-b) if both else MISSING,
                              log_difference_bp=log_bp(a,b) if both else MISSING,
                              loss_difference_usd=usd(b-a) if both else MISSING))
    out.mkdir()
    write(out/"outcomes.csv",books)
    write(out/"paired.csv",pairs)


if __name__=="__main__":
    main(Path(sys.argv[1]))
