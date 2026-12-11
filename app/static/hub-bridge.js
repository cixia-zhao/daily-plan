/* Hub 事务只在用户确认后引入。今天页与执行台共用这张确认卡。 */
window.PlanHubBridge = (() => {
  const dialog = $('#hub-bridge-dialog');
  const form = $('form', dialog);
  const close = $('.ui-icon-button-close', dialog);
  const category = $('#hub-bridge-category');
  const start = $('#hub-bridge-start');
  const add = $('#hub-bridge-add');
  const error = $('#hub-bridge-error');
  const goal = $('#hub-bridge-goal');
  const transferKeys = ['hub_item_id', 'hub_block_id', 'title', 'goal', 'bucket', 'scheduled_date', 'slot'];
  let busy = false;
  let opening = null;

  function selection(item, subject) {
    return { ...Object.fromEntries(transferKeys.map(key => [key, item[key]])), category: subject || null };
  }

  function submitter() {
    let previous = '';
    let id = '';
    return (send, payload) => {
      const signature = JSON.stringify(payload);
      if (signature !== previous) {
        id = generateRequestId();
        previous = signature;
      }
      return send('/api/hub/import', { method: 'POST', body: JSON.stringify({ ...payload, request_id: id }) });
    };
  }

  function setBusy(on) {
    busy = on;
    close.disabled = start.disabled = add.disabled = on;
    category.disabled = on || Boolean(opening?.item.category_locked);
    form.setAttribute('aria-busy', String(on));
  }

  close.onclick = () => { if (!busy) dialog.close(); };
  dialog.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
  bindDialogBackdropClose(dialog, () => busy);
  dialog.addEventListener('close', () => {
    const previous = opening;
    opening = null;
    previous?.closed?.();
  });

  function show(options) {
    if (dialog.open) return;
    opening = { ...options, submit: submitter() };
    const { item, date, active, canStart } = opening;
    const choices = (settings?.main_project_categories || []).slice();
    if (item.category_locked && item.category && !choices.includes(item.category)) choices.push(item.category);
    category.replaceChildren(new Option('独立学习项（计入有效学习）', ''),
      ...choices.map(key => new Option(categoryMeta(key).title, key)));
    category.value = choices.includes(item.category) ? item.category : '';
    $('#hub-bridge-title').textContent = canStart ? '准备执行' : '引入今日清单';
    $('#hub-bridge-item-title').textContent = item.title;
    goal.textContent = item.goal || '';
    goal.hidden = !item.goal;
    $('#hub-bridge-early').hidden = item.scheduled_date <= date;
    $('#hub-bridge-switch-note').hidden = !canStart || !active
      || (item.task_id === active.task_id && active.segment_kind === 'effective');
    error.hidden = true;
    start.hidden = !canStart;
    add.textContent = canStart ? '仅加入今日清单' : '引入今日清单';
    add.className = canStart ? 'ghost-button' : 'primary';
    setBusy(false);
    dialog.showModal();
  }

  form.onsubmit = async event => {
    event.preventDefault();
    if (!opening || busy) return;
    const { item, date, send, saved, submit, canStart } = opening;
    const mode = canStart && event.submitter?.value === 'start' ? 'start' : 'add';
    setBusy(true);
    error.hidden = true;
    try {
      const result = await submit(send, { date, mode, items: [selection(item, category.value)] });
      dialog.close();
      saved(result, mode, item);
    } catch (cause) {
      error.textContent = cause.message;
      error.hidden = false;
    } finally {
      setBusy(false);
    }
  };

  function removeTransferQuery() {
    const url = new URL(location.href);
    for (const key of ['from_hub', ...transferKeys]) url.searchParams.delete(key);
    history.replaceState(history.state, '', url);
  }

  async function openExecutionImport(options) {
    const data = $('#hub-execution-item');
    if (!data) return;
    const item = JSON.parse(data.textContent);
    if (!item) {
      removeTransferQuery();
      toast('这份 Hub 安排已过期或不完整');
      return;
    }
    const { date, active, ...state } = await api('/api/hub/context?hub_item_id=' + item.hub_item_id);
    if (item.scheduled_date < date) {
      removeTransferQuery();
      toast('这份 Hub 安排已过期');
      return;
    }
    const timerCheck = $('#timer-check-dialog');
    while (timerCheck?.open) {
      await new Promise(resolve => timerCheck.addEventListener('close', resolve, { once: true }));
    }
    show({ ...options, item: { ...item, ...state }, date, active, canStart: true, closed: removeTransferQuery });
  }

  function schedule({ selectedDate, saved }) {
    const section = $('#hub-schedule');
    const list = $('#hub-schedule-list');
    const all = $('#hub-import-all');
    const bulkSubmit = submitter();
    let rows = [];
    let sequence = 0;
    let suspended = false;
    let importing = false;

    function pendingItems() {
      const pending = new Map();
      for (const row of rows) {
        if (!row.task_id && !pending.has(row.hub_item_id)) pending.set(row.hub_item_id, row);
      }
      return [...pending.values()];
    }

    function render() {
      section.hidden = suspended || selectedDate() !== todayIso() || rows.length === 0;
      $('#hub-schedule-count').textContent = rows.length + ' 项安排';
      list.replaceChildren(...rows.map(item => {
        const row = document.createElement('li');
        const slot = document.createElement('span');
        const title = document.createElement('strong');
        const action = document.createElement(item.task_id ? 'span' : 'button');
        slot.className = 'muted hub-schedule-slot';
        slot.textContent = item.slot_label + ' 节';
        title.textContent = item.title;
        if (item.task_id) {
          action.className = 'muted hub-added';
          action.textContent = '已加入';
        } else {
          action.className = 'ghost-button';
          action.type = 'button';
          action.disabled = importing;
          action.textContent = '引入';
          action.setAttribute('aria-label', '引入 ' + item.title);
          action.onclick = () => show({ item, date: selectedDate(), canStart: false, send: api, saved: acceptImport });
        }
        row.append(slot, title, action);
        return row;
      }));
      all.hidden = pendingItems().length === 0;
      all.disabled = importing;
    }

    function acceptImport(result) {
      if (result.date !== selectedDate()) return;
      const tasks = new Map(result.tasks.map(task => [task.hub_item_id, task.id]));
      rows = rows.map(row => ({ ...row, task_id: tasks.get(row.hub_item_id) }));
      saved(result);
      render();
      toast('已引入今日清单');
    }

    all.onclick = async () => {
      if (importing || selectedDate() !== todayIso()) return;
      const items = pendingItems();
      if (items.length > 15) {
        toast('当天最多 15 项活动，请选择要引入的事务');
        return;
      }
      importing = true;
      render();
      try {
        acceptImport(await bulkSubmit(api, {
          date: selectedDate(), mode: 'add', items: items.map(item => selection(item, item.category)),
        }));
      } catch (cause) {
        toast(cause.message);
      } finally {
        importing = false;
        render();
      }
    };

    return {
      async load(date) {
        const current = ++sequence;
        rows = [];
        section.open = false;
        render();
        if (date !== todayIso()) return;
        try {
          const result = await api('/api/hub/schedule');
          if (current === sequence && result.date === selectedDate()) {
            rows = result.items;
            render();
          }
        } catch {
          // The schedule is optional and the rest of the plan remains available.
        }
      },
      suspend(value) {
        suspended = value;
        section.hidden = suspended || selectedDate() !== todayIso() || rows.length === 0;
      },
    };
  }

  return { openExecutionImport, schedule };
})();
