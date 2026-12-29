"""Спецификация полей для отдельного допуска длинной истории."""

from coverage import YEARS, shift_month
from universe import US_EXCHANGES

PROVENANCE_FIELDS = {
    "source_version_id": "string; неизменяемая версия записи",
    "evidence_id": "string; ссылка на карточку источника",
    "source_sha256": "string; SHA-256 исходных байтов или разрешенного среза",
    "available_at_utc": "datetime; наиболее раннее доказанное время доступности этой версии",
}


def table(key, **fields):
    return {"primary_key": key, "fields": fields | PROVENANCE_FIELDS}


def specification():
    windows = []
    for years in YEARS:
        begin_year = 2022 - years
        first = f"{begin_year - 1}-12"
        windows.append({
            "years": years,
            "required_decisions": years * 12,
            "first_signal_month": first,
            "last_signal_month": "2021-11",
            "first_account_month": f"{begin_year}-01",
            "last_account_month": "2021-12",
            "last_account_asof": "2021-12-31",
            "first_training_signal_month": shift_month(first, -61),
            "last_training_signal_month": shift_month(first, -2),
            "min_training_months_without_gaps": 60,
            "min_prior_price_sessions_before_first_training_signal": 253,
            "exact_first_warmup_session": None,
        })

    tables = {
        "sessions": table(
            ["primary_venue", "session_date", "source_version_id"],
            primary_venue="enum; NYSE, AMEX, NASDAQ с датированной картой исторических обозначений",
            session_date="date ISO 8601; торговая дата площадки",
            trading_state="enum; OPEN, CLOSED, HALTED, UNKNOWN",
            open_at_utc="datetime|null; первое открытие",
            close_at_utc="datetime|null; время установленного закрытия",
            signal_cutoff_at_utc="datetime|null; фактическая отсечка расчета",
            calendar_basis="string; праздник, неполная сессия или источник изменения",
        ),
        "market_scope": table(
            ["primary_venue", "session_date", "share_class", "source_version_id"],
            primary_venue="enum; канонический ключ первичной площадки",
            session_date="date ISO 8601",
            share_class="string; классификация обыкновенных акций",
            inclusion_rule_id="string; правило допуска США, площадки и класса",
            issuer_count="int|null; знаменатель в эмитентах",
            issue_count="int|null; знаменатель в выпусках",
            cap_known_issue_count="int|null; выпуски с наблюдаемой капитализацией",
            coverage="enum; COMPLETE, PARTIAL, NO_SOURCE, NOT_OPERATING, UNKNOWN",
            gap_reason="string|null; недостающий период, площадка или поле",
        ),
        "membership_versions": table(
            ["interval_id", "available_at_utc"],
            interval_id="string; стабильный ключ версии интервала, неизменный при исправлении",
            security_id="string; стабильный ключ выпуска независимо от тикера",
            issuer_id="string; стабильный ключ эмитента",
            ticker="string; действующее обозначение, может использоваться повторно",
            exchange="enum; каноническая первичная площадка",
            historical_venue_code="string; историческое обозначение площадки",
            country="ISO 3166-1 alpha-2; страна регистрации для правила US",
            share_class="string; COMMON, ADR, ETF, PREFERRED или иной выделенный класс",
            valid_from="date ISO 8601; первая действующая дата включительно",
            valid_to="date|null; первая уже недействующая дата",
            reason="string|null; листинг, смена тикера или класса, выбытие, исправление",
            market_cap_cents="int|null; капитализация выпуска в центах USD",
            market_cap_date="date|null; дата оценки капитализации",
            market_cap_available_at_utc="datetime|null; время публикации именно капитализации",
        ),
        "prices": table(
            ["security_id", "session_date", "venue", "field", "source_version_id"],
            security_id="string; выпуск",
            session_date="date ISO 8601",
            venue="string; площадка наблюдения",
            field="enum; OPEN, HIGH, LOW, VOLUME, OFFICIAL_CLOSE, NOMINAL_VENDOR_CLOSE",
            value="decimal string|null; номинальное значение до корректировок",
            unit="enum; USD_PER_SHARE, SHARES",
            observed_at_utc="datetime|null; время наблюдения или закрытия",
            price_basis="enum; RAW_NOMINAL, SPLIT_ADJUSTED, TOTAL_RETURN, UNKNOWN",
            adjustment_factor="decimal string|null; коэффициент отдельной версии",
            reported_condition="string|null; условие источника и принадлежность к фазе",
            correction_ref="string|null; ссылка на исправленную версию исходной записи",
        ),
        "issuer_disclosures": table(
            ["issuer_id", "period_end", "source_version_id"],
            issuer_id="string; эмитент",
            period_end="date ISO 8601",
            cfo="decimal string|null; денежный поток от операций",
            assets="decimal string|null; активы по отчетности",
            currency="ISO 4217; единая валюта показателей",
            filing_at_utc="datetime; публикация отчетности",
            restatement_ref="string|null; связанная пересмотренная отчетность",
        ),
        "actions_and_trading_status": table(
            ["security_id", "event_id", "source_version_id"],
            security_id="string; исходный выпуск",
            event_id="string; стабильное право, изменение или состояние торгов",
            kind="enum; CASH, SPLIT, MERGER, DELISTING, HALT, RESUME, TRADING_STATUS",
            exchange="string; площадка",
            effective_at_utc="datetime|null; вступление в силу",
            announced_at_utc="datetime|null; публикация сообщения",
            ex_date="date|null; первая дата без права",
            record_date="date|null; дата фиксации",
            payable_date="date|null; плановый срок выплаты",
            settlement_date="date|null; подтвержденная дата расчета",
            spendable_at_utc="datetime|null; доказанная доступность денег",
            cash_per_share="decimal string|null; денежная сумма или возмещение за исходную акцию",
            currency="ISO 4217|null",
            share_ratio="decimal string|null; число новых акций за исходную",
            successor_security_id="string|null; ключ нового выпуска",
            gap_reason="string|null; неполнота суммы, срока, основания или статуса",
        ),
        "exchange_close_prints": table(
            ["venue", "trade_id", "source_version_id"],
            security_id="string; стабильный выпуск",
            session_date="date ISO 8601",
            venue="string; площадка сделки",
            trade_id="string; идентификатор биржевой записи",
            executed_at_utc="datetime; фактическое время",
            price="decimal string; номинальные USD за акцию",
            quantity_shares="int; число акций",
            sale_condition="string; код условия сделки",
            correction_status="enum; ORIGINAL, CORRECTED, CANCELLED, UNKNOWN",
            correction_ref="string|null; исходная сделка для отмены или исправления",
        ),
        "optional_depth_and_order_evidence": table(
            ["venue", "observation_id", "source_version_id"],
            security_id="string; выпуск",
            venue="string; площадка",
            observation_id="string; единица свидетельства",
            kind="enum; BOOK_LEVEL, ORDER_FILL, ORDER_REJECTION",
            observation_at_utc="datetime; время наблюдения",
            side="enum; BUY, SELL, BID, ASK",
            price="decimal string|null; номинальные USD за акцию",
            quantity_shares="int|null; количество",
            level="int|null; ступень стакана",
            order_id="string|null; идентификатор собственной заявки",
            trade_id="string|null; подтвержденная связь с исполнением",
        ),
    }
    return {
        "scope": "US_COMMON_STOCKS",
        "target_exchanges": list(US_EXCHANGES),
        "status_of_market_wide_denominator": "UNKNOWN",
        "windows": windows,
        "priority_gaps": [
            {
                "months": ["1996-12", "1999-12"],
                "request": "датированный реестр и ключи выпуска для 37 ранних агрегатов",
                "verification": "сопоставить последовательности сырых цен и свечей по выпуску и сессии",
            },
            {
                "months": ["2000-01", "2021-11"],
                "request": "независимый знаменатель, отсутствующие выпуски и цены расчета",
                "verification": "сверить покрытие всех выпусков и наличие цен и прав для условного пути",
            },
            {
                "months": ["1966-11", "1996-11"],
                "request": "предыстория по календарям ранних окон и еще 253 сессии к первому обучению",
                "verification": "явно отделить отсутствие наблюдений от периода до начала работы площадки",
            },
        ],
        "tables": tables,
        "acceptance": {
            "signal_snapshot": "available_at_utc < signal_cutoff_at_utc",
            "membership_validity": "valid_from <= session_date < valid_to; null valid_to means open interval",
            "training_label_release": "completed and available strictly before the cutoff of the decision using the training sample",
            "availability_boundaries": [
                "source_version_id и evidence_id обязательны, неизвестная доступность не дает допуска",
                "поставлять полный календарь и явно отмечать недействующие и непокрытые площадки",
                "при неизвестном знаменателе доступна только ширина конкретного поставленного среза",
                "сопоставлять выпуски по стабильному ключу и эффективному интервалу",
                "отбор на сигнале инвариантен к удалению или замене будущих версий и исходов",
                "при проверке исполнения разделять отметку поставщика, биржевую сделку и собственную заявку",
                "права и незавершенные расчеты должны продолжаться после 31 декабря без сброса счета",
                "для первого прохождения нужна отдельная приемка покрытия и отдельный допуск к расчету",
            ],
        },
    }
