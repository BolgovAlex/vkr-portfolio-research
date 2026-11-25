"""Экран финансовой цели М08 поверх штатного модельного расчета."""

import argparse
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from view import screen


HERE = Path(__file__).resolve().parent
MODEL = HERE.parent if (HERE.parent / 'protocol.json').is_file() else HERE.parents[1] / 'vkr_long_goal_2026-11-25' / 'model'
PLAN = MODEL / 'protocol.json'
DEFAULTS = {'months': '36', 'initial': '100000', 'deposit': '1000', 'goal': '150000'}
MAX_GRID_WIDTH = 150_000
ASSETS = {'/style.css': ('style.css', 'text/css'), '/app.js': ('app.js', 'application/javascript')}
CALCULATION = Lock()


def integer_input(raw, label):
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ValueError(f'Введите число в поле «{label}»') from error
    if not value.is_finite() or value.copy_abs() > sys.maxsize or value != value.to_integral_value():
        raise ValueError(f'Введите целое число в поле «{label}»')
    return int(value)


def validate(raw, plan):
    labels = {'months': 'Срок', 'initial': 'Стартовый капитал', 'deposit': 'Взнос за месяц', 'goal': 'Цель'}
    values = {key: integer_input(raw[key], label) for key, label in labels.items()}
    if not 36 <= values['months'] <= 60:
        raise ValueError('Срок должен составлять от 36 до 60 месяцев')
    if min(values['initial'], values['goal']) <= 0 or values['deposit'] < 0:
        raise ValueError('Старт и цель должны быть больше нуля. Взнос может быть нулевым')
    quantum = plan['money_quantum']
    if any(values[name] % quantum for name in ('initial', 'deposit', 'goal')):
        raise ValueError(f'Введите капитал, взнос и цель с шагом {quantum} долларов')
    # Размер последнего массива штатного DP до выделения памяти в дочернем процессе.
    max_rise = max(0, max(row[1] for rows in plan['regimes'].values() for row in rows))
    max_growth = plan['notional_per_unit'] * plan['max_notional_units'] * max_rise // 100
    wealth_width = 1 + (values['initial'] + values['months'] * (values['deposit'] + max_growth)) // quantum
    if wealth_width > MAX_GRID_WIDTH:
        raise ValueError('Для этих сумм расчетная сетка превышает лимит локального запуска. Уменьшите старт или взнос')
    return values


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


@lru_cache(maxsize=16)
def calculate(months, initial, deposit, goal, fingerprint):
    output = subprocess.run([
        sys.executable, '-B', str(MODEL / 'run.py'), '--months', str(months), '--initial', str(initial),
        '--deposit', str(deposit), '--goal', str(goal),
    ], cwd=MODEL, capture_output=True, check=True, timeout=150)
    result = json.loads(output.stdout)
    if (result['protocol_sha256'] != fingerprint[0] or sha(MODEL / 'run.py') != fingerprint[1]
            or sha(MODEL / 'goal_game.py') != fingerprint[2]):
        raise RuntimeError('Версия модельного расчета изменилась')
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = 'M08-goal'

    def send(self, body, status=200, content_type='text/html'):
        self.send_response(status)
        self.send_header('Content-Type', f'{content_type}; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(body)

    def trusted(self):
        port = self.server.server_port
        host = self.headers.get('Host')
        origin = self.headers.get('Origin')
        local = host in (f'127.0.0.1:{port}', f'localhost:{port}')
        if not local or (self.command == 'POST' and origin and origin != f'http://{host}'):
            self.send(b'Localhost only', 403, 'text/plain')
            return False
        return True

    def page(self, values=DEFAULTS, result=None, error=None, status=200):
        self.send(screen(values, result, error).encode('utf-8'), status)

    def do_GET(self):
        if not self.trusted():
            return
        path = urlsplit(self.path).path
        if path == '/':
            self.page()
        elif path in ASSETS:
            filename, kind = ASSETS[path]
            self.send((HERE / filename).read_bytes(), content_type=kind)
        elif path == '/favicon.ico':
            self.send(b'', status=204)
        else:
            self.page(error='Страница не найдена', status=404)

    def do_POST(self):
        if not self.trusted():
            return
        if self.path != '/calculate':
            self.page(error='Страница не найдена', status=404)
            return
        values = DEFAULTS
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 4096:
                raise ValueError('Некорректный размер запроса')
            raw = parse_qs(self.rfile.read(size).decode(), keep_blank_values=True)
            values = {name: raw.get(name, [''])[0] for name in DEFAULTS}
            plan_bytes = PLAN.read_bytes()
            params = validate(values, json.loads(plan_bytes))
        except ValueError as error:
            self.page(values=values, error=str(error), status=422)
            return
        except OSError:
            self.page(values=values, error='Не удалось открыть протокол модели', status=503)
            return
        if not CALCULATION.acquire(blocking=False):
            self.page(values=values, error='Уже идет один расчет. Повторите после его завершения', status=409)
            return
        try:
            fingerprint = (sha256(plan_bytes).hexdigest(), sha(MODEL / 'run.py'), sha(MODEL / 'goal_game.py'))
            result = calculate(**params, fingerprint=fingerprint)
        except subprocess.TimeoutExpired:
            self.page(values=values, error='Расчет не завершился за 150 секунд. Уменьшите размер задачи', status=504)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as error:
            self.log_error('model calculation failed: %s', type(error).__name__)
            self.page(values=values, error='Ядро остановило расчет. Проверьте версию модели и зависимости', status=503)
        else:
            self.page(values=values, result=result)
        finally:
            CALCULATION.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        print(f'М08, цель: http://127.0.0.1:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
