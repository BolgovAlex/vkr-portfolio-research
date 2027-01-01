"""Один расчет по общей панели R162 и выпуск открытых сводок"""

from math import expm1, log
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import METRICS, MODES, details, feed
from release import public_result


def _hm(result, raw, months):
    out = {}
    for mode, books in result.items():
        out[mode] = {}
        for path in ("base", "low"):
            h, m = (books[k][f"nav_{path}"] for k in "HM")
            d = log(h / m) if h is not None and m is not None else None
            h, m = (books[k][f"dd_{path}"] for k in "HM")
            dd = h - m if h is not None and m is not None else None
            h_raw, m_raw = (raw[mode][b][f"dd_{path}"] for b in "HM")
            out[mode][path] = {
                "nav_order": ("UNKNOWN" if d is None else "H > M" if d > feed.TIE
                              else "M > H" if d < -feed.TIE else "TIE"),
                "relative_year_pct": None if d is None else 100 * expm1(12 * d / months),
                "dd_gap_pp": None if dd is None else 100 * dd,
                "limit_5pp": "PASS" if h_raw - m_raw <= 0.05 + feed.EPS else "FAIL",
            }
    return out


def _dollars(value):
    return "UNKNOWN" if value is None else f"{value:,.2f}".replace(",", " ").replace(".", ",")


def _signed(value, unit):
    formatted = "UNKNOWN" if value is None else f"{value:+.4f}".replace(".", ",")
    return formatted if value is None else formatted + (unit if unit == "%" else f" {unit}")


def _percentage(value):
    return "UNKNOWN" if value is None else f"{100 * value:.2f}".replace(".", ",") + "%"


