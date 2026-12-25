"""Сверить закрепленный вход R34 и записать границы без подачи"""
import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
R34 = Path("research/hq_reviews/r34")
INPUT = R34 / "inputs"
REVISION = "0866326196de62412b2595cd2d43b952703192c6"
SIGNAL = "2020-02-28"
SLOTS = {"H": ("7", "4"), "B": ("8", "5"), "M": ("9", "6")}
AUTHORIZATION = "NOT_GRANTED"


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(data):
    return sha256(data).hexdigest()


def read_table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def index(records, *fields):
    indexed = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        require(key not in indexed, f"повтор ключа {key}")
        indexed[key] = row
    return indexed


def verify_manifest(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    require(manifest["revision"] == REVISION, "другая стартовая ревизия")
    hashes = manifest["sha256"]
    require(
        all(str(INPUT / name) in hashes for name in ("kit.csv", "handoff.sha256", "next.csv", "exits.csv"))
        and str(R34 / "boundary.py") in hashes,
        "нет обязательных входов в описи Sol 1",
    )
    for name, expected in hashes.items():
        relative = Path(name)
        require(not relative.is_absolute() and ".." not in relative.parts, f"путь вне описи: {name}")
        path = root / relative
        require(not path.is_symlink(), f"закрепленный вход заменен ссылкой: {name}")
        require(digest(path.read_bytes()) == expected, f"SHA-256 отличается: {name}")

    official = index(read_table(root / INPUT / "kit.csv"), "path")
    handoff = {
        name: value for value, name in (
            line.split("  ", 1) for line in (root / INPUT / "handoff.sha256").read_text().splitlines()
        )
    }
    for name, expected in hashes.items():
        if (name,) in official:
            require(official[name,]["sha256"] == expected, f"расхождение с описью штаба: {name}")
        if name in handoff:
            require(handoff[name] == expected, f"расхождение с хешами передачи: {name}")


def receipt(root, model, slot, bound, state, expected):
    account = (root / INPUT / f"{model}.account.json").read_bytes()
    snapshot = json.loads(account)
    packet = bound.packet
    require(
        (slot["slot"], slot["previous_slot"], slot["path"], slot["authorization"]) ==
        (*SLOTS[model], "nominal", AUTHORIZATION)
        and (packet.model, packet.signal) == (model, SIGNAL)
        and (expected["model"], expected["signal"], expected["slot"], expected["previous"]) ==
        (model, SIGNAL, *SLOTS[model])
        and (expected["binding"], expected["authorization"], expected["searches"]) == ("PASS", AUTHORIZATION, "0"),
        f"{model}: вход вне разрешенного слота",
    )
    require(
        Fraction(state["settled_usd"]) == Fraction(snapshot["cash"]),
        f"{model}: касса пакета расходится с закрытием",
    )
    hashes = {
        "account_sha256": digest(account),
        "snapshot_sha256": snapshot["sha256"],
        "queue_sha256": digest((root / INPUT / f"{model}.queue.json").read_bytes()),
        "inventory_sha256": digest(bound.inventory),
        "forecast_sha256": digest(packet.files["forecast.json"]),
        "packet_lock_sha256": digest(packet.lock),
    }
    require(
        all(expected[name] == value for name, value in hashes.items())
        and bound.inventory_sha256 == hashes["inventory_sha256"]
        and hashes["forecast_sha256"] == slot["forecast_sha256"],
        f"{model}: расходятся хеши передачи",
    )
    return dict(
        model=model, signal=SIGNAL, slot=slot["slot"], previous=slot["previous_slot"],
        path=slot["path"], binding="OWN", status="PASS", authorization=AUTHORIZATION,
        settled_usd=state["settled_usd"], unsettled_usd=state["unsettled_usd"], rights_usd=state["rights_usd"],
        **hashes,
    )


def compare_exits(reference, forced):
    keys = "model", "signal", "security_id"
    expected, actual = index(reference, *keys), index(forced, *keys)
    require(expected.keys() == actual.keys(), f"разный состав выходов: {sorted(expected.keys() ^ actual.keys())}")
    for key, row in actual.items():
        source = expected[key]
        require(
            row["shares"] == int(source["shares"]) and row["mark_usd"] == Fraction(source["mark_usd"])
            and source["authorization"] == AUTHORIZATION,
            f"расхождение выхода {key}",
        )
        row["symbol"] = source["symbol"]


def assemble(root):
    from research.hq_reviews.r34.boundary import prepare
    from research.hq_reviews.r34.results.sol_1 import caps

    references = index(read_table(root / INPUT / "next.csv"), "model")
    require(references.keys() == {(model,) for model in SLOTS}, "нужны три входа H, B и M")
    exits = read_table(root / INPUT / "exits.csv")
    intake, forced, buy = [], [], []
    active = None
    for model in SLOTS:
        slot, _, bound = prepare(model)
        state, withdrawals, limits = caps.assess(bound.packet)
        ids = {row["security_id"] for row in limits}
        require(len(ids) == 16 and (active is None or active == ids), f"{model}: другой набор активных выпусков")
        active = ids
        intake.append(receipt(root, model, slot, bound, state, references[model,]))
        forced.extend(withdrawals)
        buy.extend(limits)
    compare_exits(exits, forced)
    require(len(forced) == 11 and len({row["security_id"] for row in forced}) == 4, "другое покрытие выходов")
    return intake, forced, buy


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def publish_outputs(destination, tables):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text

    intake, forced, buy = tables
    for name, records in (("intake.csv", intake), ("forced.csv", forced), ("cash_caps.csv", buy)):
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=records[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: text(value) for key, value in row.items()} for row in records)
    summaries = []
    for model in SLOTS:
        sales = [row for row in forced if row["model"] == model]
        summaries.append(dict(
            model=model, forced_rows=len(sales), forced_shares=sum(row["shares"] for row in sales),
            mark_value_usd=text(sum(row["mark_value_usd"] for row in sales)),
            net_at_limit_usd=text(sum(row["net_at_limit_usd"] for row in sales)),
            cash_caps_rows=sum(row["model"] == model for row in buy),
        ))
    write_json(destination / "report.json", dict(
        status="PASS", revision=REVISION, signal=SIGNAL, path="nominal", authorization=AUTHORIZATION,
        books=summaries, forced_rows=len(forced), cash_caps_rows=len(buy), exits_csv="MATCH",
        new_searches=0, new_trades=0, annual="NOT_RUN", account_through=SIGNAL,
        current_signal_buying_cash_from_sales_usd="0",
        source_limits=dict(
            FE_queue="STOP", FE_payment="UNKNOWN", actual_market_execution="UNKNOWN", actual_spendable_cash="UNKNOWN",
            S09_M2="STOP", annual_risk_M="UNKNOWN", price_gaps="43 UNKNOWN", event_gates="14 STOP",
        ),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    options = parser.parse_args()
    root, destination = options.root.resolve(), options.destination.resolve()
    require(root == HERE.parents[4], "запусти команду из рабочей копии с этим модулем")
    sys.path.insert(0, str(root))
    os.chdir(root)
    destination.mkdir(parents=True, exist_ok=False)
    step = "input_hashes"
    try:
        verify_manifest(root)
        step = "own_bounds"
        tables = assemble(root)
    except (ValueError, KeyError, TypeError, OSError, ImportError, csv.Error, ArithmeticError, StopIteration) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        detail = str(error).replace(f"{root}/", "")
        write_json(destination / "report.json", dict(
            status=status, revision=REVISION, signal=SIGNAL, step=step, detail=detail,
            key=list(getattr(error, "key", ())), authorization=AUTHORIZATION, new_searches=0, new_trades=0, annual="NOT_RUN",
        ))
        return 1
    publish_outputs(destination, tables)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
