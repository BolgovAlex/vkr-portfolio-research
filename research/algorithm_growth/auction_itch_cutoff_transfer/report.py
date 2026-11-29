# -*- coding: utf-8 -*-
"""Render the fixed two-day comparison from saved receipts."""
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMES = {'at_1555':'≤ 15:55:00', 'at_155730':'≤ 15:57:30', 'at_155755':'≤ 15:57:55',
         'at_155759':'≤ 15:57:59', 'before_155800':'< 15:58:00', 'at_155955':'≤ 15:59:55',
         'last_before_q':'Последний до Q'}


def decimal(value, scale=1):
    if value is None:
        return '-'
    return str((Decimal(value)*scale).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)).replace('.', ',')


def ratio(value):
    return '{}/{} ({}%)'.format(value['count'], value['denominator'], decimal(value['share'], 100))


def main():
    data = json.loads((HERE/'comparison.json').read_text())
    a, b = data['2019-12-30'], data['2020-01-30']
    lines = [
        '# Перенос проверки NOII на 30 января 2020 года', '',
        'Протокол переноса зафиксирован до просмотра нового архива: [PROTOCOL.md](PROTOCOL.md). Сравниваются два разработочных дня Nasdaq ITCH по одной методике: 30.12.2019 и 30.01.2020. [Все метрики обоих дней](comparison.json) · [Квитанция 2020](result.json) · [Таблица Q за 2020](selected.csv.gz)', '',
        'Совокупность - незачеркнутые Q с типом Closing Cross для рабочих листингов Nasdaq Q/G/S и Authenticity P. Оба поля Q положительны у {} из {} записей 30.12.2019 и у {} из {} записей 30.01.2020. Нулевую цену или объем имеют соответственно {} и {} записей Q'.format(a['cohort']['positive_q'], a['cohort']['listed_production_unbroken_q'], b['cohort']['positive_q'], b['cohort']['listed_production_unbroken_q'], a['cohort']['zero_price_or_volume_q'], b['cohort']['zero_price_or_volume_q']), '',
        'Отбор по положительному Q выполнен после события и служит только для оценки источника. Нулевой Q не означает отсутствие сделки у конкретной стратегии или заявки', '',
        '## Семь срезов по обоим дням', '',
        'Показано последнее I того же символа и locate строго до Q. Граница 15:58 открыта, остальные календарные границы включительны. Совпадение цены и совместное совпадение считают только при положительной reference price I, объем - для всех доступных I, включая нулевой Paired Shares', '',
        '| День | Срез, ET | I доступно | Цена совпала | Объем совпал | Оба совпали | Ошибка цены, медиана / p95, б.п. | Ошибка объема, медиана / p95 |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |'
    ]
    for date in ('2019-12-30','2020-01-30'):
        for key, label in NAMES.items():
            m=data[date]['all_seven_snapshots'][key]; p=m['absolute_price_error_bps']; v=m['absolute_volume_relative_error']
            lines.append('| {} | {} | {}/{} | {} | {} | {} | {} / {} | {}% / {}% |'.format(date,label,m['available_i']['count'],m['available_i']['denominator'],ratio(m['reference_price_match']),ratio(m['paired_volume_match']),ratio(m['both_match']),decimal(p['median']),decimal(p['p95_nearest_rank']),decimal(v['median'],100),decimal(v['p95_nearest_rank'],100)))
    lines += ['', 'Разные знаменатели показаны явно: нулевая reference price I не образует пару цен, нулевой Paired Shares остается наблюдением. Медиана для четного числа - среднее двух центральных значений, p95 - порядковая статистика на позиции ceil(0,95 × n). Ошибка цены - |reference − Q| / Q в б.п., ошибка объема - |paired − Q| / объем Q', '',
              '| День | Срез, ET | Ошибка цены > 5 б.п. | Ошибка объема > 10% |', '| --- | --- | ---: | ---: |']
    for date in ('2019-12-30','2020-01-30'):
        for key,label in NAMES.items():
            m=data[date]['all_seven_snapshots'][key]
            lines.append('| {} | {} | {} | {} |'.format(date,label,ratio(m['absolute_price_error_gt_5bps']),ratio(m['absolute_volume_error_gt_10pct'])))
    lines += ['', '## Две заранее заданные проверки до 15:58', '']
    for date in ('2019-12-30','2020-01-30'):
        c=data[date]['protocol_checks_before_155800']; x=c['joint_match_less_than_half']; y=c['price_error_gt_5bps_more_than_half']
        lines.append('- {}: совместное совпадение {} / {} - условие меньше половины {}; ошибка цены выше 5 б.п. {} / {} - условие больше половины {}'.format(date,x['count'],x['denominator'],'выполнено' if x['met'] else ('не выполнено' if x['met'] is False else 'не определено'),y['count'],y['denominator'],'выполнено' if y['met'] else ('не выполнено' if y['met'] is False else 'не определено')))
    lines += ['', 'Срезы 15:57:30 и < 15:58 сохранены для каждого дня независимо от направления изменения показателей. Они показывают разницу информации в пределах 30 секунд, а не результат ожидания или торговой заявки', '',
              '## Применимость', '',
              'По уведомлению Nasdaq изменения правил и публикации действовали с 04.11.2019: поздняя LOC принималась до 15:58 с ограничениями цены, а MOC прекращали принимать в 15:55. История правил 4702 и 4754 указывает, что между датой изменения в ноябре 2019 и 30.01.2020 промежуточной постоянной поправки не было. Это не исключает разовый сбой для отдельной бумаги и не подтверждает прием заявки. [Уведомление Nasdaq](https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2019-66) · [История правил Nasdaq Equity 4](https://listingcenter.nasdaq.com/rulebook/nasdaq/rules/nasdaq-equity-4)', '',
              'Срезы после 15:58 - ретроспективные сравнения вне срока приема новой LOC. Время ленты не доказывает своевременную доставку участнику, а буферы в 1, 5 и 30 секунд не моделируют обработку или отправку. Два дня не доказывают очередность, исполнение заявок, годовой рыночный риск или допуск S01', '',
              '## Проверка и повтор', '',
              'Квитанция загрузки 2020 зафиксирована до чтения архива: [input-receipt.json](input-receipt.json). Дата и ETag относятся к источнику загрузки, SHA-256 рассчитан при загрузке и повторно сверяется с файлом. Контрольная сумма издателя недоступна, поэтому это проверка целостности полученной копии, а не независимая подпись издателя. Отдельная проверка gzip сохранена в [archive-verification.json](archive-verification.json)', '',
              'Разбор C, декодирование, расчет метрик и сериализация CSV переиспользуют первый день с проверкой их SHA. Сверены длины сообщений, соответствие символов и locate, монотонность, отмены, CRC и конечное S/C. Два запуска сравниваются побайтно, [verify_table.py](verify_table.py) независимо пересчитывает сохраненную таблицу и оба критерия. Он проверяет арифметику сохраненных строк, но не является вторым независимым разбором всей исходной ленты', '',
              '```sh',
              'python3 -B research/algorithm_growth/auction_itch_cutoff_transfer/test_transfer.py',
              'python3 -B research/algorithm_growth/auction_itch_cutoff_transfer/verify_archive.py /path/to/01302020.NASDAQ_ITCH50.gz',
              'python3 -B research/algorithm_growth/auction_itch_cutoff_transfer/run.py /path/to/01302020.NASDAQ_ITCH50.gz research/algorithm_growth/auction_itch_cutoff_transfer/repeat.csv.gz > research/algorithm_growth/auction_itch_cutoff_transfer/repeat.json',
              'cmp research/algorithm_growth/auction_itch_cutoff_transfer/selected.csv.gz research/algorithm_growth/auction_itch_cutoff_transfer/repeat.csv.gz',
              'cmp research/algorithm_growth/auction_itch_cutoff_transfer/result.json research/algorithm_growth/auction_itch_cutoff_transfer/repeat.json',
              'python3 -B research/algorithm_growth/auction_itch_cutoff_transfer/verify_table.py',
              'python3 -B research/algorithm_growth/auction_itch_cutoff_transfer/compare.py > research/algorithm_growth/auction_itch_cutoff_transfer/comparison-repeat.json',
              'cmp research/algorithm_growth/auction_itch_cutoff_transfer/comparison.json research/algorithm_growth/auction_itch_cutoff_transfer/comparison-repeat.json',
              '```', '',
              'Нужны исходный архив 2020 с зафиксированным SHA, исходники и квитанция первого дня в соседней папке, Python 3, C-компилятор и zlib. Бинарный вид gzip может зависеть от версии zlib', '']
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
