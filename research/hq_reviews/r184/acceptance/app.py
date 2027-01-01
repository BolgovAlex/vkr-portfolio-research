"""Учебный портфель TEST. Каждый ответ относится к одному заранее сохраненному запросу"""

import argparse
from uuid import uuid4
from fractions import Fraction
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r184 import feed
from r184.results.astra.api import forecast, target as kelly
from r184.results.sol_1.api import target as markowitz, guard
from r184.results.sol_2.api import finish, load, save
from r184.results.sol_3.api import events
from r184.results.sol_4.api import orders, fill

MODELS = ("H", "B", "M")
STAGES = ("sales", "buys", "close")


def digest(value):
    return sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def analyze(book):
    return with_scores(book, forecast(book))


def with_scores(book, scores):
    ctx = feed.snapshot(book)
    feed.require(scores["last_label_step"] == ctx["step"] - 1, "горизонт оценок")
    choices = {}
    for m in MODELS:
        ranking = "B" if m == "B" else "H"
        selected = scores[ranking]["ranked"][:8]
        target = (markowitz if m == "M" else kelly)(ctx, selected)
        ticket = orders(ctx, target)
        choices[m] = dict(
            ranking=ranking, selected=selected, target=target, ticket=ticket
        )
    return dict(book=book, scores=scores, choices=choices)


def begin(analysis, model):
    feed.require(model in MODELS, "метод")
    return dict(**analysis, model=model)


def selected(state):
    return state["choices"][state["model"]]


def stage(state):
    for k in STAGES:
        if k not in state:
            return k
    return "done"


def requested(state):
    k = stage(state)
    if k == "sales":
        return selected(state)["ticket"]["sells"]
    if k == "buys":
        return state["sales"]["guard"]["buys"]
    feed.require(k == "close", "шаг уже закрыт")
    book = state["book"]
    return dict(
        step=book["step"],
        credits=dict.fromkeys(book["claims"]),
        dividends=dict.fromkeys(book["old"]),
        next=dict(
            step=book["step"] + 1,
            active=None,
            marks=dict.fromkeys(book["history"][-1]["marks"]),
        ),
    )


def template(state):
    k = stage(state)
    packet = requested(state)
    if k != "close":
        packet = dict.fromkeys(packet)
    return dict(request=digest(state), stage=k, data=packet)


def simulate(side, mode):
    feed.require(mode in ("full", "half", "none"), "режим TEST")

    def reply(q, p):
        n = {"full": abs(q), "half": abs(q) // 2, "none": 0}[mode]
        return [n if q > 0 else -n, p if n else None]

    return {key: reply(*order) for key, order in side.items()}


def advance(state, reply):
    k = stage(state)
    feed.require(k in STAGES, "шаг уже закрыт")
    feed.exact(reply, ("request", "stage", "data"))
    feed.require(
        reply["stage"] == k and reply["request"] == digest(state),
        "ответ к другому запросу",
    )
    book = state["book"]
    ctx = feed.snapshot(book)
    data = reply["data"]
    if k == "sales":
        sales = fill(requested(state), data)
        packet = dict(sales=sales, guard=guard(ctx, selected(state)["ticket"], sales))
    elif k == "buys":
        buys = fill(requested(state), data)
        gate = state["sales"]["guard"]
        feed.require(
            -sum(r["net"] for r in buys.values()) <= gate["reserve"] <= ctx["cash"],
            "лимит кассы",
        )
        packet = dict(buys=buys)
    else:
        feed.exact(data, ("step", "credits", "dividends", "next"))
        feed.require(feed.integer(data["step"]) == ctx["step"], "дата подтверждений")
        sales = state["sales"]["sales"]
        payments = events(ctx, sales, data["credits"], data["dividends"])
        result = finish(book, sales, state["buys"]["buys"], payments, data["next"])
        packet = dict(payments=payments, result=result)
    return {**state, k: dict(reply=reply, **packet)}


def _write(path, obj):
    data = dict(value=obj, checksum=digest(obj))
    with NamedTemporaryFile(
        mode="w", dir=path.parent, encoding="utf-8", delete_on_close=False
    ) as tmp:
        json.dump(data, tmp, ensure_ascii=False, indent=2, sort_keys=True)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)


