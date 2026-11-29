# S01. Условия дивидендов Aflac

Для AFL, CUSIP 001055102, история эмитента содержит 16 выплат в окне с 01.02.2022 до 02.02.2026. Первый ex-date - 15.02.2022, последний - 19.11.2025. Все ставки, даты фиксации и назначенной выплаты совпали с инвентарем S01. Для 15 выплат это первое подтверждение эмитентом в пакете, одна была подтверждена ранее. Все 16 условий отсутствуют в прочитанных для этих дат выпусках календаря Nasdaq. [Построчная сверка](issuer_terms.csv) · [История эмитента](https://investors.aflac.com/stock/cash-dividend-history/default.aspx) · [Зафиксированный HTML и SHA-256](sources.json)

Например, для выплаты $0,40 с ex-date 17.05.2022 эмитент указывает фиксацию 18.05 и назначенную выплату 01.06. Сверка относится к опубликованным условиям AFL. Владение акциями, фактические зачисления и права по другим выпускам требуют своих данных. Строгий допуск остается 0 из 48. [Объявление Aflac](https://investors.aflac.com/press-releases/press-release-details/2022/Aflac-Incorporated-Announces-First-Quarter-Results-Reports-First-Quarter-Net-Earnings-of-1.0-Billion-Declares-Second-Quarter-Cash-Dividend/default.aspx) · [Реестр М06](../m06_reserved_release_review/by_month.csv)

```sh
python -B -m research.completion.s01_aflac_issuer.audit --check
python -B -m research.completion.s01_aflac_issuer.audit --check --raw /path/to/aflac-history.html
```

Первая команда сверяет сохраненную выписку с замороженным составом выплат. Вторая повторно извлекает даты и суммы из закрепленной копии страницы эмитента. Прямой запрос к текущей странице вернул HTTP 403, закрепленная копия получена через архив
