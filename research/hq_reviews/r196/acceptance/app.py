"""Защита лимитов учебного счета после изменения цен, без изменения счета"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r196 import feed
from r196.feed import require
from r196.results.astra.api import bounds
from r196.results.sol_1.api import solve
from r196.results.sol_2.api import shortfall
from r196.results.sol_3.api import funding
from r196.results.sol_4.api import compare

MODELS = ("independent", "common", "ticks")


def known(report):
    require(report["status"] == "PASS", report.get("reason", "нет решения"), "UNKNOWN")
    return report


def cash_needed(s, rule, r, x):
    info = known(funding(s, rule, r, x))
    return info["deposit"] if info["exit_ok"] else None


def diagnose(s, rule, r, base=None):
    feed.validate(s, rule, r)
    solution = known(solve(s, rule, r))
    require(solution["optimal"], "минимум не подтвержден", "UNKNOWN")
    x = solution["sells"]
    if base is None:
        spot = known(solve(s, rule, 0)) if r else solution
        require(spot["optimal"], "нет текущего минимума", "UNKNOWN")
        base = spot["sells"]
    require(feed.evaluate(s, rule, 0, base)["ok"], "текущий план")
    bound = known(bounds(s, rule, r))
    point = feed.evaluate(s, rule, r, x)
    require(
        point["ok"]
        and bound["lower_turnover"] <= point["turnover"] <= bound["upper_turnover"]
        and all(x.get(k, 0) >= q for k, q in bound["lower"].items())
        and all(point[k] == solution[k] for k in ("turnover", "loss")),
        "границы решения",
    )
    p = feed.project(s, rule, feed.BAND, x, 0)
    require(
        p["cash"] == s["cash"]
        and p["residual"] == 0
        and point["nav"] == s["nav"] - point["loss"],
        "денежная сверка",
    )
    base_money = cash_needed(s, rule, r, base)
    base_prices = known(compare(s, rule, r, base))
    require(
        (base_money == 0) == base_prices["independent"]["ok"],
        "гарантия предыдущего пакета",
    )
    missing = known(shortfall(s, rule, r, x))["any"]["count"]
    require(missing == (1 if x else None), "порог недопродажи")
    misses = {}
    for name in sorted(x):
        partial = x.copy()
        partial[name] -= 1
        if not partial[name]:
            del partial[name]
        need = cash_needed(s, rule, r, partial)
        require(need != 0, "допустим меньший оборот")
        misses[name] = need
    enough = max(misses.values()) if misses and None not in misses.values() else None
    return dict(
        status="PASS",
        step=s["step"],
        rule=rule,
        radius_bp=r,
        concession_bp=feed.BAND,
        cash=p["cash"],
        old_claims=p["old_claims"],
        new_claim=p["sale_claim"],
        nav=p["nav"],
        fee=p["fee"],
        slippage=p["slippage"],
        turnover=point["turnover"],
        loss=point["loss"],
        sells=x,
        rows=p["rows"],
        base=base,
        base_turnover=base_prices["turnover"],
        base_loss=base_prices["loss"],
        base_deposit=base_money,
        mandatory=feed.required(s, rule),
        mandatory_deposit=cash_needed(s, rule, r, feed.required(s, rule)),
        base_ok={m: base_prices[m]["ok"] for m in MODELS},
        base_first_bad_bp={m: base_prices[m]["first_bad_bp"] for m in MODELS},
        lower=bound["lower_turnover"],
        upper=bound["upper_turnover"],
        one_miss=misses,
        protection="NO_SALES"
        if not misses
        else "EXIT_REQUIRED"
        if enough is None
        else "CASH",
        deposit_one_miss=enough,
    )


def usd(v):
    return f"{v // feed.USD},{v % feed.USD:06d}"


def quantities(x):
    return ", ".join(f"{n} × {v}" for n, v in sorted(x.items())) or "без продаж"


def render(d):
    r = d["radius_bp"]
    out = [
        f"TEST  /  Шаг {d['step']}  /  Все суммы в USD",
        f"Каждая оставшаяся цена может измениться на ±{r // 100},{r % 100:02d}%",
        "Лимиты 10% на выпуск и 80% на акции"
        + (", полный выход из неактивных" if d["rule"] == "exit" else ""),
        "Уступка до 0,10%, комиссия 0,03%. Счет не изменен",
        "",
        "Минимум оборота без взноса при полном исполнении",
    ]
    for row in d["rows"]:
        out.append(
            f"{row['name']}  продать {row['quantity']} шт. по цене от {usd(row['price_cents'] * feed.CENT)}  останется {row['remaining']}"
        )
    if not d["sells"]:
        out.append("Продаж не требуется")
    out += [
        f"Оборот {usd(d['turnover'])}  расходы {usd(d['loss'])}",
        f"Свободно {usd(d['cash'])}  новая выручка к расчету {usd(d['new_claim'])}",
        "До расчета выручка недоступна",
        "",
        "При сохранении объема продаж по текущим лимитам",
        f"{quantities(d['base'])}  взнос заранее {usd(d['base_deposit'])}",
        "Только обязательные продажи",
        f"{quantities(d['mandatory'])}  взнос заранее {usd(d['mandatory_deposit'])}",
    ]
    if d["one_miss"]:
        out += [
            "",
            "Если из минимального пакета не продана одна акция, гарантия теряется",
        ]
        for n, money in d["one_miss"].items():
            out.append(
                n
                + "  "
                + (
                    "деньги не заменяют обязательный выход"
                    if money is None
                    else "заранее нужно " + usd(money)
                )
            )
        out.append(
            "Для любого одного пропуска нужен взнос " + usd(d["deposit_one_miss"])
            if d["protection"] == "CASH"
            else "Общей защиты деньгами нет"
        )
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book", required=True, type=Path)
    parser.add_argument("--rule", choices=feed.RULES, default="caps")
    parser.add_argument("--radius-bp", type=int, default=100, help="от 0 до 9999 б.п.")
    parser.add_argument(
        "--json", action="store_true", help="деньги в миллионных USD, цены в центах"
    )
    args = parser.parse_args()
    try:
        s = feed.previous.from_book(feed.previous.account.read(args.book))
        d = diagnose(s, args.rule, args.radius_bp)
        print(json.dumps(d, ensure_ascii=False, indent=2) if args.json else render(d))
    except ValueError as exc:
        msg = str(exc)
        sys.exit(msg if msg.startswith(("STOP ", "UNKNOWN ")) else "STOP - формат")
    except FileNotFoundError:
        sys.exit("UNKNOWN - нет счета")
    except (OSError, KeyError, TypeError, ArithmeticError, RecursionError):
        sys.exit("STOP - вход учебного счета")


if __name__ == "__main__":
    main()