def _read(path):
    doc = feed.read(path)
    feed.exact(doc, ("value", "checksum"))
    feed.require(
        doc["checksum"] == digest(doc["value"]), "сохраненный документ изменен"
    )
    return doc["value"]


def open_step(folder, book, model):
    state = begin(analyze(book), model)
    state["decision_id"] = uuid4().hex
    folder.mkdir(exist_ok=True)
    feed.require(not any(folder.iterdir()), "нужен пустой каталог")
    _write(folder / "plan.json", state)
    return state


def resume(folder):
    state = _read(folder / "plan.json")
    feed.snapshot(state["book"])
    for k in STAGES:
        file = (
            folder / (k + ".json") if k != "close" else folder / "closed" / "close.json"
        )
        if file.exists():
            feed.require(stage(state) == k, "пропущен документ")
            receipt = _read(file)
            state = advance(state, receipt["reply"])
            feed.require(digest(receipt) == digest(state[k]), "изменен результат")
    if stage(state) == "done":
        feed.require(
            digest(load(folder / "closed" / "next.json"))
            == digest(state["close"]["result"]["book"]),
            "изменен счет",
        )
    return state


def commit_reply(folder, state, reply):
    k = stage(state)
    feed.require(
        _read(folder / "plan.json")["decision_id"] == state["decision_id"],
        "каталог другого решения",
    )
    new = advance(state, reply)
    if k == "close":
        with TemporaryDirectory(dir=folder) as temp:
            path = Path(temp) / "closed"
            path.mkdir()
            _write(path / "close.json", new[k])
            save(path / "next.json", new[k]["result"]["book"])
            feed.require(not (folder / "closed").exists(), "шаг уже закрыт")
            path.rename(folder / "closed")
    else:
        _write(folder / (k + ".json"), new[k])
    return new


def usd(x):
    whole, part = divmod(abs(x), feed.USD)
    return ("-" if x < 0 else "") + f"{whole:,}.{part:06d}".replace(",", " ").replace(
        ".", ","
    )


def listing(side):
    return (
        ", ".join(
            f"{key} {q:+d} по {p // 100},{p % 100:02d}"
            for key, (q, p) in sorted(side.items())
        )
        or "нет"
    )


