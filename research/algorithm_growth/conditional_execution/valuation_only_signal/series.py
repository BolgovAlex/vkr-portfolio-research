"""Подготовить дополнительную историю NVDA для оценки риска удержания."""

from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd


PROTOCOL = Path(__file__).with_name('protocol.json')


def array_sha256(values):
    return sha256(np.asarray(values, dtype='<f8').tobytes()).hexdigest()


def held_series(replay, signal_frame, dates, price_history, factor_year, retained_sessions, *, protocol_path=PROTOCOL):
    """Вернуть историю оценки NVDA и квитанцию из аргументов replace_market."""
    protocol_bytes = Path(protocol_path).read_bytes()
    protocol = json.loads(protocol_bytes)
    history = protocol['additional_history']
    stamp = pd.Timestamp(protocol['signal'])
    signal_at = signal_frame.signal_at_utc.min()
    if (signal_frame.empty or not signal_frame.signal_date.eq(stamp).all()
            or pd.isna(signal_at) or factor_year['id'] != protocol['regime']
            or retained_sessions != history['close_count']):
        raise ValueError('Изменились дата, рыночный режим или длина истории')

    released = replay.GATE.released
    manifest = released.load_json(released.MANIFEST)
    bars_receipt = released.file_info(released.BARS)
    windows_receipt = released.file_info(released.WINDOWS)
    admissions_receipt = released.file_info(released.ADMISSIONS)
    if (manifest['outputs'] != [bars_receipt, windows_receipt]
            or admissions_receipt not in manifest['inputs']):
        raise ValueError('Входы S02 не совпадают с манифестом релиза')

    calendar_path = replay.GATE.replay.s06_scenarios.CALENDAR
    calendar = pd.read_csv(calendar_path, usecols=['date', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date')
    calendar['daily_bar_available_at_utc'] = pd.to_datetime(
        calendar.daily_bar_available_at_utc, utc=True, format='mixed',
    )
    index = calendar.loc[:stamp].tail(retained_sessions).index
    spy_index = price_history.loc[:stamp].tail(retained_sessions).index
    if (len(index) != history['close_count'] or str(index[0].date()) != history['first_date']
            or str(index[-1].date()) != history['last_date'] or not index.equals(spy_index)):
        raise ValueError('Календарь истории NVDA не совпадает с исходным окном SPY')

    security_id = history['security_id']
    filters = [('signal_date', '=', stamp), ('security_id', '=', security_id)]
    admissions = pd.read_parquet(released.ADMISSIONS, filters=filters)
    windows = pd.read_parquet(released.WINDOWS, filters=filters)
    releases = admissions.merge(windows, on=['signal_date', 'security_id', 'provider_ticker'],
                                validate='one_to_one')
    if len(releases) != 1:
        raise ValueError('В S02 нужен один датированный ключ NVDA')
    ticker = releases.provider_ticker.iloc[0]
    bars = pd.read_parquet(
        released.BARS,
        columns=['provider_ticker', 'session_date', 'assumed_available_at_utc',
                 'source', 'adjusted_close_archive'],
        filters=[('provider_ticker', '=', ticker), ('session_date', '>=', index[0]),
                 ('session_date', '<=', stamp)],
    )
    names, prices = released.month_inputs(signal_frame, stamp, retained_sessions, releases, bars, calendar)
    if names.security_id.tolist() != [security_id] or not prices.index.equals(index):
        raise ValueError('Не восстановлено датированное окно NVDA')
    close = prices[ticker].to_numpy(dtype='<f8', copy=True)
    if not np.isfinite(close).all() or not (close > 0).all():
        raise ValueError('Неполная история скорректированных цен NVDA')
    close_sha256 = array_sha256(close)
    if close_sha256 != history['close_array_sha256_le_f8']:
        raise ValueError('Изменились замороженные скорректированные цены NVDA')
    known_bars = bars.loc[bars.assumed_available_at_utc.le(signal_at) & bars.session_date.isin(index)]

    # Формула price_model.replace_market ограничена доступными на сигнале сессиями
    market_dates = pd.DatetimeIndex(dates)
    past_dates = market_dates[market_dates <= stamp]
    if (not market_dates.is_unique or not market_dates.is_monotonic_increasing
            or len(market_dates) != len(factor_year['levels'])
            or past_dates.empty or past_dates[-1] != stamp):
        raise ValueError('Изменился календарь исходного рыночного режима')
    native = price_history.loc[past_dates]
    synthetic = pd.Series(factor_year['levels'][:len(past_dates)], index=past_dates)
    scale = synthetic / (native / native.iloc[0])
    if scale.iloc[0] != 1 or not np.isfinite(scale).all() or not (scale > 0).all():
        raise ValueError('Не подтвержден множитель modeled/native SPY')
    factors = scale.reindex(index, fill_value=1).to_numpy()
    modeled = close * factors
    if not np.isfinite(modeled).all() or not (modeled > 0).all():
        raise ValueError('Некорректная дополнительная история после рыночного множителя')

    return modeled, {
        'protocol_sha256': sha256(protocol_bytes).hexdigest(),
        'security_id': security_id,
        'provider_ticker': ticker,
        'source': known_bars.source.unique().item(),
        'signal_at_utc': signal_at.isoformat(),
        'last_assumed_bar_available_at_utc': known_bars.assumed_available_at_utc.max().isoformat(),
        'first_date': str(index[0].date()),
        'last_date': str(index[-1].date()),
        'close_count': len(close),
        'regime': factor_year['id'],
        'close_array_sha256_le_f8': close_sha256,
        'market_scale_sha256_le_f8': array_sha256(factors),
        'modeled_array_sha256_le_f8': array_sha256(modeled),
        's02_bars': bars_receipt,
        's02_windows': windows_receipt,
        's02_admissions': admissions_receipt,
    }