def section(payload):
    if payload["status"] == "STOP":
        return (
            "# R162. Конечный капитал и просадка\n\n"
            "STOP - необходимый вход или сверка полного календаря не прошли проверку\n\n"
            "Итоги книг и допуск по просадке UNKNOWN, сокращенный путь в расчет не входит\n"
        )
    lines = [
        "# R162. Конечный капитал и просадка при общих дорогих месяцах",
        "",
        "На 270 месячных переходах разработки США с 31.12.1996 по 28.06.2019 "
        "каждая книга стартует со 100 000 USD. Исходный путь учитывает комиссию "
        "без сдвига цен. В общий календарь минимума H/M входит до 27 дорогих месяцев. "
        "В такой месяц цена покупки выше на 0,10%, цена продажи ниже на 0,10%. "
        "У всех четырех книг один календарь внутри каждого тарифа",
        "",
        "| Комиссия, б.п. | Книга | Конечный капитал без сдвига, USD | Капитал на общем календаре, USD "
        "| Исходная просадка | Просадка на общем календаре | Максимум по всем допустимым календарям |",
        "| ---: | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, books in payload["result"].items():
        for book, v in books.items():
            fields = [
                mode.split("/")[0], book, _dollars(v["nav_base"]), _dollars(v["nav_low"]),
                *(_percentage(v[k]) for k in ("dd_base", "dd_low", "dd_worst")),
            ]
            lines.append("| " + " | ".join(fields) + " |")
    lines.extend(["", "## Общий календарь и допуск H/M", ""])
    lines.extend([
        "| Комиссия, б.п. | Разность просадок H − M, исходный путь | Допуск | "
        "Разность просадок H − M, общий календарь | Допуск | Порядок капиталов на общем "
        "календаре | Относительный годовой темп H к M |",
        "| ---: | ---: | :--- | ---: | :--- | :--- | ---: |",
    ])
    for mode, comparisons in payload["hm"].items():
        base, low = comparisons["base"], comparisons["low"]
        fields = [
            mode.split("/")[0], _signed(base["dd_gap_pp"], "п.п."), base["limit_5pp"],
            _signed(low["dd_gap_pp"], "п.п."), low["limit_5pp"], low["nav_order"],
            _signed(low["relative_year_pct"], "%"),
        ]
        lines.append("| " + " | ".join(fields) + " |")
    lines.extend([
        "",
        "Допуск проверяется по условию DD(H) − DD(M) ≤ 5 п.п. на каждом из двух путей "
        "с численным допуском 10⁻¹⁰ в долях. Когда разность скрыта, в таблице остается "
        "только статус сравнения. Годовой пересчет равен отношению конечных капиталов "
        "в степени 12/270 за вычетом единицы",
    ])
    main_gap = payload["hm"]["3/10"]["low"]["relative_year_pct"]
    if main_gap is not None and 0 < main_gap < 0.5:
        lines.extend([
            "",
            "При комиссии 3 б.п. капитал H выше капитала M на общем календаре "
            "минимума H/M. Годовой пересчет преимущества ниже порога 0,5% из S01. "
            "[Критерии S01](../../../../../stage_close/s01/README.md)",
        ])
    main = payload["result"]["3/10"]
    if all(main[b][m] is not None for b in "HM" for m in ("dd_base", "dd_worst")):
        lines.extend([
            "",
            "При комиссии 3 б.п. выбор календаря для наибольшей просадки увеличивает "
            f"ее у H с {_percentage(main['H']['dd_base'])} до "
            f"{_percentage(main['H']['dd_worst'])}, у M с "
            f"{_percentage(main['M']['dd_base'])} до {_percentage(main['M']['dd_worst'])}",
        ])
    lines.extend([
        "",
        "## Почему максимум просадки достигается",
        "",
        "Просадка на закрытии равна единице минус отношение капитала к максимуму "
        "включая начальную оценку. Для фиксированного интервала от отметки u до v "
        "логарифм отношения капиталов равен сумме исходных месячных логарифмов "
        "на этом интервале и поправок за выбранные дорогие месяцы. Минимум на интервале "
        "дает выбор до 27 самых отрицательных поправок внутри него. Минимум по всем "
        "36 585 интервалам дает логарифм отношения дна к пику для максимальной просадки. "
        "Восстановленный календарь проверен прямым накоплением месячных множителей",
        "",
        "Календарь наибольшей просадки выбирается отдельно для каждой книги. "
        "Для максимума разности просадок нужен один календарь для H и M. "
        "Граница отношения конечных капиталов учитывает все 270 переходов, "
        "граница просадки ищет наибольшее падение между двумя отметками",
        "",
        "UNKNOWN означает, что число скрыто правилами публикации. Опора проверена "
        "в месячных логарифмах капитала и на интервалах от пика до дна, включая "
        "восстанавливаемые разности и сравнение с постоянными сдвигами R132. "
        "При комиссии 10 б.п. скрытие исходного капитала в одной книге закрывает "
        "уровни на общем календаре и их производные у всех книг. Опубликованные "
        "поправки и парные отношения связывают эти уровни",
        "",
        "Это условный стресс для фиксированных дробных долей и полного зачета выручки "
        "в ту же сессию. Просадки относятся к месячным отметкам. Внутримесячный риск, "
        "годовой VaR, фактическое исполнение и перенос на независимый период остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def calculate(data):
    try:
        rows = feed.panel(Path(data))
        raw, traces = details(rows)
        result = public_result(rows, raw, traces)
    except (ArithmeticError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return {
            "result": {f"{f}/{s}": {b: dict.fromkeys(METRICS) for b in feed.BOOKS}
                       for f, s in MODES},
            "status": "STOP",
            "months": None,
        }
    suppressed = sum(v is None for books in result.values() for book in books.values()
                     for v in book.values())
    return {
        "result": result,
        "status": "UNKNOWN" if suppressed else "OK",
        "months": len(rows),
        "suppressed": suppressed,
        "hm": _hm(result, raw, len(rows)),
    }


def main(root, out, data):
    if Path(root).resolve() != Path(__file__).resolve().parents[5]:
        raise SystemExit("STOP - корень копии не совпадает с путем программы")
    output = Path(out)
    output.mkdir(parents=True, exist_ok=False)
    payload = calculate(data)
    (output / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (output / "section.md").write_text(section(payload), encoding="utf-8")
    return 2 if payload["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
