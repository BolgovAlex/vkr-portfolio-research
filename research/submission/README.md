# Архив ВКР для проверяющего

29 ноября 2026 года

[Скачать редакцию R9](VKR_REVIEW_2026-11-29_R9.zip) · [Карта приемки](ACCEPTANCE.md) · [Сводка проверок](STAGE_UPDATE.md)

В архиве 308 файлов, включая SHA256SUMS. В PDF 21 страница. Добавлены сверки расчетных дат S04 и М06, код исправленной отмены М08 и сборка проверочной копии из 107 файлов. Пять расчетов на четырех датах совпали побайтно. Для повторного запуска М08 нужны 42 файла из доступного проверяющему репозитория. [Дополнение к рукописи](M09_APPENDIX_R9.md)

Проверка содержимого из распакованной папки

```sh
python3 -B checks/verify_review.py
```

Повтор S03 на Python 3.12 с pandas 2.2.3 и PyArrow 21.0.0

```sh
python -B checks/s03_replay/verify_s03.py
```

В проверке М05 с допустимым стартом завершены все 440 зафиксированных путей. Лимит потери 10 000 USD прошел в четырех конфигурациях внутри сценарного закона. При потолке 20% верхние границы VaR99 составили 3 385,34 USD у Келли и 1 307,72 USD у Марковица. Отдельный рыночный год и допуск S01 остаются открытыми. [Полная проверка](../completion/m05_fixed_cohort_holdout/FEASIBLE_START.md) · [Численный отказ предыдущей серии](../completion/m05_fixed_cohort_holdout/DIAGNOSTIC.md)

Для полного повтора требуются расчетный снимок и доступ к указанным внешним входам. Горизонты 252, 756 и 1260 сессий в М08 описывают риск достигнутых фиксированных позиций. Для заявок действует годовой допуск. [Запуск М08](../completion/m08/app/README.md) · [Допуск независимого года](../algorithm_growth/auction_execution_holdout/README.md)

[Титульный лист по шаблону ПМИ](formal/README.md) · [Данные NYSE Arca](../algorithm_growth/auction_arca_development/README.md) · [Контроль моста SEC](../s03_sec_quarter_audit/full_replay/README.md)

SHA-256 архива `f50abe0d7cf3cd31239eb4c1139afd3893c29d6c1824cb5461e7b8f48032fe35`

[Предыдущая редакция R8](VKR_REVIEW_2026-11-29_R8.zip) · [Редакция R7](VKR_REVIEW_2026-11-29_R7.zip) · [Редакция R6](VKR_REVIEW_2026-11-29_R6.zip) · [Редакция R5](VKR_REVIEW_2026-11-28_R5.zip)

В S06 на 130 из 138 дат исходные средние однозначно определили все веса неизмененных сценариев. Новый способ изменил вероятности и сохранил средние на 134 датах, но не прошел критерий Brier. В основном генераторе действуют равные веса. [Проверка ранга](../s06_scenarios/mean_probability.md) · [Сравнение вероятностей](../s06_scenarios/probability_retarget.md) · [Чистое открытие М08](../completion/m08/app/clean_u4/README.md)

## Проверки редакции R7

Квитанции входят в архив и опубликованы в репозитории

- [S06. Неопределенность CRPS и Brier](../s06_scenarios/score_coverage.md)
- [М04. Причинность прогнозов на 12 сигналах](../completion/m04_forecast_pair/forecast_prefixes.md)
- [М03. Причинность накопленных состояний двух книг](../s09_holding_prefix/README.md)
- [S09. Денежный результат по режимам рынка и датам](../s09_market_regimes/README.md)
- [М08. Технический прогон показа на защите](defense/technical_rehearsal/README.md)
- [М08. Равенство браузера и ядра на трех горизонтах](../completion/m08/app/main_equivalence/README.md)
- [S01. Проверка дополнительного источника рыночных лент](../completion/s01_48_source_admission/vendor_access.md)

## Проверки S03 и дополнительные результаты

[Сверка 2 587 пар CFO и активов S03](../s03_sec_quarter_audit/public_mirror/README.md) · [Время EDGAR по всем подачам S03](../s03_sec_quarter_audit/filing_time/README.md) · [Точные периоды CFO S03](../s03_sec_quarter_audit/companyfacts_contexts/README.md) · [Историческая выдача EDGAR](../s03_sec_quarter_audit/public_edgar_logs/README.md) · [Денежная неопределенность М04](../completion/m04_kelly_pair/net_growth_uncertainty.md) · [Контроль минутного OHLCV S02](../s02_extension_1990/finnhub_minute_probe.md)

## Project Proposal и защита

[Материалы Project Proposal и ВКР](defense/README.md) - английский текст, слайды для двух выступлений, проверенное демо М08 и ответы комиссии

Project Proposal содержит 2195 слов основного текста, аннотацию на 181 слово, 13 источников и раскрытие применения ИИ. Для ВКР собраны десять слайдов и доклад на 10 минут. Даты и условия официальной подачи перечислены в комплекте
