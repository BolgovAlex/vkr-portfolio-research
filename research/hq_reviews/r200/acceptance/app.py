"""Учебный портфель TEST. Ввод, ответы, состояние счета и отчеты"""

import argparse, json, sys
from pathlib import Path
from r184.acceptance import app as engine
from r185.acceptance.app import opening
from r199.acceptance import app as guard
from r200 import feed
from r200.feed import require
from r200.acceptance import dashboard


def emit(path, content, folder):
    require(
        path.resolve()
        not in {
            (folder / k).resolve()
            for k in ("plan.json", "sales.json", "buys.json", "closed")
        },
        "служебное имя",
    )
    with path.open("x", encoding="utf-8") as file:
        file.write(content)


def display(state, as_json=False):
    screen = dashboard.screen(state)
    if as_json:
        print(json.dumps(screen, ensure_ascii=False, sort_keys=True))
    else:
        print(dashboard.brief(screen))


def sales_or_close(state, command, reply=None, mode=None):
    require(
        engine.stage(state) == command and command in ("sales", "close"),
        "ожидается другой этап",
    )
    if reply is not None:
        return feed.read(reply)
    packet = engine.template(state)
    if command == "close":
        require(
            engine.digest(state["book"]) == engine.digest(engine.feed.initial()),
            "образец только для начального счета TEST",
        )
        packet["data"] = engine.feed.closing()
    else:
        packet["data"] = engine.simulate(engine.requested(state), mode)
    return packet


def protected_purchase(folder, mode=None, reply=None, ticket=None):
    opts = argparse.Namespace(
        folder=folder, simulate=mode, reply=reply, ticket=ticket, radius_bp=feed.RADIUS
    )
    return guard.run(opts)


def demo(folder, model, mode):
    """Пишем отдельные документы и читаем перед каждой операцией"""
    folder.mkdir()
    step = folder / "first"
    engine.open_step(step, engine.feed.initial(), model)
    state = engine.resume(step)
    engine.commit_reply(step, state, sales_or_close(state, "sales", mode=mode))
    state = engine.resume(step)
    before = dashboard.screen(state)
    emit(folder / "orders.html", dashboard.render(before), step)
    if before["blocked"]:
        print(dashboard.brief(before))
        print("Покупки не записаны. Откройте orders.html")
        return
    protected_purchase(step, mode="full")
    state = engine.resume(step)
    engine.commit_reply(step, state, sales_or_close(state, "close"))
    final = dashboard.screen(engine.resume(step))
    emit(folder / "report.html", dashboard.render(final), step)
    engine.open_step(
        folder / "second", engine.load(step / "closed" / "next.json"), model
    )
    print(dashboard.brief(final))
    print(
        "Откройте orders.html для решения до покупок и report.html для итога. Следующий план сохранен в second"
    )


