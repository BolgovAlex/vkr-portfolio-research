"""Применение датированных кандидатов к 384 месячным срезам США"""

import csv
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import NAMESPACES, identify, lookup

SOURCE_SHA = "84f2bd60af58c9714feb08429d73924b8d221dc5"
CAUSES = ("no_source", "ambiguous", "shared_id")
COVERAGE = (
    "members", "permno_unique", "cusip_unique", "both", "added_by_cusip", "addressable",
    "unaddressable", *(f"{namespace}_{cause}" for namespace in NAMESPACES for cause in CAUSES),
)
COMPOSITION_CHANGES = ("entered", "exited", "retained", "reentered")
IDENTIFIER_CHANGES = tuple(
    f"{namespace}_{change}" for namespace in NAMESPACES for change in ("new_label", "new_key")
)
CHANGES = (*COMPOSITION_CHANGES, *IDENTIFIER_CHANGES)
POINT_FIELDS = ("day", "ticker", "in_index", "permno_state", "cusip_state", "status")
EXAMPLE_FIELDS = (
    "kind", "namespace", "previous_day", "day", "previous_ticker", "ticker", "first_absent_day",
)
TEN = ("TEN-199612", "TEN-202211")
POINTS = {
    "1992-01-31": ("IBM",),
    "1996-11-29": TEN,
    "1996-12-31": (*TEN, "IBM"),
    "2021-11-30": ("IBM",),
    "2021-12-31": ("IBM",),
}


def _reasons(row):
    return dict(piece.split(":", 1) for piece in row["reason"].split("|"))


def _coverage(identified):
    counts = dict.fromkeys(COVERAGE, 0)
    counts["members"] = len(identified)
    for row in identified.values():
        permno = row["permno"] is not None
        cusip = row["cusip"] is not None
        counts["permno_unique"] += permno
        counts["cusip_unique"] += cusip
        counts["both"] += permno and cusip
        for namespace, reason in _reasons(row).items():
            for cause in set(reason.lower().split("+")).intersection(CAUSES):
                counts[f"{namespace.lower()}_{cause}"] += 1
    counts["added_by_cusip"] = counts["cusip_unique"] - counts["both"]
    counts["addressable"] = counts["permno_unique"] + counts["added_by_cusip"]
    counts["unaddressable"] = counts["members"] - counts["addressable"]
    return counts


def _evidence(kind, namespace, previous_day, day, previous_ticker, ticker, first_absent_day=None):
    return {
        "kind": kind,
        "namespace": namespace,
        "previous_day": previous_day,
        "day": day,
        "previous_ticker": previous_ticker,
        "ticker": ticker,
        "first_absent_day": first_absent_day,
    }


class History:
    """Сравнение с прежними наблюдениями без подстановки ключа в текущий срез"""

    def __init__(self):
        self.previous_day = None
        self.members = set()
        self.last_member = {}
        self.last_exit = {}
        self.by_key = {}
        self.by_label = {}
        self.examples = {}

    def _composition(self, day, members):
        if self.previous_day is None:
            return dict.fromkeys(COMPOSITION_CHANGES)
        entered = members - self.members
        exited = self.members - members
        returned = sorted(entered.intersection(self.last_exit))
        if returned and "REENTRY" not in self.examples:
            ticker = returned[0]
            self.examples["REENTRY"] = _evidence(
                "REENTRY", None, self.last_member[ticker], day, ticker, ticker, self.last_exit[ticker],
            )
        self.last_exit.update(dict.fromkeys(exited, day))
        return {
            "entered": len(entered),
            "exited": len(exited),
            "retained": len(members & self.members),
            "reentered": len(returned),
        }

    def _identifier_changes(self, day, identified, counts):
        for ticker, row in identified.items():
            for namespace in NAMESPACES:
                identifier = row[namespace]
                if identifier is None:
                    continue
                key = namespace, identifier
                label = namespace, ticker
                latest_label = self.by_key.get(key)
                latest_key = self.by_label.get(label)
                if latest_label is not None and latest_label[1] != ticker:
                    prior_day, prior_ticker = latest_label
                    counts[f"{namespace}_new_label"] += 1
                    self.examples.setdefault((namespace, "NEW_LABEL"), _evidence(
                        "NEW_LABEL", namespace, prior_day, day, prior_ticker, ticker,
                    ))
                if latest_key is not None and latest_key[1] != identifier:
                    counts[f"{namespace}_new_key"] += 1
                    self.examples.setdefault((namespace, "NEW_KEY"), _evidence(
                        "NEW_KEY", namespace, latest_key[0], day, ticker, ticker,
                    ))
                self.by_key[key] = day, ticker
                self.by_label[label] = day, identifier

    def advance(self, day, identified):
        members = set(identified)
        counts = self._composition(day, members)
        counts.update(dict.fromkeys(IDENTIFIER_CHANGES, 0))
        self._identifier_changes(day, identified, counts)
        result = {"previous_day": self.previous_day, **counts}
        self.members = members
        self.last_member.update(dict.fromkeys(members, day))
        self.previous_day = day
        return result


