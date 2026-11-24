"""Replay all M03 policies with the reviewed long-window marks and economic rights."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
import gzip
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.s09 import m03_early_basis as early
from tools.s09 import m03_long_actions as actions
from tools.s09 import m03_long_centene as centene
from tools.s09 import m03_long_common as common
from tools.s09 import m03_quote_bridge as quotes
from tools.s09 import s04_economic_rights as economic
from tools.s09 import s04_locked_dividends as dividends
from tools.stage_close.s03 import file_info, load_json


CVET = common.OUT / 'cvet_quotes.csv'
CVET_SOURCES = common.OUT / 'cvet_sources.json'
QUOTES = quotes.OUT / 'valuation_marks.csv'
QUOTE_REPORT = quotes.OUT / 'quote_evidence.json'
SPINS = (
    ('2018-05-01', 'G7S00T104', 'G6700G107', 1, 1,
     'https://www.sec.gov/Archives/edgar/data/1720635/000172063519000019/nvent-2019033110q.htm'),
    ('2018-05-09', '260003108', '03755L104', 1, 2,
     'https://www.sec.gov/Archives/edgar/data/29905/000119312518161162/d585845dex991.htm'),
    ('2018-10-01', '438516106', '366505105', 1, 10,
     'https://www.sec.gov/Archives/edgar/data/773840/000119312518288474/d584530d8k.htm'),
    ('2018-10-29', '438516106', '76118Y104', 1, 6,
     'https://www.sec.gov/Archives/edgar/data/773840/000119312518309906/d646107d8k.htm'),
    ('2019-02-08', '806407102', '22304C100', 2, 5,
     'https://www.miaxglobal.com/sites/default/files/alert-files/HSIC_Distribution_44532.pdf'),
    ('2019-03-04', '302491303', '53814L108', 935301, 1000000,
     'https://www.sec.gov/Archives/edgar/data/37785/000003778519000045/fmcex991liventclose.htm'),
)
NVT_DIVIDENDS = (
    ('2018-08-02', '2018-08-17',
     'https://investors.nvent.com/press-releases/press-release-details/2018/nVent-Announces-First-Quarterly-Cash-Dividend-and-Share-Repurchase-Program/default.aspx'),
    ('2018-10-18', '2018-11-02',
     'https://www.sec.gov/Archives/edgar/data/1720635/000172063518000024/nvent-2018093010q.htm'),
    ('2019-01-24', '2019-02-08',
     'https://www.sec.gov/Archives/edgar/data/1720635/000172063519000013/nvent201810-ka.htm'),
)


def source_marks():
    receipt = load_json(QUOTE_REPORT)
    assert file_info(QUOTES)['sha256'] == receipt['csv_sha256']
    candidate = pd.read_csv(QUOTES, dtype={'date': str})
    assert candidate.scope.eq('valuation_only').all() and (~candidate.execution_allowed).all()
    assert candidate.nominal_close_usd.gt(0).all()
    covetrus = pd.read_csv(CVET, dtype={'date': str}).set_index('date', verify_integrity=True)
    assert len(covetrus) == 36
    assert covetrus.Close.gt(0).all() and covetrus.Close.between(covetrus.Low, covetrus.High).all()
    assert covetrus.loc[['2019-02-08', '2019-02-28', '2019-03-29', '2019-04-01'], 'Close'].tolist() == [
        41.01, 35.78, 31.85, 32.35]
    series = {key: group.set_index('date', verify_integrity=True).nominal_close_usd
              for key, group in candidate.groupby('security_id')}
    series['CUSIP.22304C100'] = covetrus.Close
    return series


def add_marks(marks, series, key, locked=False):
    index = pd.MultiIndex.from_arrays([pd.to_datetime(series.index), [key] * len(series)], names=marks.index.names)
    if locked:
        assert not len(index.intersection(marks.index))
        new = pd.DataFrame({economic.MARK: series.to_numpy(), 'quote_status': 'locked_spinoff_valuation_only'}, index=index)
        return pd.concat([marks, new], verify_integrity=True).sort_index(), {(day.date(), key) for day, _ in index}
    existing = marks.reindex(index)[economic.MARK]
    missing = index[existing.isna().to_numpy()]
    absent = missing.difference(marks.index)
    if len(absent):
        marks = pd.concat([marks, pd.DataFrame(index=absent)], verify_integrity=True).sort_index()
    marks.loc[missing, economic.MARK] = series.loc[missing.get_level_values('date').strftime('%Y-%m-%d')].to_numpy()
    marks.loc[missing, 'quote_status'] = 'supplemental_nominal_valuation_only'
    return marks, {(day.date(), key) for day, _ in missing}


def prepare(tape):
    tape, cash = actions.overlay_for_replay(tape, include_market=True, terms_path=actions.EXTENDED_TERMS)
    tape, split = centene.apply(tape)
    tape, rights, early_evidence = early.prepare(tape)
    marks, events, signals, clocks, releases, cta, halts, trade, instruments, files = tape
    quotes_by_issue = source_marks()
    grants = dict(rights.spin_offs)
    valuation_only = set(rights.valuation_only)
    parents = {f'CUSIP.{row[1]}' for row in SPINS}
    for key in sorted(parents | {'CUSIP.74251V102', 'CUSIP.98389B100'}):
        marks, pieces = add_marks(marks, quotes_by_issue[key], key)
        valuation_only.update(pieces)
    facts, nvt_alias = [], None
    for day_text, parent, child, num, den, issuer in SPINS:
        stamp = date.fromisoformat(day_text)
        parent, child = f'CUSIP.{parent}', f'CUSIP.{child}'
        alias = f'{child}:{day_text}-LOCKED'
        assert events[stamp][parent].basis_failure and events[stamp][parent].event_type == 'splits'
        assert set(quotes_by_issue[child].loc[day_text:].index) == {str(day) for day in clocks if day >= stamp}
        assert marks.at[(pd.Timestamp(stamp), parent), economic.MARK] > 0
        events = {**events, stamp: {key: event for key, event in events[stamp].items() if key != parent}}
        marks, pieces = add_marks(marks, quotes_by_issue[child].loc[day_text:], alias, locked=True)
        valuation_only.update(pieces)
        grants[stamp, parent] = economic.SpinOff(alias, num, den)
        if child == 'CUSIP.G6700G107':
            nvt_alias = alias
        facts.append({'ex_date': day_text, 'parent': parent, 'child': child, 'alias': alias,
                      'ratio': [num, den], 'issuer_or_exchange': issuer})
    locked = economic.RightsTape(spin_offs=grants, valuation_only=frozenset(valuation_only))
    cash_rights = tuple(dividends.LockedDividend(date.fromisoformat(ex), nvt_alias, date.fromisoformat(pay),
                                                Decimal('.175'), source) for ex, pay, source in NVT_DIVIDENDS)
    model = dividends.LockedDividendTape(locked, cash_rights)
    updated = model.prepare((marks, events, signals, clocks, releases, cta, halts, trade, instruments, files))
    assert updated[2] is signals and updated[3] is clocks and updated[7] <= trade
    return updated, model, {
        'cash_edition': cash, 'centene': split, 'early_basis': early_evidence, 'additional_distributions': facts,
        'valuation_only_marks': len(valuation_only), 'new_trading_keys': 0, 'removed_trade_keys': len(trade - updated[7]),
        'nvt_dividend_terms': list(NVT_DIVIDENDS), 'blocked_cash_assumption': 'Verified amounts accrue but no cash is released without broker receipt evidence.',
        'inputs': [file_info(path) for path in (QUOTES, QUOTE_REPORT, CVET, CVET_SOURCES,
                   Path(__file__), Path(dividends.__file__), Path(economic.__file__), Path(actions.__file__))],
    }


def check_prefix(prior, result):
    limit = prior['last_common_mark']
    for method, before in prior['methods'].items():
        after = result['methods'][method]
        for field in ('orders_common', 'fills_common'):
            assert [row for row in before[field] if row[0] <= limit] == [
                row for row in after[field] if row[0] <= limit]
        a = [row for row in before['daily_common'] if row['date'] <= limit]
        b = [row for row in after['daily_common'] if row['date'] <= limit]
        assert len(a) == len(b)
        for lhs, rhs in zip(a, b, strict=True):
            assert lhs['date'] == rhs['date']
            for key in lhs.keys() - {'date'}:
                if isinstance(lhs[key], dict):
                    assert lhs[key] == rhs[key]
                else:
                    assert abs(Decimal(lhs[key]) - Decimal(rhs[key])) < Decimal('1e-32')
    return limit


def run():
    prior_archive = common.OUT / 'cash_edition.json.gz'
    prior = json.loads(gzip.decompress(prior_archive.read_bytes()))
    original = common.development.evaluate
    model = None

    def overlay(tape):
        nonlocal model
        inputs, model, evidence = prepare(tape)
        return inputs, evidence

    def evaluate(*args, **kwargs):
        assert model is not None
        with model.adapt():
            return original(*args, **kwargs)

    with patch.object(common.development, 'evaluate', evaluate):
        output = json.loads(json.dumps(common.run(overlay, precision=50), allow_nan=False))
    assert output['coverage'] == prior['coverage']
    output['previous_edition_common_prefix_verified'] = check_prefix(prior, output)
    output['previous_edition'] = file_info(prior_archive)
    return output


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    common.save(run(), 'all_events', args.check)


if __name__ == '__main__':
    main()
