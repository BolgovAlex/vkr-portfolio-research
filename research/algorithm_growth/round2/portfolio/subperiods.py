"""Sensitivity of the unchanged two-sleeve allocation on disjoint return intervals."""

from argparse import ArgumentParser
import json
from pathlib import Path

from portfolio_checks import book, snapshot, combine


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    folder = Path(__file__).resolve().parent
    protocol = json.loads((folder / "protocol.json").read_text())
    verified_protocol = json.loads((folder / "subperiod_protocol.json").read_text())
    outcome = []
    values = {"kelly": [], "markowitz": [], "split": []}
    for index, (source, digest) in enumerate(protocol["inputs"].items()):
        a, b = (snapshot(book(args.root / source, digest)["methods"][k]) for k in ("kelly", "markowitz"))
        dates = list(a[0])
        assert dates == list(b[0])
        div = len(dates) // 2
        parts = (dates[:div + 1], dates[div:]) if index == 0 else (dates,)
        for days in parts:
            models = {"kelly": combine([a, a], days), "markowitz": combine([b, b], days),
                      "split": combine([a, b], days)}
            best = max(models[k]["annual_log"] for k in ("kelly", "markowitz"))
            for key, value in values.items():
                value.append(best - models[key]["annual_log"])
            outcome.append({"start": days[0], "end": days[-1], "returns": len(days) - 1, "policies": models})
    regret = {key: max(val) for key, val in values.items()}
    risk = all(x["policies"]["split"]["max_drawdown"] <= max(x["policies"][k]["max_drawdown"]
               for k in ("kelly", "markowitz")) for x in outcome)
    result = {"protocol": verified_protocol["id"], "periods": outcome, "max_annual_log_regrets": regret,
              "within_drawdown": risk, "pass": regret["split"] <= .8 * min(regret[k] for k in ("kelly", "markowitz")) and risk}
    out = folder / "subperiod_result.json"
    if args.check:
        assert result == json.loads(out.read_text())
    else:
        out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
