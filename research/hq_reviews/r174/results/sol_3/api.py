"""Реестр защиты, денежных проверок и архивных стартов R174"""

import csv
from collections import defaultdict
from decimal import Decimal
from io import StringIO
import json
import re

from r174 import feed

S09 = "research/stages/s09/"
HQ = "research/hq_reviews/"
GUARD = S09 + "intramonth_guard"
RULES = {"calendar": "monthly", "weekly": "weekly_guard", "daily": "daily_guard"}
POLICY_FIELDS = (
    "methods", "monitoring", "risk", "risk_policy", "portfolio_rule", "path_fit",
    "commission_bps_per_side", "limit_band", "name_count",
)
TEST = re.compile(
    r"только[^.\n]{0,80}(?:вымышлен|учебн|искусствен|синтет)"
    r"|(?:полностью|на двух|на трех|на всех)[^.\n]{0,65}"
    r"(?:вымышлен|учебн|искусствен|синтет)[^.\n]{0,38}(?:данн|счет|лент|вход|календар)"
    r"|(?:лента|среда|генератор|цепочк[^ ]*|счет[^ ]*)[^.\n]{0,24}\bTEST\b"
    r"|\bTEST\b[^.\n]{0,35}(?:вымышлен|учебн|синтет)",
    re.I,
)
FIXED = re.compile(
    r"(?:сохраненн|архивн|записан|прежн)[^.\n]{0,28}(?:исполнени|заявк|решени|подач|траектор)"
    r"|(?:готов|сохраненн|прежн)[^.\n]{0,22}(?:книг|счет)[^.\n]{0,55}(?:анализ|свер|статическ)"
    r"|только опубликованные результаты|старых стартов|выводы трех самостоятельных",
    re.I,
)
LOCAL = re.compile(
    r"(?:без|ноль|нулев|нет|запрещ|не (?:запуск|разреш|предусмотр|выполня|пересчитыв))"
    r"[^.\n]{0,80}(?:рыночн|торгов|оптимизатор|торг|новых.*счет)"
    r"|статическ[^.\n]{0,50}(?:чтени|свер|разбор|провер|восстанов|расчет)"
    r"|(?:изолированн|локальн)[^.\n]{0,25}(?:пример|провер|диагностик)"
    r"|допуск (?:к извлечению|к устранению адресных пропусков|единственного выпуска)"
    r"|только (?:архивная реконструкция|исторические документы|анализ зависимости)"
    r"|на историческ[^.\n]{0,30}данных[^.\n]{0,130}только"
    r"|без (?:обращения к первичным|первичных данных)",
    re.I,
)


def _event(event, unit, scope, status, spec, refs, why):
    return dict(event=event, unit=unit, scope=scope, status=status, spec=spec,
                refs=list(dict.fromkeys(refs)), why=why)


def _check(docs, path, *patterns):
    text = docs[path]
    for pattern in patterns:
        feed.require(re.search(pattern, text, re.I) is not None, "EVIDENCE_CHANGED")
    return text


def _fee_bp(value):
    amount = Decimal(str(value))
    feed.require(amount.is_finite() and amount >= 0 and amount == amount.to_integral(), "FEE_BP")
    return int(amount)


def _same_rule(base, overlay):
    """Проверка полей политики у дополнения, наследующего базовый протокол"""
    return all(key not in overlay or overlay[key] == base.get(key) for key in POLICY_FIELDS)


def _guard_tables(docs, directory, protocol, combinations):
    rows = list(csv.DictReader(StringIO(docs[directory + "/summary.csv"])))
    expected = {(window["name"], method, mode)
                for window in protocol["windows"] for method, mode in combinations}
    actual = {(row["window"], row["method"], row["monitoring"]) for row in rows}
    feed.require(len(rows) == len(expected) and actual == expected, "GUARD_TABLE")
    feed.require(all(row["case_complete"] in ("True", "False") for row in rows), "GUARD_CASE")
    return len(rows), sum(row["case_complete"] == "True" for row in rows)


