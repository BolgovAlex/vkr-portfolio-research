"""Локальный экран подтверждений для заявки, рассчитанной в R139"""

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r139.results.sol_4 import app as portfolio_app
from r140 import feed
from r140.results.sol_4.api import release


class InputError(ValueError):
    """Ошибка с кодом для экрана пользователя"""


def response(status, **fields):
    return {"status": status, **fields, "restrictions": portfolio_app.RESTRICTIONS.copy()}


def confirmations(data, sell_labels, amounts, labels):
    if not isinstance(data, dict):
        raise InputError("INVALID_CONFIRMATIONS")
    sales = data.get("sales", [])
    if not isinstance(sales, list):
        raise InputError("INVALID_SALES")
    e = data.get("e_confirmed")
    if "e_confirmed" in data and type(e) is not bool:
        raise InputError("INVALID_E_CONFIRMATION")
    limits = dict(zip(sell_labels, amounts, strict=True))
    seen = set()
    quantities = {}
    for row in sales:
        if not isinstance(row, dict) or not isinstance(row.get("label"), str):
            raise InputError("INVALID_SALE_LABEL")
        label = row["label"]
        if label not in limits:
            raise InputError("LABEL_WITHOUT_SALE" if label in labels else "UNKNOWN_LABEL")
        if label in seen:
            raise InputError("DUPLICATE_LABEL")
        seen.add(label)
        if "confirmed" in row:
            q = row["confirmed"]
            if type(q) is not int or q < 0:
                raise InputError("INVALID_QUANTITY")
            if q > limits[label]:
                raise InputError("EXCESS_QUANTITY")
            quantities[label] = q
    return tuple(quantities.get(label) for label in sell_labels), e


def sale_rows(sell_labels, quantities, field):
    return [
        {"label": label, field: q}
        for label, q in zip(sell_labels, quantities, strict=True) if q > 0
    ]


def sale_reasons(t, remaining):
    values = tuple(q * price for q, price in zip(remaining, t["unit"], strict=True))
    reasons = [
        code for field, code in (("goals", "SALE_GOAL_LIMIT"), ("individual", "SALE_WEIGHT_LIMIT"))
        if any(v > cap for v, cap in zip(values, t[field], strict=True))
    ]
    if feed.total(values) > t["basket"]:
        reasons.append("TOTAL_WEIGHT_LIMIT")
    return reasons


def evaluate(portfolio, evidence):
    try:
        mode, labels, s = portfolio_app.request_data(portfolio)
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        return response("STOP", reasons=["INVALID_PORTFOLIO"])

    if mode != "lock" and feed.previous.decide(s, mode) is None:
        return response("STOP", package="STOP", reasons=list(portfolio_app.rejection(s, mode)))
    t = feed.prepare(s)
    kind = t["kind"]
    if kind == "STOP":
        return response("STOP", package=kind, reasons=list(portfolio_app.rejection(s, mode)))
    sell_labels = tuple(labels[i] for i in t["sell"])
    try:
        confirmed, e = confirmations(evidence, sell_labels, t["amounts"], labels)
    except InputError as exc:
        return response("STOP", package=kind, reasons=[str(exc)])

    needs_e = s["e"] > 0
    missing_sales = [label for label, q in zip(sell_labels, confirmed, strict=True) if q is None]
    missing_e = needs_e and e is None
    if missing_sales or missing_e:
        reasons = (["MISSING_SALE_CONFIRMATION"] if missing_sales else []) + (
            ["MISSING_E_CONFIRMATION"] if missing_e else []
        )
        return response("UNKNOWN", package=kind, reasons=reasons, missing_sales=missing_sales)

    remaining = tuple(n - q for n, q in zip(t["amounts"], confirmed, strict=True))
    rows = sale_rows(sell_labels, remaining, "remaining")
    base = {"package": kind, "remaining_sales": rows}
    waiting_e = needs_e and e is False
    result = release(t, confirmed) if kind == "MIXED" else None
    waiting_sales = result is not None and result["status"] == "WAIT"
    if waiting_e or waiting_sales:
        reasons = ["E_NOT_CONFIRMED"] if waiting_e else []
        extra = {}
        if waiting_e:
            extra["e_confirmed"] = True
        if waiting_sales:
            reasons.extend(sale_reasons(t, remaining))
            sufficient = feed.greedy(t, "strict")
            additions = tuple(max(0, q - n) for q, n in zip(remaining, sufficient, strict=True))
            extra["sales"] = sale_rows(sell_labels, additions, "additional")
        return response("WAIT", **base, reasons=reasons, additional_confirmation=extra)

    if not t["buy"]:
        return response("NO_BUYS", **base)
    pairs = result["buys"] if result is not None else tuple((i, s["delta"][i]) for i in t["buy"])
    return response("RELEASE", **base, buys=[{"label": labels[i], "quantity": q} for i, q in pairs])


def read_json(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise InputError("DUPLICATE_JSON_FIELD")
        return result

    with path.open(encoding="utf-8") as stream:
        return json.load(stream, parse_float=Decimal, object_pairs_hook=unique)


def file_result(portfolio_path, evidence_path):
    try:
        return evaluate(read_json(portfolio_path), read_json(evidence_path))
    except InputError as exc:
        return response("STOP", reasons=[str(exc)])
    except (OSError, ValueError):
        return response("STOP", reasons=["INVALID_JSON_OR_FILE"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("portfolio", type=Path, help="Портфель в формате R139")
    parser.add_argument("confirmations", type=Path, help="Подтвержденные количества продаж")
    args = parser.parse_args()
    result = file_result(args.portfolio, args.confirmations)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if result["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main())
