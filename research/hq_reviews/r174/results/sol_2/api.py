"""Реестр префиксов и годовых попыток по закрепленным публикациям"""

from datetime import date
from hashlib import sha256
import json
import re

from r174 import feed


HQ = "research/hq_reviews"
M2 = "archive/s09/S09_M2"
BOOKS = ("h", "b", "m")
PILOT = "r25-short-control"
YEARS = {
    62: ("", "ANNUAL_PROTOCOL.md", "annual_record/record/attempt.json"),
    64: ("year2/", "ANNUAL_V2.md", "year2/record/record/attempt.json"),
    67: ("year3/", "ANNUAL_V3.md", "year3/record/record/attempt.json"),
}


def path(round_no, name="README.md"):
    return f"{HQ}/r{round_no}/{name}"


def anchor(docs, ref, *terms):
    text = docs[ref]
    if any(term.casefold() not in text.casefold() for term in terms):
        raise ValueError("Нет подтверждающего фрагмента")
    return ref


def number(text, pattern):
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        raise ValueError("Нет подтвержденного счетчика")
    return int(match[1])


def event(eid, status, refs, why, *, scope="OUT", unit=None, spec=None):
    return {
        "event": eid, "unit": unit or eid, "scope": scope, "status": status,
        "spec": dict(spec or {}), "refs": list(dict.fromkeys(refs)), "why": why,
    }


def annual_event(eid, status, refs, why, spec, same_policy_as=None):
    """Связь требует отдельного свидетельства и совместимой спецификации"""
    same = (
        same_policy_as is not None and same_policy_as["scope"] == "IN"
        and same_policy_as["spec"] == spec
    )
    return event(
        eid, "REPEAT" if same else status, refs, why, scope="IN",
        unit=same_policy_as["unit"] if same else None, spec=spec,
    )


def identity(docs):
    log = f"{M2}/steps.jsonl"
    protocol = anchor(docs, f"{M2}/PROTOCOL.md", "3 б.п. на сторону", "Целые количества", "без оценки рыночной частоты или допуска S01")
    report = anchor(docs, f"{M2}/README.md", "Выполнена одна невзвешенная книга M", "не запускались ни три короткие, ни три взвешенные", "Неизвестная масса M равна 1")
    approval, gate = (f"{M2}/{name}.json" for name in ("approval", "gate"))
    adm, checked = (json.loads(docs[name]) for name in (approval, gate))
    rows = [json.loads(line) for line in docs[log].splitlines() if line.strip()]
    signals = [date.fromisoformat(row["day"]) for row in rows if row["step"] == "solve_before"]
    months = [d.year * 12 + d.month for d in signals]
    started = sum(row["step"] == "before" for row in rows)
    ended = sum(row["step"] == "solve_after" for row in rows)
    feed.require(
        adm["admitted"] is True and adm["lock"] == checked["lock"] and started == 1
        and len(months) == ended == 12 and months == list(range(months[0], months[0] + 12))
        and all(row["label"] == "identity" for row in rows)
        and rows[-1]["step"] == "after" and rows[-1]["status"] == "stop"
        and rows[-1]["reason"] == "identity signals,submitted,fills,daily",
        "Граница M2",
    )
    fields = re.findall(r"^\| (signals|submitted|fills|daily) \| \d", docs[report], re.MULTILINE)
    feed.require(len(set(fields)) == len(fields) == 4, "Четыре различия identity")
    marks = number(docs[report], r"обе содержат (\d+) оценки")
    refs = (log, protocol, report, approval, gate)
    return [
        event(
            "s09-m2-identity", "ERROR", refs,
            f"В steps есть {ended} завершенных вызовов одной книги M с {marks} оценками. После сверки "
            f"0 из {len(fields)} хешей сработал STOP. Вся масса M осталась без принятой оценки. "
            "Первый пакет совпал, после следующей "
            "сделки состояние разошлось. MAYBE отражает полный собственный счет в отдельном опыте М04 "
            "с другими условиями S01",
            scope="MAYBE",
            spec={"method": "markowitz", "forecast": "historical", "shares": "whole",
                  "fee_bp": 3, "rule": "monthly"},
        ),
        event(
            "s09-m2-after-gate", "PLAN", (log, protocol, report),
            "Следующие три короткие и три взвешенные книги были обусловлены совпадением хешей. "
            "Журнал содержит только первый identity, взвешенный расчет остается UNKNOWN",
        ),
    ], started


