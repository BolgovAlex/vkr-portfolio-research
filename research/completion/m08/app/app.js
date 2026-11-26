const form = document.querySelector('#calculate');

if (form) {
  const submit = form.querySelector('button[type="submit"]');
  const cancel = document.querySelector('#cancel-calculation');
  const status = document.querySelector('#form-status');
  const alert = document.querySelector('#calculation-alert');
  const fields = form.querySelectorAll('input, select');
  const initial = status.textContent;
  let cancelRequested = false;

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

  cancel.addEventListener('click', () => {
    cancelRequested = true;
    cancel.disabled = true;
    status.textContent = 'Останавливаем расчет…';
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const body = new URLSearchParams(new FormData(form));
    document.querySelector('.results')?.remove();
    alert.replaceChildren();
    cancelRequested = false;
    cancel.hidden = false;
    cancel.disabled = false;
    submit.disabled = true;
    fields.forEach((field) => { field.disabled = true; });
    status.textContent = 'Идет расчет двух портфелей…';

    try {
      let job = await request('/jobs', { method: 'POST', body });
      const endpoint = `/jobs/${job.job_id}`;
      let cancelSent = false;
      while (job.state === 'running' || job.state === 'cancelling') {
        if (cancelRequested && !cancelSent) {
          job = await request(`${endpoint}/cancel`, { method: 'POST' });
          cancelSent = true;
        } else {
          await new Promise((resolve) => setTimeout(resolve, 250));
          job = await request(endpoint);
        }
      }
      if (job.state === 'complete') {
        window.location.assign(job.result_url);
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
      fields.forEach((field) => { field.disabled = false; });
      submit.disabled = false;
      cancel.hidden = true;
    }
  });
}