def parse(argv):
    p = argparse.ArgumentParser(
        description=__doc__,
        prog="vkr.py",
        epilog="Начните с demo и укажите новую папку. Все записи локальные. Подключения к брокеру нет",
        allow_abbrev=False,
    )
    sub = p.add_subparsers(dest="action", required=True, metavar="действие")

    def cmd(name, help_text):
        c = sub.add_parser(
            name, help=help_text, description=help_text, allow_abbrev=False
        )
        c.add_argument("folder", type=Path, metavar="КАТАЛОГ")
        return c

    d = cmd("demo", "пройти пример и получить два отчета HTML")
    d.add_argument("--model", choices=feed.MODELS, default="B")
    d.add_argument("--sales", choices=feed.MODES, default="full")
    plan = cmd(
        "plan",
        "начать шаг H, B или M с примера, своих остатков TEST или сохраненного счета",
    )
    plan.add_argument("--model", choices=feed.MODELS, required=True)
    src = plan.add_mutually_exclusive_group()
    src.add_argument("--book", type=Path)
    src.add_argument("--cash-usd")
    plan.add_argument("--position", action="append", default=[], metavar="TEST_A=11")
    plan.add_argument(
        "--claim", action="append", default=[], metavar="71/D/TEST_B=20.00"
    )
    show = cmd("show", "продолжить с последнего ответа и увидеть следующий шаг")
    cmd("report", "открыть сохраненный этап и создать автономный отчет").add_argument(
        "--out", type=Path, required=True
    )
    cmd("template", "получить бланк ответа текущего этапа").add_argument(
        "--out", type=Path, required=True
    )
    sales = cmd("sales", "подтвердить продажи")
    buys = cmd("buys", "ввести защищенные покупки при диапазоне цен ±1%")
    cmd("skip", "явно подтвердить отсутствие покупок при блокировке")
    close = cmd("close", "подтвердить платежи и цены следующей оценки")
    for x in (sales, buys, close):
        g = x.add_mutually_exclusive_group(required=True)
        g.add_argument("--reply", type=Path)
        if x is close:
            g.add_argument(
                "--sample", action="store_true", help="закрытие исходного примера"
            )
        else:
            g.add_argument("--simulate", choices=feed.MODES)
    for x in (plan, show, sales, buys, close):
        x.add_argument("--json", action="store_true")
    for name, desc in (
        ("repair", "рассчитать восстановление лимитов"),
        ("buffer", "восстановить лимиты с запасом на переоценку"),
        ("trades", "разложить результат закрытого шага"),
        ("history", "сопоставить две модели на сохраненной истории США"),
    ):
        sub.add_parser(name, help=desc)
    return p.parse_args(argv)


def run(argv):
    action = argv[0] if argv else ""
    if action == "repair":
        from r195.acceptance.app import main as repair

        return repair(argv[1:])
    if action == "buffer":
        from r196.acceptance.app import main as buffer

        old = sys.argv
        try:
            sys.argv = ["vkr.py buffer", *argv[1:]]
            return buffer()
        finally:
            sys.argv = old
    if action == "trades":
        from r198.acceptance.app import main as trades

        return trades(argv[1:])
    if action == "history":
        from r197.acceptance.app import main as history

        return history(argv[1:])
    opts = parse(argv)
    action = opts.action
    folder = opts.folder
    if action == "demo":
        return demo(folder, opts.model, opts.sales)
    if action == "plan":
        return display(engine.open_step(folder, opening(opts), opts.model), opts.json)
    state = engine.resume(folder)
    stage = engine.stage(state)
    if action == "report":
        emit(opts.out, dashboard.render(dashboard.screen(state)), folder)
        print("Отчет сохранен. Откройте файл в браузере")
        return
    if action == "template":
        if stage == "buys":
            require(
                feed.protection(state)["ticket"] is not None, "покупки заблокированы"
            )
            protected_purchase(folder, ticket=opts.out)
        else:
            emit(
                opts.out,
                json.dumps(engine.template(state), indent=2, ensure_ascii=False) + "\n",
                folder,
            )
        print("Бланк сохранен. Подтвердите каждую строку перед записью")
        return
    if action == "buys":
        require(stage == "buys", "ожидается другой этап")
        protected_purchase(folder, opts.simulate, opts.reply)
        state = engine.resume(folder)
    if action == "skip":
        require(
            stage == "buys" and feed.protection(state)["status"] == "STOP",
            "только для заблокированного пакета",
        )
        reply = engine.template(state)
        reply["data"] = engine.simulate(engine.requested(state), "none")
        state = engine.commit_reply(folder, state, reply)
        print("Покупок нет. Нарушение лимита старых позиций остается")
    if action in ("sales", "close"):
        doc = sales_or_close(state, action, opts.reply, getattr(opts, "simulate", None))
        state = engine.commit_reply(folder, state, doc)
    return display(state, getattr(opts, "json", False))


def main(argv=None):
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except FileExistsError:
        sys.exit("STOP - файл или каталог уже существует")
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        ArithmeticError,
        OSError,
        RecursionError,
    ) as e:
        if str(e).startswith("UNKNOWN"):
            sys.exit("UNKNOWN - нет данных или подтверждение неполно")
        sys.exit(
            "STOP - проверьте состояние, документ и пределы. Команда show покажет сохраненный этап"
        )
