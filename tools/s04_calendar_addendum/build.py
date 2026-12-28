"""Отдельная сверка оснований без перезаписи замороженных расчетов S04."""
import csv
import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

from tools.s04_next.build import LAST_TRADE, verify_release_full
from tools.s04_next.calendar import calendar_releases

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / 'research/stages/s04/next'
OUT = ROOT / 'research/stages/s04/calendar_addendum'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def write(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main():
    registry_path = OUT / 'sources.json'
    sources = json.loads(registry_path.read_text(encoding='utf-8'))
    calendar = read(OLD / 'daily_calendar.csv')
    trades = read(OLD / 'trade_dates.csv')
    months = read(OLD / 'month_end_application.csv')
    updates = sources['updates']
    old_inferred = {r['date'] for r in calendar if r['basis'] == 'inferred_bank_holiday_convention'}
    assert old_inferred == set(updates) | set(sources['remaining_inferred_dates'])
    assert len(old_inferred) == 9
    evidence = []
    for row in calendar:
        if row['date'] not in old_inferred:
            continue
        assert row['xnys_trading_session'] == '1' and row['candidate_standard_equity_settlement_day'] == '0'
        before = row.copy()
        if row['date'] in updates:
            update = updates[row['date']]
            assert all(source in sources['sources'] for source in update['source_ids'])
            row['basis'] = update['basis']
            row['source_ids'] = '|'.join(update['source_ids'])
        assert all(row[k] == before[k] for k in row if k not in ('basis', 'source_ids'))
        evidence.append({**row, 'original_basis': before['basis'], 'original_source_ids': before['source_ids']})

    # Повтор всех дат расчета и первых открытий использует прежние признаки календаря
    market = tuple(date.fromisoformat(r['date']) for r in calendar if r['xnys_trading_session'] == '1')
    clearing = tuple(date.fromisoformat(r['date']) for r in calendar if r['candidate_standard_equity_settlement_day'] == '1')
    releases = calendar_releases(market, clearing, LAST_TRADE)
    verify_release_full(releases, [{**r, 'date': date.fromisoformat(r['date']),
        'xnys_trading_session': int(r['xnys_trading_session']),
        'candidate_standard_equity_settlement_day': int(r['candidate_standard_equity_settlement_day'])} for r in calendar])
    assert len(releases) == len(trades) == 2898
    for row in trades:
        release = releases[date.fromisoformat(row['trade_date'])]
        assert str(release.settlement_date) == row['candidate_settlement_date']
        assert str(release.first_open_with_proceeds) == row['candidate_first_open_with_proceeds']

    inferred = set(sources['remaining_inferred_dates'])
    windows = []
    for row in trades:
        old_dates = set(filter(None, row['inferred_bank_holidays_in_window'].split('|')))
        new_dates = old_dates & inferred
        if old_dates:
            windows.append({'trade_date': row['trade_date'],
                'original_inferred_bank_holidays': '|'.join(sorted(old_dates)),
                'remaining_inferred_bank_holidays': '|'.join(sorted(new_dates)),
                'candidate_settlement_date': row['candidate_settlement_date'],
                'candidate_first_open_with_proceeds': row['candidate_first_open_with_proceeds']})
    assert len(months) == 138
    trade_by_date = {row['trade_date']: row for row in trades}
    for row in months:
        reference = trade_by_date[row['trade_date']]
        assert all(row[key] == value for key, value in reference.items())
    write(OUT / 'evidence_overlay.csv', evidence)
    write(OUT / 'trade_window_evidence.csv', windows)
    counts = Counter(r['basis'] for r in calendar if r['xnys_trading_session'] == '1' and r['candidate_standard_equity_settlement_day'] == '0')
    result = {'input_sha256': {str(p.relative_to(ROOT)): digest(p) for p in [
        OLD / 'daily_calendar.csv', OLD / 'trade_dates.csv', OLD / 'month_end_application.csv', registry_path, Path(__file__)]},
        'output_sha256': {p.name: digest(p) for p in [OUT / 'evidence_overlay.csv', OUT / 'trade_window_evidence.csv']},
        'metrics': {'calendar_days_compared': len(calendar), 'dates_or_calculation_flags_changed': 0,
            'trade_dates_recalculated': len(releases), 'settlement_dates_changed': 0, 'first_opens_changed': 0,
            'removed_clearing_days_by_evidence': dict(counts), 'trade_windows_previously_inferred': len(windows),
            'trade_windows_still_inferred': sum(bool(r['remaining_inferred_bank_holidays']) for r in windows),
            'monthly_rows_unchanged': len(months)},
        'limits': ['Остальные обычные даты не проверены по полному историческому календарю',
            'Отсутствие услуг NSCC/CNS не подтверждает зачисление брокером или исход конкретной сделки',
            'Индексированные версии старых документов могут быть недоступны по исходным адресам']}
    (OUT / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result['metrics'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
