"""Публичные счетчики просадки и конечного капитала"""

import json
from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import evaluate, feed


def summarize(panel, observed):
    expected = tuple(range(60, 60 + feed.ORIGINS))
    if set(panel) != set(feed.BOOKS) or set(observed) != set(feed.BOOKS):
        raise ValueError("Состав книг")
    books = {}
    for book in feed.BOOKS:
        rows, paths = panel[book], observed[book]
        if tuple(row["t"] for row in rows) != expected or len(paths) != feed.ORIGINS:
            raise ValueError("Календарь годовых окон")
        result = evaluate(rows, paths)
        if not (
            result["end_r"] <= result["start_r"] <= result["dd_r"]
            and result["dd_d"] <= result["dd_s"] <= result["dd_r"]
            and result["prevented"] == result["dd_r"] - result["dd_d"]
            and result["fewer_end"] <= min(result["prevented"], result["worse"])
            and result["disjoint"] <= result["prevented"]
            and result["better"] + result["worse"] + result["equal"] == feed.ORIGINS
        ):
            raise ValueError("Не сходятся счетчики")
        books[book] = result
    return dict(status="OK", books=books)


def section(result):
    title = "# Просадка и конечный капитал после выбора доли"
    if result["status"] != "OK":
        return f"{title}\n\n**{result['status']}** - {result['reason']}\n"

    books = result["books"]
    lines = [
        title,
        "",
        "На каждом из четырех прежних счетов США оценены 199 выборов доли на следующих "
        "12 месяцах. Доли получены до исходов при одной цели роста. У r ограничена "
        "конечная потеря от старта, у s - падение от старта в любой месяц, у d - "
        "максимальная просадка от уже достигнутого пика. Внешняя денежная часть "
        "приносит ноль, доля внутри года не восстанавливается",
        "",
        "При доле z капитал на закрытии j равен 1 + z(Gⱼ − 1), где Gⱼ - множитель прежнего "
        "счета от старта окна. Проверка включает начальную единицу и все 12 закрытий. "
        "Пик первого полугодия сохраняется во втором. Нарушение строгое, падение ровно "
        "на 25% допустимо",
        "",
        "| Счет | Потеря к концу r | Падение от старта r | Просадка r | Просадка s | Просадка d |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for book, row in books.items():
        fields = ("end_r", "start_r", "dd_r", "dd_s", "dd_d")
        lines.append(f"| {book} | " + " | ".join(str(row[key]) for key in fields) + " |")
    lines.extend([
        "",
        "Числа в первой таблице - превышения 25% из 199 окон по каждому счету. "
        "Разница между просадкой r и конечной потерей r показывает, сколько нарушений "
        "пропустила бы оценка только на закрытии года",
        "",
        "| Счет | Просадок предотвращено | С меньшим конечным капиталом | Непересекающихся | Капитал d выше | Ниже | Равен |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for book, row in books.items():
        fields = ("prevented", "fewer_end", "disjoint", "better", "worse", "equal")
        lines.append(f"| {book} | " + " | ".join(str(row[key]) for key in fields) + " |")
    lines.extend([
        "",
        "Предотвращенным считается окно с просадкой строго больше 25% у r и без такого "
        "превышения у d. Сохранившиеся нарушения показывает столбец просадки d. "
        "Для числа непересекающихся окон выбираем самое раннее предотвращение, затем "
        "следующие доступные окна. Одинаковая длина дает максимальное число",
        "",
    ])
    lines.extend(_findings(books))
    lines.extend([
        "",
        "В вымышленном примере прежний счет поднимается до 3/2 начального капитала "
        "до конца первого полугодия, на стыке стоит 6/5, затем падает до 1 и заканчивает "
        "год на 5/4. При полной доле просадка составляет треть. При доле 2/3 капитал "
        "падает с 4/3 до 1, касаясь ровно 25%. Конечный капитал при меньшей доле равен "
        "7/6 и уступает 5/4 при полном вложении",
        "",
        "Это оценка отдельных годовых решений на данных разработки по прежним счетам "
        "с комиссией 3 б.п. на сторону. Окна перекрываются, а внутримесячные оценки "
        "и перенос результата на адаптивную политику S08 остаются UNKNOWN",
    ])
    return "\n".join(lines) + "\n"


def _findings(books):
    h = books["H"]
    if h["dd_r"] == 0:
        lead = "У H на исходной доле r превышений 25% по просадке не наблюдалось"
    else:
        lead = (f"У H просадка при r превысила 25% в {h['dd_r']} окнах из 199, "
                f"при d осталось {h['dd_d']}")
    findings = [
        f"{lead}. При доле d конечный капитал ниже в {h['worse']} окнах, "
        f"выше в {h['better']} и равен в {h['equal']}",
    ]
    if all(row["prevented"] == 0 for row in books.values()):
        findings.extend(["", "На четырех счетах предотвращенных превышений было ноль"])
    equal = books["E"]
    if equal["dd_r"] > equal["end_r"] and equal["dd_r"] == equal["dd_d"]:
        findings.extend([
            "",
            f"У E оценка на конец года выявила превышение в {equal['end_r']} из "
            f"{equal['dd_r']} окон с просадкой при r. Все эти просадки сохранились при d. Потолок d "
            "проверяет вероятность события в сценариях, а здесь подсчитаны последующие исходы",
        ])
    return findings


def write(out, result):
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(section(result), encoding="utf-8")


def main(root, out, data):
    if Path(feed.__file__).resolve().parents[3] != root.resolve():
        raise ValueError("Путь к копии")
    out.mkdir()
    try:
        panel, observed = feed.panel(data, evaluate=True)
        result = summarize(panel, observed)
    except FileNotFoundError:
        result = dict(status="UNKNOWN", books={}, reason="Недоступен закрепленный вход")
    except (ArithmeticError, KeyError, TypeError, ValueError, StopIteration, RuntimeError):
        result = dict(status="STOP", books={}, reason="Нарушена структура, оценка позиции или календарь")
    write(out, result)
    print(result["status"])
    return int(result["status"] != "OK")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("run.py ROOT OUT DATA")
    raise SystemExit(main(*map(Path, sys.argv[1:])))