def checks_on_archive(docs):
    protocol = anchor(docs, path(22, "PROTOCOL.md"), "период по 31.01", "новая заявка", "годовой расчет равен нулю")
    records = []
    for attempt in ("first", "second", "third", "fourth"):
        ref = path(22, f"results/terra_b/{attempt}_attempt/attempt.json")
        data = json.loads(docs[ref])
        feed.require(set(data) == {"full", "prefix"}, "Фазы архивной сверки")
        for mode in ("prefix", "full"):
            block = data[mode]
            feed.require(
                block["other_input_present_during_run"] is False
                and block["prepare_code"] == block["run_code"] == 0,
                "Запись архивной сверки",
            )
            records.append(event(
                f"r22-{attempt}-{mode}", "FIXED", (ref, protocol),
                f"В журнале {mode} получен код 0. Префикс ограничен 31.01.2020, полный срез "
                "заканчивается 03.02.2020. Общий вход задан архивными подачами",
            ))
    for n, keys in ((23, ("cases",)), (24, ("controls", "costs", "independent"))):
        prefix = "results/terra_b/"
        first, second = [path(n, prefix + x + "_attempt/attempt.json") for x in ("first", "second")]
        original, revised = (json.loads(docs[ref]) for ref in (first, second))
        feed.require(
            original["status"] in ("PASS", "PASS_WITH_REVIEW_FINDING")
            and revised["status"] == "PASS"
            and all(original[k] == revised[k] for k in keys)
            and bool(revised.get("comparison_with_first_attempt")) and bool(revised.get("reason_for_repeat")),
            "Повтор локальной сетки",
        )
        records.extend([
            event(f"r{n}-fixed-grid", "TEST", (first,),
                  "Первичный локальный расчет в журнале сетки исполнений" if n == 23 else
                  "Первичный расчет сетки. Ревью зафиксировало перестановку пар в независимой таблице"),
            event(f"r{n}-fixed-grid-repeat", "REPEAT", (first, second),
                  "Совпали число примеров и таблицы исполнений и затрат после исправления проверки" if n == 23 else
                  "Те же проверки и расходы после исправления порядка пар и изоляции счетов",
                  unit=f"r{n}-fixed-grid"),
        ])
    return records


