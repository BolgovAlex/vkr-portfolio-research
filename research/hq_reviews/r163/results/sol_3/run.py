"""Статусы финансирования на фиксированной сетке без раскрытия пределов"""

import json
from pathlib import Path
import sys


def summarize(result):
    from r163.feed import GRID

    lost, minimum = {}, {}
    for fee, books in result.items():
        lost[fee] = {
            str(rho): sum(
                ordinary and not delayed
                for levels in books.values()
                for ordinary, delayed in zip(
                    levels[str(rho)]["sym"], levels[str(rho)]["late"], strict=True
                )
            )
            for rho in GRID
        }
        minimum[fee] = {
            book: {
                period: [
                    next((rho for rho in GRID if levels[str(rho)][period][i]), None)
                    for i in range(len(GRID))
                ]
                for period in ("sym", "late")
            }
            for book, levels in books.items()
        }
        minimum[fee]["HM"] = {
            period: [
                next(
                    (rho for rho in GRID
                     if all(books[book][str(rho)][period][i] for book in ("H", "M"))),
                    None,
                )
                for i in range(len(GRID))
            ]
            for period in ("sym", "late")
        }
    return dict(result=result, lost=lost, minimum_rho=minimum)


def section(summary):
    if summary.get("status") == "STOP":
        return "# Самофинансирование при дополнительной задержке\n\nSTOP - " + summary["reason"] + "\n"

    from r163.feed import GRID

    lines = [
        "# Самофинансирование при дополнительной задержке",
        "",
        "На 270 месячных переходах проверены прежние дробные цели H, B, M и E. "
        "У каждого счета собственный начальный капитал. Доля u помещается "
        "в уменьшенную книгу, остаток 1 − u остается в деньгах. "
        "В SYM симметричный сдвиг 10 б.п. применяется в любом общем наборе "
        "до 27 месяцев. Расчет выполнен при комиссии 10 и 3 б.п. на сторону",
        "",
        "Пусть Vₜ - входящий капитал условной книги на единицу ее начального "
        "капитала, а dₜ = Qₜ − Cₜ − ρLₜ - знаковая потребность. "
        "При обычном сроке нужно покрыть Vₜ[dₜ]₊. Отложенная выручка "
        "восстанавливает временно занятые деньги до следующего сигнала, "
        "поскольку Cₜ + Lₜ − Qₜ = Aₜ(1 − Wₜ) ≥ 0. При дополнительной задержке "
        "на первом пакете формула та же. Дальше требуется покрыть "
        "[Vₜ₋₁(1 − ρ)Lₜ₋₁ + Vₜdₜ]₊. В расчет входит вся прежняя "
        "незачисленная выручка. Отрицательное dₜ уменьшает сумму до взятия "
        "положительной части",
        "",
        "Для фиксированных цен предыдущего и текущего пакетов скобка равна "
        "Vₜ₋₁[(1 − ρ)Lₜ₋₁ + Aₜ₋₁Gₜ₋₁dₜ]. До этой пары исходные цены "
        "дают наибольший Vₜ₋₁, поскольку прошлые ухудшения уменьшают A "
        "и сохраняют G. Если скобка внутри неположительна, потребность равна "
        "нулю при любом префиксе. Поэтому достаточно четырех сочетаний "
        "цен пары с исходными ценами до нее. Каждое сочетание требует "
        "не более двух дорогих месяцев и достижимо при бюджете 27. "
        "Для обычного срока тем же рассуждением достаточно двух цен текущего пакета",
        "",
        "Если D - максимум требования по всем датам и разрешенным ценам, "
        "масштабирование дает условие uD ≤ 1 − u и предел u ≤ 1/(1 + D). "
        "В сетке учтен денежный допуск 10⁻¹⁰ всего начального капитала. "
        "До продажи текущего пакета доступные деньги равны 1 − u + uVₜCₜ минус "
        "прежняя непоступившая выручка в масштабе вложения. "
        "Из денежной связи двух сигналов этот остаток равен "
        "1 − u − uVₜ₋₁dₜ₋₁. Успешная оплата t−1 гарантирует "
        "его неотрицательность, поскольку возможное еще более раннее требование "
        "тоже было покрыто. Этот остаток проверен отдельно на сетке",
        "",
        "После последнего пакета остается только получить выплату. "
        "Погашение переводит требование в кассу при той же общей стоимости. "
        "После отказа дальнейшие оценки описывают потребность прежнего плана "
        "условно на оплате более ранних пакетов",
        "",
        "В таблицах указана наибольшая допустимая доля u из заданной сетки "
        "при обычном и дополнительном сроке в этом порядке",
    ]
    for fee, books in summary["result"].items():
        lines += [
            "",
            f"## Комиссия {fee} б.п. на сторону",
            "",
            "| Книга | Зачет 0% | 25% | 50% | 75% | 100% |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for book, levels in books.items():
            cells = [
                " / ".join(
                    f"{max(u for u, ok in zip(GRID, cell[period], strict=True) if ok)}%"
                    for period in ("sym", "late")
                )
                for cell in levels.values()
            ]
            lines.append(f"| {book} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "Потеря допуска - сочетание книги и доли u, проходящее при обычном сроке "
        "и отказавшее при дополнительном. Знаменатель каждого счетчика - "
        "20 сочетаний на один уровень зачета и одну комиссию",
        "",
        "| Комиссия, б.п. | Зачет 0% | 25% | 50% | 75% | 100% |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for fee, levels in summary["lost"].items():
        lines.append(f"| {fee} | " + " | ".join(map(str, levels.values())) + " |")
    half = GRID.index(50)
    hm10 = summary["minimum_rho"]["10"]["HM"]
    hm3 = summary["minimum_rho"]["3"]["HM"]

    def show(value):
        return f"{value}%" if value is not None else "нет в сетке"

    lines += [
        "",
        f"При вложении 50% начального капитала и комиссии 10 б.п. обе книги H и M "
        f"требуют немедленного зачета от {show(hm10['sym'][half])} при обычном "
        f"сроке и от {show(hm10['late'][half])} при дополнительном. "
        f"При комиссии 3 б.п. соответствующие уровни - {show(hm3['sym'][half])} "
        f"и {show(hm3['late'][half])}",
        "",
        "Минимальные доли зачета из сетки для каждой книги и общего u у H и M "
        "приведены в summary.json. Для общего u обе книги должны проходить "
        "проверку при любом разрешенном календаре, каждую оплачивал бы ее владелец",
        "",
        "В вымышленном счете на 100 000 USD размещено 50%, немедленный зачет нулевой. "
        "Первый пакет использует 18 750 USD на покупку и оставляет требование "
        "25 000 USD за продажу. Перед вторым пакетом в свободных деньгах "
        "43 750 USD. Входящая касса условной книги с учетом требования составила "
        "18 750 USD, покупка второго пакета стоит 12 500 USD, поэтому знаковая "
        "потребность равна −6 250 USD. При прежнем незачисленном требовании "
        "нужно 18 750 USD отдельного остатка на второй пакет. "
        "Если сначала заменить отрицательную потребность нулем, получилось бы 25 000 USD",
        "",
        "После второй покупки в свободной кассе 31 250 USD. "
        "Первое погашение добавляет 25 000 USD, последнее - 12 500 USD. "
        "Итоговые 68 750 USD кассы и 31 250 USD акций дают те же 100 000 USD "
        "в отсутствии переоценки и издержек",
        "",
        "Вывод относится к модели SYM и условному сроку на данных разработки. "
        "Фактические зачисления, отдельные дивиденды, результат после отказа "
        "и годовой риск остаются UNKNOWN",
    ]
    return "\n".join(lines) + "\n"


def write(out, summary):
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(section(summary), encoding="utf-8")


def main(root, out, data):
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("Выход должен быть вне рабочей копии")
    out.mkdir()
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(root / "research" / "hq_reviews")]
    try:
        from r163 import feed
        from api import Stop, delay

        rows = feed.panel(data)
        try:
            if len(rows) != 270 or sum(row["ready"] for row in rows) != 205:
                raise Stop("Не подтверждены 270 переходов и 205 допусков")
            summary = summarize(delay(rows))
        except Stop as exc:
            summary = {"result": {}, "status": "STOP", "reason": str(exc)}
    except (ImportError, OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        summary = {"result": {}, "status": "STOP", "reason": "Ошибка входа " + type(exc).__name__}
    write(out, summary)
    return 1 if summary.get("status") == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py REPO OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
