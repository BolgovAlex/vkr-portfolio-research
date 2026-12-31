"""Собрать локальный отчет из публикуемых таблиц и демонстрации"""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def build(dest):
    stats = read(dest / "history.json")
    rows = []
    for a, b in zip(
        (dest / "signals.jsonl").read_text(encoding="utf-8").splitlines(),
        (dest / "after.jsonl").read_text(encoding="utf-8").splitlines(),
        strict=True,
    ):
        p, q = json.loads(a), json.loads(b)
        if (p["day"], p["book"]) != (q["day"], q["book"]):
            raise ValueError("Разные даты")
        d, t, z = p["decision"], p["trades_in_weights"], q["after"]
        u = z["independent_entry"]
        part = None
        if u["status"] == "CONDITIONAL":
            r = u["claims"]
            part = [
                u["entry_session"],
                u["positive"],
                u["zero"],
                u["missing"],
                r["elapsed"],
                r["pending"],
                r["unknown"],
                u["common_session"],
                u["censored"],
            ]
        rows.append(
            [
                p["day"],
                p["book"],
                p["prior"],
                d["eligible"],
                d["positive"],
                t["buys"],
                t["sells"],
                d["reason"],
                z["end"],
                z["phase"],
                z["substitution"],
                part,
            ]
        )
    data = read(HERE.parent / "results/sol_1/output/demo.json")
    day1, day2 = data["steps"]
    steps = [
        day1["before"],
        day1["after_entitlement"],
        day1["after"],
        day2["before"],
        day2["after_credit"],
        day2["after"],
    ]
    sample = [
        [
            x[k]
            for k in (
                "stock_usd",
                "cash_usd",
                "pending_sales_usd",
                "rights_usd",
                "nav_usd",
            )
        ]
        for x in steps
    ]
    payload = json.dumps(
        dict(rows=rows, stats=stats, sample=sample),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    html = (HERE / "viewer.html").read_text(encoding="utf-8")
    (dest / "report.html").write_text(
        html.replace("/*DATA*/null", payload), encoding="utf-8"
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]))
