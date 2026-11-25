function connectForm() {
  const form = document.querySelector('#goal-form');
  const action = form.querySelector('button');
  const progress = document.querySelector('#progress');

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const body = new URLSearchParams(new FormData(form));
    for (const field of form.elements) field.disabled = true;
    action.textContent = 'Считаю…';
    progress.textContent = 'Идет расчет модели и денежного контроля';
    progress.classList.add('running');

    try {
      const response = await fetch(form.action, { method: 'POST', body });
      const updated = new DOMParser().parseFromString(await response.text(), 'text/html').querySelector('main');
      if (!updated) throw new Error('Missing calculation response');
      document.querySelector('main').replaceWith(updated);
      connectForm();
    } catch {
      for (const field of form.elements) field.disabled = false;
      action.textContent = 'Рассчитать';
      progress.textContent = 'Связь с локальным расчетом прервалась. Повторите запуск';
      progress.classList.remove('running');
    }
  });
}

connectForm();
