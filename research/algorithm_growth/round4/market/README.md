# Номинальный календарь для денежного опыта H44

Для шести сигналов 31.12.2019–29.05.2020 получены 1 623 совпадающих датированных номинальных опоры S04 и построены 33 819 дневных цен для учета и проверки заявок до 30.06.2020. Для каждой опоры исходное закрытие Yahoo из сохраненного Johnbrick сначала сверяется с датированной номинальной ценой. Затем используются прежний масштаб и подтвержденные изменения количества акций. Неподтвержденные изменения базы блокируют дальнейшую цену по этому пути. Поздние цены не участвуют в постановке сигнала. [Протокол](protocol.json)

Исполнения допускает отдельный исходный перечень положительных объемов. Кассовые права восстанавливаются из датированного S04, выпуска исправлений и записанных объявлений для ветки PVH от 19.03.2020. Технический ранний дивиденд Fortive передается из архивного описания той же ветки. Во входных ценах не найдено записанных денежных событий вне датированного регистра. Расчет продажи использует исходный календарь доступности денег. При пропуске свежей цены движок останавливает переоценку открытой позиции. Реконструкция воспроизвела исходные заявки, исполненные цены и дневные строки Келли и Марковица на выбранном отрезке. [Денежная сверка](../replay/README.md)

Для повторения сборка получает файлы по путям из таблицы. В код входят только правила сборки. Зафиксированный исходный Johnbrick остается отдельным входом.

| Аргумент | Вход |
| --- | --- |
| `archive` | `.research_work/long_history/prices/johnbrick_prices.parquet` |
| `halts` | `.research_work/long_history/universe/source/johnbrick_no_trade_days.csv` |
| `risk_inputs/sessions.csv` | `data/release_v1/market_inputs/sessions.csv` |
| `risk_inputs/nominal_signal_marks.parquet` | `research/stage_close/s04_causal/nominal_signal_marks.parquet` |
| `risk_inputs/development_path_events.parquet` | `research/data_foundation/s04/development_path_events.parquet` |
| `market_inputs/dividend_corrections.parquet` | `research/stages/s04/close_acceptance/dividend_corrections.parquet` |
| `market_inputs/daily_volume_matches.csv.gz` | `research/stages/s04/close_acceptance/status/daily_volume_matches.csv.gz` |
| `market_inputs/s04_nonterminal_bar_gaps.csv` | `research/stages/s04/close_acceptance/terminal/s04_nonterminal_bar_gaps.csv` |
| `market_inputs/known_execution_halts.csv` | `research/stages/s04/close_acceptance/status/known_execution_halts.csv` |
| `trade_dates` | `research/stages/s04/next/trade_dates.csv` |
| `overlay` | Проверенные события ветки PVH и запись `ftv_evidence` в `research/completion/m03_wide_development/year_end.json.gz` |

Это восстановленный вход для фиксированного набора целевых весов за первые шесть месяцев. Для запуска нативного оптимизатора на полном годе сохраняются отдельные зависимости на точные панели, корпоративные права и верификацию S04.
