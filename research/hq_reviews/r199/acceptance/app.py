"""Ограничить покупки TEST после подтверждения продаж, до следующей оценки"""

import argparse, json, sys
from pathlib import Path
from copy import deepcopy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r184.acceptance import app as engine
from r199 import feed
from r199.feed import require
from r199.results.astra.api import bounds
from r199.results.sol_1.api import solve
from r199.results.sol_2.api import sheet, confirm
from r199.results.sol_3.api import funding
from r199.results.sol_4.api import proportional


def passed(answer):
    require(answer["status"] == "PASS", "решение не доказано", "UNKNOWN")
    return answer


def protect(s, r, request):
    feed.validate(s, r)
    base = feed.initial(s)
    empty = feed.evaluate(s, r, {})
    limit = passed(bounds(s, r))
    exact = passed(solve(s, r))
    prop = passed(proportional(s, r))
    require(
        empty["ok"] == limit["feasible"] == exact["feasible"] == prop["feasible"],
        "допуск",
    )
    top = passed(funding(s, r, base))
    minimum = passed(funding(s, r, {}))
    initial = feed.evaluate(s, r, base)
    require(
        initial["ok"] == limit["initial_ok"] == (top["deposit"] == 0), "исходный пакет"
    )
    for x, amount in [(base, top["deposit"]), ({}, minimum["deposit"])]:
        require(
            feed.evaluate(s, r, x, amount)["ok"]
            and (amount == 0 or not feed.evaluate(s, r, x, amount - feed.CENT)["ok"]),
            "минимальный взнос",
        )
    result = dict(
        status="PASS" if empty["ok"] else "STOP",
        radius_bp=r,
        cash=s["cash"],
        claims=s["claims"],
        initial=s["buys"],
        initial_value=initial["turnover"],
        initial_reserve=initial["reserve"],
        first_bad_bp=limit["first_bad_bp"],
        upper=limit["upper_turnover"],
        deposit=top["deposit"],
        empty_deposit=minimum["deposit"],
        binding=minimum["binding"] if not empty["ok"] else top["binding"],
    )
    if not empty["ok"]:
        return dict(result, reason="Лимиты нарушены даже без покупок", ticket=None)
    require(exact["optimal"], "нет доказательства оптимума", "UNKNOWN")
    for candidate in (exact, prop):
        check = feed.evaluate(s, r, candidate["buys"])
        require(
            check["ok"]
            and all(check[k] == candidate[k] for k in ("turnover", "reserve")),
            "деньги и лимиты",
        )
    x = exact["buys"]
    require(
        exact["turnover"] <= limit["upper_turnover"]
        and feed.objective(s, x) <= feed.objective(s, prop["buys"]),
        "сравнение",
    )
    form = passed(sheet(s, r, x, request))
    require(
        form["approved"]
        and form["reserve"] == exact["reserve"]
        and form["free"] == s["cash"] - exact["reserve"],
        "резерв",
    )
    return dict(
        result,
        buys=x,
        turnover=exact["turnover"],
        reserve=form["reserve"],
        free=form["free"],
        proportional=prop["buys"],
        common_value=prop["turnover"],
        common_reserve=prop["reserve"],
        interval=[prop["left"], prop["right"], prop["right_closed"]],
        ticket=dict(radius_bp=r, orders=form["orders"], reply=form["template"]),
    )


def simulated(plan, mode):
    doc = deepcopy(plan["ticket"])
    require(doc is not None, "покупки запрещены")
    doc["reply"]["data"].update(engine.simulate(doc["orders"], mode))
    return doc


def verified_reply(s, plan, document):
    ref = plan["ticket"]
    require(ref is not None, "покупки запрещены")
    feed.exact(document, ref.keys())
    require(
        feed.integer(document["radius_bp"]) == ref["radius_bp"]
        and engine.digest(document["orders"]) == engine.digest(ref["orders"]),
        "изменена очередь",
    )
    checked = passed(
        confirm(
            s,
            ref["radius_bp"],
            plan["buys"],
            ref["reply"]["request"],
            document["reply"],
        )
    )
    require(
        checked["accepted"] and checked["spent"] <= plan["reserve"] <= s["cash"],
        "оплата",
    )
    return checked


