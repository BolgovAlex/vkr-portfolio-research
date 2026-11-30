# Воспроизводимый комплект ВКР R24

R24 дополняет R23 результатами проверки отчетов внешних держателей, квартальных ценовых точек и открытой статистики аукционов. [Закрепленная ревизия и файлы](manifest.json)

## Свидетельства S01

- У внешнего держателя ATVI подтверждены торговая и расчетная даты 13.10.2023, 26 080 акций по $95,00. В выписках KRS отдельно проверены DRE, TWTR, WRB и ANSS. Оригиналы 17 отчетов содержат 6 249 страниц. [Выписка City of Miami](../post_r24/research/completion/s01_atvi_miami/README.md) · [DRE и TWTR](../post_r24/research/completion/s01_krs_october_2022/README.md) · [WRB и ANSS](../post_r24/research/completion/s01_krs_quarterly_library/README.md)
- На 16 квартальных сигналах у 4 657 из 6 875 сочетаний «выпуск–дата» совпали цена KRS и основная цена CTA. Для октября 2023 есть оценки на всех 23 сессиях удержания у 313 из 313 условных выпусков и 425 из 437 выпусков полного состава. [Квартальные точки](../post_r24/research/completion/s01_krs_quarterly_anchors/README.md) · [Дневная проверка](../post_r24/research/completion/s01_oct23_fund_prices/README.md)
- На 49 границах у 7 041 из 7 064 сочетаний с положительным ClosingCross совпали оценки IWB и ITOT. Среди 253 ранее присоединенных цен NOCP выявлено одно расхождение, SWKS 02.01.2026. [Сверка цен и объема](../post_r24/research/completion/s01_cross_volume_price_checks/README.md)

Для S09 внешний держатель VFC сообщил о 65 целых KTB 23.05.2019 и $9,82 за дробную часть 28.05.2019. [Результат сверки VFC](../post_r24/research/algorithm_growth/round6/vfc_holder_distribution/README.md)

Новые источники покрывают отдельные денежные события, оценки и агрегаты. Строгий допуск S01 остается 0 из 48, S09 - 0 из 46. Формальная подача и защита учитываются отдельно

## Повтор из распаковки

Запуск в корне распаковки проверяет R23, отпечатки и ссылки R24, сверяет итоги с таблицами и проверяет состояние допуска

```sh
python3.12 -B checks/r24_build/package.py verify
python3.12 -B checks/r24_build/package.py verify --public-inputs /path/to/public-inputs
```

Параметр public-inputs дополнительно проверяет четыре внешних архива. Команды для повтора расчетов из исходной ревизии приведены отдельно. [Входы и команды](EXTERNAL.md)

## Сборка

```sh
python3.12 -B research/submission/r24/package.py build \
  --base-zip /path/to/VKR_REVIEW_2026-11-30_R23.zip \
  --repo-root /path/to/source-snapshot --output /path/to/VKR_REVIEW_2026-11-30_R24.zip
```
