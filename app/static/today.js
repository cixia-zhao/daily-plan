/* 今天页：晨间目标录入、计划草稿微调、航线切换与独立清单。 */
if (page === 'today') {
  const ROUTE_SLOT_COUNT = 5;
  const SUB_CATEGORY_SHORT_LABELS = {
    计算机网络: '计网',
    操作系统: 'OS',
    计算机组成原理: '计组',
  };

  const dateInput = $('#plan-date');
  const dateButton = $('#plan-date-button');
  const todayButton = $('#plan-jump-today');
  const requestedDate = new URLSearchParams(location.search).get('date');
  dateInput.value = PlanUI.validDate(requestedDate) ? requestedDate : todayIso();
  renderPlanDate();

  let currentPlan = null;
  const fromExecution = new URLSearchParams(location.search).get('view')==='plan' &&
    document.referrer.startsWith(location.origin+'/execute');
  function revisiting(plan=currentPlan){
    return plan && plan.status!=='draft' && plan.date===todayIso();
  }
  const mini = $('#plan-mini'), stopMini = $('button',mini);
  let timer, timerRequest = 0;
  function resetTimer(){
    ++timerRequest;
    timer = null;
    mini.hidden = true;
  }
  function elapsed(){
    return timer.active.seconds + Math.floor((performance.now()-timer.at)/1000);
  }
  function tickMini(){
    if(!timer)return;
    if(!revisiting()||timer.day!==dateInput.value)return resetTimer();
    const seconds=timer.previous+(timer.active.focus_group_id&&!timer.active.included?0:elapsed());
    $('time',mini).textContent=[Math.floor(seconds/3600),Math.floor(seconds/60)%60,seconds%60].map(n=>String(n).padStart(2,'0')).join(':');
  }
  async function syncMini(){
    if(!revisiting() || currentPlan.date!==dateInput.value)return resetTimer();
    if(document.hidden||stopMini.disabled)return;
    const day=currentPlan.date, seq=++timerRequest;
    try{
      const state=await api('/api/daily-execution/'+day);
      if(seq!==timerRequest||dateInput.value!==day)return;
      const active=state.active_segment;
      if(!active)return resetTimer();
      const previous=active.focus_group_id?state.segments.reduce((sum,s)=>
        s.id!==active.id && s.focus_group_id===active.focus_group_id && s.segment_kind==='effective' && s.included ? sum+s.seconds : sum,0):0;
      timer={day,active,previous,at:performance.now()};
      $('strong',mini).textContent=active.task_title;
      mini.hidden=false;
      tickMini();
    }catch{if(seq===timerRequest&&timer)$('strong',mini).textContent='待同步 · '+timer.active.task_title;}
  }
  stopMini.onclick=async()=>{
    if(!timer||timer.day!==todayIso()||timer.day!==dateInput.value)return;
    const {day,active}=timer;
    stopMini.disabled=true;
    ++timerRequest;
    try{
      await api('/api/daily-execution/'+day+'/stop',{method:'POST',body:JSON.stringify({
        segment_id:active.id,started_at:active.started_at,elapsed_seconds:elapsed()
      })});
      resetTimer();
      toast('本段计时已停止');
    }catch(e){toast(e.message);}
    finally{stopMini.disabled=false;syncMini();}
  };
  setInterval(tickMini,1000);
  setInterval(syncMini,15000);
  document.addEventListener('visibilitychange',syncMini);
  window.addEventListener('pageshow',e=>{if(e.persisted)syncMini();});
  let swapSourceId = null;
  let targetEditState = null;
  let targetEditBusy = false;
  let planLoadSequence = 0;
  let savedDraft = null;
  const hubSchedule = window.PlanHubBridge?.schedule({
    selectedDate: () => dateInput.value,
    canImport() {
      if (currentPlan?.status !== 'draft' || JSON.stringify(taskPayload()) === savedDraft) return true;
      toast('请先保存修改过的草稿，再加入周安排');
      return false;
    },
    saved(result) {
      planLoadSequence++;
      invalidateCalendarMonth(result.date);
      renderPlan(result.plan);
    },
  });

  function renderPlanDate() {
    const date = dateInput.value;
    renderPlanDateButton(date);
    const moveFocus = date === todayIso() && document.activeElement === todayButton;
    todayButton.hidden = date === todayIso();
    if (moveFocus) dateButton.focus({ preventScroll: true });
    $('#reset-day').setAttribute('aria-label', `重置 ${formatDateLabel(date)} 的数据`);
  }

  function upcomingSundayIso(fromDate) {
    const anchor = new Date(`${fromDate}T12:00:00+08:00`);
    const offset = (7 - anchor.getDay()) % 7 || 7;
    return shiftDays(fromDate, offset);
  }

  function setTodayStage(stage) {
    hubSchedule?.suspend(Boolean(targetEditState));
    const checkinStage = $('#today-checkin-stage');
    const reviewStage = $('#today-review-stage');
    const showingReview = stage === 'review';
    if (!showingReview) $('#morning-light').append($('#light-list'));
    checkinStage.classList.toggle('hidden', showingReview);
    reviewStage.classList.toggle('hidden', !showingReview);
    document.body.classList.toggle('today-list-stage', showingReview);
    $('#adjust-checkin').classList.toggle('hidden', !showingReview || currentPlan?.status !== 'draft');
    $('#today-page-title').textContent = targetEditState ? '修改目标时长' : '计划';
    if (showingReview) window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  const taskById = id => currentPlan?.tasks.find(task => String(task.id) === String(id));

  function draftTasksFromDom() {
    if (!currentPlan || currentPlan.status !== 'draft') return currentPlan?.tasks || [];
    return $$('.task-card[data-task-id]').map(card => {
      const original = taskById(card.dataset.taskId);
      const activeTab = $('.sub-category-tabs .active', card);
      return {
        ...original,
        title: $('.title-input', card)?.value || original.title,
        estimated_minutes: Number($('.minutes-input', card)?.value ?? original.estimated_minutes),
        completion_criteria: $('.criteria-input', card)?.value ?? original.completion_criteria,
        sub_category: activeTab?.dataset.val || original.sub_category,
        task_type: original.task_type,
        is_sub: Boolean(card.closest('#sub-route-list')),
      };
    });
  }

  function syncDraftFromDom() {
    if (!currentPlan || currentPlan.status !== 'draft') return;
    currentPlan.tasks = draftTasksFromDom();
  }

  function currentEstimatedMinutes() {
    const tasks = currentPlan?.status === 'draft' ? draftTasksFromDom() : currentPlan?.tasks || [];
    return tasks.reduce((sum, task) => sum + Number(task.estimated_minutes || 0), 0);
  }

  function updateTimeSummary() {
    const summary = $('#time-summary');
    if (!currentPlan) {
      summary.classList.add('hidden');
      return;
    }
    summary.classList.remove('hidden');
    const inputs=$$('#main-route-list .minutes-input');
    const total = revisiting()?inputs.reduce((sum,n)=>sum+Number(n.value),0):currentEstimatedMinutes();
    summary.textContent = `计划合计 ${total} 分`;
    const display = $('#plan-total-display');
    if (display) display.innerHTML = `${total} <small>分钟</small>`;
    $('#plan-main-count').textContent = `${revisiting()?inputs.filter(n=>Number(n.value)>0).length:currentPlan.tasks.filter(task => !task.is_sub).length} 项主要安排`;
  }

  function taskPayload() {
    return draftTasksFromDom().map(task => ({
      id: task.id,
      title: task.title,
      category: task.category,
      estimated_minutes: task.estimated_minutes,
      priority: task.priority,
      completion_criteria: task.completion_criteria,
      reason: task.reason || '',
      source: task.source || 'rule',
      task_type: task.task_type,
      is_sub: task.is_sub ? 1 : 0,
      sub_category: task.sub_category || null,
    }));
  }

  function renderSubmitButton(plan) {
    const button = $('#open-execution-desk');
    if (plan.status === 'draft') {
      button.classList.add('hidden');
    } else {
      button.className = 'primary btn-submit';
      button.disabled = false;
      button.textContent = dateInput.value === todayIso() ? '开始执行' : '查看当日执行记录';
    }
  }

  function subCategoryTabs(task) {
    const values = categoryMeta(task.category).sub_categories || [];
    if (!values.length) return '';
    return `<div class="sub-category-tabs" data-task-id="${task.id}">${values.map(value =>
      `<button type="button" class="tab-btn ${task.sub_category === value ? 'active' : ''}" data-val="${esc(value)}">${esc(SUB_CATEGORY_SHORT_LABELS[value] || value)}</button>`
    ).join('')}</div>`;
  }

  function taskControls(task, index, routeLength) {
    if (currentPlan.status !== 'draft') return '';
    return `<div class="task-controls">
      <button type="button" class="ui-icon-button order-button move-up" ${index === 0 ? 'disabled' : ''} aria-label="上移" title="上移">${uiIcon('up')}</button>
      <button type="button" class="ui-icon-button order-button move-down" ${index === routeLength - 1 ? 'disabled' : ''} aria-label="下移" title="下移">${uiIcon('down')}</button>
      <button type="button" class="ghost-button route-swap-button" data-id="${task.id}">调整航线</button>
      <button type="button" class="ui-icon-button delete-task" aria-label="删除任务" title="删除任务">${uiIcon('close')}</button>
    </div>`;
  }

  function renderTask(task, index, routeLength) {
    if(currentPlan.status!=='draft'){
      const adjust=revisiting()&&!task.is_sub;
      const value=adjust?`<label class="minutes-label"><input class="minutes-input" data-goal-category="${esc(task.category)}" aria-label="${esc(task.title)}目标分钟" type="number" min="0" max="720" required value="${task.estimated_minutes}"> 分钟</label>`:
        `<span>计划 ${task.estimated_minutes} 分　有效 ${task.actual_minutes || 0} 分</span>`;
      return `<article class="task-card task-archive-card task-text-only revision-row" data-task-id="${task.id}">
        <div class="task-content"><h3 class="task-archive-title">${esc(task.title)}</h3><div class="task-meta task-paper-tags">${value}</div></div>
        ${adjust?'<button type="button" class="clear-target" aria-label="取消安排 '+esc(task.title)+'">'+uiIcon('close')+'</button>':''}</article>`;
    }
    const isSub=Boolean(task.is_sub);
    const timeBlock=isSub?'<span class="execution-locked">确认后记录实际时间</span>':
      `<label class="minutes-label"><input class="minutes-input" data-goal-category="${esc(task.category)}" aria-label="${esc(task.title)}目标分钟" type="number" min="0" max="720" step="15" value="${task.estimated_minutes}"> 分钟</label>`;
    const titleBlock=`<input class="task-archive-title title-input" type="text" aria-label="${esc(task.title)}名称" value="${esc(task.title)}">`;
    const criteriaBlock=isSub?'':`<input class="task-archive-note criteria-input" type="text" value="${esc(task.completion_criteria)}" placeholder="完成标准">`;
    const editor = `<dialog class="task-edit-dialog" aria-label="${esc(task.title)}设置">
      <div class="task-edit-heading"><h3>项目设置</h3><button type="button" class="ui-icon-button ui-icon-button-close task-edit-close" aria-label="完成并关闭" title="完成">${uiIcon('close')}</button></div>
      ${subCategoryTabs(task)}
      ${criteriaBlock}
      ${taskControls(task, index, routeLength)}
    </dialog>`;
    return `<article class="task-card task-archive-card task-text-only ${isSub ? 'sub-route-task' : 'main-route-task'} ${task.completed ? 'completed' : ''}" data-task-id="${task.id}" data-category="${esc(task.category)}">
      <div class="task-content"><div class="task-name-group"><div class="task-title-row">${titleBlock}</div></div>
        <div class="task-meta task-paper-tags">${timeBlock}</div>
      </div>
      <button type="button" class="task-edit-open" aria-label="${esc(task.title)}设置" title="项目设置"><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/></svg></button>
      <button type="button" class="route-target hidden" data-id="${task.id}">与此项交换</button>
      ${editor}
    </article>`;
  }

  function renderPlaceholder(isSub) {
    return `<article class="route-placeholder" data-route="${isSub ? 'sub' : 'main'}">
      <button type="button" class="placeholder-target" disabled>空位</button>
    </article>`;
  }

  function renderRoute(list, tasks, isSub) {
    const slots = tasks.map((task, index) => renderTask(task, index, tasks.length));
    while (slots.length < ROUTE_SLOT_COUNT) slots.push(renderPlaceholder(isSub));
    list.innerHTML = slots.join('');
  }

  function renderPlan(plan) {
    const fromServer = plan !== currentPlan;
    targetEditState = null;
    configureTargetForm(false);
    currentPlan = plan;
    swapSourceId = null;
    setTodayStage('review');
    $('#sub-route-details').open = true;
    selectPlanRoute('main');
    syncMini();
    $('#plan-back').hidden=!revisiting(plan);
    renderSubmitButton(plan);
    $('#draft-actions').classList.remove('hidden');
    $('#save-draft').classList.toggle('hidden', plan.status !== 'draft');
    $('#approve-plan').classList.toggle('hidden', plan.status !== 'draft');
    $('#degraded-notice').classList.toggle('hidden', !plan.degraded_reason);

    const mainTasks = plan.tasks.filter(task => !task.is_sub);
    const subTasks = plan.tasks.filter(task => task.is_sub);
    $('#sub-route-count').textContent = `${subTasks.length} 项`;
    $('#compact-sub-count').textContent = `${subTasks.length} 项`;
    renderRoute($('#main-route-list'), mainTasks, false);
    renderRoute($('#sub-route-list'), subTasks, true);
    bindTaskEvents();
    if (fromServer) savedDraft = plan.status === 'draft' ? JSON.stringify(taskPayload()) : null;
    updateTimeSummary();
  }

  function selectPlanRoute(route) {
    const previous = $('#plan-section').dataset.route;
    $('#plan-section').dataset.route = route;
    $('#plan-light').hidden = route !== 'light';
    if (route === 'light') $('#plan-light').append($('#light-list'));
    $$('.plan-route-tab').forEach(button => {
      const selected = button.dataset.route === route;
      button.classList.toggle('active', selected);
      button.setAttribute('aria-pressed', String(selected));
    });
    PlanUI.indicator($('.plan-route-tabs'), '[aria-pressed=true]', '.plan-tab-indicator');
    if (previous && previous !== route) PlanUI.enter($('#plan-section .columns-layout'), route === 'sub' ? 1 : -1);
  }
  const planTabs = $('.plan-route-tabs');
  if (planTabs) {
    const line = document.createElement('span');
    line.className = 'plan-tab-indicator surface-tab-indicator';
    planTabs.append(line);
    new ResizeObserver(() => PlanUI.indicator(planTabs, '[aria-pressed=true]', '.plan-tab-indicator')).observe(planTabs);
  }
  $$('.plan-route-tab').forEach(button => { button.onclick = () => selectPlanRoute(button.dataset.route); });

  function markPlanDirtyAfterSubmission() {
    if (currentPlan?.status === 'submitted') {
      currentPlan.status = 'approved';
      renderSubmitButton(currentPlan);
    }
  }

  function cancelSwap() {
    swapSourceId = null;
    $$('.swap-source').forEach(card => card.classList.remove('swap-source'));
    $$('.route-target').forEach(button => button.classList.add('hidden'));
    $$('.placeholder-target').forEach(button => { button.disabled = true; button.textContent = '空位'; });
  }

  function beginSwap(sourceId) {
    if (String(swapSourceId) === String(sourceId)) {
      cancelSwap();
      return;
    }
    cancelSwap();
    swapSourceId = sourceId;
    const sourceCard = $(`.task-card[data-task-id="${sourceId}"]`);
    const sourceIsSub = Boolean(sourceCard.closest('#sub-route-list'));
    sourceCard.classList.add('swap-source');
    $('.task-edit-dialog', sourceCard)?.close();
    selectPlanRoute(sourceIsSub ? 'main' : 'sub');
    $$('.task-card[data-task-id]', sourceIsSub ? $('#main-route-list') : $('#sub-route-list')).forEach(card => {
      $('.route-target', card)?.classList.remove('hidden');
    });
    $$('.placeholder-target', sourceIsSub ? $('#main-route-list') : $('#sub-route-list')).forEach(button => {
      button.disabled = false;
      button.textContent = '交换到这里';
    });
  }

  function completeSwap(targetId, targetIsSub) {
    syncDraftFromDom();
    const source = taskById(swapSourceId);
    const sourceIsSub = Boolean(source.is_sub);
    const sourceTasks = currentPlan.tasks.filter(task => Boolean(task.is_sub) === sourceIsSub);
    const targetTasks = currentPlan.tasks.filter(task => Boolean(task.is_sub) === targetIsSub);
    const sourceIndex = sourceTasks.findIndex(task => task.id === source.id);
    sourceTasks.splice(sourceIndex, 1);

    if (targetId === null) {
      source.is_sub = targetIsSub;
      if (!source.is_sub && source.estimated_minutes === 0) source.estimated_minutes = 30;
      targetTasks.push(source);
    } else {
      const targetIndex = targetTasks.findIndex(task => String(task.id) === String(targetId));
      const target = targetTasks[targetIndex];
      source.is_sub = targetIsSub;
      target.is_sub = sourceIsSub;
      if (!source.is_sub && source.estimated_minutes === 0) source.estimated_minutes = 30;
      if (!target.is_sub && target.estimated_minutes === 0) target.estimated_minutes = 30;
      targetTasks[targetIndex] = source;
      sourceTasks.splice(sourceIndex, 0, target);
    }
    currentPlan.tasks = sourceIsSub ? [...targetTasks, ...sourceTasks] : [...sourceTasks, ...targetTasks];
    renderPlan(currentPlan);
  }

  function moveWithinRoute(taskId, direction) {
    syncDraftFromDom();
    const task = taskById(taskId);
    const routeTasks = currentPlan.tasks.filter(item => Boolean(item.is_sub) === Boolean(task.is_sub));
    const otherTasks = currentPlan.tasks.filter(item => Boolean(item.is_sub) !== Boolean(task.is_sub));
    const index = routeTasks.findIndex(item => item.id === task.id);
    const nextIndex = index + direction;
    if (nextIndex < 0 || nextIndex >= routeTasks.length) return;
    [routeTasks[index], routeTasks[nextIndex]] = [routeTasks[nextIndex], routeTasks[index]];
    currentPlan.tasks = task.is_sub ? [...otherTasks, ...routeTasks] : [...routeTasks, ...otherTasks];
    renderPlan(currentPlan);
  }

  function bindTaskEvents() {
    if(!revisiting())bindGoalSuggestions($$('#plan-section .minutes-input'));
    $$('.task-edit-dialog').forEach(dialog => bindDialogBackdropClose(dialog));
    $$('.task-edit-open').forEach(button => {
      button.onclick = () => $('.task-edit-dialog', button.closest('.task-card')).showModal();
    });
    $$('.task-edit-close').forEach(button => {
      button.onclick = () => button.closest('dialog').close();
    });

    $$('.sub-category-tabs button').forEach(button => {
      button.onclick = async () => {
        const container = button.closest('.sub-category-tabs');
        const card = button.closest('.task-card');
        $$('button', container).forEach(item => item.classList.remove('active'));
        button.classList.add('active');
        if (currentPlan.status !== 'draft') {
          try {
            await api(`/api/tasks/${card.dataset.taskId}`, {
              method: 'PATCH',
              body: JSON.stringify({ sub_category: button.dataset.val }),
            });
            markPlanDirtyAfterSubmission();
          } catch (error) {
            toast(error.message);
          }
        }
      };
    });

    $$('.route-swap-button').forEach(button => { button.onclick = () => beginSwap(button.dataset.id); });
    $$('.route-target').forEach(button => {
      button.onclick = () => {
        const targetCard = button.closest('.task-card');
        completeSwap(targetCard.dataset.taskId, Boolean(targetCard.closest('#sub-route-list')));
      };
    });
    $$('.placeholder-target').forEach(button => {
      button.onclick = () => {
        completeSwap(null, button.closest('#sub-route-list') !== null);
      };
    });
    $$('.move-up').forEach(button => {
      button.onclick = () => moveWithinRoute(button.closest('.task-card').dataset.taskId, -1);
    });
    $$('.move-down').forEach(button => {
      button.onclick = () => moveWithinRoute(button.closest('.task-card').dataset.taskId, 1);
    });
    $$('.delete-task').forEach(button => {
      button.onclick = () => {
        syncDraftFromDom();
        const id = button.closest('.task-card').dataset.taskId;
        currentPlan.tasks = currentPlan.tasks.filter(task => String(task.id) !== String(id));
        renderPlan(currentPlan);
      };
    });
    $$('.clear-target').forEach(b=>b.onclick=()=>{
      const input=$('.minutes-input',b.closest('.task-card'));
      input.value=0;updateTimeSummary();input.focus();
    });
    $$('.minutes-input').forEach(input => { input.oninput = () => updateTimeSummary(); });

  }

  let targetHistory = {};
  let targetHistorySequence = 0;
  let goalSuggestionInput = null;
  let goalSuggestionPanel = null;
  const boundGoalInputs = new WeakSet();

  function closeGoalSuggestions() {
    if (goalSuggestionInput) goalSuggestionInput.setAttribute('aria-expanded', 'false');
    goalSuggestionPanel?.remove();
    goalSuggestionPanel = null;
    goalSuggestionInput = null;
  }

  function positionGoalSuggestions() {
    if (!goalSuggestionInput?.isConnected || !goalSuggestionPanel) {
      closeGoalSuggestions();
      return;
    }
    const box = goalSuggestionInput.getBoundingClientRect();
    const viewport = window.visualViewport;
    const top = viewport?.offsetTop || 0;
    const left = viewport?.offsetLeft || 0;
    const width = viewport?.width || innerWidth;
    const height = viewport?.height || innerHeight;
    goalSuggestionPanel.style.width = `${Math.min(296, width - 24)}px`;
    goalSuggestionPanel.style.maxHeight = `${Math.max(80, Math.min(260, height - 24))}px`;
    const panelHeight = goalSuggestionPanel.getBoundingClientRect().height;
    goalSuggestionPanel.style.left = `${Math.max(left + 12, Math.min(box.left, left + width - goalSuggestionPanel.offsetWidth - 12))}px`;
    const submit = $(goalSuggestionInput.closest('#plan-section') ? '#approve-plan' : '#checkin-form [type=submit]')?.getBoundingClientRect();
    const coversSubmit = submit && box.bottom + 6 < submit.bottom && box.bottom + panelHeight + 6 > submit.top;
    goalSuggestionPanel.style.top = `${box.bottom + panelHeight + 8 <= top + height - 12 && !coversSubmit ? box.bottom + 6 : Math.max(top + 12, box.top - panelHeight - 6)}px`;
  }

  function showGoalSuggestions(input) {
    if (input.disabled) return;
    closeGoalSuggestions();
    goalSuggestionInput = input;
    const category = input.dataset.targetCategory || input.dataset.goalCategory;
    const meta = categoryMeta(category);
    const common = meta.common_minutes?.length ? meta.common_minutes : [30, 60, 90, 120];
    const recent = (targetHistory[category] || []).filter(value => !common.includes(value));
    const group = (title, values) => values.length
      ? `<p>${title}</p><div class="target-suggestion-options">${values.map(value => `<button type="button" data-goal-minutes="${value}">${value}</button>`).join('')}</div>`
      : '';
    const panel = document.createElement('div');
    panel.id = 'target-suggestions';
    panel.className = 'target-suggestions';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-label', `${meta.title}目标分钟候选`);
    panel.innerHTML = group('常用分钟', common) + group('最近用过', recent);
    goalSuggestionPanel = panel;
    input.setAttribute('aria-controls', panel.id);
    input.setAttribute('aria-expanded', 'true');
    $$('button', panel).forEach(button => {
      button.onclick = () => {
        input.value = button.dataset.goalMinutes;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
        input.focus({ preventScroll: true });
        closeGoalSuggestions();
      };
    });
    panel.onkeydown = event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        input.focus({ preventScroll: true });
        closeGoalSuggestions();
      }
    };
    document.body.appendChild(panel);
    positionGoalSuggestions();
  }

  function bindGoalSuggestions(inputs) {
    inputs.forEach(input => {
      if (boundGoalInputs.has(input)) return;
      boundGoalInputs.add(input);
      input.step = '15';
      input.setAttribute('aria-haspopup', 'dialog');
      input.setAttribute('aria-expanded', 'false');
      input.addEventListener('focus', () => showGoalSuggestions(input));
      input.addEventListener('click', () => { if (goalSuggestionInput !== input) showGoalSuggestions(input); });
      input.addEventListener('input', () => input.setCustomValidity(''));
      input.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
          closeGoalSuggestions();
          return;
        }
        if (event.altKey && event.key === 'ArrowDown') {
          event.preventDefault();
          goalSuggestionPanel?.querySelector('button')?.focus();
          return;
        }
        if (['ArrowUp', 'ArrowDown'].includes(event.key)) {
          event.preventDefault();
          input.value = Math.max(0, Math.min(720, Number(input.value || 0) + (event.key === 'ArrowUp' ? 15 : -15)));
          input.dispatchEvent(new Event('input', { bubbles: true }));
          input.dispatchEvent(new Event('change', { bubbles: true }));
        }
      });
    });
  }

  async function loadTargetHistory() {
    const target = dateInput.value;
    const sequence = ++targetHistorySequence;
    targetHistory = {};
    closeGoalSuggestions();
    try {
      const result = await api(`/api/target-suggestions?before_date=${encodeURIComponent(target)}`);
      if (sequence === targetHistorySequence && target === dateInput.value) targetHistory = result.categories;
    } catch {
      /* 候选历史读取失败仍保留常用值与手动输入。 */
    }
  }

  document.addEventListener('pointerdown', event => {
    if (goalSuggestionPanel && !goalSuggestionPanel.contains(event.target) && event.target !== goalSuggestionInput) {
      closeGoalSuggestions();
    }
  });
  document.addEventListener('focusin', event => {
    if (goalSuggestionPanel && !goalSuggestionPanel.contains(event.target) && event.target !== goalSuggestionInput) {
      closeGoalSuggestions();
    }
  });
  window.addEventListener('resize', positionGoalSuggestions);
  window.addEventListener('scroll', positionGoalSuggestions, { capture: true, passive: true });
  window.visualViewport?.addEventListener('resize', positionGoalSuggestions);

  function validateMorningTargets() {
    for (const input of $$('[data-target-category]')) {
      input.setCustomValidity('');
      if (input.value === '' || !Number.isInteger(Number(input.value)) || Number(input.value) < 0 || Number(input.value) > 720) {
        input.setCustomValidity('请输入0～720的整数分钟。');
        input.reportValidity();
        return false;
      }
    }
    return true;
  }

  function configureTargetForm(editing) {
    $('#target-edit-note').hidden = !editing;
    $('#cancel-target-edit').hidden = !editing;
    $('#checkin-submit > span').textContent = editing ? '保存并返回清单' : '生成草稿';
    $('#checkin-submit .checkin-next').hidden = editing;
    $('#morning-energy-field').hidden = editing || !settings?.show_energy_selector;
    $('#morning-day-type-field').hidden = editing || !settings?.show_day_type_selector;
    $('#target-edit-error').hidden = true;
    $('#target-edit-error').textContent = '';
    $('#checkin-form').classList.toggle('editing-targets', editing);
  }

  function renderMorningTargets(tasks = null) {
    const fields = tasks || (settings.main_project_categories || [])
      .map(category => ({
        category,
        title: categoryMeta(category).title,
        estimated_minutes: settings.draft_main_minutes_by_category?.[category] || 0,
      }));
    $('#morning-targets').innerHTML = fields.map(task => `<label><span class="target-field-label">${esc(task.title)}<small>分钟</small></span><input type="number" min="0" max="720" step="15" required aria-label="${esc(task.title)}目标分钟" data-target-category="${esc(task.category)}" ${task.id ? `data-target-task-id="${Number(task.id)}"` : ''} value="${Number(task.estimated_minutes)}"></label>`).join('');
    const update = () => {
      $('#morning-total').textContent = `计划合计 ${$$('[data-target-category]').reduce((sum, input) => sum + Number(input.value || 0), 0)} 分`;
    };
    $$('[data-target-category]').forEach(input => { input.oninput = update; });
    bindGoalSuggestions($$('[data-target-category]'));
    update();
  }

  function beginTargetEdit() {
    if (targetEditBusy || currentPlan?.status !== 'draft') return;
    closeGoalSuggestions();
    syncDraftFromDom();
    targetEditState = { date: dateInput.value, tasks: taskPayload() };
    configureTargetForm(true);
    renderMorningTargets(currentPlan.tasks.filter(task => !task.is_sub));
    setTodayStage('checkin');
    window.scrollTo({ top: 0, behavior: 'smooth' });
    $('#today-page-title').focus({ preventScroll: true });
    window.PlanUI?.enter($('#today-checkin-stage'), -1);
  }

  function setTargetEditBusy(busy) {
    targetEditBusy = busy;
    $('#checkin-form').setAttribute('aria-busy', String(busy));
    $$('#checkin-form input, #checkin-form select, #checkin-form button').forEach(node => { node.disabled = busy; });
    [dateButton, todayButton, $('#reset-day'), $('#restore-reset')].forEach(node => {
      if (node) node.disabled = busy;
    });
  }

  async function saveTargetEdit() {
    if (targetEditBusy || !targetEditState) return;
    const edit = targetEditState;
    const minutes = new Map($$('[data-target-task-id]').map(input => [Number(input.dataset.targetTaskId), Number(input.value)]));
    const tasks = edit.tasks.map(task => (minutes.has(task.id) ? { ...task, estimated_minutes: minutes.get(task.id) } : task));
    closeGoalSuggestions();
    $('#target-edit-error').hidden = true;
    setTargetEditBusy(true);
    $('#checkin-submit > span').textContent = '正在保存…';
    try {
      const plan = await api(`/api/daily-plans/${edit.date}`, { method: 'PUT', body: JSON.stringify({ tasks }) });
      invalidateCalendarMonth(edit.date);
      renderPlan(plan);
      $('#adjust-checkin').focus({ preventScroll: true });
      window.PlanUI?.enter($('#today-review-stage'));
      toast('目标时长已保存');
    } catch (error) {
      $('#target-edit-error').textContent = error.message;
      $('#target-edit-error').hidden = false;
    } finally {
      setTargetEditBusy(false);
      if (targetEditState) $('#checkin-submit > span').textContent = '保存并返回清单';
    }
  }

  $('#cancel-target-edit').onclick = () => {
    if (targetEditBusy) return;
    closeGoalSuggestions();
    renderPlan(currentPlan);
    $('#adjust-checkin').focus({ preventScroll: true });
    window.PlanUI?.enter($('#today-review-stage'));
  };


  async function loadPlanForDate() {
    const date = dateInput.value;
    const sequence = ++planLoadSequence;
    void hubSchedule?.load(date);
    renderPlanDate();
    PlanUI.setDate(date);
    Light.load(date);
    $('#plan-back').hidden=true;
    history.replaceState({fromExecution:fromExecution||history.state?.fromExecution}, '', `/?date=${encodeURIComponent(date)}`);
    refreshResetRecovery(null);
    loadTargetHistory();
    cancelSwap();
    targetEditState = null;
    configureTargetForm(false);
    renderMorningTargets();
    resetTimer();
    currentPlan = null;
    setTodayStage('checkin');
    $('#time-summary').classList.add('hidden');
    updateTimeSummary();
    try {
      const plan = await api(`/api/daily-plans/${date}`);
      if (sequence === planLoadSequence) { renderPlan(plan); if (Light.direct) selectPlanRoute('light'); }
    } catch (error) {
      if (sequence === planLoadSequence && error.status !== 404) toast(error.message);
    }
    if (sequence !== planLoadSequence) return;
    await refreshResetRecovery(date, async () => {
      if (date === dateInput.value) await loadPlanForDate();
    });
  }

  async function selectPlanDate(nextDate) {
    if (targetEditBusy || nextDate === dateInput.value) return;
    if (targetEditState && $$('[data-target-task-id]').some(input => Number(input.value) !== targetEditState.tasks.find(task => task.id === Number(input.dataset.targetTaskId))?.estimated_minutes)) {
      if (!await confirmAction('尚未保存的目标时长会丢弃，原清单保持不变。', { title: '放弃修改并切换日期？', confirmLabel: '放弃并切换' })) return;
    }
    dateInput.value = nextDate;
    await loadPlanForDate();
  }

  $('#reset-day').onclick = async () => {
    const date = dateInput.value;
    try {
      const result = await resetDailyDataFor(date);
      if (!result) return;
      invalidateCalendarMonth(date);
      if (date === dateInput.value) await loadPlanForDate();
      toast(result.message);
    } catch (error) {
      toast(error.message);
    }
  };


  $('#checkin-form').onsubmit = async event => {
    event.preventDefault();
    if (targetEditBusy || !validateMorningTargets()) return;
    if (targetEditState) {
      await saveTargetEdit();
      return;
    }
    closeGoalSuggestions();
    const submit = event.submitter;
    if (currentPlan?.status === 'draft') {
      const confirmed = await confirmAction('重新生成会覆盖当前未确认草稿。', { title: '重新生成草稿？', confirmLabel: '重新生成' });
      if (!confirmed) return;
    }
    submit.disabled = true;
    submit.firstElementChild.textContent = '正在生成…';
    try {
      const plan = await api('/api/daily-plans/draft', {
        method: 'POST',
        body: JSON.stringify({
          date: dateInput.value,
          energy: settings.show_energy_selector ? $('input[name=energy]:checked').value : 'normal',
          target_minutes: Object.fromEntries($$('[data-target-category]').map(input => [input.dataset.targetCategory, Number(input.value)])),
          day_type: settings.show_day_type_selector ? $('#day-type').value : 'normal',
        }),
      });
      invalidateCalendarMonth(dateInput.value);
      renderPlan(plan);
      void hubSchedule?.load(dateInput.value);
    } catch (error) {
      toast(error.message);
    } finally {
      submit.disabled = false;
      submit.firstElementChild.textContent = '生成草稿';
    }
  };

  $('#save-draft').onclick = async () => {
    try {
      renderPlan(await api(`/api/daily-plans/${dateInput.value}`, { method: 'PUT', body: JSON.stringify({ tasks: taskPayload() }) }));
      invalidateCalendarMonth(dateInput.value);
      void hubSchedule?.load(dateInput.value);
      toast('草稿已保存');
    } catch (error) {
      toast(error.message);
    }
  };

  $('#approve-plan').onclick = async () => {
    const button = $('#approve-plan');
    if (button.disabled) return;
    const targetDate = dateInput.value;
    button.disabled = true;
    $('#save-draft').disabled = true;
    try {
      await api(`/api/daily-plans/${targetDate}`, { method: 'PUT', body: JSON.stringify({ tasks: taskPayload() }) });
      await api(`/api/daily-plans/${targetDate}/approve`, { method: 'POST' });
      invalidateCalendarMonth(targetDate);
      window.location.href = `/execute?date=${encodeURIComponent(targetDate)}`;
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
      $('#save-draft').disabled = false;
    }
  };

  $('#adjust-checkin').onclick = beginTargetEdit;
  function leavePlan(){
    if(history.state?.fromExecution&&history.length>1&&revisiting())history.back();
    else location.replace('/execute?date='+encodeURIComponent(dateInput.value));
  }
  $('#plan-back').onclick=leavePlan;
  const conflict=$('#goal-conflict');
  bindDialogBackdropClose(conflict);
  $('.ui-icon-button-close',conflict).onclick=()=>conflict.close('');
  function resolveConflict(task,change,detail){
    $('#conflict-title').textContent=task.title+(detail.segment?'正在计时':'的目标已更新');
    $('p',conflict).textContent=detail.segment?'取消目标会移入今日未安排，计时继续，记录保留。':'另一处修改了同一目标，已记录的时间会保留。';
    $('[value=latest]',conflict).textContent='保留最新目标　'+detail.current+' 分钟';
    $('[value=mine]',conflict).textContent=detail.segment?'取消目标并继续计时':'使用我的修改　'+change.minutes+' 分钟';
    conflict.returnValue='';
    return new Promise(resolve=>{
      conflict.onclose=()=>resolve(conflict.returnValue);
      $$('.paper-line',conflict).forEach(b=>b.onclick=()=>conflict.close(b.value));
      conflict.showModal();
    });
  }
  $('#open-execution-desk').onclick=async event=>{
    if(!revisiting())return leavePlan();
    if(stopMini.disabled)return toast('正在停止计时，请稍候');
    const changes=[];
    for(const input of $$('#main-route-list .minutes-input')){
      if(!input.validity.valid){selectPlanRoute('main');input.reportValidity();return;}
      const id=Number(input.closest('.task-card').dataset.taskId),previous=taskById(id).estimated_minutes;
      if(input.valueAsNumber!==previous)changes.push({id,previous,minutes:input.valueAsNumber});
    }
    const plan=currentPlan;
    const button=event.currentTarget;
    button.disabled=true;
    mini.inert=true;
    $('#today-review-stage').inert=true;
    $('#today-page-header').inert=true;
    try{
      while(changes.length){
        try{
          await api('/api/daily-plans/'+plan.date+'/goals',{method:'PATCH',body:JSON.stringify({plan_id:plan.id,changes})});
          invalidateCalendarMonth(plan.date);
          break;
        }catch(error){
          const detail=error.conflict,change=changes.find(c=>c.id===detail?.id);
          if(!change||currentPlan!==plan)throw error;
          const answer=await resolveConflict(taskById(change.id),change,detail);
          if(!answer||currentPlan!==plan)return;
          if(answer==='latest')changes.splice(changes.indexOf(change),1);
          else {change.previous=detail.current;change.retain_segment=detail.segment;}
        }
      }
      if(currentPlan===plan)leavePlan();
    }catch(e){toast(e.message);}
    finally{button.disabled=false;mini.inert=false;$('#today-review-stage').inert=false;$('#today-page-header').inert=false;}
  };
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      cancelSwap();
    }
  });

  ensureSettings()
    .then(async () => {
      renderMorningTargets();
      $('#morning-energy-field').hidden = !settings.show_energy_selector;
      $('#morning-day-type-field').hidden = !settings.show_day_type_selector;
      bindSharedCalendarTrigger(dateButton, () => dateInput.value, selectPlanDate, '选择计划日期');
      dateButton.disabled = false;
      todayButton.onclick = () => location.assign('/return-today');
      await loadPlanForDate();
    })
    .catch(error => toast(error.message));
}
