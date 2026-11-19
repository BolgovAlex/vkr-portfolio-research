"""Targeted BEAM suspension sensitivity using unchanged S07 model targets."""

import json
from pathlib import Path

import pandas as pd

from tools.s07 import partial_rebalance as core


def main():
    source = core.s02.Inputs()
    config = core.s02.read_json(source.read(core.OUT / 'protocol.json'))
    overlay = core.s02.read_json(source.read(core.OUT / 'terminal_status_protocol.json'))
    baseline = core.s02.read_json(source.read(core.OUT / 'result.json'))
    assert baseline['code_sha256'][Path(core.__file__).relative_to(core.ROOT).as_posix()] == core.s02.checksum(
        source.read(core.__file__))
    file = source.read(core.OUT / 'targets.csv')
    assert core.s02.checksum(file) == baseline['output_sha256']['targets.csv']
    assert overlay['parent'] == config['id']
    signal = pd.Timestamp(overlay['signal'])
    security_id = overlay['security_id']
    calendar, _, windows, prices, price_source = core.load_inputs(config, source)
    assert pd.Timestamp(overlay['suspension_accepted_at_utc']) < calendar.at[signal, 'signal_at_utc']
    next_session = calendar.index[calendar.index.get_loc(signal) + 1]
    assert next_session == pd.Timestamp(overlay['first_untradable_session'])
    for arm in baseline['periods']['full']['arms']:
        stop = arm['stop']
        assert pd.Timestamp(stop['day']) == next_session and stop['security_id'] == security_id
        assert stop['provider_ticker'] == overlay['provider_ticker'] and stop['units'] == 0

    saved_targets = pd.read_csv(file, parse_dates=['signal'], float_precision='round_trip')
    targets = {}
    for day, group in saved_targets.groupby('signal'):
        pool = windows.loc[windows.signal_date.eq(day)]
        available = dict(zip(pool.security_id, pool.provider_ticker))
        if day == signal:
            assert available[security_id] == overlay['provider_ticker']
            group = group.loc[group.security_id.ne(security_id)]
        weights = {method: dict(zip(group.security_id, group[method])) for method in core.METHODS}
        targets[day] = available, weights
    events = core.unresolved_outcomes(source, config, calendar.index)
    start = pd.Timestamp(config['first_signal'])
    end = pd.Timestamp(config['last_session'])
    last_signal = pd.Timestamp(config['last_signal'])
    results = {(method, fraction): core.replay(config, prices, price_source, targets, events,
               start=start, end=end, last_signal=last_signal, method=method, fraction=fraction)
               for method in core.METHODS for fraction in config['fractions']}
    common_end = min(item[0].day.iat[-1] for item in results.values())
    baseline_end = pd.Timestamp(baseline['periods']['full']['common_end'])
    assert common_end > baseline_end and baseline_end == signal
    original = pd.read_csv(source.read(core.OUT / 'daily.csv'), parse_dates=['day'])
    assert core.s02.checksum(core.OUT / 'daily.csv') == baseline['output_sha256']['daily.csv']
    outputs = []
    for (method, fraction), (marks, decisions, stop, _, orders) in results.items():
        assert not any(order['signal_day'] == signal and order['security_id'] == security_id for order in orders)
        before = original.loc[original.period.eq('full') & original.method.eq(method) &
                              original.fraction.eq(fraction) & original.day.le(signal)].reset_index(drop=True)
        new_before = marks.loc[marks.day.le(signal)].reset_index(drop=True)
        pd.testing.assert_series_equal(before.nav, new_before.nav, rtol=1e-10)
        outputs.append({'method': method, 'fraction': fraction, 'stop': stop,
                        **core.metrics(marks.loc[marks.day.le(common_end)],
                                       decisions.loc[decisions.day.lt(common_end)])})
    payload = {'protocol': overlay['id'], 'start': config['first_signal'],
               'baseline_common_end': baseline_end.date().isoformat(), 'common_end': common_end.date().isoformat(),
               'arms': outputs, 'input_sha256': source.receipts, 'code_sha256': core.s02.checksum(Path(__file__)),
               'reserved_outcomes_read': False}
    (core.OUT / 'terminal_status_result.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n',
                                                        encoding='utf-8')
    print(payload['baseline_common_end'], '->', payload['common_end'])
    for row in outputs:
        print(row['method'], row['fraction'], row['stop'])


if __name__ == '__main__':
    main()
