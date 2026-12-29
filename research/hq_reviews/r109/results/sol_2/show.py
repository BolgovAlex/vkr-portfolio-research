"""Просмотр сохраненного шага TEST."""

import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r109")
ROLE = Path(__file__).resolve().parent


def load(name):
    path = ROLE / f"{name}.py"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _format_money(value, scale, digits):
    if value is None:
        return "-"
    whole, rest = divmod(abs(value), scale)
    prefix = "-" if value < 0 else ""
    grouped = f"{whole:,}".replace(",", " ")
    return f"{prefix}{grouped},{rest:0{digits}d}"


def usd(value):
    return _format_money(value, 1_000_000, 6)


def usd_slack(value):
    return _format_money(value, 10_000_000, 7)


def usd_price(value):
    return _format_money(value, 100, 2)


def shares(value):
    return f"{value:+d}" if value else "0"


def _table(headers, rows, left_columns=()):
    widths = [max(len(label), *(len(row[i]) for row in rows)) for i, label in enumerate(headers)]

    def line(values):
        return "  ".join(value.ljust(widths[i]) if i in left_columns else value.rjust(widths[i])
                         for i, value in enumerate(values)).rstrip()
    return [line(headers), *(line(row) for row in rows)]


def render(view):
    plan, result, next_step = view["plan"], view["result"], view["next"]
    gate_text = {"ADMITTED": "условия выполнены", "SALE_FAILED": "обязательная продажа не прошла",
                 "NO_GUARANTEE": "гарантии нет, разрешены только продажи"}
    action_text = {"FULL": "исходный пакет сохранен", "CUT": "покупки сокращены",
                   "STOP": "покупки заблокированы"}
    outcomes = {"FILLED": "Исполнено", "LIMIT_REFUSAL": "Отказ по лимиту",
                "SALE_FAILED": "Отменено условием", "NO_GUARANTEE": "Покупка запрещена",
                "CUT": "Снято защитой", "NO_ORDER": "Без заявки"}
    lines = [
        f"TEST {view['model']}, бюджет {view['budget']}, шаг {view['step']}",
        "",
        "ДО СДЕЛКИ",
        f"Стоимость счета {usd(plan['nav'])} USD, доступная касса {usd(plan['opening'])} USD",
        f"Касса до зачисления {usd(plan['cash_before_release'])} USD, зачислено {usd(plan['released_claims'])} USD",
        f"{plan['action']} - {action_text[plan['action']]}",
        ("Обязательные продажи " + (", ".join(plan["required"]) or "отсутствуют")
         if plan["required"] is not None else "Условный пакет отсутствует"),
        f"Исходный резерв {usd(plan['initial_reserve'])} USD, условный резерв {usd(plan['conditional_reserve'])} USD",
        f"Гарантия по запасам 80% и 10%, USD   {usd_slack(plan['guarantee80'])}   {usd_slack(plan['guarantee10'])}",
        "Подписанные количества в акциях, отметка и лимит в USD",
    ]
    planned_rows = [[row["key"], str(row["old"]), usd_price(row["mark"]), str(row["target"]),
                     shares(row["initial"]), shares(row["conditional"]), usd_price(row["limit"]),
                     "да" if row["required"] else "-"] for row in plan["positions"]]
    lines.extend(_table(["Выпуск", "Было", "Отметка", "Цель", "Подано исходно", "При условии", "Лимит", "Обяз."],
                        planned_rows, (0,)))
    confirmation = ("Подтвержденные обязательные продажи " + (", ".join(result["confirmed"]) or "отсутствуют")
                    if result["confirmed"] is not None else "Контроль подтверждений отсутствует")
    lines.extend(["", "ПОСЛЕ СДЕЛКИ", f"{result['gate']} - {gate_text[result['gate']]}", confirmation,
                  f"Выпущенный резерв {usd(result['reserve'])} USD, списано за покупки {usd(result['paid'])} USD",
                  "Предложения и отметки в USD, префикс минус означает продажу"])
    notes = [[row["key"], shares(row["sent"]), usd_price(row["price"]), shares(row["filled"]),
              str(row["after"]), usd_price(row["close"]), usd(row["dividend"]), usd(row["sale"]), outcomes[row["status"]]]
             for row in result["issues"]]
    lines.extend(_table(["Выпуск", "Выпущено", "Цена", "Исполнено", "Остаток", "Закрытие", "Права USD",
                         "Выручка USD", "Итог"], notes, (0, 8)))
    lines.extend([
        f"Касса {usd(result['cash'])} USD, выручка к расчету {usd(result['sales'])} USD",
        f"Новые права {usd(result['earned'])} USD, всего требований {usd(result['claims'])} USD",
        f"Акции по закрытию {usd(result['stock'])} USD, стоимость счета {usd(result['nav_after'])} USD",
        f"Переоценка {usd(result['revaluation'])} USD, сдвиг цены {usd(result['slippage'])} USD, комиссия {usd(result['fee'])} USD",
        f"Запасы 80% и 10% до прав, USD   {usd_slack(result['before_rights80'])}   {usd_slack(result['before_rights10'])}",
        f"Запасы 80% и 10% на закрытии, USD   {usd_slack(result['close80'])}   {usd_slack(result['close10'])}",
        "",
    ])
    if next_step is None:
        lines.append("КОНЕЦ ПУТИ. Требования остаются непогашенными")
    else:
        holdings = ", ".join(f"{issue} × {row['quantity']}" for issue, row in next_step["positions"].items()) or "пусто"
        lines.extend([f"К СИГНАЛУ {next_step['step']}",
                      f"Доступная касса по правилу NEXT {usd(next_step['opening'])} USD",
                      f"Стоимость по переносимым отметкам {usd(next_step['nav'])} USD",
                      f"Переносятся акции {holdings}"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("H", "B", "M"), required=True)
    parser.add_argument("--budget", choices=("0", "1", "2", "ALL"), required=True)
    parser.add_argument("--step", type=int, choices=range(600), metavar="0..599", required=True)
    parser.add_argument("--json", action="store_true", help="вывод с целыми значениями в миллионных USD и центах")
    args = parser.parse_args()
    audit, records = load("audit"), load("records")
    try:
        view = records.read_step(Path.cwd() / TASK / "shared", (args.model, args.budget, args.step), audit)
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN ") else "STOP"
        if args.json:
            print(json.dumps(dict(status=status, reason=str(error)), ensure_ascii=False))
        else:
            print(str(error))
        return 2
    print(json.dumps(view, ensure_ascii=False, indent=2) if args.json else render(view), end="\n" if args.json else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
