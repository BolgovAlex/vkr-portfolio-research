"""Денежные счетчики для четырех сохраненных счетов на 199 сигналах"""

import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CENTS, LIMIT, cash


BOOKS = ("H", "B", "M", "E")
ORIGINS = tuple(range(60, 259))


class Stop(ValueError):
    """Причина остановки для открытой сводки"""


def report(panel):
    if set(panel) != set(BOOKS):
        raise Stop("Не подтверждены четыре счета")
    books = {}
    rescued = {}
    for book in BOOKS:
        rows = panel[book]
        if tuple(row["t"] for row in rows) != ORIGINS:
            raise Stop("Не подтверждены 199 срезов в общем порядке")
        counts = cash(rows)
        continuous_over = sum(row["z_i"] * row["q_max"] > LIMIT for row in rows)
        rescued[book] = continuous_over - counts["over_i"]
        invalid_r = any(row["z_r"] * row["q_max"] > LIMIT for row in rows)
        if invalid_r or counts["over_r"] or rescued[book] < 0:
            raise Stop("Противоречие точного порога после округления вниз")
        books[book] = counts
    return {"books": books}, rescued


def section(summary, rescued):
    if summary.get("status") == "STOP":
        return "# Перевод капитала в центах\n\nSTOP - " + summary["reason"] + "\n"

    lines = [
        "# Сумма под управлением и точность допуска",
        "",
        "На учебном счете начальный капитал W₀ равен 100 000 USD, или N = 10 000 000 центов. "
        "Для доли z перевод равен n = ⌊Nz⌋ центов, внешний денежный остаток равен N − n. "
        "Сумма двух частей всегда равна N, в том числе при нулевом и полном переводе. "
        "Внутренние деньги и прежние расходы входят в результат управляемой части",
        "",
        "При худшем допустимом квантиле q_max годовой VaR95 всего капитала равен "
        "(n/N)q_max в долях и n q_max / 100 в USD. "
        "Если q_max = a/b, проверка превышения имеет целочисленный вид 4na > Nb. "
        "Ровно 25% допустимы. Квантиль в долларах сравнивается до округления для показа. "
        "При положительном q_max округление перевода вниз сохраняет допустимость. "
        "При q_max ≤ 0 положительный лимит соблюдается для любой доли",
        "",
        "Для каждой книги посчитаны 199 дат, на каждой использованы последние 60 месяцев. "
        "Доли i и r берутся из общего расчета до последующего исхода. "
        "У i потолок получен при независимом соединении полугодий, у r - при худшей связи. "
        "Все столбцы превышений проверены по одному q_max. "
        "В последнем столбце перевод r заменен потолком Nz_r. Если сумма уже выражена "
        "целым числом центов, округление вверх ее сохраняет",
        "",
        "| Счет | Округленные переводы различаются | i выше порога | r выше порога | "
        "r выше порога после округления вверх |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for book, row in summary["books"].items():
        lines.append(
            f"| {book} | {row['changed_cents']} | {row['over_i']} | {row['over_r']} | "
            f"{row['ceil_over']} |"
        )
    h = summary["books"]["H"]
    lines += [
        "",
        f"Для H учет худшей связи меняет сумму перевода на {h['changed_cents']} "
        f"из {len(ORIGINS)} дат. При округлении r вверх VaR95 пересекает границу "
        f"на {h['ceil_over']} датах",
        "",
    ]
    if any(rescued.values()):
        counts = ", ".join(f"{book} - {n}" for book, n in rescued.items())
        lines += [
            "Число дат, где округление вниз устранило превышение при непрерывной доле i "
            f"({counts})",
            "",
        ]
    else:
        lines += [
            "Среди дат со строгим превышением по непрерывной доле i округление вниз "
            "ни разу не убрало превышение на четырех счетах",
            "",
        ]
    lines += [
        "В вымышленном примере q_max = 3/8, поэтому предельная доля r равна 2/3. "
        "Перевод 66 666,66 USD оставляет 33 333,34 USD снаружи и дает VaR95 "
        "24 999,99750 USD. Перевод 66 666,67 USD дает VaR95 25 000,00125 USD "
        "и превышает лимит 25 000 USD. Сравнение по суммам риска, показанным "
        "с точностью до цента, скрыло бы разницу",
        "",
        "В расчете линейно масштабируются отдельные состояния сохраненных счетов "
        "с комиссией 3 б.п. на сторону. Внешняя ставка и плата за перевод равны нулю. "
        "Проверка опирается на сценарный квантиль. Последующие фактические потери "
        "в этой проверке остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, summary, rescued):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary, rescued), encoding="utf-8")


def main(root, out, data):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Выход должен быть вне рабочей копии")
    out.mkdir()
    sys.path.insert(0, str(root / "research" / "hq_reviews"))
    try:
        from r156 import feed

        if feed.CENTS != CENTS or feed.LIMIT != LIMIT:
            raise Stop("Изменен размер учебного счета или порог")
        panel = feed.panel(data)
        summary, rescued = report(panel)
    except Stop as exc:
        summary, rescued = {"books": {}, "status": "STOP", "reason": str(exc)}, {}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"books": {}, "status": "STOP", "reason": "Ошибка входа " + type(exc).__name__}
        rescued = {}
    write(out, summary, rescued)
    return 1 if summary.get("status") == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
