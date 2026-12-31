"""США 1997-2021. Публичный просмотр и явный локальный повтор без торговли"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
OUTPUT = HERE / "acceptance/output"
ROLES = HERE / "results"
BOOKS = ("H", "B", "M", "E")
NAMES = {
    "H": "Исторический Келли",
    "B": "Келли с бустингом",
    "M": "Марковиц",
    "E": "Равные доли",
}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)


def public_date(day, book, after):
    def lookup(name):
        with (OUTPUT / (name + ".jsonl")).open(encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                if row["day"] == day and row["book"] == book:
                    return row
        raise ValueError("Нет сигнала")

    result = lookup("signals")
    if after:
        result["after"] = lookup("after")["after"]
    return result


def signal(record, book, details):
    from r133.results.astra.api import describe
    from r133.results.sol_1.api import plan

    job, orders, nodes, before, _ = record
    state = before[book]
    selection = describe(job, orders[book], nodes, book)
    instructions = plan(job, orders[book], state["positions"])
    d = selection["public"]
    t = instructions["public"]
    result = dict(
        day=job["day"],
        book=book,
        prior=state["prior"],
        decision={
            key: d[key]
            for key in (
                "ready",
                "size",
                "good",
                "common",
                "eligible",
                "positive",
                "method",
                "reason",
            )
        },
        trades_in_weights={key: t[key] for key in ("buys", "sells", "exits", "status")},
    )
    if details:
        result["private"] = dict(
            before=state,
            selection=selection["private"],
            trades_in_weights=instructions["private"],
        )
    return result


def after_month(record, book, cut, details):
    job, orders, _, _, closed = record
    close = closed[book]
    out = dict(
        end=job["end"],
        phase=close["status"],
        substitution=close["missing_weight"] > 0,
        execution="UNKNOWN",
        spendable="UNKNOWN",
        continuous_shares="STOP",
    )
    if details:
        out["private"] = {"close_in_weights": close}
    if cut is None:
        out["independent_entry"] = {"status": "NO_NOMINAL_COVERAGE"}
        return out
    from r133.results.sol_3.api import claims
    from r133.results.sol_4.api import purchase

    j, goals, s, frame, following, sizes = cut
    if job != j or goals[book] != orders[book] or job["day"] != s["day"]:
        raise ValueError("Несовместимые состояния")
    size = sizes[book]
    buy = purchase(job, orders[book], s, size, frame, following)
    rights = claims(job, s, size, frame, following)
    v = buy["public"]
    r = rights["public"]
    if (v["positive"], v["missing"]) != (r["positive"], r["missing"]):
        raise ValueError("Конфликт количества")
    out["independent_entry"] = dict(
        status="CONDITIONAL",
        entry_session=frame["span"][1],
        common_session=following["span"][1] if following is not None else None,
        **{
            key: v[key]
            for key in (
                "targets",
                "positive",
                "missing",
                "zero",
                "transferred",
                "censored",
                "transfer_unknown",
            )
        },
        claims={
            key: r[key]
            for key in ("elapsed", "pending", "unknown", "shared", "unresolved")
        },
    )
    if details:
        out["private"].update(purchase=buy["private"], claims=rights["private"])
    return out


def replay_date(root, day, book, after, details):
    from r133 import feed
    from r133.results.sol_2.api import walk

    record = None
    for record in walk(root, day, after):
        pass
    if record is None or record[0]["day"] != day:
        raise ValueError("Нет состояния")
    row = signal(record, book, details)
    if after:
        cut = None
        if day >= feed.LATE:
            (cut,) = feed.cuts(root, first=day, through=day)
        row["after"] = after_month(record, book, cut, details)
    return row


def history(root):
    if root is None:
        return load(OUTPUT / "history.json")
    from r133.results.sol_2.api import history as replay

    return replay(root)


def example():
    from r133.results.sol_1.example import demo

    result = demo()
    if result != load(ROLES / "sol_1/output/demo.json"):
        raise ValueError("Повтор демонстрации")
    return result


def history_text(data):
    lines = ["США  |  Старт 100 000 USD  |  Доли  |  Данные разработки"]
    for field, label in (
        ("strict", "Без подстановок"),
        ("flat", "Продолжение с нулевым изменением пропусков"),
    ):
        period = data[field]
        lines.extend(
            [
                "",
                f"{label} до {period['end']}, {period['months']} мес.",
                "Метод                    Капитал, USD     За год    Просадка",
            ]
        )
        for k in BOOKS:
            r = period["books"][k]
            lines.append(
                f"{k}  {NAMES[k]:<21}{r['nav_usd']:>13,.2f} {r['cagr']:>10.2%} {r['max_drawdown']:>10.2%}"
            )
    counts = data["flat"]["books"]["H"]
    lines.extend(
        [
            "",
            f"Допуск к выбору акций в {counts['ready_months']} месяцах, в деньгах {counts['cash_rule_months']}",
            "Первый пропуск у положительной позиции H  "
            + data["first_missing"]["H"]["end"],
            "Непрерывный счет в целых акциях на широком рынке  0/25 лет",
            "Фактические исполнения и доступность денег неизвестны",
        ]
    )
    return "\n".join(lines)


def date_text(data):
    d, t = data["decision"], data["trades_in_weights"]
    lines = [
        f"{data['day']}  |  {d['method']}  |  Вход {data['prior']}",
        f"Допуск к акциям  {'да' if d['ready'] else 'нет'}",
        f"Кандидаты {d['size']}, общих месяцев {d['common']}, пригодных для обучения {d['good']}",
        f"Выбрано {d['eligible']}, положительных целей {d['positive']}",
        f"Изменения долей  покупки {t['buys']}, продажи {t['sells']}, из них выходы без связи {t['exits']}",
    ]
    if not d["ready"]:
        lines.append(str(d["reason"]))
    if "after" in data:
        a = data["after"]
        lines += [
            "",
            f"Закрытие {a['end']}  |  {a['phase']}  |  Подстановка за месяц  {'да' if a['substitution'] else 'нет'}",
        ]
        u = a["independent_entry"]
        if u["status"] == "NO_NOMINAL_COVERAGE":
            lines.append("Для покупки в штуках нет номинального среза")
        else:
            c = u["claims"]
            lines.extend(
                [
                    f"Отдельный вход без старых акций по условной цене {u['entry_session']}",
                    f"Целей {u['targets']}, покупок {u['positive']}, нулевых количеств {u['zero']}, неизвестных {u['missing']}",
                    f"Календарь прав  срок наступил {c['elapsed']}, ожидаются {c['pending']}, неизвестно {c['unknown']}",
                    f"Перенос единицы  подтвержден {u['transferred']}, неизвестен {u['transfer_unknown']}, за границей {u['censored']}",
                ]
            )
        lines.append(
            "Непрерывный счет в акциях остановлен. Фактические сделки и зачисления неизвестны"
        )
    return "\n".join(lines)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    for name in ("history", "date", "demo"):
        parser = modes.add_parser(name)
        parser.add_argument("--json", action="store_true", help="Вывод в JSON")
        if name != "demo":
            parser.add_argument(
                "--data",
                type=Path,
                help="Локальный каталог R133_DATA для полного повтора",
            )
        if name == "date":
            parser.add_argument("day", help="Точная дата сигнала в формате ГГГГ-ММ-ДД")
            parser.add_argument("book", choices=BOOKS)
            parser.add_argument(
                "--after",
                action="store_true",
                help="Добавить последующую оценку и пример покупки",
            )
            parser.add_argument(
                "--details",
                action="store_true",
                help="Только локально с --data. Показать частные позиции в JSON",
            )
    args = cli.parse_args(argv)
    if getattr(args, "details", False) and args.data is None:
        cli.error("--details требует --data")
    try:
        if args.mode == "demo":
            result = example()
            print(
                encode(result)
                if args.json
                else (ROLES / "sol_1/output/demo.md").read_text(encoding="utf-8")
            )
            return 0
        mode = "LOCAL_REPLAY" if args.data is not None else "PUBLISHED"
        if args.mode == "history":
            result = history(args.data)
            if result["status"] != "OK_CONDITIONAL":
                raise ValueError("Неполный счет")
            render = history_text
        else:
            if args.data is None:
                result = public_date(args.day, args.book, args.after)
            else:
                result = replay_date(
                    args.data, args.day, args.book, args.after, args.details
                )
            if result["trades_in_weights"]["status"] != "OK":
                raise ValueError("Не определены инструкции")
            render = date_text
        if args.json or getattr(args, "details", False):
            print(encode({"source": mode, **result}))
        else:
            print(
                "Локальный повтор" if args.data is not None else "Опубликованная сводка"
            )
            print(render(result))
        return 0
    except (
        ValueError,
        TypeError,
        ArithmeticError,
        KeyError,
        IndexError,
        OSError,
        ImportError,
        RuntimeError,
        StopIteration,
    ) as error:
        print(
            f"STOP ({type(error).__name__})  Проверьте дату сигнала, версию файлов и доступ к входам",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
