const form = document.querySelector('#calculate');

if (form) {
  const submit = form.querySelector('button[type="submit"]');
  const cancel = document.querySelector('#cancel-calculation');
  const status = document.querySelector('#form-status');
  const alert = document.querySelector('#calculation-alert');
  const fields = form.querySelectorAll('input, select');
  const initial = status.textContent;
  const progress = [
    'Готовим входы и рассчитываем первый портфель…',
    'Первый портфель рассчитан. Рассчитываем второй…',
    'Оба портфеля рассчитаны. Собираем отчет о риске…',
  ];
  /** @type {AbortController | null} */
  let activeRun = null;

  async function request(url, options) {
    const response = await fetch(url, options);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.message);
    return payload;
  }

  function showError(message) {
    const content = document.createElement('div');
    content.className = 'alert';
    content.setAttribute('role', 'alert');
    content.textContent = message;
    alert.replaceChildren(content);
  }

  /** @returns {Promise<void>} */
  function waitForPoll(signal) {
    return new Promise(resolve => {
      function resume() {
        clearTimeout(timer);
        signal?.removeEventListener('abort', resume);
        resolve();
      }
      const timer = setTimeout(resume, 250);
      signal?.addEventListener('abort', resume, { once: true });
    });
  }

  async function track(job, signal) {
    const endpoint = `/jobs/${job.job_id}`;
    let pollSignal = signal;
    for (;;) {
      if (job.state !== 'running' && job.state !== 'cancelling') return job;
      if (pollSignal?.aborted) {
        pollSignal = undefined;
        job = await request(`${endpoint}/cancel`, { method: 'POST' });
        continue;
      }
      const message = progress[job.portfolios_ready];
      if (job.state === 'running' && message && status.textContent !== message) {
        status.textContent = message;
      }

      await waitForPoll(pollSignal);
      if (pollSignal?.aborted) continue;
      try {
        job = await request(endpoint, { signal: pollSignal });
      } catch (error) {
        if (!pollSignal?.aborted) throw error;
      }
    }
  }

  cancel.addEventListener('click', () => {
    cancel.disabled = true;
    status.textContent = 'Останавливаем расчет…';
    activeRun?.abort();
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (activeRun) return;
    const run = new AbortController();
    activeRun = run;
    const body = new URLSearchParams(new FormData(form));
    document.querySelector('.results')?.remove();
    alert.replaceChildren();
    cancel.hidden = false;
    cancel.disabled = false;
    submit.disabled = true;
    fields.forEach((field) => { field.disabled = true; });
    status.textContent = progress[0];

    try {
      const started = await request('/jobs', { method: 'POST', body });
      const job = await track(started, run.signal);
      if (job.state === 'complete') {
        if (run.signal.aborted) {
          const link = document.createElement('a');
          link.href = job.result_url;
          link.textContent = 'Открыть результат';
          status.replaceChildren('Расчет завершился до отмены. ', link);
        } else {
          window.location.assign(job.result_url);
        }
      } else if (job.state === 'cancelled') {
        status.textContent = job.message;
      } else {
        status.textContent = initial;
        showError(job.message);
      }
    } catch (error) {
      status.textContent = initial;
      showError(error.message || 'Не удалось проверить статус расчета');
    } finally {
      activeRun = null;
      fields.forEach((field) => { field.disabled = false; });
      submit.disabled = false;
      cancel.hidden = true;
    }
  });
}
