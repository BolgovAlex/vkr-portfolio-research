# Внешние снимки для R19

Для команд ниже оставайтесь в корне распакованного R19. Храните исходные снимки и окружение Python вне него, чтобы проверка комплекта видела его исходный состав. На машине сборки внешние ZIP находятся в `/Users/asbolgov/Documents/ChatGPT/вкр`

## Зафиксированные локальные входы

Владелец хранит три снимка в `VKR_R19_FROZEN_INPUTS_2026-11-29.zip` с SHA-256 `0bfb7e5c4118eb3348ab3a0c6939c18ef4c97751b6992e17f9f0f34448e702b2`. Доступ к исходным снимкам согласуется с владельцем. При наличии доступа распакуйте их вне комплекта с сохранением путей и передайте каталог в `--frozen-inputs`. Для S09 используется `data/release_v1/prices/raw/events_HSIC.json`. Для S03 используются `johnbrick_no_trade_days.csv` и `johnbrick_exit_gaps.csv` из `.research_work/long_history/universe/source`. Расчет сверяет файл по SHA-256 из [манифеста](manifest.json)

## S01. Cboe BZX

Распакуйте `VKR_S01_CBOE_BZX_HALTS_SOURCES_2026-11-29.zip` в отдельную папку. SHA-256 ZIP `979d1cecb426df606294c9d28ed4448ec4e5aedfcd74358c6d9daf5c5ca29125`. В ней должны лежать пять файлов от `BatsHalts2022.csv` до `BatsHalts2026.csv` с отпечатками и адресами из [квитанции](../../../research/completion/s01_cboe_bzx_halts/evidence.json). Файлы получены 29.11.2026, текущий ответ сервера может отличаться

```sh
/path/to/r19-env/bin/python -B checks/r19_build/package.py verify --cboe-raw /path/to/cboe-halts
```

## S02 и S03. Ранние выпуски Yahoo

Установите зависимости S02 и S03 в отдельное окружение. Для повторов требуются внешние исходные и промежуточные снимки из таблиц ниже

```sh
python3.12 -m venv /path/to/r19-early-env
/path/to/r19-early-env/bin/python -m pip install -r checks/post_r19/requirements-long-history.txt
/path/to/r19-early-env/bin/python -B checks/r19_build/package.py replay-early \
  --inputs /path/to/early-inputs \
  --audit-output /path/to/early-audit \
  --quotes /path/to/yahoo-historical \
  --frozen-inputs /path/to/r19-frozen-inputs
```

В `/path/to/yahoo-historical` распакуйте `VKR_S02_YAHOO_HISTORICAL_SOURCES_2026-11-29.zip`. В нем зафиксированы ответы и `quotes.json`. SHA-256 ZIP `5f6a80f38e97a6157d195bd68055f55f8b079b8bc819eda6eb052aaf0942f921`. Адреса и отпечатки ответов есть в [квитанции S02](../../../research/stages/s02/extension_1990/yahoo_historical_symbols/quotes.json)

Проверка сначала сравнивает JSON и CSV допуска 87 из 120, затем сравнивает Parquet признаков S03 по ключам, значениям и пропускам, а также JSON и помесячный CSV. Проверка использует сохраненные выходы предыдущих выпусков. Для повторной сборки этих выходов также нужны их исходные файлы

| Файл в `/path/to/early-inputs` | SHA-256 |
| --- | --- |
| `crsp-kaggle-meliodaz.zip` | `0aaf4f22aca6525ddf8500314b019dda65f4a21649a0b57b602dc244d2985ecc` |
| `prices.parquet` | `7b58eeafc855a502469fc5090eb703f76516172deebe13d51609fd6eb2c5f3f5` |
| `community-pre1996-pit.csv` | `5824e89f86d36f89d0b84a7ead19ba06f2c3f249233a11855d6e27614ac9eed6` |
| `crsp_permnos.csv` | `e05aed933a8e671eff7d3c14b9a54e452e24d244c0164a80238fd01bd4ada220` |
| `wrds_sp500_changes.csv` | `d92eebe8a68309fa3879e256eb3b07c4d18bb5bdec70b678246be1d31a489420` |
| `members_19960102.csv` | `be49384b56f0ddf39ae7b2808321dfe2bec5113f5cc6e4b07dffae2eca804ceb` |
| `membership_intervals.parquet` | `1e22ffca5e15d52872912413c55e64ead85bbb835e2148f5bbaaf84f33ea7cd0` |

На машине сборки эти входы находятся в `/private/tmp/vkr-s02-early-replay.J3HAWB/inputs`. Исходные адреса перечислены в [аудите ранней панели](../../../research/stages/s02/extension_1990/dated_candle_audit.md) и [квитанции дневных цен](../../../research/stages/s02/extension_1990/daily_price_sources.md)

| Файл в `/path/to/early-audit` | SHA-256 |
| --- | --- |
| `wiki_monthly_pairs.parquet` | `3512ff8e69562ce7898f8979d0b06cdb61d05fb3f0fad215a6c334c8c7a135b7` |
| `cmu_monthly_pairs.parquet` | `fd545a9bb1c05515ad26869f9da062692d62b120cdec6954f6a4928bfa484883` |

На машине сборки результаты WIKI и CMU находятся в `/private/tmp/vkr-s02-early-replay.J3HAWB/output`. Их заново строит сценарий `research/s02_extension_1990/audit_dated_candles.py`. Команда и дополнительные входы приведены в [аудите ранней панели](../../../research/stages/s02/extension_1990/dated_candle_audit.md)

## Предшествующие выпуски Kibot и Yahoo 1996

Эти снимки нужны для пересчета предыдущих выпусков, на которые опирается новый повтор. Для команд из [описания Kibot](../../../research/stages/s02/extension_1990/kibot_daily_expansion/README.md) и [описания предыдущего S03](../../../research/stages/s03/market_features/verified_early/README.md) скопируйте `checks/post_r19` во временный каталог и используйте его как корень расчета. Для S03 добавьте два файла Johnbrick по путям из манифеста. Передайте абсолютные пути к исходным снимкам

| Снимок в рабочей папке ВКР | SHA-256 ZIP |
| --- | --- |
| `VKR_S02_KIBOT_1989-1996_SOURCES_2026-11-29.zip` | `89b0eab218999e2960890ed372de7d02c17d019a37bd03d940400ae5dd9244c8` |
| `VKR_S02_YAHOO_1996_SOURCES_2026-11-29.zip` | `a154282aa5afd412c5ff9b103bf3353f2600fa74eabd13a4f5575c1833af65ab` |
| `VKR_S03_KIBOT_ADJUSTED_SOURCES_2026-11-29.zip` | `6ec7bb07986054731bbc5ce032cf300e108e577de7be75344b58c5681ce7900c` |

## S09. Исходные цены HSIC и APA

Повтор из R19 использует сохраненные выдержки цен из трех источников и внешний снимок события HSIC. Размеры, адреса и SHA-256 полных внешних котировок описаны в [квитанции HSIC](../../../research/algorithm_growth/round6/hsic_nominal_scale/sources.json). Для APA в комплект входят выдержки и однострочный ответ Nasdaq. SHA-256 полных внешних файлов приведены в [квитанции APA](../../../research/algorithm_growth/round6/apa_march_mark/sources.json)
