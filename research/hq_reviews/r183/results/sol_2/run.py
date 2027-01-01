"""Сводка и просмотр выбранного года истории США"""

import json
from pathlib import Path
import re
import sys


def _range(history):
    first, last = history["min"], history["max"]
    return str(first) if first == last else f"{first}-{last}"


def _share(report):
    if report["pct"] is None:
        return "UNKNOWN (нет знаменателя)"
    return f"{report['count']}/{report['denominator']} ({report['pct']}%)"


def _edge(name, r):
    s, a = r["signal"], r["after"]
    prior = "STRICT" if s["strict_in"] else "FLAT"
    close = "STRICT" if a["strict_out"] else "FLAT"
    entry = "целый вход в охвате" if a["covered"] else "вне охвата целых входов"
    return (
        f"{name} | сигнал {s['day']}, закрытие {a['end']} | "
        f"{s['common']}/60 общих, {s['good']}/60 пригодных | {s['reason']} | {prior} -> {close} | {entry}"
    )


def _view(version, r):
    history = r["index_history"]
    broad = r["broad_history"]
    entries = r["entries"]
    outcomes = r["index_outcomes"]
    n = r["months"]
    lines = [
        f"{version} | {r['year']} | закрытий {n}",
        f"Индекс до сигнала | общая предыстория {_range(history['common'])}/60, "
        f"пригодная для обучения {_range(history['good'])}/60",
        f"Широкий архив до сигнала | p60 {_share(broad['p60_share'])}, единица метка-месяц",
        f"Решения | порог обучения {history['good']['signals_at_least_36']}/{n}, "
        f"выбор HBM {r['ready']}/{n}, деньги {r['cash_decisions']}/{n}",
        f"Капитал в долях | строгий вход {r['strict_in']}/{n}, строгий выход {r['strict_out']}/{n}, "
        f"зависимый выход {r['dependent_closes']}/{n}, строгий выбор {r['strict_active']}/{n}",
        f"Индекс после сигнала | выходов {outcomes['exits']}, "
        f"выходов без исхода {_share(outcomes['exit_missing'])}",
        f"Отдельные целые входы | охват {r['covered']}/{n}, "
        f"цены и перенос {_share(entries['priced_transfer_share'])}, "
        f"плюс общая сессия и права {_share(entries['clear_entries_share'])}",
        f"Выбытие по ступеням | вне охвата {entries['uncovered']}, нет полной цены {entries['no_full_price']}, "
        f"нет переноса после цены {entries['no_transfer_after_price']}, "
        f"нет общей сессии или полноты по правам после переноса {entries['not_clear_after_price_transfer']}",
    ]
    boundary = r["phase_boundary"]["first_dependent"]
    if boundary:
        lines.append(f"Первый зависимый переход | сигнал {boundary['day']}, закрытие {boundary['end']}")
    return "\n".join(lines + [
        _edge("Первый переход", r["first"]),
        _edge("Последний переход", r["last"]),
        f"Непрерывный счет в целых акциях | {r['whole_account']}",
    ])


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 and (len(args) != 4 or args[2] != "--year"):
        print("STOP")
        return 2
    try:
        here = Path(__file__).resolve()
        root = Path(args[0]).resolve(strict=True)
        out = Path(args[1]).resolve()
        if root != here.parents[5] or out.is_relative_to(root) or out.exists():
            raise ValueError("Нужны корень копии и новый внешний каталог")
        sys.path[:0] = [str(here.parents[3]), str(here.parent)]
        from api import study, year
        from r183 import feed

        view = None
        if len(args) == 2:
            result = study()
        else:
            y = args[3]
            if re.fullmatch(r"[0-9]{4}", y) is None:
                raise ValueError("Нужны четыре цифры года")
            result = year(r for r in feed.cases() if r["after"]["end"][:4] == y)
            view = _view(feed.VERSION, result)
        payload = json.dumps({"result": result}, ensure_ascii=False, indent=2) + "\n"
        out.mkdir(parents=True)
        pending = out / ".summary.tmp"
        try:
            pending.write_text(payload, encoding="utf-8")
            pending.replace(out / "summary.json")
        finally:
            pending.unlink(missing_ok=True)
        if view is not None:
            print(view)
    except Exception:
        print("STOP")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