def prefix(docs):
    records = checks_on_archive(docs)
    plan = anchor(docs, path(25, "PLAN.md"), "Запрещены годовая книга", "23 дневные строки", "Комиссия 3 б.п.")
    admission = anchor(docs, path(25, "review/ADMISSION.md"), "допустить один короткий расчет")
    operational = anchor(docs, path(31), "Два сохраненных решения", "программа прошла только nominal")
    records.append(event(
        "r25-short-nominal", "LOCAL", (plan, admission, operational),
        "Короткий допуск на два сигнала с 31.12.2019 по 03.02.2020. Второе решение использует "
        "собственные остатки после первого. Три книги и шесть решений ограничены горизонтом допуска",
        unit=PILOT,
    ))
    records.append(event(
        "r25-short-zero", "UNKNOWN", (admission, operational, path(30)),
        "Короткий допуск предусматривал нулевую замену. В R30 zero проведен по закрепленным "
        "пакетам. Для отдельного старта с собственными решениями zero нужен первичный журнал",
    ))
    resumed = anchor(docs, path(27), "продолжением из снимка", "совпали все 69 оценок")
    records.append(event(
        "r27-snapshot", "REPEAT", (resumed, plan),
        "Снимок на 31.01.2020 восстановил учет до 03.02.2020. В обоих вариантах расчетов "
        "по продажам совпали 69 оценок с тремя начальными",
        unit=PILOT,
    ))
    rechecks = {
        28: ("Все суммы совпали с R25", "Два режима срока выручки дали те же шесть пакетов. Единица здесь одна сверка"),
        30: ("Самостоятельных решений zero не было", "Номинал и нулевая поправка проведены на заданных пакетах R25"),
        31: ("новых решений и сделок нет", "Модули восстановили свой счет по двум решениям R25 и использовали его на втором сигнале"),
        32: ("69 оценок с тремя начальными", "Хеши учета на закрепленных пакетах совпали. Прямая передача в тесте остановилась во всех шести случаях"),
        33: ("106 целей, 64 ненулевые строки подачи и шесть резервов", "Исправлена передача свидетельств из памяти. Тот же учет подтвержден на сохраненных пакетах"),
    }
    for n, (phrase, why) in rechecks.items():
        records.append(event(f"r{n}-short-check", "REPEAT", (anchor(docs, path(n), phrase), plan), why, unit=PILOT))
    held = anchor(docs, path(51), "без третьей подачи", "41 оценка и 40 переходов")
    records.append(event(
        "r34-r51-hold", "FIXED", (anchor(docs, path(34), "Количества акций оставались неизменными"), held),
        "Остатки с общего закрытия 03.02 оценены до 28.02.2020. Всего 40 переходов на книгу "
        "от исходного старта. Третья подача еще не входит в этот участок",
    ))
    records.append(event(
        "r35-prior-view", "ERROR", (anchor(docs, path(35), "Нарушение протокола Terra A", "Целевые количества третьего решения неизвестны"),),
        "Условные цены открылись до фиксации лимитов. Осталась арифметическая сверка. "
        "Статус третьей цели в этом контроле UNKNOWN",
    ))
    proposed = path(36, "inputs/attempt.json")
    draft = json.loads(docs[proposed])
    feed.require(
        draft["authorization"] == "NOT_GRANTED" and draft["available_searches"] == 0
        and draft["submission"] == "STOP" and draft["scope"] == "PREPARATION_ONLY",
        "Подготовительный допуск",
    )
    records.append(event(
        "r36-decision-plan", "PLAN",
        (proposed, path(36), anchor(docs, path(39, "ADMISSION.md"), "только решение на 28.02.2020")),
        "Статус STOP в поле submission относится к подготовке, доступный поиск равен нулю. "
        "Поздний допуск к одному сигналу рассматривается как отдельный эпизод",
    ))
    target = anchor(docs, path(40), "41 ненулевое изменение", "Новых подач и записей по счетам нет")
    accepted = anchor(docs, path(40, "PLAN.md"), "бюджет поиска исчерпан")
    decision = anchor(docs, path(39, "PROTOCOL.md"), "решения на 28.02.2020", "59 строк")
    for book in BOOKS:
        records.append(event(
            f"r39-decision-{book}", "LOCAL", (decision, target, accepted),
            "По принятому пакету исчерпан допуск к решению одного сигнала 28.02.2020. "
            "Февральские цели стали входом следующей отдельной проверки",
        ))
    records.append(event(
        "r46-fe-strict", "ERROR", (anchor(docs, path(46), "Переноса FE недостаточно"), path(35), path(59)),
        "Строгий учет остановлен перед 02.03.2020 по подтверждению расчета и полноте событий. "
        "Его требуется отличать от отказа доказательства решения на пятом сигнале годового счета",
    ))
    fee = anchor(docs, path(56), "тариф 3 б.п.", "Ставка 10 б.п.", "Сохранены количества, лимиты и цены")
    records.append(event(
        "r56-r57-fixed-fee", "FIXED", (fee, anchor(docs, path(57), "Сохранены количества двух пакетов")),
        "На прежних количествах и ценах отдельно оценены 3 и 10 б.п. и расход на выход. "
        "При новом резервировании и новом выборе количества тариф стал бы параметром политики",
    ))
    march = anchor(docs, path(58, "PROTOCOL.md"), "закреплены 59 строк решения R39 и пакета R45", "STOP до 02.03.2020", "PLAN_CLOSE переносит")
    observed = anchor(docs, path(59), "сверены 66 мартовских закрытий", "Сохраненный условный март повторно не запускали")
    pos = number(docs[observed], r"сверены (\d+) мартовских закрытий")
    records.append(event(
        "r58-r59-fixed-march", "FIXED", (march, path(58, "ADMISSION.md"), observed, path(45)),
        f"Условное продолжение с остатка на 28.02 и третьим заверенным пакетом. Сверено {pos} мартовских "
        "закрытий трех книг до 31.03.2020. Дата выплаты в PLAN_CLOSE является условием этого пути. "
        "На 31.03 подготовлен вход, годовые команды потребовали отдельного начала",
    ))
    records.append(event(
        "r61-artificial-commands", "TEST", (anchor(docs, path(61), "Три команды впервые прошли на искусственных входах"),),
        "Три искусственные задачи, 49 сочетаний задачи и выпуска. Сверялись подача, доказательство и резерв",
    ))

    # Указатель по оставшимся циклам без повторного чтения крупных таблиц
    groups = (
        ("r26-r29-preparation", "PLAN", (26, 29),
         "Подготовка годовых входов и передачи состояния до получения цели"),
        ("r37-r38-diagnostics", "LOCAL", (37, 38),
         "Условные цены выхода, права и касса у сохраненных портфелей"),
        ("r41-r45-execution", "LOCAL", (41, 42, 43, 44),
         "Локальные сопоставления продаж, глубины и оценок на готовых составах"),
        ("r47-r50-cash", "LOCAL", (47, 48, 49, 50),
         "Внутридневное финансирование и сценарии исполнения заданного спроса"),
        ("r52-r54-marks", "LOCAL", (52, 53, 54),
         "Вклад прежнего пакета и границы оценки уже сформированного портфеля"),
        ("r55-price-versions", "TEST", (55,),
         "Искусственная смена версий цены в копиях счета"),
        ("r60-annual-preparation", "PLAN", (60,),
         "Контроль доступности входов и подготовка годовых модулей до запуска"),
    )
    for eid, status, rounds, why in groups:
        refs = tuple(anchor(docs, path(n), "# ") for n in rounds)
        records.append(event(eid, status, refs, why))

    covered = {
        int(m[1]) for row in records for ref in row["refs"]
        if (m := re.match(r"research/hq_reviews/r(\d+)/", ref)) and 22 <= int(m[1]) <= 61
    }
    feed.require(covered == set(range(22, 62)), "Указатель префиксов")
    return records, {
        "prefix_rounds": len(covered),
        "prefix_replays_or_continuations": (
            sum(row["status"] == "REPEAT" for row in records)
            + sum(row["event"] in ("r34-r51-hold", "r58-r59-fixed-march") for row in records)
        ),
    }


