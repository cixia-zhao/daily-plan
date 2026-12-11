/* One paper review for long-running and midnight-cutoff segments. */
(() => {
  const dialog = $('#timer-check-dialog');
  const notice = $('#timer-check-notice');
  const opener = $('#timer-check-open');
  const form = $('#timer-check-adjust');
  const input = $('#timer-check-time');
  const presets = $('#timer-check-presets');
  const confirm = $('#timer-check-confirm');
  const remove = $('#timer-check-delete');
  const error = $('#timer-check-error');
  let items = [];
  let item = null;
  let revision = 0;
  let requesting = false;
  let saving = false;
  let dismissed = false;
  let resolved = false;

  function updateNotice() {
    notice.hidden = items.length === 0;
    opener.textContent = items.length > 1 ? '核对计时（' + items.length + '）' : '核对计时';
  }

  function armDelete(armed) {
    remove.dataset.armed = String(armed);
    remove.textContent = armed ? '确认删除这段' : '删除误触记录';
  }

  function fill(entry, keepTime = '') {
    item = entry;
    const { started_at: start, latest_end: end, reason } = entry;
    const midnight = reason === 'midnight';
    const running = !entry.ended_at;
    const [year, month, date] = start.slice(0, 10).split('-');
    $('#timer-check-facts').textContent = `${year}年${Number(month)}月${Number(date)}日　${start.slice(11, 16)} 开始`;
    $('#timer-check-task').textContent = entry.label_name ? entry.task_title + ' / ' + entry.label_name : entry.task_title;
    $('#timer-check-reason').textContent = midnight
      ? '跨过午夜，已自动停在 23:59。'
      : running ? '已连续计时满 4 小时，还在学吗？' : '这段计时曾连续满 4 小时，请核对结束时间。';
    confirm.textContent = !midnight && running ? '还在学，确认继续' : '没问题，确认保留';
    input.min = start.slice(11);
    input.max = end.slice(11);
    input.value = keepTime;
    form.hidden = end <= start;
    presets.replaceChildren();
    for (const [minutes, label] of [[30, '+30分'], [60, '+1小时'], [120, '+2小时']]) {
      // Both strings are already Beijing local times. Use a UTC date only for arithmetic.
      const local = new Date(Date.parse(start + 'Z') + minutes * 60_000).toISOString().slice(0, 19);
      if (local > end) continue;
      const button = document.createElement('button');
      button.className = 'ghost-button';
      button.type = 'button';
      button.textContent = label;
      button.onclick = () => { input.value = local.slice(11); armDelete(false); input.focus(); };
      presets.append(button);
    }
    presets.hidden = !presets.children.length;
    armDelete(false);
  }

  function openIfReady() {
    if (dismissed || saving || !items.length || document.hidden
        || $('dialog[open], .confirm-modal:not(.hidden), .calendar-modal:not(.hidden)')) return;
    fill(items[0]);
    error.hidden = true;
    dialog.showModal();
  }

  async function refresh() {
    if (requesting || saving) return;
    requesting = true;
    const atRequest = revision;
    try {
      const result = await api('/api/timer-checks');
      if (revision !== atRequest) return;
      items = result.items;
      updateNotice();
      if (dialog.open && item) {
        const updated = items.find(entry => entry.id === item.id);
        if (!updated) dialog.close();
        else if (updated.reason !== item.reason || updated.ended_at !== item.ended_at
            || updated.started_at !== item.started_at) fill(updated, input.value);
        else input.max = updated.latest_end.slice(11);
      } else openIfReady();
    } catch {
      // The current page stays usable during a network interruption.
    } finally {
      requesting = false;
    }
  }

  async function submit(action) {
    if (saving || !item) return;
    const entry = item;
    saving = true;
    revision++;
    error.hidden = true;
    $$('button, input', dialog).forEach(node => { node.disabled = true; });
    try {
      const ended_at = action === 'correct' ? entry.started_at.slice(0, 11) + input.value : null;
      const result = await api('/api/timer-checks/' + entry.id, {
        method: 'POST',
        body: JSON.stringify({ action, reason: entry.reason, started_at: entry.started_at, expected_end: entry.ended_at, ended_at }),
      });
      items = items.filter(record => record.id !== entry.id);
      updateNotice();
      resolved = true;
      dialog.close();
      document.dispatchEvent(new CustomEvent('timer-check-resolved', { detail: result }));
      toast(action === 'correct' ? '已修正结束时间' : action === 'delete' ? '已删除这段计时' : '已确认计时');
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    } finally {
      saving = false;
      $$('button, input', dialog).forEach(node => { node.disabled = false; });
      if (dialog.open) void refresh();
    }
  }

  opener.onclick = () => { dismissed = false; openIfReady(); void refresh(); };
  $('#timer-check-later').onclick = () => { if (!saving) dialog.close(); };
  confirm.onclick = () => { armDelete(false); void submit('confirm'); };
  form.onsubmit = event => { event.preventDefault(); armDelete(false); void submit('correct'); };
  input.oninput = () => armDelete(false);
  remove.onclick = () => {
    if (remove.dataset.armed === 'true') void submit('delete');
    else armDelete(true);
  };
  bindDialogBackdropClose(dialog, () => saving);
  dialog.addEventListener('cancel', event => { if (saving) event.preventDefault(); });
  dialog.addEventListener('close', () => {
    dismissed = !resolved;
    resolved = false;
    item = null;
    openIfReady();
    if (!dialog.open && items.length) opener.focus({ preventScroll: true });
  });
  document.addEventListener('close', event => {
    if (event.target !== dialog) openIfReady();
  }, true);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) void refresh(); });
  window.addEventListener('pageshow', event => { if (event.persisted) void refresh(); });
  document.addEventListener('timer-check-due', () => { void refresh(); });
  if (page === 'execute') setInterval(() => { if (!document.hidden) void refresh(); }, 30_000);
  void refresh();
})();
