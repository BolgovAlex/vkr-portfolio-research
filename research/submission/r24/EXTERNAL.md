# Внешние входы R24

Четыре комплекта открытых источников можно проверить по имени, размеру и SHA-256 из [манифеста](manifest.json). Котировки поставщика, сводки CTA и отчеты KRS сопоставляются по закрепленным квитанциям каждого расчета

| Вход | Проверка |
| --- | --- |
| VKR_S01_KRS_HOLDINGS_SOURCES_2026-11-30.zip | Две квартальные точки KRS, CTA и NOCP с исходными квитанциями |
| VKR_S01_KRS_QUARTERLY_ANCHORS_SOURCES_2026-11-30.zip | 16 пар квартальных отчетов KRS и таблиц CTA |
| VKR_S01_OCT23_FUND_PRICE_SOURCES_2026-11-30.zip | Ответы фондов, CTA и архив котировок для октября и квартального контроля |
| VKR_S01_49_BOUNDARY_FUND_PRICE_SOURCES_2026-11-30.zip | 98 ответов фондов и 393 архивных графика S02 по 49 границам |

Квартальные транзакционные отчеты KRS и выписка City of Miami загружаются по адресам и проверяются по SHA-256 из материалов соответствующего аудита. [Источники KRS](../post_r24/research/completion/s01_krs_quarterly_library/sources.json) · [Источник ATVI](../post_r24/research/completion/s01_atvi_miami/result.json)

Команды из корня исходной ревизии используют распакованные исходники. Для проверки отчетов нужен pypdf 7.2.0. Ценовой код использует окружение S02 с Pandas и Parquet. Для проверок оценок фондов архивные графики и их реестры размещаются под data/release_v1/prices исходной ревизии. Для VFC нужны декларация Палаты представителей и меморандум OCC. [Ссылки на исходники и имена файлов](../post_r24/research/algorithm_growth/round6/vfc_holder_distribution/README.md)

```sh
python -B -m research.completion.s01_atvi_miami.audit --raw /path/to/miami.pdf --check
python -B -m research.completion.s01_krs_october_2022.audit --raw /path/to/2022-December.pdf --check
python -B -m research.completion.s01_krs_quarterly_library.audit --raw /path/to/krs-reports --check
python -B -m research.completion.s01_krs_holdings_anchors.audit --raw /path/to/holdings-inputs --check
python -B -m research.completion.s01_krs_quarterly_anchors.audit --raw /path/to/quarterly-inputs --check
python -B -m research.completion.s01_oct23_fund_prices.audit --funds /path/to/fund-reports --cta /path/to/cta --check
python -B -m research.completion.s01_cross_volume_price_checks.audit --raw /path/to/fund-reports --check
python -B -m research.algorithm_growth.round6.vfc_holder_distribution.audit --raw /path/to/vfc-sources --check
```
