"""Две условные покупки на вымышленном счете без доступа к исходам"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import ADMITTED, BUDGET, F, ZERO, balances, frame, require, stage_risk


EXAMPLE = {
    "cash": "0.010003",
    "exit": "0.924997",
    "positions": [
        {"id": "TEST_A", "old": "0.055", "target": "0.09"},
        {"id": "TEST_B", "old": "0", "target": "0.09"},
        {"id": "TEST_EXIT", "old": "0.01", "target": "0"},
    ],
    "paths": {"H": [["-1", "0.60", "0"]], "B": [["-1", "0.58", "0"]]},
    "proposal": ["0", "0.01", "0"],
}


def _exact(value, field):
    if type(value) is int or isinstance(value, Fraction):
        return Fraction(value)
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value):
        return Fraction(value)
    raise ValueError(f"{field} должен быть задан конечным числом в долях")


def _pct(ratio):
    return f"{100 * ratio:.8f}".rstrip("0").rstrip(".")


def _signal(document):
    required = {"cash", "exit", "positions", "paths"}
    require(isinstance(document, dict) and required <= set(document) <= required | {"proposal"},
            "Ожидаются только поля сигнала cash, exit, positions, paths и необязательное proposal")
    items = document["positions"]
    require(isinstance(items, list) and bool(items), "Нужны позиции")
    keys = tuple(item["id"] for item in items)
    require(all(isinstance(k, str) and k.strip() and k.isprintable() for k in keys)
            and len(set(keys)) == len(keys), "Имена позиций")
    c = tuple(_exact(item["old"], "old") for item in items)
    z = tuple(_exact(item["target"], "target") for item in items)
    e = _exact(document["exit"], "exit")
    book = frame(c, e, z)
    require(book["C"] == _exact(document["cash"], "cash"), "Входящие доли и касса должны дать единицу")
    raw_paths = document["paths"]
    require(isinstance(raw_paths, dict) and set(raw_paths) == {"H", "B"}
            and all(isinstance(v, list) and all(isinstance(row, list) for row in v)
                    for v in raw_paths.values()), "Две матрицы прогнозов H и B")
    paths = {k: tuple(tuple(_exact(x, k) for x in r) for r in mat)
             for k, mat in raw_paths.items()}
    return keys, book, paths


def _candidate(book, paths, proposed):
    if not isinstance(proposed, list):
        return None
    try:
        p = tuple(_exact(x, "proposal") for x in proposed)
        first, _ = balances(book, p)
    except (ValueError, TypeError):
        return None
    return (p, first) if stage_risk(paths, first) <= BUDGET else None


def quote(document):
    """На входе только сигнальные поля и при необходимости готовый первый пакет"""
    keys, book, paths = _signal(document)
    p = book["prop"]
    first, final = balances(book, p)
    prop_risk, final_risk = (stage_risk(paths, step) for step in (first, final))
    report = {
        "scope": "TEST",
        "status": "PROP",
        "budget_percent": _pct(BUDGET),
        "first_nominal_percent": _pct(book["U"]),
        "prop_risk_percent": _pct(prop_risk),
        "final_risk_percent": _pct(final_risk),
    }
    if final_risk > BUDGET:
        return dict(report, status="STOP", reason="Конечная цель нарушает бюджет")
    if prop_risk > BUDGET:
        if book["U"] in (ZERO, book["P"]) or sum(v > 0 for v in book["d"]) <= 1:
            return dict(report, status="STOP", reason="Единственный первый пакет нарушает бюджет")
        offered = _candidate(book, paths, document.get("proposal"))
        if offered is None:
            return dict(report, status="UNKNOWN", reason="Нет точно проверенного первого пакета")
        p, first = offered
        report["status"] = "ALLOC"

    second = tuple(d - v for d, v in zip(book["d"], p, strict=True))
    report.update(
        sales_pct=_pct(book["S"]),
        external_exit_pct=_pct(book["e"]),
        cash_before_pct=_pct(book["C"]),
        records=[
            {"id": k, "sale_pct": _pct(old - h), "first_buy_pct": _pct(v),
             "second_buy_pct": _pct(late), "first_stock_pct": _pct(y), "final_stock_pct": _pct(z)}
            for k, old, h, v, late, y, z in zip(
                keys, book["c"], book["h"], p, second, first.stock, final.stock, strict=True
            )
        ],
        first={
            "debit_pct": _pct((1 + F) * sum(p, ZERO)),
            "risk_pct": _pct(stage_risk(paths, first)),
            "cash_pct": _pct(first.cash),
            "receivable_pct": _pct(first.due),
            "fee_pct": _pct(first.fee),
        },
        canceled_second_cash_after_credit_pct=_pct(first.cash + first.due),
        final={
            "debit_pct": _pct((1 + F) * sum(second, ZERO)),
            "cash_pct": _pct(final.cash),
            "receivable_pct": _pct(final.due),
            "fee_pct": _pct(final.fee),
        },
        second_before_credit="WAIT_CREDIT" if any(second) else "NO_ORDER",
        second_after_full_credit="READY" if any(second) else "NO_ORDER",
    )
    return report


def display(report):
    status = report["status"]
    if "scope" not in report:
        return f"{status} - {report['reason']}"
    lines = [
        f"Учебный сигнал - {status}, доли в процентах входящей стоимости",
        f"Бюджет ES95 {report['budget_percent']}%, риск PROP {report['prop_risk_percent']}%, "
        f"при завершении {report['final_risk_percent']}%",
    ]
    if status not in ADMITTED:
        lines.append(report["reason"])
        return "\n".join(lines)
    lines.extend([
        f"Продажи {report['sales_pct']}%, из них выходы вне состава {report['external_exit_pct']}%",
        f"Касса до покупок {report['cash_before_pct']}%",
        "",
        "Бумага  Продать  Купить сейчас  Купить после зачисления  Состав после 1  Состав после 2",
    ])
    for p in report["records"]:
        columns = (p["id"], p["sale_pct"], p["first_buy_pct"], p["second_buy_pct"],
                   p["first_stock_pct"], p["final_stock_pct"])
        lines.append("  ".join(columns))
    first, final = report["first"], report["final"]
    lines.extend([
        "",
        f"Покупка сейчас - списание {first['debit_pct']}%, "
        f"касса {first['cash_pct']}%, к получению {first['receivable_pct']}%, "
        f"риск после первого пакета {first['risk_pct']}%, комиссия {first['fee_pct']}%",
        f"Вторая покупка до зачисления - {report['second_before_credit']}, "
        f"после полного условного зачисления - {report['second_after_full_credit']}",
        f"Если вторую покупку отменить, после зачисления касса "
        f"{report['canceled_second_cash_after_credit_pct']}%",
        f"При завершении списание второго этапа {final['debit_pct']}%, "
        f"касса {final['cash_pct']}%, требование {final['receivable_pct']}%, "
        f"общая комиссия {final['fee_pct']}%",
    ])
    return "\n".join(lines)


def _unique(items):
    result = dict(items)
    require(len(result) == len(items), "Повтор поля JSON")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", nargs="?", type=Path, help="Сигнал вымышленного счета")
    parser.add_argument("--json", action="store_true", help="Машиночитаемый отчет")
    args = parser.parse_args()
    try:
        document = (EXAMPLE if args.account is None else
                    json.loads(args.account.read_text(encoding="utf-8"), parse_float=Fraction,
                               object_pairs_hook=_unique))
        report = quote(document)
    except OSError:
        report = {"status": "STOP", "reason": "Не удалось прочитать учебный JSON"}
    except (ValueError, KeyError, TypeError) as err:
        report = {"status": "STOP", "reason": str(err)}
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else display(report))
    return 0 if report["status"] in ADMITTED else 2


if __name__ == "__main__":
    raise SystemExit(main())
