"""Построчная сверка R15 A21 на закрепленных книгах и объемах."""
import argparse
import csv
from decimal import Decimal
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from capacity_a21 import BPS, books_2020, coverage_2020, orders_2020, orders_2021, paired_stats
from inputs_a21 import ROOT, a20_lookup, as_json, calendar, csv_rows, digest, need, read_inputs, timestamp
from sales import build_sales


def render(value):
    return format(value, "f") if isinstance(value, Decimal) else value


def csv_bytes(rows):
    need(bool(rows), "Пустая итоговая таблица")
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=rows[0].keys(), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: render(v) for k, v in row.items()})
    return buffer.getvalue().encode()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def hq_rows(orders20, rows21, books):
    capacity, sales = [], []
    panels = {name: [x for x in orders20 if x["book"] == name] for name in books}
    panels.update({"quantity_before_limits": rows21, "quantity_after_equity": rows21})
    for series, rows in panels.items():
        year = 2020 if series in books else 2021
        stage = {"quantity_before_limits": "before", "quantity_after_equity": "after"}.get(series)
        for bp in BPS:
            covered = [x for x in rows if x["lag_volume"] is not None]
            qty_field = ("signed_order" if year == 2020 else
                         "quantity_before_5pct" if stage == "before" else "quantity_after_5pct")
            cut_field = f"lag_cut_{bp}bp" if year == 2020 else f"{stage}_cut_{bp}bp"
            clips = [x for x in covered if x[cut_field]]
            capacity.append({
                "year": year, "series": series, "bp": bp, "rows": len(rows),
                "covered": len(covered), "active_covered": sum(x[qty_field] != 0 for x in covered),
                "shares": sum(abs(x[qty_field]) for x in covered),
                "clipped_rows": len(clips), "cut_shares": sum(x[cut_field] for x in clips),
            })
            if year == 2020 and bp == 10:
                for x in clips:
                    need(x["coverage"] == "paired", "Продажа вне общей поддержки")
                    sales.append({
                        "series": series, "lag": x["lag"], "signal": x["signal"],
                        "execution": x["execution"], "security_id": x["security_id"],
                        "symbol": x["lag_symbol"], "signed_order": x["signed_order"],
                        "lag_cap": x["lag_cap_10bp"], "lag_cut": x[cut_field],
                        "ex_cap": x["execution_cap_10bp"], "ex_cut": x["execution_cut_10bp"],
                    })
    return capacity, sales


def calculate(base, hq):
    raw, revisions = read_inputs(base, hq)
    sessions, signal_days = calendar(raw["sessions"])
    early = a20_lookup(raw, signal_days)
    books = books_2020(as_json(raw["nominal"]), as_json(raw["alternative"]))
    orders = orders_2020(books, early, as_json(raw["execution"]))
    late = [x for x in orders if x["lag_status"] == "Q_late"]
    need(len(late) == 11 and all(x["lag_volume"] is None for x in late), "Поздние Q исключены")
    missing = [x for x in orders if x["lag_status"] == "unknown_missing_prior_symbol"]
    need(len(missing) == 6 and all(not x["lag_symbol"] and x["lag_volume"] is None for x in missing),
         "Отсутствующие ранние символы")
    standalone21, summary21 = orders_2021(as_json(raw["order2021"]), early)
    hq_capacity, sales_cases = hq_rows(orders, standalone21, books)
    need(csv_bytes(hq_capacity) == raw["hq_capacity"], "Таблица capacity.csv штаба")
    need(csv_bytes(sales_cases) == raw["hq_sales"], "Таблица sales_10bp.csv штаба")
    sales = build_sales(books, csv_rows(raw["hq_sales"]), csv_rows(raw["settlement"]))
    for s in sales:
        day = s["first_spendable_open"]
        opening = timestamp(sessions[day]["open_at_utc"])
        s["first_spendable_open_at_utc"] = opening.isoformat()
    coverage = coverage_2020(orders, tuple(books))
    pairs = paired_stats(orders, tuple(books))
    reverse = [x for x in orders if x["coverage"] == "paired" and x["execution_minus_lag_abs_10bp"] < 0]
    need(len(reverse) == 1, "Обратная сторона при 10 б.п.")
    buy = reverse[0]
    need((buy["book"], buy["signal"], buy["security_id"], buy["signed_order"],
          buy["lag_quantity_10bp"], buy["execution_quantity_10bp"]) ==
         ("boosted_standard", "2020-03-31", "CUSIP.302130109", 144, 144, 135),
         "Покупка EXPD на обратной стороне")
    outputs = {
        "orders_2020.csv": csv_bytes(orders), "coverage.csv": csv_bytes(coverage),
        "paired_2020.csv": csv_bytes(pairs), "orders_2021.csv": csv_bytes(standalone21),
        "sales_expd.csv": csv_bytes(sales),
    }
    receipt = {
        "task": "R15 / A21", "revisions": revisions,
        "input_manifest_sha256": digest((ROOT / "inputs.json").read_bytes()),
        "published_outputs": {k: digest(v) for k, v in outputs.items()},
        "hq_reference_sha256": {k: digest(raw[k]) for k in ("limits", "hq_capacity", "hq_sales")},
        "development": "2019-12-31..2021-12-31", "strict_early_volumes": 0,
        "late_2020": {"keys": 4, "orders": len(late)},
        "missing_prior_identity_2020": {"keys": 2, "orders": len(missing)},
        "coverage_2020": {x["coverage"]: {k: v for k, v in x.items() if k not in ("book", "coverage")}
                          for x in coverage if x["book"] == "all_books"},
        "paired_2020": [x for x in pairs if x["book"] == "all_books"],
        "standalone_2021": summary21,
        "scope": "Fixed orders and archived fill prices. Early volumes conditional, execution volumes retrospective.",
    }
    outputs["receipt.json"] = json_bytes(receipt)
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("hq", type=Path)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--check", action="store_true")
    target.add_argument("--out", type=Path, help="Новый каталог результатов")
    args = parser.parse_args()
    outputs = calculate(args.base.resolve(), args.hq.resolve())
    if args.check:
        result = ROOT / "output"
        need({x.name for x in result.iterdir()} == set(outputs), "Состав выпуска")
        for file, value in outputs.items():
            need((result / file).read_bytes() == value, f"Данные выпуска: {file}")
    else:
        args.out.mkdir()
        for file, value in outputs.items():
            (args.out / file).write_bytes(value)
    print("PASS A21: 597 подач 2020, 155 строк 2021, четыре сверки EXPD")
    for file, value in sorted(outputs.items()):
        print(digest(value), file)


if __name__ == "__main__":
    main()