def _guard_events(docs):
    base_path = GUARD + "/protocol.json"
    base = json.loads(docs[base_path])
    combinations = [(method, mode) for method in base["methods"] for mode in base["monitoring"]]
    feed.require(set(base["monitoring"]) == RULES.keys() and base["stage"] == "development",
                 "GUARD_RULES")
    _check(
        docs, base_path, r"monthly signal|month.end", r"historical volatility",
        r"actual holdings", r"whole shares", r"before their settlement",
    )
    refs = {
        tag: f"{GUARD}{suffix}"
        for tag, suffix in (("base", ""), ("finra", "_finra"), ("gis", "_gis"))
    }
    findings = dict(guard_rows=0, guard_complete_rows=0, guard_method_modes=len(combinations),
                    guard_updated_rows=0, guard_updated_attempt_variants=0, guard_attempts=0)
    events = []
    for tag, directory in refs.items():
        protocol_path = directory + "/protocol.json"
        log_path = directory + "/attempts.jsonl"
        table_path = directory + "/summary.csv"
        readme = directory + "/README.md"
        protocol = json.loads(docs[protocol_path])
        records = [json.loads(line) for line in docs[log_path].splitlines() if line.strip()]
        feed.require(
            [x["attempt"] for x in records] == list(range(1, len(records) + 1)),
            "GUARD_ATTEMPTS",
        )
        if tag != "base":
            feed.require(protocol["base_protocol"] == base_path and _same_rule(base, protocol),
                         "GUARD_RULE_CHANGED")
        if tag == "base":
            _check(docs, readme, r"тремя режимами контроля", r"неопределенн|отсутствуют",
                   r"следующем закрытии")
            feed.require(
                [r["status"] for r in records] ==
                ["stopped_in_reconciliation", "complete_with_shared_prefixes", "complete"]
                and "Same frozen thresholds, cases, windows and date rules" in records[1]["change"],
                "GUARD_BASE_LOG",
            )
        elif tag == "finra":
            _check(docs, protocol_path, r"Preserve all six policies", r"Keep original S04 evidence")
            _check(docs, readme, r"политик, пороги", r"оба календарных счета дали прежний")
            feed.require(
                [r["status"] for r in records] == [
                    "complete_with_initial_source_coverage",
                    "complete_with_expanded_source_coverage", "complete"
                ],
                "GUARD_FINRA_LOG",
            )
        else:
            _check(docs, protocol_path, r"same six pre-existing policies", r"No changed signal")
            feed.require(
                [r["status"] for r in records] == ["complete_with_shared_prefix", "complete"]
                and records[0]["original_prefix_exact"] is True
                and records[0]["applied_event_records"] == 1,
                "GUARD_GIS_LOG",
            )
        count, complete = _guard_tables(docs, directory, protocol, combinations)
        findings["guard_rows"] += count
        findings["guard_complete_rows"] += complete
        findings["guard_attempts"] += len(records)
        if tag != "base":
            findings["guard_updated_rows"] += count
        for record in records:
            attempt = record["attempt"]
            if record["mode"] == "check":
                events.append(_event(
                    f"guard.{tag}.{attempt}.check", f"guard.{tag}.check", "OUT", "TEST", {},
                    [log_path, readme], "mode=check подтверждает сверку той же серии",
                ))
                continue
            status = "ERROR" if tag == "base" and attempt == 1 else "REPEAT"
            if tag != "base":
                findings["guard_updated_attempt_variants"] += len(combinations)
            if status == "ERROR":
                why = ("status журнала указывает общий отказ сверки после начала расчета. "
                       "Отказ относится к пакету, отдельных итогов по режимам журнал не дает")
            elif tag == "base":
                why = ("change в журнале меняет допуск численной сверки. "
                       "Пороги, варианты, окна, календарь и требование точного совпадения состояния сохранены")
            elif tag == "finra":
                why = ("status журнала различает первоначальное и расширенное покрытие. "
                       "Подтверждения объема и остановок дополнены, прежние пороги, цены и правило сделки сохранены")
            else:
                why = ("original_prefix_exact и applied_event_records подтверждают прежний префикс "
                       "и одно добавленное денежное событие. Нового сигнала или порога нет")
            for method, mode in combinations:
                unit = f"guard.{method}.{mode}"
                events.append(_event(
                    f"guard.{tag}.{attempt}.{method}.{mode}", unit, "IN", status,
                    dict(method=method, forecast="historical", universe="low_volatility",
                         shares="whole", fee_bp=_fee_bp(base["commission_bps_per_side"]), rule=RULES[mode]),
                    [base_path, protocol_path, log_path, table_path, readme], why,
                ))
    return events, findings