def fingerprint(text):
    return sha256(text.encode("utf-8")).hexdigest()


def read_annual(docs, n):
    folder, protocol_name, journal_name = YEARS[n]
    protocol, journal = path(n, protocol_name), path(n, journal_name)
    start, adm, outcome = (
        path(n, folder + name) for name in (
            "ANNUAL_START.json", "annual_runtime/ANNUAL_ADMISSION.json", "ANNUAL_RESULT.md",
        )
    )
    started, decision, report = (json.loads(docs[ref]) for ref in (start, adm, journal))
    feed.require(
        report["trial"] == started["trial"] == decision["trial"]
        and decision["decision"] == "ONE_PAIRED_PATH"
        and decision["independent"] == "PASS" and decision["application"] == "PLAN_CLOSE_3"
        and fingerprint(docs[adm]) == started["approval"]
        and fingerprint(docs[protocol]) == decision["protocol"]
        and report["annual_risk"] == "UNKNOWN" and 0 < report["commands"] <= decision["annual_calls"]
        and report["start"] in docs[outcome] + docs[path(n, folder + "ANNUAL_REVIEW.md")],
        "Связь годового старта, допуска и журнала",
    )
    last = {key: date.fromisoformat(value) for key, value in report["last_common"].items()}
    common = date.fromisoformat("2020-04-30")
    final = date.fromisoformat("2020-12-30")
    commands = report["commands"]
    if report["status"] == "STOP":
        feed.require(
            last == {"nominal": common} and report["blocked"]["detail"].startswith("nominal")
            and number(docs[outcome], r"(\d+) из 252") == 83
            and number(docs[outcome], r"(\d+) команд из") == commands and 12 < commands < 15,
            "Последняя общая оценка",
        )
    else:
        feed.require(
            report["status"] == "OK" and last == {"nominal": final, "zero": final}
            and commands == decision["annual_calls"] == 72
            and "Все 12 таблиц, пакеты, права и расчеты совпали побайтно" in docs[outcome],
            "Годовое завершение",
        )
    return report["status"], commands, last, (start, adm, journal, protocol, outcome)


