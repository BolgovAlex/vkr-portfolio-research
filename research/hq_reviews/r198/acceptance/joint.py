"""Разбор девяти уже закрытых учебных путей"""

import argparse, csv, io, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r185 import feed as previous
from r198 import feed
from r198.feed import require
from r198.acceptance.app import analyze, reconcile, render


def assemble():
    summary, stages, tests = [], [], []
    for key, s in feed.cases():
        r = analyze(s)
        ref = previous.closed(*key.split("/"))["close"]["result"]
        reconcile(r, ref)
        b = r["bridge"]
        w = r["witnesses"]
        a = r["rotation"]
        f = r["liquidity"]["stages"]["DONE"]
        summary.append(
            dict(
                key=key,
                hold=b["nav"]["HOLD"],
                sales=b["nav"]["SALES"],
                done=b["nav"]["DONE"],
                hold_delta=b["hold_delta"],
                step_delta=b["account_delta"],
                sales_delta=b["sales_delta"],
                buys_delta=b["buys_delta"],
                **{
                    name: a[name]
                    for name in (
                        "common",
                        "selection",
                        "gross",
                        "fee",
                        "slippage",
                        "net",
                    )
                },
                cash=f["cash"],
                claims=f["claims"],
                shortage=f["recovery"]["residual"],
                **{name: w[name].get("count") for name in ("flip", "caps", "exit")},
            )
        )
        for label in feed.STAGES:
            for time in ("mark", "close"):
                p = r["limits"]["stages"][label][time]
                stages.append(
                    dict(
                        key=key,
                        stage=label,
                        time=time,
                        nav=p["nav"],
                        equity=p["equity"],
                        margin10=p["margin10"],
                        margin80=p["margin80"],
                        caps=p["caps_ok"],
                        largest=" ".join(p["largest"]),
                        inactive=" ".join(p["inactive"]),
                    )
                )
        for name, v in w.items():
            tests.append(
                dict(
                    key=key,
                    test=name,
                    status=v["status"],
                    count=v.get("count"),
                    missing=" ".join(
                        f"{n}={q}" for n, q in sorted(v.get("missing", {}).items())
                    ),
                    net=v.get("net"),
                    caps=v.get("caps"),
                    exits=v.get("exits"),
                    close_margin10=v.get("close_margin10"),
                    close_inactive=" ".join(v.get("close_inactive", [])),
                )
            )
    require(len(summary) == 9 and len(stages) == 54 and len(tests) == 45, "число путей")
    return dict(summary=summary, stages=stages, witnesses=tests)


def build():
    from r198.acceptance.figure import chart

    tables = assemble()
    files = {f"{k}.csv": csv_bytes(rows) for k, rows in tables.items()}
    files["decisions.svg"] = chart(tables)
    files["example.txt"] = (
        render(analyze(dict(feed.cases())["B/full"])) + "\n"
    ).encode()
    return files


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    target = parser.parse_args().out
    files = build()
    if target:
        target.mkdir()
    for name, value in files.items():
        if target:
            (target / name).write_bytes(value)
        else:
            require((HERE / "output" / name).read_bytes() == value, name)
    if not target:
        print("MATCH R198", len(files), "files, 9 paths, 54 valuations, 45 checks")
