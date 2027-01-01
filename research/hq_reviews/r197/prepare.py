"""Подготовить общий срез до передачи пяти ролям"""

import argparse, csv, io, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r194 import feed as previous
from r197 import feed as f


def build():
    books = previous.books()
    rows = []
    for h in f.HORIZONS:
        for i in range(len(f.YEARS) + 1 - h):
            j = i + h
            a, b = books["H"][i], books["H"][j]
            rows.append(
                dict(
                    years=str(h),
                    start=a.date,
                    end=b.date,
                    ready=str(b.ready - a.ready),
                    **{
                        name: f.ratio(
                            f.CAPITAL * books[name][j].nav / books[name][i].nav
                        )
                        for name in f.BOOKS
                    },
                )
            )
    f.decode(rows)
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=f.FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = build()
    if args.write:
        with f.FILE.open("xb") as file:
            file.write(data)
    f.require(f.FILE.read_bytes() == data, "общие оценки")
    print("calendar 1997-2018, 22 + 18 + 13, H B M E")
