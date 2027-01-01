"""После закрытия TEST сопоставить сделки и удержание без изменения счета"""

import argparse, json, sys
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r198 import feed
from r198.feed import require
from r198.results.astra.api import rotation
from r198.results.sol_1.api import limits
from r198.results.sol_2.api import bridge, describe
from r198.results.sol_3.api import liquidity
from r198.results.sol_4.api import envelope


def passed(d):
    require(d["status"] == "PASS", "неполный разбор", "UNKNOWN")
    return d


def checks(points):
    return dict(
        caps=all(points[t]["caps_ok"] for t in ("mark", "close")),
        exits=all(points[t]["exit_ok"] for t in ("mark", "close")),
    )


def witness(s, kept, net):
    changed = feed.reduced(s, kept)
    require(passed(bridge(changed))["net"] == net, "свидетель")
    p = passed(limits(changed))["stages"]["DONE"]
    missing = {
        k: row["qty"] - kept.get(k, 0)
        for k, row in s["buys"].items()
        if row["qty"] != kept.get(k, 0)
    }
    return dict(
        status="PASS",
        count=sum(missing.values()),
        missing=missing,
        net=net,
        **checks(p),
        close_margin10=p["close"]["margin10"],
        close_inactive=p["close"]["inactive"],
    )


def choose(q, order, k, required=None):
    """Дополнить обязательные пропуски до k в порядке наибольшего вклада"""
    dropped = required.copy() if required else {name: 0 for name in q}
    remaining = k - sum(dropped.values())
    for name in order:
        take = min(remaining, q[name] - dropped[name])
        dropped[name] += take
        remaining -= take
        if not remaining:
            break
    require(not remaining, "недобор")
    return dropped