def _archive_report(docs, marker):
    hits = [
        (path, count.group(1))
        for entries in _round_index(docs).values()
        for path, text in entries
        if (count := re.search(marker, text, re.I)) is not None
    ]
    feed.require(len(hits) == 1, "ARCHIVE_REPORT")
    path, amount = hits[0]
    return path, {"три": 3, "девять": 9}[amount.lower()]


def _historic_candidates(docs):
    archival, windows = _archive_report(docs, r"(три) отдельных старта прежней условной программы")
    m04, paths = _archive_report(docs, r"(девять) сохраненных годовых частей одного")
    legacy = HQ + "r95/acceptance/CHAPTER.md"
    r70 = HQ + "r70/ARCHIVE_ADMISSION.md"
    scope = HQ + "r69/SCOPE.md"
    _check(docs, archival, r"три отдельных старта", r"3 б\.п")
    _check(docs, legacy, r"Келли с бустингом", r"историческим прогнозом", r"календарную")
    _check(docs, r70, r"статического разбора")
    _check(docs, m04, r"девять сохраненных годовых частей одного", r"для трех политик в каждом режиме",
           r"ставка 3 б\.п")
    _check(docs, scope, r"известны исходы H, B и M", r"3 б\.п")

    methods = {
        "h": dict(method="kelly", forecast="historical", fee_bp=3),
        "b": dict(method="kelly", forecast="boosting", fee_bp=3),
        "m": dict(method="markowitz", fee_bp=3),
    }
    events = []
    modes, leftover = divmod(paths, len(methods))
    feed.require(leftover == 0, "ARCHIVE_REGIMES")
    for series, count in (("r70-legacy", windows), ("m04", modes)):
        for course in range(1, count + 1):
            for name, spec in methods.items():
                unit = f"{series}.{course}.{name}"
                if series == "m04":
                    refs = [m04, legacy]
                    why = ("Раздел сравнения R78 подтверждает сохраненный путь по каждой политике в трех "
                           "режимах закрытого опыта. Триггер и связь режимов с одной конфигурацией не подтверждены")
                else:
                    refs = [archival, legacy, r70]
                    why = ("Годовые сравнения подтверждают три начальных состояния каждой книги. "
                           "Допуск R70 относится к описи, отсутствие различий правил между окнами не доказано")
                events.append(_event(unit, unit, "MAYBE", "RUN", spec, refs, why))
    return events