def usd(x):
    return f"{x // feed.USD},{x % feed.USD:06d}".rstrip("0").ljust(
        len(str(x // feed.USD)) + 3, "0"
    )


def describe(p):
    lines = [
        f"TEST | Покупки | отклонение до {p['radius_bp']} б.п. | USD",
        f"Касса {usd(p['cash'])}   Требования вне кассы {usd(p['claims'])}",
        f"Исходная очередь {usd(p['initial_value'])}   Добавочный капитал для нее {usd(p['deposit'])}",
    ]
    if p["ticket"] is None:
        lines.extend(
            [
                "STOP - " + p["reason"] + " - " + ", ".join(p["binding"]),
                f"Расчетный дефицит капитала при нуле покупок {usd(p['empty_deposit'])}",
            ]
        )
    else:
        lines.extend(
            [
                f"По выпускам {usd(p['turnover'])}   Общий множитель {usd(p['common_value'])}",
                f"Резерв с комиссией {usd(p['reserve'])}   Свободно {usd(p['free'])}",
                "Выпуск      Было   Оставить   Снять   Лимит",
            ]
        )
        for name, (n, price) in sorted(p["initial"].items()):
            q = p["buys"].get(name, 0)
            lines.append(
                f"{name:<10}{n:>6}{q:>11}{n - q:>8}{usd(price * feed.CENT):>9}"
            )
        if "spent" in p:
            lines.append(
                f"Покупки записаны   Списано {usd(p['spent'])}   Осталось {usd(p['balance'])}"
            )
        else:
            lines.append("Предложение до подтверждения покупок")
    return "\n".join(lines)


def run(args):
    folder = args.folder
    require(
        not (folder / "buys.json").exists() and not (folder / "closed").exists(),
        "покупки уже закрыты",
    )
    state = engine.resume(folder)
    require(engine.stage(state) == "buys", "сначала подтвердите продажи")
    s = feed.extract(state)
    plan = protect(s, args.radius_bp, engine.digest(state))
    if args.ticket or args.reply or args.simulate:
        require(plan["ticket"] is not None, "лимиты нарушены даже без покупок")
        if args.ticket:
            require(
                args.ticket.resolve().parent != folder.resolve()
                or args.ticket.name not in ("buys.json", "closed"),
                "служебное имя",
            )
            with args.ticket.open("x", encoding="utf-8") as file:
                json.dump(plan["ticket"], file, indent=2)
                file.write("\n")
        else:
            packet = (
                feed.read(args.reply) if args.reply else simulated(plan, args.simulate)
            )
            checked = verified_reply(s, plan, packet)
            future = engine.advance(state, checked["reply"])
            require(
                -sum(v["net"] for v in future["buys"]["buys"].values())
                == checked["spent"],
                "списание",
            )
            engine.commit_reply(folder, state, checked["reply"])
            plan.update(spent=checked["spent"], balance=checked["free"])
    return plan


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--radius-bp", type=int, default=100)
    parser.add_argument("--json", action="store_true")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--ticket", type=Path, help="создать бланк")
    action.add_argument("--reply", type=Path, help="внести заполненный ответ в счет")
    action.add_argument("--simulate", choices=feed.MODES, help="явная имитация TEST")
    args = parser.parse_args(argv)
    try:
        p = run(args)
        print(
            json.dumps(p, ensure_ascii=False, sort_keys=True)
            if args.json
            else describe(p)
        )
        return 0 if p["status"] == "PASS" else 1
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        IndexError,
        ArithmeticError,
    ) as error:
        print(
            "UNKNOWN - ответ или решение неполны"
            if str(error).startswith("UNKNOWN")
            else "STOP - проверьте этап, документ, лимиты и путь",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
