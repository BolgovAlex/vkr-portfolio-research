"""Локальная демонстрация двух решений TEST"""

import argparse
from dataclasses import fields
import json
from pathlib import Path
import os
import sys
from tempfile import NamedTemporaryFile


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import _answer, desk, feed


class UnknownInput(ValueError):
    """Отсутствуют входные поля или модули общей сборки"""


def _roles():
    try:
        from r160.results.astra.api import choose
        from r160.results.sol_1.api import markowitz
        from r160.results.sol_3.api import advance
        from r160.results.sol_4.api import release
    except ModuleNotFoundError as exc:
        name = exc.name or ""
        if name.startswith("r160.results."):
            raise UnknownInput("Нужна общая копия R160 с модулями выбора, учета и подтверждений") from None
        raise
    return dict(choose=choose, markowitz=markowitz, release=release, advance=advance)


def load_book(path):
    with path.open(encoding="utf-8") as stream:
        values = json.load(stream)
    keys = {field.name for field in fields(feed.Book)}
    if not isinstance(values, dict) or values.keys() - keys:
        raise ValueError("STOP структура JSON счета")
    if keys - values.keys() or any(value is None for value in values.values()):
        raise UnknownInput("У счета отсутствуют обязательные поля")
    if not all(isinstance(values[key], list) for key in ("price", "qty", "H", "B")):
        raise ValueError("STOP формат векторов счета")
    if any(item is None for key in ("price", "qty") for item in values[key]):
        raise UnknownInput("Отсутствует отметка или количество")
    values["price"], values["qty"] = tuple(values["price"]), tuple(values["qty"])
    for key in ("H", "B"):
        if any(row is None for row in values[key]):
            raise UnknownInput("Отсутствует строка прогноза")
        if not all(isinstance(row, list) for row in values[key]):
            raise ValueError("STOP формат сценариев")
        if any(item is None for row in values[key] for item in row):
            raise UnknownInput("Отсутствует значение прогноза")
        values[key] = tuple(tuple(row) for row in values[key])
    return feed.validate(feed.Book(**values))


