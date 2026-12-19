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
  const keep = $('#hub-keep');
  const keepGoal = $('input', keep);
  category.onchange = () => { $('#hub-independent').hidden = Boolean(category.value); };

  function effect(status) {
    if (status === 'draft') return '加入时会同时确认今天的整份草稿';
    if (status === 'submitted') return '更改清单后需要重新提交';
    if (status === 'new') return '将创建今天的清单';
    return '';
  }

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
    keepGoal.disabled = on;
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
    category.replaceChildren(new Option('独立学习', ''),
      ...choices.map(key => new Option(categoryMeta(key).title, key)));
    category.value = choices.includes(item.category) ? item.category : '';
    $('#hub-bridge-title').textContent = canStart ? '准备执行' : '加入今日清单';
    $('#hub-bridge-item-title').textContent = item.title;
    category.onchange();
    $('#hub-period').textContent = item.scheduled_date + '　' + (item.slot_label || (item.slot * 2 - 1) + '–' + item.slot * 2) + ' 节';
    keep.hidden = !item.task_id || (item.current_goal || '') === (item.goal || '');
    keepGoal.checked = true;
    $('span', keep).textContent = '沿用今日目标　' + (item.current_goal || '未设置');
    const note = effect(item.plan_status);
    $('#hub-effect').hidden = !note;
    $('#hub-effect').textContent = note;
    $('#hub-bridge-switch-note').textContent = active?.task_title
      ? '开始后将从「' + active.task_title + '」切换到「' + item.title + '」' : '开始后将切换当前计时';
    goal.textContent = item.goal || '';
    goal.hidden = !item.goal;
    $('#hub-bridge-early').hidden = item.scheduled_date <= date;
    $('#hub-bridge-switch-note').hidden = !canStart || !active
      || (item.task_id === active.task_id && active.segment_kind === 'effective');
    error.hidden = true;
    start.hidden = !canStart;
    add.textContent = canStart ? '仅加入今日清单' : '加入今日清单';
    if (item.plan_status === 'draft') add.textContent = '确认草稿并加入';
    if (item.task_id) add.textContent = '仅更新清单';
    add.className = canStart ? 'ghost-button' : 'primary';
    setBusy(false);
    if (!item.task_id && item.remaining === 0) {
      error.textContent = '今日清单已满，请先腾出位置';
      error.hidden = false;
      start.disabled = add.disabled = true;
    }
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
      const chosen = selection(item, category.value);
      if (!keep.hidden && keepGoal.checked) chosen.goal = item.current_goal || null;
      const result = await submit(send, { date, mode, expected_status: item.plan_status, items: [chosen] });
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
      toast('这份周安排已过期或不完整');
      return;
    }
    const { date, active, ...state } = await api('/api/hub/context?hub_item_id=' + item.hub_item_id);
    if (item.scheduled_date < date) {
      removeTransferQuery();
      toast('这份周安排已过期');
      return;
    }
    const timerCheck = $('#timer-check-dialog');
    while (timerCheck?.open) {
      await new Promise(resolve => timerCheck.addEventListener('close', resolve, { once: true }));
    }
    show({ ...options, item: { ...item, ...state }, date, active, canStart: true, closed: removeTransferQuery });
  }

  function schedule({ selectedDate, saved, canImport }) {
    const section = $('#hub-schedule');
    const list = $('#hub-schedule-list');
    const all = $('#hub-import-all');
    const bulkSubmit = submitter();
    let rows = [];
    let sequence = 0;
    let suspended = false;
    let importing = false;

    const retry = $('#hub-retry');
    let unavailable = false;
    let context = {};
    retry.onclick = () => load(selectedDate());

    function groups() {
      const grouped = new Map();
      for (const row of rows) {
        if (!grouped.has(row.hub_item_id)) grouped.set(row.hub_item_id, []);
        grouped.get(row.hub_item_id).push(row);
      }
      return Array.from(grouped.values());
    }

    function pendingItems() {
      return groups().map(group => group.find(row => !row.done && !row.task_id)).filter(Boolean);
    }

    function visibility() {
      const hidden = suspended || selectedDate() !== todayIso();
      section.hidden = hidden || rows.length === 0;
      retry.hidden = hidden || !unavailable;
    }

    function render() {
      visibility();
      const grouped = groups();
      $('#hub-schedule-count').textContent = grouped.length + ' 项';
      list.replaceChildren(...grouped.map(group => {
        const item = group.find(row => !row.done) || group[0];
        const row = document.createElement('li');
        const slot = document.createElement('span');
        const title = document.createElement('strong');
        slot.className = 'muted hub-schedule-slot';
        slot.textContent = group.length > 1 ? group.length + ' 个时段' : item.slot_label + ' 节';
        title.textContent = item.title;
        row.append(slot, title);
        if (item.task_id) {
          const added = document.createElement('span');
          added.className = 'muted hub-added';
          added.textContent = '已加入';
          row.append(added);
        } else {
          const action = document.createElement('button');
          action.className = 'ghost-button';
          action.type = 'button';
          action.disabled = importing;
          action.textContent = item.done ? '仍加入' : '加入';
          action.setAttribute('aria-label', action.textContent + ' ' + item.title);
          action.onclick = () => canImport() && show({ item: { ...item, ...context }, date: selectedDate(), canStart: false, send: api, saved: acceptImport });
          row.append(action);
        }
        if (group.length > 1 || item.done || item.goal) {
          const info = document.createElement('div');
          info.className = 'hub-periods muted';
          for (const period of group) {
            const line = document.createElement('div');
            line.textContent = [
              group.length > 1 && period.slot_label + ' 节',
              period.goal, period.done && '该时段已完成',
              !item.task_id && !item.done && group.length > 1 && period === item && '默认加入',
            ].filter(Boolean).join('　');
            info.append(line);
          }
          row.append(info);
        }
        return row;
      }));
      const count = pendingItems().length;
      all.hidden = !count;
      all.disabled = importing || count > context.remaining;
      all.textContent = count > context.remaining ? '还可加入 ' + context.remaining + ' 项，请逐项选择' : '全部加入（' + count + ' 项）';
    }

    function acceptImport(result) {
      if (result.date !== selectedDate()) return;
      const tasks = new Map(result.tasks.map(task => [task.hub_item_id, task.id]));
      rows = rows.map(row => ({ ...row, task_id: tasks.get(row.hub_item_id) }));
      context.plan_status = result.plan.status;
      context.remaining = result.hub_remaining;
      saved(result);
      render();
      toast('已加入今日清单');
    }

    all.onclick = async () => {
      const date = selectedDate();
      if (importing || date !== todayIso() || !canImport()) return;
      const items = pendingItems();
      if (!items.length || items.length > context.remaining) return;
      importing = true;
      const current = sequence;
      render();
      try {
        const note = effect(context.plan_status);
        if (note && !await confirmAction(note, { title: '加入 ' + items.length + ' 项安排？', confirmLabel: '确认加入' })) return;
        if (current !== sequence || date !== selectedDate()) return;
        acceptImport(await bulkSubmit(api, {
          date, mode: 'add', expected_status: context.plan_status, items: items.map(item => selection(item, item.category)),
        }));
      } catch (cause) {
        toast(cause.message);
      } finally {
        importing = false;
        render();
      }
    };

    async function load(date) {
      const current = ++sequence;
      rows = [];
      unavailable = false;
      section.open = false;
      render();
      if (date !== todayIso()) return;
      try {
        const result = await api('/api/hub/schedule');
        if (current !== sequence || result.date !== selectedDate()) return;
        context = { remaining: result.remaining, plan_status: result.plan_status };
        rows = result.items;
        unavailable = result.unavailable;
      } catch {
        if (current !== sequence) return;
        unavailable = true;
      }
      render();
    }

    return { load, suspend(value) { suspended = value; visibility(); } };
  }

  return { openExecutionImport, schedule };
})();
