(() => {
  const dialog = document.createElement('dialog');
  dialog.style.cssText = 'max-width:680px;width:90%;border:1px solid var(--line);border-radius:12px;padding:24px;background:var(--card);color:var(--text)';
  dialog.classList.add('modal');
  dialog.setAttribute('aria-labelledby', 'cv-dialog-title');
  dialog.innerHTML = `<div class="modal-head">
    <h2 id="cv-dialog-title">Просмотр и HLS-ссылка</h2>
    <form method="dialog"><button class="registry-close">Закрыть</button></form>
    </div><p class="camera"></p>
    <p class="preview-state"></p>
    <p class="state" role="status"></p><p class="error" role="alert" style="color:#b33"></p>
    <button data-action="start" class="edit-only">Запросить просмотр</button>
    <button data-action="stop" class="edit-only">Отменить просмотр</button>
    <button data-action="status">Обновить статус</button>
    <button class="modules">Модули анализа</button>
    <p class="feedback" role="status" hidden></p>
    <p><label>HLS для внешнего потребителя <input class="url" readonly style="width:100%"></label></p>
    <button class="watch">Смотреть поток</button><button class="copy">Копировать ссылку</button><small> Ссылка действует ограниченное время.</small>
    <p><label class="seek" hidden>Секунда MP4 <input class="second" type="number" min="0" step="0.1" value="0"></label>
    <button class="snapshot">Получить JPEG</button> <a class="download" hidden>Скачать JPEG</a></p>
    <img class="jpeg" alt="JPEG-кадр камеры" hidden style="max-width:100%">
    <details class="edit-only"><summary>Использовать MP4 для ручного просмотра</summary>
    <p>Файл заменит источник в этом окне. Модули продолжат получать поток камеры.</p>
    <input class="file" type="file" accept="video/mp4"><button class="upload">Загрузить MP4</button>
    <button class="network">Вернуться к URL камеры</button></details>`;
  document.body.append(dialog);
  const q = x => dialog.querySelector(x);
  let id, data, timer, busy = false, imageUrl, generation = 0;
  async function request(url, options) {
    const r = await fetch(url, options);
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      throw new Error(typeof body.detail === 'string' ? body.detail : `Ошибка HTTP ${r.status}`);
    }
    return r;
  }
  const statusLabels = {
    STARTING: 'Подключаемся к источнику',
    RETRY_WAIT: 'Ожидаем повторного подключения',
    STOPPED: 'Трансляция остановлена',
    NOT_REGISTERED: 'Источник ещё не создан',
    MISSING: 'Источник недоступен'
  };
  const errorLabels = {
    HLS_UNAVAILABLE: 'Пока нет готового HLS. Медиасервис продолжает попытки.',
    HLS_START_FAILED: 'Не удалось запустить чтение потока. Медиасервис повторит попытку.',
    STREAM_START_TIMEOUT: 'За время запуска не получен первый сегмент HLS.',
    STREAM_EXITED: 'Чтение видеопотока завершилось до получения первого сегмента.',
    STREAM_CAPACITY_REACHED: 'Все слоты трансляций заняты. Медиасервис повторит попытку.'
  };

  async function action(action) {
    const opened = generation;
    const path = `api/integrations/cameras/${id}/stream/${action}`;
    const options = action === 'status'
      ? { cache: 'no-store', timeout: 8000 }
      : { method: 'POST', timeout: 22000 };
    const value = await api(path, options, 1);
    if (action !== "status") document.dispatchEvent(new CustomEvent("cv-status-changed"));
    if (generation !== opened || !dialog.open) return;
    data = value;
    const state = data.running ? 'готов' : statusLabels[data.status] || 'пока недоступен';
    q('.preview-state').textContent = data.previewRequested ? 'Ручной просмотр запрошен' : 'Ручной просмотр выключен';
    q('.state').textContent = `Поток: ${state}.${data.analysisRequested ? ' Камера подключена к модулю анализа.' : ''}`;
    q('.url').value = data.hlsUrl || '';
    const retryAt = typeof data.retryAt === 'number' ? data.retryAt * 1000 : Date.parse(data.retryAt);
    const retry = data.status === 'RETRY_WAIT' && retryAt > Date.now()
      ? ` Следующая попытка после ${new Date(retryAt).toLocaleTimeString()}.` : '';
    const message = errorLabels[data.error] || data.error || '';
    q('.error').textContent = message + retry;
  }
  function feedback(message) {
    q('.feedback').hidden = !message;
    q('.feedback').textContent = message;
  }

  function updateControls() {
    const video = data?.sourceKind === 'videos';
    q('[data-action="start"]').disabled = busy || !data || data.previewRequested;
    q('[data-action="stop"]').disabled = busy || !data?.previewRequested;
    q('[data-action="status"]').disabled = busy;
    q('.watch').disabled = q('.copy').disabled = busy || !data?.hlsUrl;
    q('.snapshot').disabled = busy || !data?.snapshotUrl || !(data.running || video);
    q('.seek').hidden = !video;
    q('.upload').disabled = q('.network').disabled = busy;
  }

  async function run(fn, background = false) {
    if (busy) return;
    const opened = generation;
    busy = true;
    if (!background) feedback('');
    updateControls();
    try { await fn(); }
    catch (e) {
      if (opened === generation) {
        if (background) q('.error').textContent = 'Статус пока не обновился. Повторим автоматически.';
        else feedback(e.message);
      }
    } finally {
      if (opened === generation) {
        busy = false;
        updateControls();
      }
    }
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-cv]');
    if (!b) return;
    generation++;
    id = Number(b.dataset.cv); data = null;
    q('.camera').textContent = b.closest('.card').querySelector('.name').textContent;
    q('.url').value = ''; q('.state').textContent = 'Получаю состояние…';
    q('.preview-state').textContent = ''; q('.error').textContent = '';
    feedback('');
    q('.jpeg').hidden = true; q('.download').hidden = true;
    dialog.showModal();
    run(() => action('status'));
    clearInterval(timer);
    timer = setInterval(refreshStatus, 10000);
  });
  function refreshStatus() {
    if (dialog.open && !document.hidden && !busy) void run(() => action('status'), true);
  }
  document.addEventListener('visibilitychange', refreshStatus);
  dialog.addEventListener('close', () => {
    generation++;
    busy = false;
    clearInterval(timer);
    if (imageUrl) URL.revokeObjectURL(imageUrl);
    imageUrl = null;
  });
  dialog.querySelectorAll('[data-action]').forEach(button => {
    button.onclick = () => run(async () => {
      const command = button.dataset.action;
      const opened = generation;
      await action(command);
      if (opened !== generation || !dialog.open) return;
      if (command === 'status') feedback('Статус обновлён.');
      else if (command === 'start' && data.previewRequested) feedback('Запрос на ручной просмотр принят.');
      else if (command === 'stop' && !data.previewRequested) {
        feedback('Запрос на ручной просмотр отменён. Подключённые модули и задания продолжают работать.');
      }
    });
  });
  q('.modules').onclick = () => {
    window.parent.postMessage({ type: 'registry-modules', id }, location.origin);
    dialog.close();
  };
  q('.watch').onclick = () => run(async () => {
    if (!data?.hlsUrl) throw new Error('Сначала запустите трансляцию');
    window.parent.postMessage({type: 'registry-live', url: data.hlsUrl}, location.origin);
  });
  q('.copy').onclick = () => run(async () => {
    if (!q('.url').value) throw new Error('Сначала запустите трансляцию');
    try {
      await navigator.clipboard.writeText(q('.url').value);
      feedback('HLS-ссылка скопирована.');
    }
    catch { q('.url').select(); throw new Error('Выделена ссылка — нажмите Ctrl+C'); }
  });
  q('.snapshot').onclick = () => run(async () => {
    if (!data?.snapshotUrl) throw new Error('Сначала запустите трансляцию');
    const url = new URL(data.snapshotUrl); url.searchParams.set('second', q('.second').value);
    const opened = generation;
    const blob = await (await request(url)).blob();
    if (opened !== generation || !dialog.open) return;
    if (imageUrl) URL.revokeObjectURL(imageUrl);
    imageUrl = URL.createObjectURL(blob);
    q('.jpeg').src = imageUrl; q('.jpeg').hidden = false;
    q('.download').href = imageUrl; q('.download').download = `camera-${id}.jpg`; q('.download').hidden = false;
  });
  q('.upload').onclick = () => run(async () => {
    const file = q('.file').files[0];
    if (!file) throw new Error('Выберите MP4');
    const opened = generation;
    const form = new FormData(); form.append('file', file);
    await request(`api/integrations/cameras/${id}/video`, {method: 'POST', body: form});
    if (opened === generation) await action('status');
  });
  q('.network').onclick = () => run(async () => {
    const opened = generation;
    await request(`api/integrations/cameras/${id}/video`, {method: 'DELETE'});
    if (opened === generation) await action('status');
  });
})();
