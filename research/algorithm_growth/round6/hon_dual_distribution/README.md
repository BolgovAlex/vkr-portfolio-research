# S09. Удержание Honeywell через два выделения

В 12 из 46 окон разработки было возможно владение HON до открытия 01.10.2018. Для этих окон проведены 1 392 оценки условного пакета на 233 уникальных сессиях. Последнее окно заканчивается 04.09.2019. [Оценки и границы окон](result.json)

Исходный пакет состоит из 30 HON. При удержании через экс-сессии 01.10 он дает право на 3 Garrett, а 29.10 - еще на 5 Resideo. Для целого числа дочерних акций пакет должен делиться на 10 и на 6. Минимальный такой пакет равен 30. Даты реестров - 18.09 и 16.10 соответственно. Продажа HON до отделения могла передать право покупателю. Продажи дочерних акций в условном счете недоступны без подтвержденной доставки. [Условия Garrett](https://investor.honeywell.com/static-files/967be3e0-8b60-4acb-a1f6-d324d9fd687d) · [Раскрытие SEC о Resideo](https://www.sec.gov/Archives/edgar/data/773840/000119312518309906/d646107d8k.htm) · [Экс-сессия Resideo](https://infomemo.theocc.com/infomemos?number=43861)

Первая оценка по закрытию 01.10 составила $5 048,37. На 04.09 пакет оценивается в $5 209,50. В эту сумму входят $5 014,20 стоимости HON, $96,90 стоимости дочерних акций и $98,40 денежных прав. Доступные средства составляют $0. Четыре права HON по $0,82 на акцию подтверждены объявлениями эмитента, последняя выплата назначена на 06.09 и приходится уже после отсечки. [Ноябрь](https://www.honeywell.com/us/en/news/press-releases/2018/09/honeywell-to-increase-dividend-by-10percent-effective-in-fourth-quarter-2018) · [Февраль](https://www.honeywell.com/us/en/news/press-releases/2019/02/honeywell-announces-quarterly-dividend) · [Май](https://www.honeywell.com/us/en/news/press-releases/2019/04/honeywell-announces-quarterly-dividend) · [Август](https://www.honeywell.com/us/en/news/press-releases/2019/07/honeywell-announces-quarterly-dividend)

На всех 20 сессиях до второго выделения архивные цены HON потребовали сверки с номинальными закрытиями. В расчет включены напрямую консолидированные цены CTA. Для Garrett совпали 233 из 233 закрытий в двух закрепленных архивах, для Resideo - 213 из 213, для HON после второго выделения - 213 из 213. На 31.12 и 04.09 цены трех выпусков дополнительно подтвердились CTA. [20 исходных строк CTA](cta_extract.json) · [Контрольные строки](cta_anchors.json) · [Архивы Nasdaq и Yahoo](raw)

В общем аудите S09 обе записи выделения сохраняют признак неизвестного базиса. Ноябрьская выплата HON уже подтверждена в общем слое, три более поздних выплаты добавлены в этот условный счет. Строгий допуск остается 0 из 46 окон. [Ранее подтвержденные права](../reused_cash_terms/terms.csv)

```sh
python -m research.algorithm_growth.round6.hon_dual_distribution.run --check
python -m research.algorithm_growth.round6.hon_dual_distribution.run --check --cta-dir /path/to/cta
```

Для второй команды нужны 22 исходных файла CTA с именами CTA.Summary.EODSUM.YYYYMMDD.csv. Точные даты, строки и SHA-256 указаны в выписках. [Исходная сводка за 01.10.2018](https://ftp.nyse.com/cts_summary_files/CTA.Summary.EODSUM.20181001.csv?date=20181001)
