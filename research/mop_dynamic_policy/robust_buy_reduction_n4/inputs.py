"""Reconstruct the archived and hold-rule N4 packets from the accepted states"""

from collections import defaultdict
import csv
from decimal import Context, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
import hashlib
from itertools import product
import json
from pathlib import Path
import runpy


POLICY = Path("research/mop_dynamic_policy")
N2 = POLICY / "lot_boundary_n2"
N3_LOTS = POLICY / "markowitz_kkt_n3/results/lots.csv"
HQ = Path("research/hq_reviews/r17")
STATE = N2 / "state.py"
DECISIONS = N2 / "package/decisions.csv"
NEAR = Path("research/hq_reviews/r15/lots.csv")
FEE = F(3, 10_000)
BAND = F(1, 20)
CENT = F(1, 100)
ARCHIVE_CONTEXT = Context(prec=40, rounding=ROUND_HALF_EVEN)
METHODS = set(product(("once", "separate"), ("exact", "binary64")))
SCENARIOS = {"start", "target", "full_mark", "box_mark", "full_limit", "box_limit"}
MONEY = {
    "nav": "nav_usd", "cash": "cash_usd", "receivables": "receivables_usd",
    "unsettled": "unsettled_usd", "marked_equity": "marked_equity_usd",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def whole(value):
    quantity = F(value)
    require(quantity.denominator == 1, f"Дробное количество {value}")
    return quantity.numerator


def csv_rows(root, name):
    with (root / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def index_rows(rows, *columns):
    index = {tuple(row[col] for col in columns): row for row in rows}
    require(len(index) == len(rows), f"Повтор ключа {columns}")
    return index


def verify_hashes(root, files):
    for name, expected in files.items():
        with (root / name).open("rb") as file:
            require(hashlib.file_digest(file, "sha256").hexdigest() == expected,
                    f"Вход изменен до разбора: {name}")


def order_limit(mark, signed):
    if signed > 0:
        return (mark * (1 + BAND) // CENT) * CENT
    return -((-mark * (1 - BAND)) // CENT) * CENT


def reconstruct_packet(assets, raw, cash):
    quotes = {key: order_limit(assets[key][1], q) for key, q in raw.items() if q}
    reserve = sum((q * quotes[key] * (1 + FEE) for key, q in raw.items() if q > 0), F(0))
    scale = min(F(1), cash / reserve) if reserve else F(1)
    rows = []
    for key, (held, mark) in assets.items():
        q = raw[key]
        sent = q * scale // 1 if q > 0 else q
        limit = quotes[key] if sent else None
        require(held + q >= 0 and held + sent >= 0 and
                (sent == q if q <= 0 else 0 <= sent <= q),
                f"Недопустимый размер заявки {key}")
        require(not sent or (limit > 0 and sent * (limit - mark) >= 0),
                f"Лимит вне исходного коридора {key}")
        rows.append({"key": key, "held": held, "mark": mark, "raw": q, "sent": sent, "limit": limit})
    sent_reserve = sum((r["sent"] * r["limit"] * (1 + FEE) for r in rows if r["sent"] > 0), F(0))
    require(sent_reserve <= cash, "Резерв покупок превышает расходуемую кассу")
    return rows, reserve, sent_reserve


def check_state(state, row):
    model, day = state["model"], state["day"]
    require(F(state["fee"]) == FEE and F(state["band"]) == BAND, f"Комиссия или коридор {model} {day}")
    require(all(F(state[k]) == F(row[column]) for k, column in MONEY.items()) and
            state["prefix_fill_count"] == whole(row["prefix_fill_count"]),
            f"Касса или исходный NAV отличаются от N2 {model} {day}")
    assets = {
        key: (whole(state["held"].get(key, 0)), F(state["marks"][key]))
        for key in sorted(state["targets"].keys() | state["held"].keys())
    }
    equity = sum((h * p for h, p in assets.values()), F(0))
    nav, cash = F(state["nav"]), F(state["cash"])
    require(min(h for h, _ in assets.values()) >= 0 and min(p for _, p in assets.values()) > 0 and
            cash >= 0 and nav > 0 and equity == F(state["marked_equity"]) and
            equity + cash + F(state["receivables"]) + F(state["unsettled"]) == nav,
            f"Исходная стоимость бумаг или состояние счета {model} {day}")
    raw = {}
    with localcontext(ARCHIVE_CONTEXT):
        for key, (held, mark) in assets.items():
            w = state["targets"].get(key, 0)
            exact_lot = F(w) * nav // mark
            archive_lot = int(state["nav"] * w / state["marks"][key])
            require(exact_lot == archive_lot, f"Рациональный и архивный лоты различаются {model} {day} {key}")
            raw[key] = exact_lot - held
    rows, reserve, sent_reserve = reconstruct_packet(assets, raw, cash)
    saved = {key: (whole(q), F(p)) for key, q, p in state["submitted"]}
    require(len(saved) == len(state["submitted"]) and
            saved == {r["key"]: (r["sent"], r["limit"]) for r in rows if r["sent"]} and
            len(saved) == whole(row["baseline_submitted_rows"]) and
            reserve == F(row["buy_reserve_before_scaling_usd"]) and
            sent_reserve == F(row["submitted_buy_reserve_usd"]) == F(state["reserved_buys"]),
            f"Штатная подача или резерв отличаются от N2 {model} {day}")
    return assets, rows, reserve, sent_reserve


def hold_target(day, nav, archived, group, near):
    key, held, mark = archived["key"], archived["held"], archived["mark"]
    ident = f"{day} {key}"
    require(len(group) == 4 and {(r["interpolation"], r["current_representation"]) for r in group} == METHODS,
            f"Нет четырех вариантов N3 {ident}")
    physical = held * mark / nav
    permitted = {"exact": physical, "binary64": F(float(physical))}
    lots, holds = [], []
    for row in group:
        require(row["status"] == "CERTIFIED" and whole(row["held"]) == held and
                F(row["effective_lot_mark_usd"]) == mark and
                whole(row["archive_raw_signed"]) == archived["raw"] and
                whole(row["archive_target_lots"]) == held + archived["raw"] and
                whole(row["archive_submission"]) == archived["sent"] and
                (F(row["archive_limit"]) if row["archive_limit"] else None) == archived["limit"],
                f"Позиция, цена, статус или подача N3 изменились {ident}")
        w = F(row["exact_target_fraction"])
        lot = w * nav // mark
        require(w >= 0 and lot == whole(row["exact_target_lots"]), f"Целый лот N3 изменился {ident}")
        lots.append(lot)
        holds.append(held > 0 and row["classification"] == "hold_interior" and
                     w == permitted[row["current_representation"]] and F(row["hold_slack"]) > 0)
    if all(holds):
        ref = next(r for r in group if (r["interpolation"], r["current_representation"]) == ("separate", "binary64"))
        record = {"signal": day, "security_id": key, "ticker": ref["ticker"], "held": held,
                  "in_near25": int((day, key) in near), "input_dependent": int(len(set(lots)) > 1),
                  "archived_signed": archived["sent"], "proposed_signed": 0,
                  "binary_fraction_signed": whole(ref["exact_raw_signed"]),
                  "binary_string_signed": whole(ref["nearest_raw_signed"])}
        return 0, record
    require(len(set(lots)) == 1, f"STOP: неоднозначный целый лот N3 {ident}")
    return lots[0] - held, None


def load(root: Path, *, manifest_verified=False):
    """Read the fixed 48 packages after validating their pinned input bytes"""
    root = root.resolve()
    manifest = json.loads((Path(__file__).with_name("manifest.json")).read_bytes())
    pins = manifest["files_sha256"]
    paths = {STATE, DECISIONS, N3_LOTS, NEAR, HQ / "packets.csv", HQ / "limits.csv", HQ / "holds.csv"}
    require(all(path.as_posix() in pins for path in paths), "Не все источники пакета закреплены")
    if not manifest_verified:
        verify_hashes(root, pins)
    ledger = runpy.run_path(str(root / STATE))
    require(set(ledger["SOURCE_PATHS"]) <= pins.keys(), "Не все источники денежной сверки закреплены")
    states = ledger["load"](root)

    decisions = index_rows(csv_rows(root, DECISIONS), "model", "signal")
    packets = index_rows(csv_rows(root, HQ / "packets.csv"), "model", "signal", "rule", "security_id")
    limits = index_rows(csv_rows(root, HQ / "limits.csv"), "model", "signal", "rule", "scenario")
    holds = index_rows(csv_rows(root, HQ / "holds.csv"), "signal", "security_id")
    near = {(row["signal"], row["security_id"]) for row in csv_rows(root, NEAR)
            if row["series"] == "markowitz_standard"}
    n3 = defaultdict(list)
    for row in csv_rows(root, N3_LOTS):
        n3[row["signal"], row["security_id"]].append(row)
    require((len(states), len(decisions), len(packets), len(limits), len(holds), len(near), len(n3)) ==
            (36, 36, 892, 288, 26, 25, 226), "Изменилась полнота исходных состояний")

    result = []
    for state in states:
        model, day = state["model"], state["day"]
        assets, archive, reserve, sent_reserve = check_state(state, decisions.pop((model, day)))
        nav, cash = F(state["nav"]), F(state["cash"])
        variants = [("archive", archive, reserve, sent_reserve)]
        if model == "M":
            raw, exact_rows = {}, {}
            for row in archive:
                key = row["key"]
                group = n3.pop((day, key))
                raw[key], check = hold_target(day, nav, row, group, near)
                if check:
                    expected = holds.pop((day, key))
                    require({k: str(v) for k, v in check.items()} == expected,
                            f"Доказанное удержание отличается от HQ {day} {key}")
                exact_rows[key] = [r for r in group if r["current_representation"] == "exact"]
            alt, alt_reserve, alt_sent_reserve = reconstruct_packet(assets, raw, cash)
            for row in alt:
                for exact in exact_rows[row["key"]]:
                    require(whole(exact["exact_raw_signed"]) == row["raw"] and
                            whole(exact["exact_submission"]) == row["sent"] and
                            (F(exact["exact_limit"]) if exact["exact_limit"] else None) == row["limit"],
                            f'Подача по точной доле отличается от N3 {day} {row["key"]}')
            variants.append(("hold", alt, alt_reserve, alt_sent_reserve))
        for rule, rows, raw_cost, sent_cost in variants:
            for row in rows:
                check = packets.pop((model, day, rule, row["key"]))
                require((whole(check["held"]), F(check["mark"]), whole(check["raw"]), whole(check["sent"]),
                         F(check["limit"]) if check["limit"] else None) ==
                        tuple(row[k] for k in ("held", "mark", "raw", "sent", "limit")),
                        f'Строка отличается от HQ {model} {day} {rule} {row["key"]}')
            baseline = {scenario: limits.pop((model, day, rule, scenario)) for scenario in sorted(SCENARIOS)}
            changed = sum(row["sent"] != orig["sent"] for row, orig in zip(rows, archive, strict=True))
            for check in baseline.values():
                require((F(check["nav_usd"]), F(check["cash_usd"]), F(check["raw_reserve_usd"]),
                         F(check["sent_reserve_usd"]), whole(check["changed_vs_archive"])) ==
                        (nav, cash, raw_cost, sent_cost, changed),
                        f"Касса или резерв отличаются от HQ {model} {day} {rule}")
            result.append({
                "model": model, "day": day, "rule": rule, "nav": nav, "cash": cash,
                "receivables": F(state["receivables"]), "unsettled": F(state["unsettled"]),
                "equity": F(state["marked_equity"]), "rows": rows, "baseline": baseline,
                "raw_reserve": raw_cost, "sent_reserve": sent_cost, "changed_vs_archive": changed,
                "prefix_fill_count": state["prefix_fill_count"],
            })
    require(len(result) == 48 and not any((decisions, packets, limits, n3, holds)),
            "Не все исходные строки сверены")
    return result
