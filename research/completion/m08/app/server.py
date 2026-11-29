"""Локальный интерфейс к историческому расчету М08."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, urlsplit

import export_run
from jobs import Jobs
import views
from worker import APP, DEFAULTS, HORIZONS, VERSION, digest, document, m08


SAVED = APP / 'runs'
RECORD_ID = re.compile(r'm08-[0-9a-f]{20}-[0-9a-f]{12}')
JOB_ROUTE = re.compile(r'/jobs/([0-9a-f]{32})(/cancel)?')
ASSETS = {'/style.css': ('style.css', 'text/css; charset=utf-8'),
          '/app.js': ('app.js', 'application/javascript; charset=utf-8')}
CANCELLED = 'Расчет отменен'
BUSY = 'Другой расчет еще выполняется'


def load_saved(run_id):
    payload = (SAVED / f'{run_id}.json').read_bytes()
    record = json.loads(payload)
    checksum = record.pop('record_sha256')
    identity = record.pop('record_id')
    expected = f"{record['core']['run_id']}-{checksum[:12]}"
    if record['core']['status'] != 'calculated' or record['schema_version'] != VERSION or identity != run_id or expected != run_id or digest(record) != checksum:
        raise ValueError('Версия или контрольная сумма сохраненного расчета не совпала')
    return {**record, 'record_sha256': checksum, 'record_id': identity}, payload


def save_record(run_id, record):
    payload = document(record)
    SAVED.mkdir(parents=True, exist_ok=True)
    target = SAVED / f'{run_id}.json'
    with NamedTemporaryFile(dir=SAVED, suffix='.tmp', delete=False) as file:
        scratch = Path(file.name)
        try:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
            try:
                os.link(scratch, target)
            except FileExistsError:
                if target.read_bytes() != payload:
                    raise ValueError('Под этим идентификатором уже сохранена другая версия расчета')
        finally:
            scratch.unlink()


def saved_index():
    runs = []
    for file in sorted(SAVED.glob('m08-*.json')):
        run_id = file.stem
        if not RECORD_ID.fullmatch(run_id):
            continue
        try:
            record, _ = load_saved(run_id)
        except (ValueError, KeyError, TypeError):
            runs.append({'run_id': run_id, 'record_id': run_id})
        else:
            runs.append({**record['core'], 'record_id': run_id})
    return sorted(runs, key=lambda row: (row.get('signal_date', ''), row['run_id']), reverse=True)


class Handler(BaseHTTPRequestHandler):
    server_version = 'M08'

    def send(self, body, *, status=200, content_type='text/html; charset=utf-8', attachment=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if attachment:
            self.send_header('Content-Disposition', f'attachment; filename="{attachment}"')
        self.end_headers()
        self.wfile.write(body)

    def json(self, value, status=200):
        self.send(document(value), status=status, content_type='application/json; charset=utf-8')

    def redirect(self, destination):
        self.send_response(303)
        self.send_header('Location', destination)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def allowed(self):
        port = self.server.server_port
        host = self.headers.get('Host')
        if host not in (f'127.0.0.1:{port}', f'localhost:{port}'):
            self.send(b'Localhost only', status=403, content_type='text/plain; charset=utf-8')
            return False
        origin = self.headers.get('Origin')
        if self.command == 'POST' and origin and origin != f'http://{host}':
            self.send(b'Local origin only', status=403, content_type='text/plain; charset=utf-8')
            return False
        return True

    def screen(self, *, values=None, record=None, saved=False, notice=None, status=200):
        values = values or DEFAULTS
        self.send(views.workspace(values, self.server.available_dates, HORIZONS, record, saved, notice).encode(), status=status)

    def result(self, run_id, *, export=None):
        if not RECORD_ID.fullmatch(run_id):
            self.screen(notice='Расчет не найден', status=404)
            return
        try:
            record, payload = load_saved(run_id)
        except FileNotFoundError:
            record = self.server.jobs.active_record
            if export or record is None or record['record_id'] != run_id:
                self.screen(notice='Расчет не найден. Для экспорта сначала сохраните результат', status=404)
                return
            self.screen(values=views.values_from(record), record=record)
        except (ValueError, KeyError, TypeError):
            self.screen(notice='Не удалось открыть сохраненный расчет. Проверьте версию и контрольную сумму', status=422)
        else:
            if export == 'zip':
                self.send(export_run.archive(record, payload), content_type='application/zip', attachment=f'{run_id}.zip')
            elif export == 'json':
                self.send(payload, content_type='application/json; charset=utf-8', attachment=f'{run_id}.json')
            else:
                self.screen(values=views.values_from(record), record=record, saved=True)

    def do_GET(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        if path == '/':
            self.screen()
        elif path == '/runs':
            self.send(views.archive(saved_index()).encode())
        elif path in ASSETS:
            name, content_type = ASSETS[path]
            self.send((APP / name).read_bytes(), content_type=content_type)
        elif (route := JOB_ROUTE.fullmatch(path)) and not route[2]:
            self.job_status(route[1], self.server.jobs.snapshot(route[1]))
        elif path.startswith('/result/'):
            self.result(path.removeprefix('/result/'))
        elif path.startswith('/export/'):
            target = path.removeprefix('/export/')
            if target.endswith('.zip'):
                self.result(target.removesuffix('.zip'), export='zip')
            else:
                self.result(target, export='json')
        elif path == '/favicon.ico':
            self.send(b'', status=204)
        else:
            self.screen(notice='Страница не найдена', status=404)

    def fields(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            size = 0
        if not 0 < size <= 4096:
            raise ValueError('Размер запроса недопустим')
        decoded = self.rfile.read(size).decode()
        return {key: items[0] for key, items in parse_qs(decoded, keep_blank_values=True).items()}

    @staticmethod
    def job_message(state, outcome):
        if state == 'cancelled':
            return CANCELLED
        if 'report' in outcome:
            return views.refusal(outcome['report'])
        return outcome.get('message')

    def job_status(self, job_id, snapshot, status=200):
        if snapshot is None:
            self.json({'message': 'Расчет не найден'}, status=404)
            return
        state, outcome, portfolios_ready = snapshot
        payload = {'job_id': job_id, 'state': state}
        if state == 'running':
            payload['portfolios_ready'] = portfolios_ready
        if state == 'complete':
            payload['result_url'] = f"/result/{outcome['record']['record_id']}"
        if 'report' in outcome:
            payload['reason'] = outcome['report']['status']
        message = self.job_message(state, outcome)
        if message:
            payload['message'] = message
        self.json(payload, status=status)

    def do_POST(self):
        if not self.allowed():
            return
        if (route := JOB_ROUTE.fullmatch(self.path)) and route[2]:
            self.job_status(route[1], self.server.jobs.cancel(route[1]))
            return
        try:
            fields = self.fields()
        except ValueError as error:
            if self.path == '/jobs':
                self.json({'message': str(error)}, status=400)
            else:
                self.screen(notice=str(error), status=400)
            return
        if self.path in ('/jobs', '/calculate'):
            values = {key: fields.get(key, '') for key in DEFAULTS}
            for key in ('horizon', 'currency'):
                values[key] = fields.get(key, DEFAULTS[key])
            job = self.server.jobs.start(values)
            if self.path == '/jobs':
                if job is None:
                    self.json({'message': BUSY}, status=409)
                else:
                    self.job_status(job.id, self.server.jobs.snapshot(job.id), status=202)
            elif job is None:
                self.screen(values=values, notice=BUSY, status=409)
            else:
                job.finished.wait()
                if job.state == 'complete':
                    self.redirect(f"/result/{job.outcome['record']['record_id']}")
                else:
                    self.screen(values=values, notice=self.job_message(job.state, job.outcome),
                                status=503 if job.state == 'error' else 422)
        elif self.path == '/save':
            run_id = fields.get('run_id', '')
            record = self.server.jobs.active_record
            if not RECORD_ID.fullmatch(run_id) or record is None or record['record_id'] != run_id:
                self.screen(notice='Откройте текущий расчет перед сохранением', status=404)
                return
            try:
                save_record(run_id, record)
            except (ValueError, OSError) as error:
                self.log_error('save failed: %r', error)
                self.screen(values=views.values_from(record), record=record,
                            notice='Сохранение не завершено. Исходный расчет доступен', status=409)
            else:
                self.redirect(f'/result/{run_id}')
        else:
            self.screen(notice='Страница не найдена', status=404)


def main():
    global SAVED
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--runs-dir', type=Path, default=SAVED)
    args = parser.parse_args()
    SAVED = args.runs_dir.resolve()
    with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        try:
            server.available_dates = tuple(m08.load_json(m08.gate.OUT)['signal_coverage'])
        except FileNotFoundError:
            server.available_dates = ()
        server.jobs = Jobs()
        print(f'М08: http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.jobs.close()


if __name__ == '__main__':
    main()
