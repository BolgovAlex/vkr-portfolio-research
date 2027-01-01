"""Потеря относительно цели в закрытом шаге TEST, без записи в счет"""

import argparse, json, sys
from decimal import Decimal
from pathlib import Path
from r204 import feed, prepare
from r204.results.sol_2.api import bridge
from r204.results.sol_4.api import without_ticket


def anonymize(c):
    hidden = {
        k: v for k, v in c.items() if k not in ("protected", "approved", "queue", "id")
    }
    hidden.update(
        id="TEST",
        queue="TEST",
        approved={k: dict(g=o["g"]) for k, o in c["approved"].items()},
    )
    return hidden


def closed(folder):
    state = prepare.engine.resume(folder)
    feed.require(prepare.engine.stage(state) == "done", "нужен закрытый шаг TEST")
    key = "TEST"
    p = prepare.plan(state)
    g = prepare.queue(state, p, key, None)
    r = prepare.outcome(state, g, key)
    return anonymize(feed.combine(p, g, r, prepare.ending(state, key)))


def audit(c):
    b = bridge(c)
    known = c.get("protected") is not None
    d = {
        k: b[k]
        for k in (
            "model",
            "step",
            "next_step",
            "start",
            "nav",
            "reference",
            "cash_end",
            "claims_end",
            "execution",
            "initial",
            "gate_effect",
            "protection",
            "response",
            "after_gate",
            "total",
            "fees",
        )
    }
    d.update(ticket=known, unit="microUSD", loss_bp=b["bp"]["total"])
    if not known:
        z = without_ticket(c)
        feed.require(
            z["combined"] == b["after_gate"] and z["execution"] == b["execution"],
            "вклад очереди",
        )
        d["quantity_unique"] = z["quantity_unique"]
        for field in ("protection", "response"):
            d[field] = z[field]["exact"]
            d[field + "_range"] = [z[field]["lo"], z[field]["hi"]]
    return d


def usd(x):
    return (
        "UNKNOWN"
        if x is None
        else format(Decimal(x) / feed.USD, ".6f").replace(".", ",")
    )


def text(d):
    def part(key):
        if d[key] is not None:
            return usd(d[key])
        lo, hi = d.get(key + "_range", [None, None])
        return (
            "UNKNOWN"
            if lo is None or hi is None
            else f"UNKNOWN от {usd(lo)} до {usd(hi)}"
        )

    loss = d["total"]
    rate = (
        "UNKNOWN"
        if loss is None
        else format(Decimal(loss) * 10000 / d["start"], ".4f").replace(".", ",")
    )
    note = (
        "Очередь известна из условия примера"
        if d["ticket"]
        else "Бланка нет. Количества однозначны по ответам"
        if d["quantity_unique"]
        else "Бланка нет. Для каждой покупки исполнение <= отправка <= разрешенное количество"
    )
    return "\n".join(
        (
            f"TEST {d['model']} | шаг {d['step']} -> {d['next_step']} | USD",
            f"Итог счета {usd(d['nav'])} | ориентир {usd(d['reference'])}",
            f"Касса {usd(d['cash_end'])} | открытые требования {usd(d['claims_end'])}",
            f"Отставание от цели {usd(loss)} USD ({rate} б.п. начального капитала)",
            "Отрицательное значение означает опережение ориентира",
            f"Цена и расходы {usd(d['execution'])}, включая комиссию {usd(d['fees'])}",
            f"Начальное сокращение {usd(d['initial'])} | проверка после продаж {usd(d['gate_effect'])}",
            f"Защита и ответ вместе {usd(d['after_gate'])}",
            note,
            f"  Защита {part('protection')} | ответ {part('response')}",
            "Это учебная модель. Ориентир не гарантирует доступную сделку",
        )
    )


def main(args):
    p = argparse.ArgumentParser(description=__doc__)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("folder", nargs="?", type=Path, metavar="КАТАЛОГ")
    source.add_argument(
        "--example",
        choices=[m + "/" + r for m in feed.MODELS for r in feed.MODES],
        metavar="МОДЕЛЬ/ОТВЕТ",
        help="Например, B/guard_half",
    )
    p.add_argument(
        "--without-ticket", action="store_true", help="Скрыть очередь примера"
    )
    p.add_argument("--json", action="store_true", help="Суммы в миллионных долях USD")
    opt = p.parse_args(args)
    try:
        if opt.folder is not None:
            c = closed(opt.folder)
        else:
            c = next(x for x in feed.cases() if x["id"] == opt.example)
            if opt.without_ticket:
                c = anonymize(c)
        d = audit(c)
        print(json.dumps(d, ensure_ascii=False, indent=2) if opt.json else text(d))
    except (ValueError, TypeError, KeyError, OSError) as exc:
        print(f"Разбор остановлен - {exc}", file=sys.stderr)
        return 2
    return 0
