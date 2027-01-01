"""R204. Единая ведомость по шести ответам трех методов TEST"""

import argparse, csv, io, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r204 import feed
from r204.feed import require
from r204.acceptance import app
from r204.acceptance.figure import chart
from r204.results.astra.api import envelope
from r204.results.sol_1.api import constraints
from r204.results.sol_2.api import bridge
from r204.results.sol_3.api import cash
from r204.results.sol_4.api import execution, without_ticket


def reconcile(c):
    k = c["id"]
    a, s, t, u, w = envelope(c), constraints(c), bridge(c), cash(c), execution(c)
    z = without_ticket(app.anonymize(c))
    require(
        t["nav"] == c["nav"] == u["nav"]
        and t["reference"] - t["nav"] == a["actual"] == t["total"],
        k,
    )
    require(a["lo"] <= t["total"] <= a["hi"], k)
    for name in ("cash_start", "cash_end", "buy_debit", "credited", "earned"):
        require(u[name] == t[name], k + " " + name)
    require(
        t["claims_end"] == sum(u["claims_end"].values())
        and t["sale_receivable"] == u["sale_net"],
        k,
    )
    require(
        all(
            t[n] == s[n]
            for n in ("initial", "gate_effect", "protection", "breach10", "breach80")
        ),
        k,
    )
    require(
        all(w[n] == t[n] for n in ("fees", "execution", "protection", "response")), k
    )
    require(
        t["after_gate"] == w["combined"] == z["combined"]
        and z["execution"] == w["execution"],
        k,
    )
    for n in ("protection", "response"):
        require(z[n]["lo"] <= w[n] <= z[n]["hi"], k)
    return dict(
        **{
            name: t[name]
            for name in (
                "id",
                "start",
                "reference",
                "nav",
                "cash_end",
                "claims_end",
                "execution",
                "fees",
                "initial",
                "gate_effect",
                "protection",
                "response",
                "after_gate",
                "total",
                "breach10",
                "breach80",
            )
        },
        guarantee=s["guarantee"] or "NA",
        total_bp=t["bp"]["total"],
        no_ticket_unique=z["money_unique"],
        protection_lo=z["protection"]["lo"],
        protection_hi=z["protection"]["hi"],
        lo=a["lo"],
        hi=a["hi"],
        choices=a["combinations"],
    )


def build():
    panel = {c["id"]: c for c in feed.cases()}
    rows = {k: reconcile(c) for k, c in panel.items()}
    require(
        len(rows) == 18 and sum(len(c["orders"]) for c in panel.values()) == 162,
        "состав",
    )
    summary = []
    for model in feed.MODELS:
        full, half, none = [
            rows[model + "/guard" + suffix] for suffix in ("", "_half", "_none")
        ]
        for x in (half, none):
            for field in ("queue", "approved", "sales", "orders", "marks"):
                require(panel[x["id"]][field] == panel[full["id"]][field], field)
            require(
                all(x[n] == full[n] for n in ("reference", "lo", "hi", "choices")),
                model,
            )
        summary.append(
            dict(
                model=model,
                full=full["total"],
                half=half["total"],
                none=none["total"],
                opposite=any(x["total"] * full["total"] < 0 for x in (half, none)),
                lo=full["lo"],
                hi=full["hi"],
                choices=full["choices"],
            )
        )
    c = panel["B/guard_half"]
    text = (
        "\n\n".join(app.text(app.audit(case)) for case in (c, app.anonymize(c))) + "\n"
    )
    return {
        "summary.csv": csv_bytes(summary),
        "cases.csv": csv_bytes(list(rows.values())),
        "ranges.svg": chart(summary).encode(),
        "example.txt": text.encode(),
    }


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
        print("MATCH R204", len(files), "files, 18 paths, 162 lines")