def _points(day, identified):
    cases = []
    for ticker in POINTS.get(day, ()):
        row = identified.get(ticker)
        if row is None:
            states = {"PERMNO": "OUTSIDE", "CUSIP": "OUTSIDE"}
            status = "OUTSIDE"
        else:
            for namespace in NAMESPACES:
                identifier = row[namespace]
                if identifier is not None and lookup(identified, namespace, identifier) != ticker:
                    raise ValueError(f"{day}: обратный поиск противоречит прямому")
            states = _reasons(row)
            status = row["status"]
        cases.append({
            "day": day,
            "ticker": ticker,
            "in_index": row is not None,
            "permno_state": states["PERMNO"],
            "cusip_state": states["CUSIP"],
            "status": status,
        })
    return cases


def _totals(records, fields):
    return {field: sum(row[field] for row in records if row[field] is not None) for field in fields}


def analyze(feed, root):
    days = feed.dates(feed.END)
    if len(days) != 384 or days[0] != "1990-01-31" or days[-1] != "2021-12-31":
        raise ValueError("Нужны 384 закрепленных месячных закрытия")

    history = History()
    records = []
    points = []
    frames = feed.frames(feed.END, root, include=("funds",))
    for day, frame in zip(days, frames, strict=True):
        if frame["day"] != day:
            raise ValueError(f"{day}: не совпадает дата среза")
        identified = identify(frame)
        records.append({"day": day, **_coverage(identified), **history.advance(day, identified)})
        points.extend(_points(day, identified))

    decisions = [row for row in records if feed.FIRST <= row["day"] <= feed.LAST]
    if len(decisions) != 300:
        raise ValueError("Нужны ровно 300 дат решений")
    controls = [
        {field: row[field] for field in ("day", *COVERAGE)}
        for row in records
        if row["day"] in ("1992-01-31", feed.FIRST, feed.LAST, feed.END)
    ]
    summary = {
        "source_sha": SOURCE_SHA,
        "scope": "DATED_S03_INDEX",
        "status": "OK",
        "wide_universe": "STOP",
        "submission": "STOP",
        "cross_namespace_identity": "UNKNOWN",
        "historical_availability": "UNKNOWN",
        "calendar_months": len(records),
        "decisions": len(decisions),
        "all_months": _totals(records, (*COVERAGE, *CHANGES)),
        "decision_totals": _totals(decisions, COVERAGE),
        "controls": controls,
    }
    return summary, records, points, list(history.examples.values())


def _pct(numerator, denominator):
    return f"{100 * numerator / denominator:.2f}".replace(".", ",")


def _number(value):
    return f"{value:,}".replace(",", " ")