def _money_prefixes(docs):
    base = S09 + "base"
    protocol = json.loads(docs[base + "/case_protocol.json"])
    _check(docs, base + "/README.md", r"четырех вариантах", r"две|117 сессий", r"проведен портфельный прогон")
    _check(docs, base + "/case_protocol.json", r"непогашенные требования", r"недоступная выручка")
    feed.require(protocol["cost_bps"] == 10 and bool(protocol["signals"]), "PREFIX_PROTOCOL")
    events = []
    for method in protocol["methods"]:
        spec = dict(method=method)
        if method != "cash":
            spec.update(fee_bp=_fee_bp(protocol["cost_bps"]))
        unit = f"s09.narrow.{method}"
        events.append(_event(
            unit, unit, "MAYBE", "RUN", spec, [base + "/case_protocol.json", base + "/README.md"],
            "methods и cost_bps подтверждают условный счет на двух торгуемых бумагах. "
            "Применимость этого контроля к широкой сетке S01 не подтверждена",
        ))
    wide = S09 + "wide_1990/README.md"
    _check(docs, wide, r"прошли все", r"Ежемесячный контроль равных весов")
    events.append(_event(
        "s09.wide.equal", "s09.wide.equal", "MAYBE", "RUN", dict(method="equal", rule="monthly"),
        [wide], "Отчет фиксирует длинный условный контроль. Самостоятельная постановка в пределах "
        "разработки S01 и сопоставимость исполнения не установлены",
    ))

    entries = (
        ("holding_prefix", "TEST", r"совпали с выпущенным архивом", "Сверка прежнего учета М03"),
        ("input_prefixes", "TEST", r"трем датам", "Три проверки доступности входов на сигнале"),
        ("market_regimes", "FIXED", r"разработочном окне", "Разрезы сохраненного денежного результата"),
        ("multiinput_ledger_prefix", "TEST", r"Базовый расчет повторяет", "Повтор и подмена будущих входов"),
        ("orders_causality", "FIXED", r"зафиксированных состояниях|совпали с архивом",
         "Проверка записанных заявок при зафиксированных состояниях"),
        ("session_causality_local", "TEST", r"на одном сигнале", "Локальная подмена будущего входа"),
    )
    for name, status, anchor, why in entries:
        path = S09 + name + "/README.md"
        _check(docs, path, anchor)
        unit = f"s09.{name}"
        events.append(_event(unit, unit, "OUT", status, {}, [path],
                             f"Вводный раздел подтверждает назначение. {why}"))
    return events


def _round_index(docs):
    rounds = defaultdict(list)
    for path, text in sorted(docs.items()):
        m = re.fullmatch(r"research/hq_reviews/r(\d+)/.+", path)
        if m and 68 <= int(m[1]) <= 130:
            rounds[int(m[1])].append((path, text))
    feed.require(set(rounds) == set(range(68, 131)), "ROUND_SCOPE")
    return rounds


NARROW_SCOPE = {
    72: ("LOCAL", "PRICE_ADMISSION.md", r"без позиций и операций"),
    76: ("TEST", "PLAN.md", r"в этой проверке вымышлены"),
    88: ("LOCAL", "ADMISSION.md", r"по опубликованным таблицам"),
    96: ("LOCAL", "ADMISSION.md", r"Бюджет новых прогонов"),
    114: ("LOCAL", "PLAN.md", r"Новая проекция архивной копии"),
    125: ("LOCAL", "ADMISSION.md", r"однократное извлечение.*360 месячным датам"),
    127: ("LOCAL", "ADMISSION.md", r"открывает локальную подготовку входов"),
    128: ("LOCAL", "ADMISSION.md", r"Ролям разрешены только выданные через интерфейс блоки"),
}