def annual(docs):
    evidence = {n: read_annual(docs, n) for n in YEARS}
    base = anchor(docs, path(62, "ANNUAL_PROTOCOL.md"), "31.12.2019 до 30.12.2020", "Целого количества",
                  "H и M получают историю, B получает boosted_market")
    cap_fee = number(docs[base], r"комиссия (\d+) б.п.")
    proof64 = anchor(docs, path(64, "year2/ANNUAL_RESULT.md"),
                     "При сохранении целевой функции, данных и правил учета", "совпали 12 решений")
    proof67 = anchor(docs, path(67, "ANNUAL_V3.md"), "отличается только универсальная реализация Келли")
    check67 = anchor(docs, path(67, "year3/ANNUAL_RESULT.md"), "подтверждены 13 решений и 249 дневных записей")
    review67 = anchor(docs, path(67, "year3/ANNUAL_REVIEW.md"), "неизменность M и учета")
    calendar = anchor(docs, path(66), "В каждом месяце зафиксирована одна подача")
    records, pilots = [], {}
    completed = set()

    for n, (status, commands, last, refs) in evidence.items():
        zero_records = []
        stop_book = BOOKS[(commands - 1) % len(BOOKS)] if status == "STOP" else None
        for book in BOOKS:
            spec = dict(
                method="markowitz" if book == "m" else "kelly",
                forecast="boosting" if book == "b" else "historical",
                shares="whole", fee_bp=cap_fee, rule="monthly",
            )
            if status == "STOP":
                ending = f"Общая граница {last['nominal']}, 83 из 252 переходов. "
                if book == stop_book:
                    issue = ("не получилось доказательство при покупке и снижении позиции до потолка"
                             if n == 62 else "частичная продажа потребовала более общего доказательства")
                    ending += f"На команде {commands} у {book.upper()} {issue}"
                elif n == 64 and book == "h":
                    ending += "Пятое решение H подтверждено и осталось вне общего пятого пакета"
                else:
                    ending += "Четыре подтвержденных пакета до отказа общего прогона"
                action = "ERROR" if book == stop_book else "RUN"
            else:
                ending = f"До {last['nominal']} приняты 12 решений и 252 перехода на своем счете"
                action = "RUN"
                completed.add(book)

            old = pilots.get(book)
            links = (*refs, base, calendar)
            if old:
                links += (evidence[62][3][2], proof64)
            if n == 67:
                links += (proof67, check67, review67)
            note = (
                "Допуск, START и журнал фиксируют полный запуск с пустых позиций на 31.12.2019. "
                if n == 62 else
                "Отдельный START с нуля и прежнее правило. Заменено доказательство при смешанном обороте. "
                if n == 64 else
                "Отдельный START с нуля и прежнее правило. Универсальное доказательство прошло контроль префикса. "
            )
            row = annual_event(f"r{n}-nominal-{book}", action, links, note + ending, spec, old)
            records.append(row)
            if n == 62:
                pilots[book] = row
            if status == "OK" and "zero" in last:
                zero_records.append(annual_event(
                    f"r{n}-zero-{book}", "RUN", refs,
                    f"Повтор из пустого счета к {last['zero']}. Общая сверка обеих лент дала "
                    "12 совпавших таблиц, совпадение пакетов, прав, расчетов и дневных состояний",
                    spec, pilots[book],
                ))
        records.extend(zero_records)

    records.append(event(
        "r62-r64-zero-unstarted", "PLAN",
        (evidence[62][3][2], proof64, evidence[64][3][2]),
        "На обоих остановленных допусках расчет zero следовал за полным nominal. "
        "Поля last_common содержат только nominal",
    ))
    records.append(event(
        "r63-r65-r66-after-stop", "LOCAL", (path(63), path(65), path(66)),
        "Сверка записанных сертификатов и разложение оценок по достигнутому общему отрезку "
        "после остановок. Результат ограничен 83 общими переходами",
    ))
    return records, {
        "annual_starts": len(evidence),
        "annual_stops": sum(state == "STOP" for state, *_ in evidence.values()),
        "annual_completed_studies": sum(state == "OK" for state, *_ in evidence.values()),
        "completed_strategies": len(completed),
        "annual_confirmed_path_replays": len({
            row["event"].rsplit("-", 1)[0] for row in records if row["status"] == "REPEAT"
        }),
    }


def collect(docs):
    first, identity_starts = identity(docs)
    short, short_counts = prefix(docs)
    year, year_counts = annual(docs)
    events = first + short + year
    feed.validate(events, docs)
    return {
        "events": events,
        "gaps": [
            "По S09-M2 нужен принятый контроль четырех таблиц и привязка настроек M к спецификации S01. "
            "Первый пакет совпал, расхождение месяца изменило следующее состояние",
            "Для отдельной оптимизации zero короткого R25 нужен первичный журнал. У R30 сохранена "
            "проверка тех же пакетов, а для R67 подтвержден отдельный повтор полного года",
            "Строгому переходу через 02.03.2020 нужны подтверждение момента зачисления FE и полный учет "
            "событий. Для PLAN_CLOSE_3 нужны свидетельства по условным цене, праву и дате платежа",
            "Для совместимости с новым контролем S01 нужны доказанные настройки прогноза, γ, риска, "
            "правил исполнения и расчета новой политики с тарифом 10 б.п.",
            "Для точного остатка нужна полная опись самостоятельных запусков проекта с журналами START "
            "и основаниями для объединения единиц между сериями",
        ],
        "finding": {"m2_identity_starts": identity_starts, **short_counts, **year_counts},
    }
