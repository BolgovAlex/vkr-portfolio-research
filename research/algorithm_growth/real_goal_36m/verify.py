from decimal import Decimal as D, ROUND_HALF_UP
import json
from pathlib import Path


def check(path):
    result = json.loads(path.read_text())
    rows = result['results']
    rate = D(result['index_start']) / D(result['index_end'])
    assert result['months'] == 36 and result['marks_per_native_book'] == 758
    assert D(rows['cash']['nominal_usd']) == D(result['start_real_usd']) + D(result['deposits_nominal_usd'])
    for row in rows.values():
        actual = (D(row['nominal_usd']) * rate).quantize(D('0.01'), rounding=ROUND_HALF_UP)
        assert actual == D(row['real_usd'])
    goal = D(result['goal_real_usd'])
    assert D(rows['markowitz']['real_usd']) < D(rows['kelly']['real_usd']) < goal
    assert D(rows['spy_20_cash_80']['real_usd']) < goal < D(rows['spy_50_cash_50']['real_usd'])
    for name in ('markowitz', 'kelly'):
        assert D(rows['spy_20_cash_80']['real_usd']) > D(rows[name]['real_usd'])
        assert D(rows['spy_20_cash_80']['drawdown_pct']) < D(rows[name]['drawdown_pct'])
    return {'months': result['months'], 'verified_terminal_balances': len(rows)}


if __name__ == '__main__':
    print(json.dumps(check(Path(__file__).with_name('evidence.json')), ensure_ascii=False))
