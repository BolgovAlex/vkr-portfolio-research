from argparse import ArgumentParser
import csv
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from attribution import (
    SCOPE, account, factor_bridge, forecast_bridges, read_assets, read_holdings, read_scenarios,
    realized_pairs, require,
)
from figure import render


BASE = "da81ed8664120de9f526e0b257d3557efb3823b6"
INPUTS = (
    "research/hq_reviews/r53/inputs/assets.csv",
    "research/hq_reviews/r53/inputs/portfolio.csv",
    "research/hq_reviews/r21/market/2019-12-31/forecast.json",
    "research/hq_reviews/r21/results/astra/cases/H_2019-12-31/matrices.json",
    "research/hq_reviews/r21/results/astra/cases/B_2019-12-31/matrices.json",
)


def load_pinned(root):
    pins = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        require(path not in pins, f"Дубликат хеша {path}")
        pins[path] = digest
    require(pins.keys() == set(INPUTS), "Изменилась опись входов Сол 2")
    result = []
    for path in INPUTS:
        data = (root / path).read_bytes()
        require(sha256(data).hexdigest() == pins[path], f"Хеш входа не совпал {path}")
        if path.endswith(".csv"):
            rows = list(csv.DictReader(StringIO(data.decode("utf-8"), newline="")))
            require(all(None not in row and None not in row.values() for row in rows),
                    f"Неполная строка {path}")
            result.append(rows)
        else:
            result.append(json.loads(data))
    return result


def calculate(asset_rows, position_rows, forecast, hist, ml):
    assets = read_assets(asset_rows)
    holdings = read_holdings(position_rows, assets)
    means, nodes = read_scenarios(assets, forecast, {"HIST": hist, "ML": ml})
    accounts, details = account(assets, holdings)
    realized, realized_assets = realized_pairs(details)
    predictions, forecast_assets = forecast_bridges(assets, realized_assets, means, nodes)
    factors = factor_bridge(accounts, details, means)
    return {
        "account.csv": accounts, "account_assets.csv": details,
        "pair_realized.csv": realized, "pair_assets.csv": realized_assets,
        "forecast_bridge.csv": predictions, "forecast_assets.csv": forecast_assets,
        "factors.csv": factors,
    }


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: str(value) if isinstance(value, Fraction) else value
                             for name, value in row.items()})


def write_status(out, **result):
    status = {
        "source_revision": BASE, "scope": SCOPE,
        "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
        "annual_slots": {"status": "NOT_GRANTED", "count": 72},
        "annual_risk": "UNKNOWN", "market_execution": "UNKNOWN",
        "event_coverage": "UNKNOWN", "actual_credit": "UNKNOWN", "cash_available": "UNKNOWN",
        "training_target_equivalence": "UNKNOWN", **result,
    }
    (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8", newline="\n")
    manifest = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(out.iterdir())
    )
    (out / "output.sha256").write_text(manifest, encoding="utf-8", newline="\n")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        tables = calculate(*load_pinned(root))
        diagram = render(tables["pair_assets.csv"], tables["pair_realized.csv"],
                         tables["forecast_bridge.csv"])
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="STOP", reason=str(error))
        return 2
    for filename, rows in tables.items():
        write_csv(out / filename, rows)
    (out / "forecast_and_result.svg").write_text(diagram, encoding="utf-8", newline="\n")
    write_status(out, calculation="PASS", issuers=16, scenarios_per_matrix=60,
                 rounded_versions=["once", "separate"], first_execution="2020-01-02",
                 valuation_before_second_package="2020-02-03")
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