def constrained(s, net, points, exit_required, budget=10000):
    """Для фиксированного числа пропусков ослабить ограничения, затем проверить свидетель"""
    if not net:
        return dict(status="TIE")
    q = {k: v["qty"] for k, v in s["buys"].items()}
    held = feed.positions(s, "DONE")
    direction = 1 if net < 0 else -1
    bounds = []
    for phase, bar in (("mark", s), ("close", s["next"])):
        marks = {k: v * feed.CENT for k, v in bar["marks"].items()}
        gain = {k: -(marks[k] + s["buys"][k]["net"] // n) for k, n in q.items()}
        bounds.append(
            (
                points[phase]["nav"],
                gain,
                sorted(q, key=gain.get, reverse=True),
                marks,
                set(bar["active"]),
            )
        )
    close_gain = bounds[-1][1]
    order = sorted(q, key=lambda k: (-direction * close_gain[k], k))
    for k in range(1, min(sum(q.values()), budget) + 1):
        need = {name: 0 for name in q}
        for nav, change, rank, marks, active in bounds:
            ceiling = nav + sum(
                change[name] * n for name, n in choose(q, rank, k).items()
            )
            if ceiling <= 0:
                need = None
                break
            for name, n in held.items():
                cap = (
                    0
                    if exit_required and name not in active
                    else ceiling // (10 * marks[name])
                )
                if n > cap:
                    if n - cap > q.get(name, 0):
                        need = None
                        break
                    need[name] = max(need[name], n - cap)
            if need is None:
                break
        if need is None or sum(need.values()) > k:
            continue
        need = choose(q, order, k, need)
        value = net + sum(close_gain[name] * n for name, n in need.items())
        if value * direction <= 0:
            continue
        kept = {name: n - need[name] for name, n in q.items() if n > need[name]}
        candidate = witness(s, kept, value)
        if candidate["caps"] and (not exit_required or candidate["exits"]):
            return candidate
        return dict(status="UNKNOWN", lower=k, reason="BOUND_NOT_ATTAINED_BY_WITNESS")
    if sum(q.values()) > budget:
        return dict(status="UNKNOWN", lower=budget + 1, reason="BUDGET")
    return dict(status="IMPOSSIBLE")


def analyze(s):
    feed.validate(s)
    r = passed(rotation(s))
    l = passed(limits(s))
    b = passed(bridge(s))
    f = passed(liquidity(s))
    e = passed(envelope(s))
    require(
        r["net"]
        == b["net"]
        == e["net"]
        == Q(r["common"]) + Q(r["selection"]) - r["cost"]
        and b["residual"] == 0
        and b["gross"] == r["gross"]
        and b["fee"] == r["fee"]
        and b["slippage"] == r["slippage"],
        "вклад",
    )
    for stage in feed.STAGES:
        close = l["stages"][stage]["close"]
        cash = f["stages"][stage]
        require(
            b["nav"][stage]
            == close["nav"]
            == close["equity"] + cash["cash"] + cash["claims"]
            and 0 <= cash["before_credit"] == cash["cash"] - f["credited"],
            "баланс",
        )
    witnesses = {}
    for choice in ("low", "high", "flip"):
        v = e[choice]
        if v["kept"] is None:
            witnesses[choice] = dict(status="TIE" if not b["net"] else "IMPOSSIBLE")
        else:
            rec = witness(s, v["kept"], v["net"])
            if choice == "flip":
                require(
                    rec["count"] == v["count"] and rec["net"] * b["net"] < 0, "знак"
                )
            witnesses[choice] = rec
    for name in ("caps", "exit"):
        witnesses[name] = constrained(s, b["net"], l["stages"]["DONE"], name == "exit")
    return dict(
        step=s["step"],
        rotation=r,
        limits=l,
        bridge=b,
        liquidity=f,
        envelope=e,
        witnesses=witnesses,
    )


def reconcile(report, result):
    done = report["liquidity"]["stages"]["DONE"]
    require(
        report["bridge"]["nav"]["DONE"] == result["nav"]
        and done["cash"] == result["book"]["cash"]
        and done["remaining_claims"] == result["book"]["claims"]
        and result["residual"] == 0,
        "сохраненный счет",
    )


def usd(v):
    return ("−" if v < 0 else "") + f"{abs(v) // feed.USD},{abs(v) % feed.USD:06d}"


def render(report):
    b = report["bridge"]
    f = report["liquidity"]["stages"]["DONE"]
    lines = [
        f"TEST  /  Закрытый шаг {report['step']}  /  USD",
        describe(b),
        "",
        f"Осталось в кассе {usd(f['cash'])}, требований {usd(f['claims'])}",
        f"В том числе выручка к расчету {usd(f['pending_sales'])}",
        f"Комиссия {usd(b['fee'])}, уступка {usd(b['slippage'])}",
        "",
        "На закрытии",
    ]
    for stage, title in zip(feed.STAGES, ("Удержание", "Только продажи", "Все сделки")):
        p = report["limits"]["stages"][stage]["close"]
        broken = [
            name
            for name, k in (("10% на выпуск", "issue_ok"), ("80% на акции", "total_ok"))
            if not p[k]
        ]
        lines.append(
            title
            + "   "
            + ("нарушено " + ", ".join(broken) if broken else "лимиты соблюдены")
            + "   вне списка - "
            + (", ".join(p["inactive"]) or "нет")
        )
    lines += ["", "Минимум недокупленных акций для смены знака относительно удержания"]
    for key, label in (
        ("flip", "Без ограничений"),
        ("caps", "С лимитами на двух оценках"),
        ("exit", "С лимитами и выходом из неактивных"),
    ):
        w = report["witnesses"][key]
        if w["status"] == "PASS":
            missing = ", ".join(f"{n} × {v}" for n, v in sorted(w["missing"].items()))
            text = f"{w['count']} шт. ({missing}), разность {usd(w['net'])}"
        else:
            text = {
                "IMPOSSIBLE": "невозможно",
                "TIE": "исходная разность нулевая",
                "UNKNOWN": "минимум неизвестен",
            }[w["status"]]
        lines.append(label + "   " + text)
    lines += [
        "",
        "Цены закрытия известны только после сделок. Счет и заявки не изменены",
    ]
    return "\n".join(lines)


def main(argv=None):
    cmd = argparse.ArgumentParser(description=__doc__)
    cmd.add_argument("step", type=Path, help="папка решения с закрытием")
    cmd.add_argument("--json", action="store_true", help="суммы в миллионных USD")
    args = cmd.parse_args(argv)
    try:
        from r184.acceptance.app import resume

        state = resume(args.step)
        data = feed.extract(state)
        report = analyze(data)
        reconcile(report, state["close"]["result"])
        print(
            json.dumps(report, ensure_ascii=False, indent=2)
            if args.json
            else render(report)
        )
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
        RecursionError,
        ArithmeticError,
    ) as exc:
        sys.exit(
            str(exc)
            if str(exc).startswith(("STOP ", "UNKNOWN "))
            else "STOP документ шага"
        )


if __name__ == "__main__":
    main()
