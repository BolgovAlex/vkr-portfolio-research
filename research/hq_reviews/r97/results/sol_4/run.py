"""Механическая оценка базы и отдельные контрольные операции R97"""

import csv
import hashlib
import json
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from close import process
from impact import MECHANICAL_FIELDS, analyze, mechanical
from r97_sol4_prices import CENT_MICRO, FEE_BP, MODELS, YEARS, commission, price_cost
from r97_sol4_probes import SYN, calendar, request, snapshot
from r97_sol4_report import section

BASE_SHA = "f62772e1ec45a7e602487dc694c29220471c9a5c"
SCOPE = Path("research/hq_reviews/r97")
STATIC_FIELDS = (*MECHANICAL_FIELDS, "base_nominal_micro")


def stats(rows: list[dict]) -> dict:
    amounts = {name: sum(row[name] for row in rows) for name in STATIC_FIELDS}
    realized = [Fraction(r["effective_bp_q"]) for r in rows if r["effective_bp_q"]]
    share = Fraction(amounts["base_tick_extra_micro"], amounts["base_slip_micro"]) if amounts["base_slip_micro"] else None
    return {
        "submissions": len(rows), "recorded_executions": len(realized), **amounts,
        "rounding_share_q": str(share) if share is not None else "",
        "min_effective_bp_q": str(min(realized)) if realized else "",
        "max_effective_bp_q": str(max(realized)) if realized else "",
    }


def _issue(reason: str, file: Path, status: str) -> dict:
    return {"status": status, "issues": [{"key": file.as_posix(), "reason": reason}]}


def static_tables(root: Path) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    books, orders = [], []
    for year in YEARS:
        for model in MODELS:
            source = SCOPE / f"shared/{year}_{model}.json"
            try:
                raw = json.loads((root / source).read_text(encoding="utf-8"))
            except FileNotFoundError:
                result = _issue("CONTROL_NOT_AVAILABLE", source, "UNKNOWN")
            except json.JSONDecodeError:
                result = _issue("INVALID_CONTROL_JSON", source, "STOP")
            else:
                result = mechanical(raw)
                if result["status"] == "OK" and (result["year"], result["model"]) != (year, model):
                    result = _issue("CONTROL_KEY_MISMATCH", source, "STOP")
            prefix = {"year": year, "model": model, "status": result["status"]}
            if result["status"] == "OK":
                book_orders = [{**prefix, **row} for row in result["rows"]]
                orders.extend(book_orders)
                books.append({**prefix, "through": result["through"], "transitions": result["transitions"],
                              "reason": "", **stats(book_orders)})
            else:
                issue = result["issues"][0]
                books.append({**prefix, "reason": f"{issue['key']}/{issue['reason']}"})
    packet_rows = defaultdict(list)
    for row in orders:
        packet_rows[row["year"], row["model"], row["signal"], row["date"]].append(row)
    packets = [{"year": y, "model": m, "signal": s, "date": d, **stats(rows)}
               for (y, m, s, d), rows in sorted(packet_rows.items())]
    sides = [{"side": side, **stats([row for row in orders if row["side"] == side])} for side in ("BUY", "SELL")]
    return books, orders, packets, sides