def _section(summary, examples):
    decision = summary["decision_totals"]
    all_rows = summary["all_months"]
    denominator = decision["members"]
    before = _pct(decision["permno_unique"], denominator)
    after = _pct(decision["addressable"], denominator)
    gain = _pct(decision["added_by_cusip"], denominator)
    controls = "\n".join(
        f"| {row['day']} | {row['members']} | {row['permno_unique']} | {row['cusip_unique']} | "
        f"{row['addressable']} | {row['unaddressable']} |"
        for row in summary["controls"]
    )
    descriptions = {
        "REENTRY": "Возврат метки",
        "NEW_KEY": "Другой ключ у метки",
        "NEW_LABEL": "Другая метка у ключа",
    }
    cases = "\n".join(
        f"| {descriptions[row['kind']]} | {row['namespace'].upper() if row['namespace'] else 'Состав'} | "
        f"{row['previous_ticker']} | {row['ticker']} | {row['previous_day']} | "
        f"{row['first_absent_day'] or 'UNKNOWN'} | {row['day']} |"
        for row in examples
    )
    return f"""# Датированные ключи выпусков на входе программы

Каждый из {summary['calendar_months']} месячных срезов дает полный набор точных архивных меток S03. Для метки рассматриваются PERMNO из дополнений текущего дня и CUSIP по буквальному совпадению в раскрытиях фондов на ту же дату. Однозначный кандидат связан с одной меткой в рамках своего источника. Для CUSIP также нужна ровно одна строка с этой меткой. При неоднозначности или повторе ключа поле соответствующего источника получает None, причина указана отдельно

Число строк состава в сумме по {summary['decisions']} датам решений - {_number(denominator)}. Число строк с однозначным ключом растет с {_number(decision['permno_unique'])} ({before}%) при одном PERMNO до {_number(decision['addressable'])} ({after}%) при подключении отдельного CUSIP. Прирост - {_number(decision['added_by_cusip'])} строк, или {gain} п.п. Число строк с двумя однозначными ключами равно {decision['both']}. Число строк без однозначного кандидата равно {_number(decision['unaddressable'])}

| Дата | Меток в составе | PERMNO | CUSIP | Хотя бы один ключ | UNKNOWN |
| --- | ---: | ---: | ---: | ---: | ---: |
{controls}

На закрытии 29.11.1996 у TEN-199612 есть однозначный PERMNO. На 31.12.1996 эта метка выходит из состава, а входящая TEN-202211 имеет UNKNOWN по обоим ключам. У IBM в январе 1992 и на первом сигнале доступен PERMNO, на последнем сигнале и в декабре 2021 доступен CUSIP. Для связи двух ключей IBM между датами требуется отдельное свидетельство. Декабрь 2021 служит контролем после последней даты решений

По {summary['calendar_months'] - 1} соседним парам закрытий число входов равно {all_rows['entered']}, число выходов {all_rows['exited']}, число возвратов метки {all_rows['reentered']}. Число смен кандидата у одной метки - {all_rows['permno_new_key']} для PERMNO и {all_rows['cusip_new_key']} для CUSIP. Число смен метки при прежнем ключе - {all_rows['permno_new_label']} и {all_rows['cusip_new_label']} соответственно. При учете смен сравниваются последовательные известные наблюдения внутри каждого источника

| Первый случай | Основание | Прежняя метка | Текущая метка | Прежнее наблюдение | Первое отсутствие | Текущее наблюдение |
| --- | --- | --- | --- | --- | --- | --- |
{cases}

В проекции выявлено {all_rows['permno_ambiguous']} строк с несколькими кандидатами PERMNO и {all_rows['cusip_ambiguous']} неоднозначных строк CUSIP. Повторов ключа у разных меток среди строк состава {all_rows['permno_shared_id']} и {all_rows['cusip_shared_id']} соответственно. Отдельные искусственные тесты проверяют блокировку обоих типов конфликтов

Оценка относится к датированному составу архивного индекса S03. Тождество выпусков между поставками и историческая доступность версии имеют статус UNKNOWN. Для широкого рынка и подачи действует STOP
"""


def _write_rows(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: value if value is not None else "UNKNOWN" for key, value in row.items()} for row in rows)


def main(repo, output, root):
    sys.path.insert(0, str(repo / "research/hq_reviews"))
    from r126 import feed

    try:
        summary, records, points, examples = analyze(feed, root)
    except OSError:
        raise SystemExit("Не удалось прочитать разрешенный вход R126") from None
    manuscript = _section(summary, examples)
    output.mkdir(parents=True, exist_ok=False)
    _write_rows(output / "months.csv", ("day", *COVERAGE, "previous_day", *CHANGES), records)
    _write_rows(output / "point_cases.csv", POINT_FIELDS, points)
    _write_rows(output / "transition_examples.csv", EXAMPLE_FIELDS, examples)
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO OUTPUT R126_DATA")
    main(*(Path(argument).resolve() for argument in sys.argv[1:]))
