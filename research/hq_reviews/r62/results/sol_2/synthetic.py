import csv

from adapter import CENT, HEADERS, HORIZON, MODELS, analyze, load_calendar


LOTS = {"H": 5, "B": 7, "M": 3}
OFFSETS = (0, 200, 200, -100, -200, -200, 200, 100)


def write_panel(folder, dates, *, omit=None):
    folder.mkdir()
    tables = {name: [] for name in HEADERS}
    for model in MODELS:
        initial = 1_000_000_000
        tables["daily"].append({"model": model, "date": dates[0], "cash": initial, "rights": 0, "pending": 0,
                                "equity": 0, "nav": initial, "price": 0, "earned": 0, "fee": 0, "buy": 0, "sell": 0})
        lot = LOTS[model]
        cash = initial - lot * 10_000 * (CENT + 3)
        prior_price = 10_000
        for i, when in enumerate(dates[1:]):
            cents = 10_000 + OFFSETS[i % len(OFFSETS)] + 5 * (i // len(OFFSETS))
            fee = lot * cents * 3 if i == 0 else 0
            buy = lot * cents * CENT if i == 0 else 0
            equity = lot * cents * CENT
            change = 0 if i == 0 else lot * (cents - prior_price) * CENT
            if (model, when) != omit:
                tables["daily"].append({"model": model, "date": when, "cash": cash, "rights": 0, "pending": 0,
                                        "equity": equity, "nav": cash + equity, "price": change,
                                        "earned": 0, "fee": fee, "buy": buy, "sell": 0})
            tables["positions"].append({"model": model, "date": when, "security_id": "SYN.A",
                                        "shares": lot, "cents": cents})
            if i == 0:
                tables["orders"].append({"model": model, "signal": dates[0], "date": when, "security_id": "SYN.A",
                                         "order": lot, "limit_cents": 10_500, "close_cents": cents, "fill": lot,
                                         "fee_micro": fee})
            prior_price = cents
    fields = {**HEADERS, "events": "model date security_id origin action amount_micro".split()}
    for name, names in fields.items():
        with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as out:
            writer = csv.DictWriter(out, names, lineterminator="\n")
            writer.writeheader()
            writer.writerows(tables.get(name, []))


def exercise(work):
    dates, _ = load_calendar()
    full, broken = work / "synthetic_full", work / "synthetic_break"
    write_panel(full, dates)
    missing = dates[100]
    write_panel(broken, dates, omit=("B", missing))
    complete = analyze(full, HORIZON)
    partial = analyze(broken, HORIZON)
    assert complete["status"] == "OK" and complete["summary"]["sessions_per_book"] == 252, complete["issues"]
    assert partial["status"] == "UNKNOWN" and partial["end"] == dates[99], partial["issues"]
    assert partial["issues"][0]["key"] == f"daily/B/{missing}"
    assert max(row["date"] for row in partial["rows"]["daily"]) == dates[99]
    common = len(partial["rows"]["daily"])
    assert len(complete["rows"]["windows"]) == 36 and common == 300
    return {"scope": "SYNTHETIC_ONLY", "full": {"status": complete["status"], "end": complete["end"],
            "sessions_per_book": complete["summary"]["sessions_per_book"], "windows": len(complete["rows"]["windows"]),
            "common_daily_rows": len(complete["rows"]["daily"])},
            "single_book_break": {"model": "B", "missing_date": missing, "status": partial["status"],
                                  "end": partial["end"], "issues": partial["issues"], "common_daily_rows": common}}
