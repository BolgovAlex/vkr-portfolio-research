# Независимый повтор ранней панели S02

27 ноября 2026 года

В чистой папке заново собраны 11 зафиксированных входов для 1989-1999 годов. Десять из них использованы в двух расчетах. Отдельный файл готовых списков Johnbrick members.parquet также сверен по SHA-256. Файлы Johnbrick, WIKI, CRSP и CMU совпали с предыдущими квитанциями. CSV из открытой таблицы WRDS восстановлен с исходным порядком строк и окончаниями CRLF. Его SHA-256 совпал с зафиксированным. [Исходные данные](daily_price_sources.md) · [Дополнительные входы](dated_candle_audit.md) · [Таблица WRDS](https://wrds-www.wharton.upenn.edu/classroom/sp500-introduction/over-time/)

| Выход | Строк | SHA-256 повторного расчета |
| --- | ---: | --- |
| [Окна цен](monthly_windows.csv) | 120 | 423a9f4bcee786342f4cb2988518eca0a14a3869bd6fdb217f30955aaeffd00b |
| [Окна сверенных свечей](monthly_dated_candles.csv) | 120 | 9db7ae607ba54ba64af91b97cf362cd351e0001adedb5fdd28ce620d0fb06f18 |
| [Контрольные выпуски](dated_examples.csv) | 80 | fb870e3f7606a739615f23071a152ba62cbc537fdaf5a7cabadba445ec7c60a5 |

Все три файла побайтно совпали с опубликованными. В январе 1990 года прошло 193, 188 и 147 из 500 выпусков для окон 21, 63 и 253 сессии. Из 120 дат в 46 есть минимум 200 выпусков с полным окном в 253 сессии. Штатные проверки усечения в 1993 и 1998 годах прошли. Для WIKI и CMU закрытия сверены с CRSP. В базовом Johnbrick проверены расположение цен внутри бара, объем и непрерывность. Шкала фактического открытия и полнота сделок требуют отдельных данных

Повтор из корня проекта. INPUTS - папка с опубликованными входами по хешам, WRDS_HTML - сохраненная страница WRDS, OUTPUT - свободная папка результатов

```sh
mkdir -p "$OUTPUT"
python -B research/s02_extension_1990/restore_wrds_snapshot.py "$WRDS_HTML" "$INPUTS/wrds_sp500_changes.csv"
python -B research/s02_extension_1990/audit_daily_prices.py "$INPUTS" "$OUTPUT/monthly_windows.csv" --monthly-windows
python -B research/s02_extension_1990/audit_dated_candles.py "$INPUTS" "$INPUTS/cmu_history.tar.gz" "$OUTPUT"
```

Этот повтор относится к отдельному снимку Johnbrick от 3 ноября 2026 года. Для основного выпуска S02 закреплен другой файл цен. [Манифест основного выпуска](../stage_close/s02/build_manifest.json)
