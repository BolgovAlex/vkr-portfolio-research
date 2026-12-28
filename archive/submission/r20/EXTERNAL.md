# Входы для повтора R20

## S02. Календарная карта

Для команды `verify --replay-s02` достаточно распаковки R20 и установленного окружения. В архиве сохранены производные панели, контрольные суммы и результаты предыдущих выпусков. Для сборки ранних исходных выборок действуют [инструкции R19](../r19/EXTERNAL.md#s02-и-s03-ранние-выпуски-yahoo)

## S03. Квартальные файлы SEC

Квартальные ZIP загружаются отдельно по [манифесту](../../../research/stages/s03/sec_quarter_audit/full_replay/wayback/sources.json). Для загрузки из распаковки R20 запустите

```sh
(cd checks/post_r20 && /path/to/r20-env/bin/python -B -m tools.repro.acquire_s03_sec_archives \
  --zip-dir /absolute/path/to/sec-quarters --jobs 5)
```

Команда `verify --sec-quarters /absolute/path/to/sec-quarters` сверяет SHA-256 всех ZIP и повторяет сравнение по сохраненным Parquet. С квитанцией сравниваются счетчики и отпечатки, с опубликованными таблицами - распакованные строки CSV. [Результат S03](../../../research/stages/s03/sec_quarter_audit/full_replay/wayback/README.md)

## S09. Оценки и права

Для `verify --replay-s09` укажите `--frozen-inputs` с распакованным снимком R19. Нужен `data/release_v1/prices/raw/events_HSIC.json` с SHA-256 `604ab19a2d0a44c5a41eaedb24fe304b9312c6fa841b9e59d5b5a618942d59b0`. Способ получения входа приведен в [инструкциях R19](../r19/EXTERNAL.md)

Для отдельной проверки выдержек HPE установите pypdf 7.2.0 и добавьте `--hpe-raw /path/to/hpe-source-folder`. В папке нужны `all_stocks_5yr.csv`, `nasdaq_HPE.json` и пять PDF с именами из [квитанции HPE](../../../research/algorithm_growth/round6/hpe_april_marks/sources.json). В квитанции зафиксированы открытые адреса, размеры и SHA-256. Снимок Nasdaq взят на указанную дату. Для повтора требуется экземпляр с тем же SHA-256
