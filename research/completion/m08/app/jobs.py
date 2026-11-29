"""Выполнение и отмена одного активного расчета М08."""

from contextlib import ExitStack
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
from secrets import token_hex
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread, Timer

from worker import APP, document


IN_PROGRESS = ('running', 'cancelling')
TECHNICAL_ERROR = 'Ядро остановило расчет. Техническая причина записана в терминале'
INCOMPLETE = {'signal_outside_supported_release', 'missing_signal_history', 'missing_execution_session',
              'execution_incomplete', 'missing_input_artifacts', 'missing_input_file', 'missing_exchange_rate'}


@dataclass
class Job:
    id: str = field(default_factory=lambda: token_hex(16))
    state: str = 'running'
    process: subprocess.Popen | None = None
    finished: Event = field(default_factory=Event)
    outcome: dict = field(default_factory=dict)
    progress_path: Path | None = None

    def snapshot(self):
        ready = 0
        if self.state == 'running' and self.progress_path is not None:
            ready = int(self.progress_path.read_text())
        return self.state, self.outcome, ready


class Jobs:
    def __init__(self):
        self.lock = Lock()
        self.entries = {}
        self.current = None
        self.active_record = None

    def start(self, values):
        with self.lock:
            if self.current and self.current.state in IN_PROGRESS:
                return None
            job = Job()
            self.current = job
            self.entries[job.id] = job
            while len(self.entries) > 16:
                self.entries.pop(next(iter(self.entries)))
            Thread(target=self.run, args=(job, values), daemon=True).start()
            return job

    def snapshot(self, job_id):
        with self.lock:
            job = self.entries.get(job_id)
            if job is None:
                return None
            return job.snapshot()

    @staticmethod
    def signal(process, code):
        if process.poll() is None:
            try:
                os.killpg(process.pid, code)
            except ProcessLookupError:
                pass

    def cancel(self, job_id):
        with self.lock:
            job = self.entries.get(job_id)
            if job is None:
                return None
            if job.state == 'running':
                job.state = 'cancelling'
                if job.process is not None:
                    self.signal(job.process, signal.SIGTERM)
                    escalation = Timer(1, self.signal, args=(job.process, signal.SIGKILL))
                    escalation.daemon = True
                    escalation.start()
            return job.snapshot()

    def close(self):
        if self.current is not None:
            self.cancel(self.current.id)
            self.current.finished.wait()

    def run(self, job, values):
        with ExitStack() as scratch:
            self.run_with_progress(job, values, scratch)

    def run_with_progress(self, job, values, scratch):
        try:
            with self.lock:
                if job.state == 'running':
                    folder = Path(scratch.enter_context(TemporaryDirectory(prefix='m08-progress-')))
                    progress = folder / 'portfolios_ready'
                    progress.write_text('0')
                    job.progress_path = progress
                    job.process = subprocess.Popen(
                        [sys.executable, '-B', str(APP / 'worker.py'), str(progress)], stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            outcome = {}
            if job.process is not None:
                stdout, stderr = job.process.communicate(document(values))
                if job.process.returncode == 0:
                    outcome = json.loads(stdout)
                elif job.state != 'cancelling':
                    logging.error('Ядро М08 завершилось с кодом %s\n%s', job.process.returncode,
                                  stderr.decode(errors='replace'))
        except (OSError, ValueError):
            logging.exception('Не удалось получить ответ ядра М08')
            outcome = {}

        with self.lock:
            if job.state == 'cancelling':
                job.state = 'cancelled'
            elif 'record' in outcome:
                job.state = 'complete'
                self.active_record = outcome['record']
                job.outcome = outcome
            elif 'report' in outcome:
                job.state = 'incomplete' if outcome['report']['status'] in INCOMPLETE else 'refused'
                job.outcome = outcome
            else:
                job.state = outcome.get('failure', 'error')
                job.outcome = {'message': outcome.get('message', TECHNICAL_ERROR)}
            job.finished.set()
