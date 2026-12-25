"""Одна сборка R33 Astra, только фиксированные количества с 03.02 до 28.02"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))


def table(rows, text):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k:text(v) for k,v in row.items()})
    return buf.getvalue().encode()


def calculate(root, status):
    from research.hq_reviews.r33.results.astra import source as s, attribution as a
    s.check(root == s.ROOT, "repository root")
    s.audit()
    dates, symbols = s.schedule()
    books = {m:s.opening(m, dates) for m in s.MODELS}
    segment = a.collect(books, symbols, dates, s.february.documents())
    status["last_confirmed_date"] = s.LAST
    issues, totals, timing = {}, {}, {}
    for model, book in books.items():
        issues[model], totals[model], timing[model] = a.by_issue(book, symbols, segment)
    pairs = [row for left,right in a.PAIRS for row in a.compare(left, right, issues, totals)]
    tables = {"attribution.csv":[r for m in s.MODELS for r in issues[m].values()],
              "pairs.csv":pairs, "books.csv":list(totals.values()), "timing.csv":list(timing.values())}
    status.update(opening=s.FIRST, through=s.LAST, sessions_after_opening=len(dates)-1,
                  prices=len(dates)*len(symbols), events=sum(int(r["source_records"]) for r in dates),
                  books=len(books), issues=len(symbols), pairs=len(a.PAIRS), log_bp_decimals=12)
    return {name:table(rows, s.ledger.text) for name,rows in tables.items()}


def run(root, out):
    out.mkdir()
    status = dict(scope="US_DEVELOPMENT_FIXED_HOLDINGS", authorization="NOT_GRANTED", searches=0, new_trades=0,
                  annual_paths=0, actual_credit="UNKNOWN", cash_available="UNKNOWN", actual_execution="UNKNOWN",
                  submission="STOP", last_confirmed_date=None)
    try:
        files = calculate(root, status)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ArithmeticError, csv.Error) as exc:
        status.update(status=getattr(exc, "status", "STOP"), reason=getattr(exc, "reason", type(exc).__name__),
                      last_confirmed_date=getattr(exc, "last_confirmed", status["last_confirmed_date"]))
    else:
        for name, raw in files.items():
            (out / name).write_bytes(raw)
        status.update(status="PASS", sha256={k:sha256(v).hexdigest() for k,v in files.items()})
    (out / "result.json").write_text(json.dumps(status, sort_keys=True, indent=2, ensure_ascii=False)+"\n",
                                     encoding="utf-8")
    print(status["status"], status["last_confirmed_date"], status.get("reason", ""))
    return {"PASS":0, "STOP":2, "UNKNOWN":3}[status["status"]]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