def _screen_rounds(docs):
    rounds = _round_index(docs)
    lags = defaultdict(list)
    for n, entries in sorted(rounds.items()):
        by_match = {
            label: [path for path, text in entries if pattern.search(text)]
            for label, pattern in (("FIXED", FIXED), ("TEST", TEST), ("LOCAL", LOCAL))
        }
        # В этих раундах узкий допуск точнее общих фраз в планах
        if n in (73, 74):
            path = HQ + ("r73/FEES_ADMISSION.md" if n == 73 else "r74/PLAN.md")
            _check(docs, path, r"3 и 10 б\.п", r"вымышлен|аналитическ")
            lags["TEST"].append((n, path))
        elif n in (78, 94, 121, 122, 123):
            file = "PLAN.md" if n == 78 else "acceptance/CHAPTER.md"
            path = f"{HQ}r{n}/{file}"
            _check(docs, path, r"Входящие количества" if n == 123 else r"сохраненн|опубликованн|зафиксированн|прежн")
            lags["FIXED"].append((n, path))
        elif n in (92, 93, 97, 105, 109, 113):
            path = f"{HQ}r{n}/ADMISSION.md"
            _check(docs, path, r"\bTEST\b|вымышлен|искусствен|учебн|ZZ")
            lags["TEST"].append((n, path))
        elif n in NARROW_SCOPE:
            label, file, anchor = NARROW_SCOPE[n]
            path = f"{HQ}r{n}/{file}"
            _check(docs, path, anchor)
            lags[label].append((n, path))
        else:
            label = next((name for name, paths in by_match.items() if paths), "UNKNOWN")
            ref = by_match[label][0] if label != "UNKNOWN" else entries[0][0]
            lags[label].append((n, ref))

    reasons = {
        "FIXED": ("Признаки прошлых подач, исполнений и сохраненных решений. Здесь также чтение девяти "
                  "частей М04 в R78 и трех прежних стартов в R94. R121-R123 ведут учет по готовым записям"),
        "TEST": ("Явный учебный материал или отдельный тест. Допуски R73 и R74 разделяют проверку 3 и 10 "
                 "б.п. на вымышленных точках и запуск полной политики"),
        "LOCAL": ("Признаки статического допуска, локальной проверки или явного запрета нового прогона"),
        "UNKNOWN": ("По описи не выделено конкретной начатой спецификации. Для уточнения нужен журнал старта"),
    }
    events = [
        _event(f"screen.{label.lower()}", f"screen.{label.lower()}", "OUT", label, {},
               [ref for _, ref in hits], f"{reasons[label]}. Раундов в этой группе {len(hits)}")
        for label, hits in sorted(lags.items())
    ]
    finding = dict(
        screened_rounds=len(rounds),
        test_rounds=len(lags["TEST"]),
        fixed_rounds=len(lags["FIXED"]),
        local_rounds=len(lags["LOCAL"]),
        unclear_rounds=len(lags["UNKNOWN"]),
    )
    return events, finding


def _unstarted_controls(docs):
    plan = HQ + "r70/PLAN.md"
    _check(docs, plan, r"нет допуска к торговому расчету E или C")
    return _event(
        "r69.ec.plan", "r69.ec.plan", "OUT", "PLAN", {},
        [HQ + "r68/PLAN.md", plan],
        "Потребность в контролях E и C сформулирована, план R70 прямо фиксирует отсутствие допуска в R69",
    )


def collect(docs):
    guard, finding = _guard_events(docs)
    historic = _historic_candidates(docs)
    prefix = _money_prefixes(docs)
    screened, summary = _screen_rounds(docs)
    events = guard + historic + prefix + screened + [_unstarted_controls(docs)]
    finding.update(summary)
    finding.update(
        ambiguous_series=4,
        possible_listed_units=sum(e["scope"] == "MAYBE" for e in events),
    )
    gaps = [
        "Для М04 нет первичного журнала из R77 и спецификаций трех режимов. Нужна связь девяти путей с конфигурациями и исходами отдельных стартов",
        "Для трех прежних окон R70 нужны журналы решений, версии вычислителей и признаки равенства правил H, B и M между годами и с другими опытами",
        "Узкий условный счет S09 на двух бумагах требует явной связи с лимитом S01. Нужен также допуск части длинного контрольного счета равных весов как самостоятельного опыта разработки",
        "Продление раннего префикса GIS заканчивается на другом неподтвержденном платеже. Оно не подтверждает полный запланированный горизонт",
        "Нет отдельного подтверждения нового полного сравнения при 10 б.п. в R73-R74. Учебные копии не закрывают вопрос расхода",
        "Публичная опись покрывает все номера раундов, но заголовки и допуски не исчерпывают число запусков. Нужны привязки полных попыток, включая ошибки, по всем версиям",
    ]
    return dict(events=events, gaps=gaps, finding=finding)
