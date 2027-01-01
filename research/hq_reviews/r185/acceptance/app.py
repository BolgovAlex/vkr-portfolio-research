"""Портфель TEST. Сохраните один этап, затем подтвердите следующий"""

import argparse
import json
from pathlib import Path
import re
import sys

from r184.acceptance import app as engine
from r185 import feed
from r185.results.sol_2.api import make_book
from r185.acceptance import report


def parse_pairs(items, positions=False):
    data = {}
    for item in items:
        name, sep, value = item.partition("=")
        feed.require(
            sep and name and name not in data, "повтор или формат пары ключ=значение"
        )
        if positions:
            feed.require(re.fullmatch(r"[1-9][0-9]*", value), "количество акций")
            value = int(value)
        data[name] = value
    return data


def opening(args):
    if args.book is not None:
        feed.require(not (args.position or args.claim), "изменение загружаемого счета")
        return engine.load(args.book)
    original = feed.source.initial()
    if args.cash_usd is None:
        feed.require(not (args.position or args.claim), "задайте --cash-usd")
        return original
    return make_book(
        original["history"],
        args.cash_usd,
        parse_pairs(args.position, True),
        parse_pairs(args.claim),
    )


def export(state, path):
    page = report.html(state)
    with path.open("x", encoding="utf-8") as file:
        file.write(page)
    print("Отчет сохранен в новом файле HTML")


def demo(folder, model, mode):
    step = folder / "first"
    folder.mkdir()
    state = engine.open_step(step, feed.source.initial(), model)
    for k in ("sales", "buys", "close"):
        doc = engine.template(state)
        doc["data"] = (
            feed.source.closing()
            if k == "close"
            else engine.simulate(
                engine.requested(state), mode if k == "sales" else "full"
            )
        )
        state = engine.commit_reply(step, state, doc)
    engine.render(state)
    export(state, folder / "report.html")
    nxt = engine.load(step / "closed" / "next.json")
    engine.open_step(folder / "second", nxt, model)
    print("Сохранены первый шаг, report.html и следующий план в second")


def run():
    if len(sys.argv) > 1 and sys.argv[1] in ("show", "template", *engine.STAGES):
        return engine.cli()
    p = argparse.ArgumentParser(
        description=__doc__,
        epilog="Для каждого решения выбирайте отдельную папку. Все подтверждения действуют только в TEST",
    )
    sub = p.add_subparsers(dest="action", required=True)
    for action, help_text in [
        ("demo", "пройти пример и создать отчет"),
        ("plan", "создать решение"),
        ("report", "открыть сохраненный этап и вывести отчет"),
    ]:
        cmd = sub.add_parser(action, help=help_text)
        cmd.add_argument("folder", type=Path)
        if action in ("demo", "plan"):
            cmd.add_argument(
                "--model", choices=engine.MODELS, required=action == "plan", default="B"
            )
        if action == "demo":
            cmd.add_argument("--sales", choices=feed.MODES, default="full")
        if action == "plan":
            src = cmd.add_mutually_exclusive_group()
            src.add_argument(
                "--book", type=Path, help="начальный или сохраненный счет TEST-184"
            )
            src.add_argument(
                "--cash-usd", help="касса в USD с точностью до шести знаков после точки"
            )
            cmd.add_argument(
                "--position", action="append", default=[], metavar="TEST_A=11"
            )
            cmd.add_argument(
                "--claim", action="append", default=[], metavar="71/D/TEST_B=20.00"
            )
            cmd.add_argument("--json", action="store_true")
        if action == "report":
            cmd.add_argument(
                "--out",
                type=Path,
                help="новый файл HTML, без этого параметра выводится JSON",
            )
    for action, label in [
        ("sales", "подтвердить продажи"),
        ("buys", "подтвердить покупки"),
        ("close", "подтвердить платежи и закрытие"),
        ("template", "получить шаблон ответа"),
        ("show", "посмотреть свое решение"),
    ]:
        sub.add_parser(action, help=label)
    args = p.parse_args()
    if args.action == "demo":
        return demo(args.folder, args.model, args.sales)
    if args.action == "report":
        state = engine.resume(args.folder)
        if args.out is not None:
            return export(state, args.out)
        result = report.collect(state)
    else:
        result = engine.open_step(args.folder, opening(args), args.model)
        if not args.json:
            return engine.render(result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    try:
        run()
    except FileExistsError:
        sys.exit("STOP - для записи нужен новый файл или каталог")
    except ValueError as exc:
        msg = str(exc)
        sys.exit(
            msg if msg.startswith(("STOP ", "UNKNOWN ")) else "STOP - формат документа"
        )
    except (OSError, KeyError, TypeError, RecursionError):
        sys.exit("STOP - файл, порядок или формат данных")