def render(state):
    ctx = feed.snapshot(state["book"])
    plan = selected(state)
    print(f"TEST | шаг {ctx['step']} | {state['model']} | все суммы в USD")
    print(
        f"Капитал {usd(ctx['nav'])} | касса {usd(ctx['cash'])} | требования {usd(sum(ctx['claims'].values()))}"
    )
    for m in MODELS:
        c = state["choices"][m]
        print(
            f"{m} | отбор {c['ranking']} | предварительный резерв {usd(c['ticket']['reserve'])}"
        )
    print("H и B используют Келли, Марковиц M берет список H")
    names = state["scores"][plan["ranking"]]
    print(
        "Первые восемь по прогнозу, б.п. | "
        + ", ".join(
            f"{key} {Fraction(names['score_bp'][key]):.2f}" for key in plan["selected"]
        )
    )
    for key in sorted(ctx["old"].keys() - set(plan["selected"])):
        print(
            key,
            "| выход за пределы восьмерки"
            if key in names["ranked"]
            else "| вне активного списка",
        )
    for key, qty in sorted(plan["target"].items()):
        demand = qty - ctx["old"].get(key, 0)
        planned = plan["ticket"]["buys"].get(key, [0])[0]
        if demand > planned:
            print(key, f"| касса ограничила покупку до {planned} из {demand}")
    print(
        "Цели в акциях | "
        + ", ".join(
            f"{key} {plan['target'].get(key, 0)}"
            for key in sorted(set(plan["target"]) | ctx["old"].keys())
        )
    )
    print("Продажи | " + listing(plan["ticket"]["sells"]))
    if "sales" not in state:
        print("Покупки ожидают подтверждения продаж")
    else:
        g = state["sales"]["guard"]
        print(
            "Требование по новым продажам | "
            + usd(sum(row["net"] for row in state["sales"]["sales"].values()))
        )
        print("Разрешенные покупки | " + listing(g["buys"]))
        print(f"Допуск {g['status']} | резерв {usd(g['reserve'])}")
        if g["status"] == "BREACH":
            print(
                "Лимит уже превышен после продаж | остаются в силе проведенные продажи"
            )
            for key, limit in (("margin10_x10", 10), ("margin80_x10", 80)):
                if g[key] < 0:
                    v = -g[key]
                    print(
                        f"Превышение {limit}% | {v // 10000000},{v % 10000000:07d} USD"
                    )
            for key, old in sorted(ctx["old"].items()):
                qty = old + state["sales"]["sales"].get(key, {"qty": 0})["qty"]
                if 10 * qty * ctx["marks"][key] * feed.CENT > g["nav_sales"]:
                    print(key, "| выше 10% после продаж")
    if "buys" in state:
        print(
            "Списано за покупки с комиссией | "
            + usd(-sum(r["net"] for r in state["buys"]["buys"].values()))
        )
    if "close" in state:
        result = state["close"]["result"]
        b = result["book"]
        print(
            f"Итог {usd(result['nav'])} | касса {usd(b['cash'])} | требования {usd(sum(b['claims'].values()))}"
        )
        print(
            f"Комиссии {usd(result['fees'])} | проскальзывание {usd(result['slippage'])} | невязка {usd(result['residual'])}"
        )
        print(
            "Остатки | "
            + (", ".join(f"{k} {v}" for k, v in sorted(b["old"].items())) or "нет")
        )
        print(
            "Превышения на закрытии | "
            + (
                ", ".join(f"{limit}%" for limit in (80, 10) if result[f"breach{limit}"])
                or "нет"
            )
        )
        print("Новый счет сохранен в closed/next.json")
    else:
        print("Следующий шаг | " + stage(state))


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    for action in ("plan", "show", "template", *STAGES):
        parser = sub.add_parser(action)
        parser.add_argument("folder", type=Path)
        if action != "template":
            parser.add_argument("--json", action="store_true")
        if action == "plan":
            parser.add_argument("--book", type=Path)
            parser.add_argument("--model", choices=MODELS, required=True)
        if action in STAGES:
            g = parser.add_mutually_exclusive_group(required=True)
            g.add_argument("--reply", type=Path)
            if action == "close":
                g.add_argument("--sample", action="store_true")
            else:
                g.add_argument("--simulate", choices=("full", "half", "none"))
    args = p.parse_args()
    action = args.action
    if action == "plan":
        book = load(args.book) if args.book else feed.initial()
        state = open_step(args.folder, book, args.model)
    else:
        state = resume(args.folder)
        if action == "template":
            print(json.dumps(template(state), ensure_ascii=False, indent=2))
            return
        if action in STAGES:
            feed.require(stage(state) == action, "ожидается другой этап")
            if args.reply:
                reply = feed.read(args.reply)
            else:
                reply = template(state)
                if action == "close":
                    feed.require(
                        digest(state["book"]) == digest(feed.initial()),
                        "образец только для начального примера",
                    )
                    reply["data"] = feed.closing()
                else:
                    reply["data"] = simulate(requested(state), args.simulate)
            state = commit_reply(args.folder, state, reply)
    if args.json:
        print(json.dumps(state, ensure_ascii=False, indent=2))
    else:
        render(state)


if __name__ == "__main__":
    try:
        cli()
    except ValueError as exc:
        msg = str(exc)
        sys.exit(
            msg if msg.startswith(("STOP ", "UNKNOWN ")) else "STOP - формат документа"
        )
    except (OSError, KeyError, TypeError, RecursionError):
        sys.exit("STOP - файл, порядок или формат данных")