def save_book(path, book):
    payload = json.dumps(book, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def money(value):
    whole, units = divmod(abs(value), feed.USD)
    cents = f"{units:09d}".rstrip("0").ljust(2, "0")
    return f"{'-' if value < 0 else ''}{whole:,}".replace(",", " ") + f",{cents} USD"


def _qty(q):
    if q is None:
        return "-"
    return ", ".join(f"{key} × {n}" for key, n in zip(feed.LABELS, q, strict=True) if n) or "деньги"


def _bp(value):
    return "-" if value is None else f"{value:.6f}".replace(".", ",") + " б.п."


def _plans(choice, m):
    lines = []
    if choice is not None:
        status = choice["status"]
        if status == "PLAN":
            lines.append(f"Келли H и B. Цель {_qty(choice['q'])}")
            if choice.get("delta_bp") is not None:
                lines.append(f"Минимальный допуск {_bp(choice['delta_bp'])}")
            if "loss_h_bp" in choice and "loss_b_bp" in choice:
                lines.append(f"Отставание по H {_bp(choice['loss_h_bp'])}, по B {_bp(choice['loss_b_bp'])}")
        elif status == "CONFLICT":
            lines.append(f"CONFLICT. Минимальный допуск {_bp(choice.get('delta_bp'))}")
            lines.append(f"Состав лучшего компромисса {_qty(choice.get('minimax'))}")
        elif status == "EMPTY":
            lines.append("EMPTY. Нет пакета в пределах денег и весов")
        else:
            lines.append(choice.get("reason", status))
    if m is not None:
        if m["status"] == "PLAN":
            m_line = f"Марковиц на H. Цель {_qty(m['q'])}"
            if "score_bp" in m:
                m_line += f", значение критерия {_bp(m['score_bp'])}"
            lines.append(m_line)
            if "loss_h_bp" in m and "loss_b_bp" in m:
                lines.append(f"Отставание M по H {_bp(m['loss_h_bp'])}, по B {_bp(m['loss_b_bp'])}")
            if "within" in m:
                lines.append("M проходит обе полосы" if m["within"] else "M выходит за пределы совместной полосы")
        else:
            lines.append(f"Марковиц на H. {m.get('reason', m['status'])}")
    return lines


REASONS = {
    "RELEASE": "Продажи подтверждены полностью, покупки разрешены в пределах пакета",
    "WAIT": "Продажи подтверждены частично, покупки заблокированы",
    "UNKNOWN": "Подтверждение продаж отсутствует",
    "SKIP": "В пакете нет заявки на стороне выбранного недоисполнения",
    "CONFLICT": "Два прогноза не дают общей цели в заданном допуске",
    "EMPTY": "Нет финансово допустимого пакета",
    "STOP": "Вход или расчет остановлен",
}


def render(book, variant, result):
    status = result["status"]
    lines = [f"TEST {book.name if book is not None else 'счет'} / {variant} / {status}",
             result.get("reason", REASONS[status])]
    if book is None:
        return "\n".join(lines)
    lines.extend(["",
                  "До сигнала",
                  f"NAV {money(book.nav)}, свободно {money(book.cash)}, "
                  f"ожидается {money(book.pending)}, права {money(book.rights)}"])
    lines.extend(_plans(result["choice"], result["m"]))

    orders, fills, next_book = (result[k] for k in ("orders", "fills", "next_book"))
    columns = ("Было", "Продать", "Купить", "Продано", "Куплено", "Осталось")
    lines.extend(["", f"{'Выпуск':<7} " + " ".join(f"{head:>8}" for head in columns)])
    for i, label in enumerate(feed.LABELS):
        target = (orders["sell"][i], orders["buy"][i]) if orders is not None else ("-", "-")
        done = (fills["sold"][i], fills["bought"][i]) if fills is not None else ("-", "-")
        remaining = next_book["qty"][i] if next_book is not None else "-"
        values = (book.qty[i], *target, *done, remaining)
        lines.append(f"{label:<7} " + " ".join(f"{value:>8}" for value in values))

    gate = result["release"]
    if gate is not None and gate.get("max_bp") is not None:
        max_bp = gate["max_bp"]
        lines.append(f"Граница сдвига полного пакета {max_bp // 100},{max_bp % 100:02d}% цены")
    ledger = result["ledger"]
    if ledger is not None:
        lines.extend([
            "",
            f"Покупки списали {money(ledger['debit'])}, чистая выручка от продаж {money(ledger['credit'])}",
            f"Комиссия 0,10% от суммы исполнения, удержано {money(ledger['fee'])}",
            f"Неблагоприятный сдвиг 0,10% цены, потеря по отметкам {money(ledger['slip'])}",
            f"До зачисления свободно {money(ledger['free'])}, ожидается "
            f"{money(book.pending + ledger['credit'])}, прежние права {money(book.rights)}",
            f"Стоимость после исполнений по прежним отметкам {money(ledger['nav_after'])}",
            "",
            f"Следующий сигнал {next_book['name']}",
            f"Зачислены прежние требования {money(ledger['paid'])} и чистая выручка "
            f"{money(ledger['credit'])}",
            f"NAV {money(ledger['next_nav'])}, свободно {money(next_book['cash'])}, "
            f"ожидается {money(next_book['pending'])}, новые права {money(next_book['rights'])}",
        ])
        stock = feed.value(book.price, next_book["qty"])
        largest = max(price * qty * feed.CENT for price, qty in zip(book.price, next_book["qty"], strict=True))
        if 5 * stock > 4 * ledger["nav_after"] or 10 * largest > ledger["nav_after"]:
            lines.append("После исполнений сохранилось превышение веса по прежним отметкам")
        lines.extend(_plans(result["next_choice"], result["next_m"]))
        lines.append("На втором сигнале показан расчет решения")
    return "\n".join(lines)


def main(argv=None, *, roles=None):
    cases = {book.name: book for book in feed.cases()}
    parser = argparse.ArgumentParser(description="Два локальных решения на вымышленном счете TEST")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--case", choices=tuple(cases), help="встроенный счет")
    source.add_argument("--load", type=Path, help="загрузить счет из JSON")
    parser.add_argument("--variant", choices=feed.VARIANTS, default="full", help="сценарий исполнения TEST")
    parser.add_argument("--json", action="store_true", help="машинный ответ desk")
    parser.add_argument("--save", "--save-next", dest="save", type=Path, help="новый JSON для следующего счета")
    args = parser.parse_args(argv)
    book = None
    try:
        book = cases[args.case] if args.case is not None else load_book(args.load)
        result = desk(book, args.variant, **(_roles() if roles is None else roles))
    except (UnknownInput, FileNotFoundError) as exc:
        reason = str(exc) if isinstance(exc, UnknownInput) else "Файл счета недоступен"
        result = dict(_answer("UNKNOWN"), reason=reason)
    except (ArithmeticError, ImportError, KeyError, TypeError, ValueError, OSError) as exc:
        reason = str(exc)
        result = dict(_answer("STOP"), reason=reason if reason.startswith("STOP ") else "Некорректный вход или модуль")
    exit_code = int(result["status"] in ("STOP", "UNKNOWN"))
    if args.save is not None:
        if result["next_book"] is None:
            print("Следующий счет отсутствует", file=sys.stderr)
            exit_code = 1
        else:
            try:
                save_book(args.save, result["next_book"])
            except OSError:
                print("Счет не сохранен. Нужен новый файл в доступной папке", file=sys.stderr)
                exit_code = 1
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
          if args.json else render(book, args.variant, result))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
