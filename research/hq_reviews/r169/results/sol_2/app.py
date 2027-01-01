"""Учебный расчет MAX и ROBUST на одном сигнале, без закрытия"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import feed, verified_trade


EXAMPLE = {
    "cash": "0.845",
    "exit": "0.05",
    "positions": [
        {"id": "TEST_A", "old": "0.09", "target": "0.10"},
        {"id": "TEST_B", "old": "0.015", "target": "0.09"},
    ],
    "losses": {"H": ["0.10"] * 25, "B": ["0.12"] + ["0"] * 24},
}


def _exact(value, field):
    if type(value) is int or isinstance(value, Fraction):
        return Fraction(value)
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value):
        return Fraction(value)
    raise ValueError(f"{field} должен быть задан в долях")


def _pct(ratio):
    return f"{100 * ratio:.8f}".rstrip("0").rstrip(".")


def _book(document):
    required = {"cash", "exit", "positions", "losses"}
    feed.require(isinstance(document, dict) and set(document) == required,
                 "Нужны только cash, exit, positions и losses")
    cash = _exact(document["cash"], "cash")
    e = _exact(document["exit"], "exit")
    items = document["positions"]
    feed.require(isinstance(items, list) and bool(items), "Нужны позиции")
    keys = tuple(item["id"] for item in items)
    feed.require(all(isinstance(k, str) and k.strip() and k.isprintable() for k in keys)
                 and len(set(keys)) == len(keys), "Имена позиций")
    c = tuple(_exact(item["old"], "old") for item in items)
    x = tuple(_exact(item["target"], "target") for item in items)
    feed.require(min((*c, *x, cash, e)) >= 0 and cash + e + sum(c, feed.ZERO) == 1
                 and sum(x, feed.ZERO) <= 1, "Доли и входящая касса")
    laws = document["losses"]
    feed.require(isinstance(laws, dict) and set(laws) == {"H", "B"}
                 and all(isinstance(v, list) for v in laws.values()), "Два закона потерь")
    losses = {k: tuple(_exact(v, k) for v in seq) for k, seq in laws.items()}
    risk, _ = feed.risks(losses["H"], losses["B"])
    book = dict(c=c, x=x, e=e, risk=risk)
    book["k"] = feed.choose(book)
    return keys, cash, book


def quote(document):
    """Синтетические заявки при полном зачете выручки"""
    keys, cash, book = _book(document)
    tickets = {}
    for arm in ("MAX", "ROBUST"):
        plan = verified_trade(book, arm)
        alpha, fee = plan["alpha"], plan["fee"]
        r = book["risk"][arm]
        tickets[arm] = {
            "risk_full_percent": _pct(r),
            "scale_percent": _pct(alpha),
            "risk_with_fee_percent": _pct(alpha * r + fee),
            "fee_percent": _pct(fee),
            "cash_after_settlement_percent": _pct(plan["cash"]),
            "exit_percent": _pct(book["e"]),
            "target_stock_percent": _pct(alpha * sum(book["x"], feed.ZERO)),
            "orders": [
                {"id": k, "side": "BUY" if d > 0 else "SELL",
                 "notional_percent": _pct(abs(d))}
                for k, d in zip(keys, plan["d"], strict=True) if d
            ],
        }
    return {
        "scope": "TEST",
        "status": "OK",
        "cash_before_percent": _pct(cash),
        "risk_budget_percent": _pct(feed.BUDGET),
        "plans": tickets,
    }


def display(report):
    if report["status"] == "STOP":
        return f"STOP - {report['reason']}\nДопустимая заявка UNKNOWN"
    lines = [
        "Учебный сигнал одного владельца",
        f"Входящая касса {report['cash_before_percent']}%, "
        f"бюджет ES95 {report['risk_budget_percent']}% входящей стоимости",
    ]
    for arm, p in report["plans"].items():
        lines.extend([
            "",
            f"{arm} - риск полного пакета до комиссии {p['risk_full_percent']}%, "
            f"допустимая часть исходной цели {p['scale_percent']}%",
            f"ES95 с комиссией {p['risk_with_fee_percent']}%, "
            f"комиссия {p['fee_percent']}% входящей стоимости",
        ])
        lines.extend(f"{d['side']}  {d['id']}  {d['notional_percent']}% капитала" for d in p["orders"])
        lines.extend([
            f"Выходы вне состава {p['exit_percent']}% капитала",
            f"Акции после операции {p['target_stock_percent']}%, "
            f"касса после условного полного зачета {p['cash_after_settlement_percent']}%",
        ])
    return "\n".join(lines)


def _unique(items):
    result = dict(items)
    feed.require(len(result) == len(items), "Повтор поля JSON")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", nargs="?", type=Path, help="Синтетические доли и законы потерь")
    parser.add_argument("--json", action="store_true", help="Машиночитаемый отчет")
    args = parser.parse_args()
    try:
        document = (EXAMPLE if args.account is None else
                    json.loads(args.account.read_text(encoding="utf-8"), parse_float=Fraction,
                               object_pairs_hook=_unique))
        report = quote(document)
    except OSError:
        report = {"status": "STOP", "reason": "Не удалось прочитать учебный JSON", "plans": None}
    except (ValueError, KeyError, TypeError) as err:
        report = {"status": "STOP", "reason": str(err), "plans": None}
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else display(report))
    return 2 if report["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main())