def close_probes(root: Path) -> list[dict]:
    sessions = calendar(root)
    cases = (
        ("BUY_TOUCH", "BUY", 1001, 1003), ("BUY_REFUSED", "BUY", 1001, 1002),
        ("REQUIRED_SALE_REFUSED", "SELL", 1001, 1000), ("REQUIRED_SALE_TOUCH", "SELL", 1001, 999),
        ("MISSING_POSITION_MARK", "HOLD", 1001, 1000), ("ZERO_EXECUTION_PRICE", "SELL", 1, 1),
    )
    out = []
    for case, side, c, limit in cases:
        query = request(sessions, side, c, limit)
        if case == "MISSING_POSITION_MARK":
            query["prices_cents"] = {}
        result = process(query)
        fill = next(iter(result.get("fills", ())), {})
        mark = result.get("prices_cents", {}).get(SYN)
        reason = result["issues"][0]["reason"] if "issues" in result else ""
        if fill:
            hypothetical_slip = price_cost(fill["change"], c, fill["price_cents"])
            hypothetical_fee_delta = commission(fill["change"], fill["price_cents"]) - commission(fill["change"], c)
        else:
            hypothetical_slip = hypothetical_fee_delta = None
        out.append({
            "case": case, "signal": query["signal"], "date": query["date"], "side": side,
            "status": result["status"], "reason": reason, "close_cents": None if side == "HOLD" else c,
            "limit_cents": None if side == "HOLD" else limit, "price_cents": fill.get("price_cents"),
            "returned_mark_cents": mark, "filled": fill.get("filled"), "fee_micro": fill.get("fee_micro"),
            "required_exit": fill.get("required_exit"), "release": fill.get("release"),
            "requested": fill.get("change"), "slip_if_filled_micro": hypothetical_slip,
            "fee_delta_if_filled_micro": hypothetical_fee_delta,
            "mechanical_effect_if_filled_micro": (-hypothetical_slip - hypothetical_fee_delta
                                                 if hypothetical_slip is not None and hypothetical_fee_delta is not None else None),
        })
    return out


def impact_probes() -> list[dict]:
    """Три отдельные пары однодневных записей, заданные вручную"""

    examples = (
        ("H", 1001, 1003, 1003, 10, 10),
        ("B", 1001, 1003, 1002, 10, 0),
        ("M", 1000, 1001, 1001, 10, 10),
    )
    out = []
    for model, c, p, limit, q, filled in examples:
        base = snapshot(model, c, c, limit, q, q)
        changed = snapshot(model, c, p, limit, q, filled)
        response = analyze(base, changed)
        if response["status"] == "OK":
            out.append({"model": model, "through": response["through"], "status": "OK", "close_cents": c, "price_cents": p,
                        "limit_cents": limit, "base_qty": q, "changed_qty": filled, **response["totals"]})
        else:
            issue = response["issues"][0]
            out.append({"model": model, "status": response["status"], "reason": f"{issue['key']}/{issue['reason']}"})
    return out


def run(root: Path, out: Path) -> None:
    books, orders, packets, sides = static_tables(root)
    try:
        cases = close_probes(root)
    except FileNotFoundError:
        cases = [{"case": "CALENDAR_NOT_AVAILABLE", "status": "UNKNOWN", "reason": "MISSING_CALENDAR"}]
    impact = impact_probes()
    expected = {"BUY_TOUCH": "OK", "BUY_REFUSED": "OK", "REQUIRED_SALE_REFUSED": "OK", "REQUIRED_SALE_TOUCH": "OK",
                "MISSING_POSITION_MARK": "UNKNOWN", "ZERO_EXECUTION_PRICE": "STOP"}
    clean = all(b["status"] == "OK" for b in books + impact) and {r["case"]: r["status"] for r in cases} == expected
    largest = max(packets, key=lambda row: row["base_tick_extra_micro"], default=None)
    manifest = root / SCOPE / "sol_4.sha256"
    summary = {
        "role": "sol_4", "status": "OK" if clean else "PARTIAL" if orders else "STOP",
        "base_sha": BASE_SHA, "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest() if manifest.is_file() else "UNKNOWN",
        "scope": "SYNTHETIC_R93_FIXED_RECORDED_FILLS", "expected_books": 6,
        "available_books": sum(b["status"] == "OK" for b in books),
        "money_units": "micro-USD", "cent_micro": CENT_MICRO, "commission_bp": FEE_BP,
        "mechanical_totals": stats(orders), "biggest_rounding_packet": largest, "sides": sides,
        "books": books, "close_cases": cases, "isolated_impact": impact,
        "adaptive_path": "UNKNOWN", "real_execution": "UNKNOWN", "market_admission": "STOP",
    }
    tables = {"mechanical_books": books, "mechanical_orders": orders, "mechanical_packets": packets, "mechanical_sides": sides,
              "close_probes": cases, "impact_probes": impact}
    out.mkdir()
    for name, rows in tables.items():
        fields = list(dict.fromkeys(k for row in rows for k in row)) or ["year", "model", "date"]
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
