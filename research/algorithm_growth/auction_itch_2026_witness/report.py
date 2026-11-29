# -*- coding: utf-8 -*-
"""Render the witness after both full runs have matched."""
from decimal import Decimal
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
STATUS={'not_assessed':'не оценен','missing':'Q не найден','ambiguous_key':'противоречивый ключ',
        'multiple':'несколько Q','directory_not_known_at_q':'R неизвестен к Q',
        'matching_b':'совпавший B','zero_price_or_volume':'нулевая цена или объем','positive':'положительный Q'}
DIR={'unique':'однозначен','missing':'не найден','ambiguous':'неоднозначен','not_available_by_close':'после 16:00'}
LISTING={'not_nasdaq':'иной листинг','nasdaq_production':'Nasdaq production','not_production':'не production','unknown':'неизвестен'}


def clock(ns):
    if ns is None: return '-'
    sec,nano=divmod(ns,10**9)
    return '{:02d}:{:02d}:{:02d}.{:09d}'.format(sec//3600,(sec//60)%60,sec%60,nano)


def main():
    data=json.loads((HERE/'result.json').read_text())
    summary=data['coverage']['summary']; source=data['source']; flow=data['flow']
    d=summary['directory_status_counts']; l=summary['listing_status_counts']; q=summary['q_status_counts_among_nasdaq_production']
    lines=['# Nasdaq 12 июня 2026 года - рыночный контроль М05','',
           'Один публичный день внутри календарного окна М05, выбранный по доступности полного файла до просмотра ленты. [Протокол](PROTOCOL.md) · [Квитанция ленты](result.json) · [Фиксация состава](universe-receipt.json)', '',
           'Вход - 424 аналитически допущенных кандидата сигнала 29.05.2026 из S02, зафиксированных без использования цены, объема или наличия Q 12 июня. Это состав для контроля источника, а не список фактически поданных заявок', '',
           '## Покрытие 424 кандидатов', '',
           '| Группа | Число |', '| --- | ---: |',
           '| Однозначный R к 16:00 ET | {} |'.format(d['unique']),
           '| R по точному тикеру отсутствует | {} |'.format(d['missing']),
           '| R неоднозначен | {} |'.format(d['ambiguous']),
           '| R найден только после 16:00 ET | {} |'.format(d['not_available_by_close']),
           '| Рабочий листинг Nasdaq Q/G/S с Authenticity P | {} |'.format(l['nasdaq_production']),
           '| Иной листинг | {} |'.format(l['not_nasdaq']),
           '| Не production | {} |'.format(l['not_production']),
           '| Листинг неизвестен | {} |'.format(l['unknown']), '',
           'Для {} рабочих листингов Nasdaq статус Q с типом Closing Cross:'.format(summary['nasdaq_production_denominator']), '',
           '| Статус | Число |', '| --- | ---: |',
           '| Один Q с положительными ценой и объемом | {} |'.format(q['positive']),
           '| Один Q с нулевой ценой или объемом | {} |'.format(q['zero_price_or_volume']),
           '| Q не найден | {} |'.format(q['missing']),
           '| Найден B с тем же номером | {} |'.format(q['matching_b']),
           '| Несколько Q | {} |'.format(q['multiple']),
           '| Противоречивый символ или locate | {} |'.format(q['ambiguous_key']),
           '| R не был известен к Q | {} |'.format(q['directory_not_known_at_q']), '',
           'Нулевой Q, отсутствие Q и неоднозначность не превращаются в нулевой доход или статус исполнения. R сопоставляется по буквальному тикеру и уникальному locate. В ITCH R нет CUSIP, поэтому эта связка не подтверждает непрерывность выпуска между датой сигнала и 12 июня', '',
           '## Четыре заранее выбранные бумаги', '',
           '| Бумага | CUSIP на сигнале | R: locate, категория / тип | H до Q: состояние, время ET | Q: время ET, цена USD, акции, match | B по номеру | Статус |',
           '| --- | --- | --- | --- | --- | --- | --- |']
    for name in ('AAPL','MSFT','NVDA','AMZN'):
        row=data['fixed_four'][name]; r=row['directory']; crosses=row['crosses']
        directory='-'
        if r: directory='{}, {} / {}'.format(r['locate'],r['category'],r['authenticity'])
        h='-'; output='-'; broken='-'
        if len(crosses)==1:
            x=crosses[0]; last=x['last_h_before_q']
            if last: h='{}, {}'.format(last['state'],clock(last['time_ns']))
            price=format(Decimal(x['price_raw_1e4'])/10000,'.4f').replace('.',',')
            shares=format(x['shares'],',').replace(',',' ')
            output='{}, {}, {}, {}'.format(clock(x['time_ns']),price,shares,x['match_id'])
            broken='да' if x['matching_b_seen'] else 'не найден'
        elif len(crosses)>1:
            output='несколько записей - см. квитанцию'
        lines.append('| {} | {} | {} | {} | {} | {} | {} |'.format(name,row['cusip'],directory,h,output,broken,STATUS[row['q_status']]))
    lines += ['', 'H - последнее сопоставленное сообщение о состоянии до Q, если оно есть и история времен не противоречива. B проверен по номеру, но спецификация B прямо описывает отмены E/C/P; отсутствие совпавшего B не доказывает исполнение отдельной заявки или отсутствие всех возможных исправлений', '',
              '## Отдельная диагностика Class B', '']
    for entry in data['class_b_diagnostics']['rows']:
        detail=entry.get('diagnostic_row')
        status='R отсутствует' if not entry['directory_symbol_observed'] else 'R {}, {}, {}'.format(DIR[detail['directory_status']],LISTING[detail['listing_status']],STATUS[detail['q_status']])
        lines.append('- {} -> {}: {}'.format(entry['cohort_ticker'],entry['proposed_itch_symbol'],status))
    lines += ['', 'Это отдельная проверка формата по раскрытию SEC и соглашению Nasdaq, без изменения буквального числителя выше. Связь тикера и CUSIP на дату сигнала не подтверждает непрерывность идентификатора до 12 июня. [Раскрытие SEC](https://www.sec.gov/Archives/edgar/data/778206/000200032425004145/primary_doc.xml) · [Формат CQS Nasdaq](https://nasdaqtrader.com/Trader.aspx?id=CQSSymbolConvention)', '',
              '## Проверка и ограничение', '',
              'Размер исходного gzip - {} байт, SHA-256 - {}. Дата, URL и ETag сохранены в [квитанции загрузки](input-receipt.json); опубликованной контрольной суммы издателя в квитанции нет'.format(source['archive_bytes'],source['archive_sha256']), '',
              'Лента прочитана до CRC и конечного S/C: {} сообщений, {} записей Q всех типов, {} Q Closing Cross, {} сообщений B. Проверены размер, SHA, длины R/H/Q/B и ключи. Два полных запуска дали одинаковый результат, отдельная программа пересчитала группы и сверила 424 строки. Она проверяет сохраненные строки и арифметику, но не является независимым разбором полной ленты'.format(flow['records'],flow['Q_all'],flow['Q_closing_C'],flow['B_all']), '',
              'Факт аукциона не подтверждает назначенную дату стратегии, очередь, отправку или исполнение конкретной заявки. День внутри окна не подтверждает весь год, риск годового VaR или допуск S01', '',
              'Из корня снимка при наличии исходного файла и зафиксированной квитанции:', '', '```sh',
              'python3 -B research/algorithm_growth/auction_itch_2026_witness/verify_universe.py',
              'python3 -B research/algorithm_growth/auction_itch_2026_witness/test_universe.py',
              'python3 -B research/algorithm_growth/auction_itch_2026_witness/test_scanner.py',
              'python3 -B research/algorithm_growth/auction_itch_2026_witness/test_coverage.py',
              'python3 -B research/algorithm_growth/auction_itch_2026_witness/test_integration.py',
              'python3 -B research/algorithm_growth/auction_itch_2026_witness/run.py /path/to/S061226-v50.txt.gz > research/algorithm_growth/auction_itch_2026_witness/repeat.json',
              'cmp research/algorithm_growth/auction_itch_2026_witness/result.json research/algorithm_growth/auction_itch_2026_witness/repeat.json',
              'python3 -B research/algorithm_growth/auction_itch_2026_witness/verify_result.py', '```', '']
    print('\n'.join(lines))


if __name__=='__main__': main()
