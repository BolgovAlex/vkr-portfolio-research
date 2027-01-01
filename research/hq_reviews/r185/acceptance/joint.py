"""Сопоставление этапов учебного портфеля. Цены в центах, суммы в миллионных USD"""

import csv
from fractions import Fraction
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r185 import feed
from r185.acceptance import report


def table(rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=rows[0].keys(), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def files():
    phases = []
    names = []
    paths = []
    for m in feed.MODELS:
        for mode in feed.MODES:
            closed = feed.closed(m, mode)
            current = {
                k: v for k, v in closed.items() if k not in ("sales", "buys", "close")
            }
            for phase in report.PHASE:
                if phase != "plan":
                    current[phase] = closed[phase]
                info = report.collect(current)
                a = info["account"]
                w = info["wallet"]
                l = info["limits"]["signal" if phase == "plan" else phase]
                phases.append(
                    dict(
                        model=m,
                        sale_mode=mode,
                        phase=phase,
                        nav=a["nav"],
                        equity=a["equity"],
                        cash=a["cash"],
                        reserve=w["reserved"],
                        free=w["free"],
                        claims=a["claims_total"],
                        credited=w["credited"],
                        margin10_x10=l["margin10_x10"],
                        margin80_x10=l["margin80_x10"],
                        breach10=" ".join(l["breach10"]),
                        breach80=l["breach80"],
                        cash_to_limits=l["cash_to_limits"],
                    )
                )
            c = info["cost"]
            sel = info["selection"]["methods"][m]
            start = feed.snapshot(closed["book"])
            end = feed.snapshot(closed["close"]["result"]["book"])
            benchmark = (
                start["nav"]
                + closed["close"]["payments"]["earned"]
                + sum(
                    (end["marks"][k] - start["marks"][k]) * v["target"] * feed.CENT
                    for k, v in sel["rows"].items()
                )
            )
            feed.require(
                benchmark == c["benchmark_nav"] and c["actual_nav"] == end["nav"],
                "ориентир",
            )
            paths.append(
                dict(
                    model=m,
                    sale_mode=mode,
                    target_usd_micro=sel["equity"],
                    negative_value=sel["negative_value"],
                    **{
                        k: c[k]
                        for k in (
                            "benchmark_nav",
                            "actual_nav",
                            "gap",
                            "fees",
                            "slippage",
                            "cash_effect",
                            "gate_effect",
                            "fill_effect",
                            "residual",
                        )
                    },
                    gap_bp=f"{Fraction(c['gap_bp']):.6f}",
                    slippage_bp=f"{Fraction(c['slippage_bp']):.6f}"
                    if c["slippage_bp"] is not None
                    else None,
                )
            )
            for key, row in sorted(c["rows"].items()):
                names.append(
                    dict(
                        model=m,
                        sale_mode=mode,
                        issue=key,
                        **{
                            k: row[k]
                            for k in "old target proposed sent filled held mark closing fees slippage cash_effect gate_effect fill_effect gap".split()
                        },
                    )
                )
    return {
        "paths.csv": table(paths),
        "stages.csv": table(phases),
        "issues.csv": table(names),
        "example.html": report.html(feed.closed("B", "full")),
    }


def main():
    feed.require(sys.argv[1:] in ([], ["--write"]), "режим")
    dest = HERE / "output"
    if sys.argv[1:]:
        dest.mkdir(exist_ok=True)
    for name, value in files().items():
        if sys.argv[1:]:
            with (dest / name).open("xb") as file:
                file.write(value.encode())
        else:
            feed.require((dest / name).read_bytes() == value.encode(), name)
    print("MATCH TEST-185 9 paths 36 stages HTML")


if __name__ == "__main__":
    main()
