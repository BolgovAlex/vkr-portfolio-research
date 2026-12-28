"""Check whether published S04 holder outcomes support a matched S03 forecast."""

import argparse
import hashlib
import json
from pathlib import Path

import duckdb


HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parents[1]
FEATURES = RESEARCH / 'stages/s03/feature_release/development_features.parquet'
HOLDERS = RESEARCH / 'data_foundation/s04/development_holder_labels.parquet'
PILOT_SIGNALS = ('2019-12-31', '2020-01-31', '2021-04-30', '2021-05-28')


def count_by_status(connection):
    return dict(connection.execute('''
        SELECT outcome_status, count(*)
        FROM holders
        GROUP BY outcome_status
        ORDER BY outcome_status
    ''').fetchall())


def signal_support(connection, signal):
    rows = connection.execute('''
        SELECT count(*), count(*) FILTER (WHERE market_features),
               count(*) FILTER (WHERE market_features AND holder_observed),
               min(CAST(entry AS DATE)), max(CAST(entry AS DATE)),
               min(CAST("end" AS DATE)), max(CAST("end" AS DATE))
        FROM panel
        WHERE CAST(signal_date AS DATE) = ?::DATE
    ''', [signal]).fetchone()
    training = connection.execute('''
        WITH eligible AS (
            SELECT CAST(signal_date AS DATE) AS date, count(*) AS rows
            FROM panel
            WHERE market_features AND holder_observed
              AND CAST("end" AS DATE) < ?::DATE
            GROUP BY 1
            ORDER BY 1 DESC
            LIMIT 60
        )
        SELECT count(*), coalesce(sum(rows), 0), min(date), max(date)
        FROM eligible
    ''', [signal]).fetchone()
    names = ('joined_rows', 'market_rows', 'observed_market_holder_outcomes',
             'first_entry', 'last_entry', 'first_end', 'last_end',
             'mature_training_dates', 'mature_training_rows', 'first_train_date', 'last_train_date')
    return dict(zip(names, (*rows, *training), strict=True))


def calculate():
    with duckdb.connect() as connection:
        connection.read_parquet(str(FEATURES)).create_view('features')
        connection.read_parquet(str(HOLDERS)).create_view('holders')
        connection.execute('''
            CREATE VIEW panel AS
            SELECT f.signal_date, f.security_id, h.entry, h."end",
                   (isfinite(f.momentum_21) AND isfinite(f.volatility_21_annualized)
                       AND f.volatility_21_annualized > 0 AND isfinite(f.relative_volume_20)
                       AND isfinite(f.atr_14_pct)) AS market_features,
                   (h.outcome_status = 'complete_conditional_holder_path'
                       AND isfinite(h.gross_holder_return_before_costs)) AS holder_observed
            FROM features AS f
            JOIN holders AS h USING (signal_date, security_id)
        ''')
        counts = {}
        for table in ('features', 'holders', 'panel'):
            total, unique = connection.execute(f'''
                SELECT count(*), count(DISTINCT (signal_date, security_id)) FROM {table}
            ''').fetchone()
            if total != unique:
                raise ValueError(f'Повтор ключа в {table}')
            counts[table] = total
        end_before_signal = connection.execute('''
            SELECT COUNT(*) FROM holders
            WHERE outcome_status = 'complete_conditional_holder_path'
              AND (entry IS NULL OR "end" IS NULL OR CAST(entry AS DATE) <= CAST(signal_date AS DATE)
                   OR CAST("end" AS DATE) <= CAST(entry AS DATE))
        ''').fetchone()[0]
        if end_before_signal:
            raise ValueError('Нарушена последовательность сигнал, вход, выход')
        observed, proven_vintage = connection.execute('''
            SELECT count(*) FILTER (WHERE outcome_status = 'complete_conditional_holder_path'),
                   count(*) FILTER (WHERE outcome_status = 'complete_conditional_holder_path'
                                      AND historical_first_version_confirmed)
            FROM holders
        ''').fetchone()
        scored_support = connection.execute('''
            SELECT count(*), count(DISTINCT signal_date) FROM panel
            WHERE market_features AND holder_observed AND year(signal_date) BETWEEN 2018 AND 2021
        ''').fetchone()
        return {
            'inputs': {str(path.relative_to(RESEARCH)): hashlib.sha256(path.read_bytes()).hexdigest()
                       for path in (FEATURES, HOLDERS)},
            'rows': counts,
            'holder_status': count_by_status(connection),
            'observed_holder_outcomes': observed,
            'observed_with_confirmed_first_version': proven_vintage,
            'scored_support_2018_2021': dict(zip(('rows', 'dates'), scored_support, strict=True)),
            'signals': {signal: signal_support(connection, signal) for signal in PILOT_SIGNALS},
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + '\n'
    if not args.check:
        print(result, end='')
        return
    if result != (HERE / 'result.json').read_text(encoding='utf-8'):
        parser.exit(1, 'Пересчет поддержки S04 расходится с result.json\n')
    print('Проверка поддержки меток S04 пройдена')


if __name__ == '__main__':
    main()
