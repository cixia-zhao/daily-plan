// 仅本机临时库：验证计时卡片项目切换、开始/暂停/停止图标控件、暂停续接与独立专注区分、以及副航线底部快捷新建航线项目（范围A）。
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const base = process.env.DAILY_PLAN_TEST_URL;
if (!base || !['127.0.0.1', 'localhost'].includes(new URL(base).hostname)) throw Error('仅本机隔离服务');

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, timezoneId: 'Asia/Shanghai' });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const api = async (path, method = 'GET', data) => {
      const response = await page.request.fetch(`${base}/api/${path}`, { method, data });
      assert(response.ok(), await response.text());
      return response.json();
    };
    assert((await api('system/health')).database_path.startsWith('/tmp/'));

    const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' });
    const tomorrowDate = new Date(Date.now() + 86400000).toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' });
    await api('daily-plans/draft', 'POST', { date: today, energy: 'normal', day_type: 'normal', target_minutes: { math: 60, english: 30 } });
    await api(`daily-plans/${today}/approve`, 'POST');

    await page.goto(`${base}/execute`);
    await page.locator('#execute-panel').waitFor();

    // 1. 验证副航线底部「新建航线项目」入口：无需展开副航线即可见，名称和独立加号图标，触控热区 >= 44px
    const routeBtn = page.locator('#route-project-open');
    await routeBtn.waitFor({ state: 'visible' });
    assert.equal((await routeBtn.innerText()).trim(), '新建航线项目', '按钮名称保持「新建航线项目」');
    assert(await routeBtn.locator('svg').isVisible());
    const routeBtnBox = await routeBtn.boundingBox();
    assert(routeBtnBox.height >= 44, '新建航线项目按钮触控高度 >= 44px');
    const subToggle = page.locator('[data-section-key="sub-route"]');
    assert.equal(await subToggle.getAttribute('aria-expanded'), 'false', '副航线默认折叠时即可看到新建入口');
    const subBox = await subToggle.boundingBox();
    assert(routeBtnBox.y >= subBox.y + subBox.height - 2, '新建入口位于副航线折叠栏下方');

    // 打开纸面弹窗并检查设计契约（关闭叉号、16px 输入字号、Esc 关闭）
    await routeBtn.click();
    const routeDialog = page.locator('#route-project-dialog');
    await routeDialog.waitFor({ state: 'visible' });
    assert(await page.locator('#route-project-close').isVisible(), '弹窗右上角必须有关闭叉号');
    const inputFontSize = await page.locator('#route-project-name').evaluate(el => parseFloat(getComputedStyle(el).fontSize));
    assert(inputFontSize >= 16, '移动端输入框字号不小于 16px');
    await page.keyboard.press('Escape');
    await routeDialog.waitFor({ state: 'hidden' });

    // 范围 A 原子创建：验证 badInput 被拒绝，以及主航线项目（带默认目标分钟）
    await routeBtn.click();
    await routeDialog.waitFor({ state: 'visible' });
    await page.locator('#route-project-name').fill('期末复习');
    await page.locator('#route-project-minutes').type('1e');
    await page.locator('#route-project-submit').click();
    await page.locator('#route-project-error').waitFor({ state: 'visible' });
    assert(await routeDialog.isVisible(), '非法数字输入 badInput 必须被拦截，不得静默按 0 提交');
    await page.locator('#route-project-minutes').fill('45');
    await page.locator('#route-project-form input[name="route"][value="main"]').check({ force: true });
    await page.locator('#route-project-submit').click();
    await routeDialog.waitFor({ state: 'hidden' });
    await page.locator('.execution-task-card', { hasText: '期末复习' }).waitFor({ state: 'visible' });

    // 范围 A 原子创建：副航线项目（留空按 0）
    await routeBtn.click();
    await routeDialog.waitFor({ state: 'visible' });
    await page.locator('#route-project-name').fill('论文润色');
    await page.locator('#route-project-minutes').fill('');
    await page.locator('#route-project-form input[name="route"][value="sub"]').check({ force: true });
    await page.locator('#route-project-submit').click();
    await routeDialog.waitFor({ state: 'hidden' });
    await page.locator('.execution-task-card', { hasText: '论文润色' }).waitFor({ state: 'visible' });

    // 验证已持久化到长期设置且次日草稿自动包含
    const savedSettings = await api('settings');
    const titles = Object.values(savedSettings.task_titles || {});
    assert(titles.includes('期末复习'), '主航线新项目已写入长期设置');
    assert(titles.includes('论文润色'), '副航线新项目已写入长期设置');
    const tomorrowDraft = await api('daily-plans/draft', 'POST', { date: tomorrowDate, energy: 'normal', day_type: 'normal', target_minutes: {} });
    assert(tomorrowDraft.tasks.some(t => t.title === '期末复习' && !t.is_sub), '次日草稿自动包含长期主航线新项目');
    assert(tomorrowDraft.tasks.some(t => t.title === '论文润色' && t.is_sub), '次日草稿自动包含长期副航线新项目');

    // 2. 刷新进入干净初始态，验证计时卡片改造与智能直达
    await page.reload();
    await page.locator('#execution-controls-fab').waitFor({ state: 'visible' });
    await page.locator('#execution-controls-fab').click();
    await page.locator('#execution-controls').waitFor({ state: 'visible' });
    await page.waitForTimeout(420);

    // 验证去掉「今日」与「·」，且切换控件高度 >= 44px
    const switcherBox = await page.locator('#execute-project-switcher').boundingBox();
    assert(switcherBox.height >= 44, `项目切换控件触控高度应 >= 44px，实际 ${switcherBox.height}`);
    const goalLabelText = (await page.locator('#execute-goal-label').innerText()).trim();
    assert(!goalLabelText.includes('今日'), `目标行不应包含「今日」：${goalLabelText}`);
    assert(!goalLabelText.includes('·'), `目标行不应包含「·」：${goalLabelText}`);
    assert.match(goalLabelText, /总计\s+\S+.*分/);

    // 尚未主动选项目时点 ▶：应展开项目选择列表，选完即开始
    const playBtn = page.locator('#execute-play');
    const pauseBtn = page.locator('#execute-pause');
    const stopBtn = page.locator('#execute-stop');
    await playBtn.waitFor({ state: 'visible' });
    const playBox = await playBtn.boundingBox();
    assert(playBox.width >= 44 && playBox.height >= 44, '开始图标按钮热区 >= 44×44px');
    await playBtn.click();
    const projectMenu = page.locator('#execute-project-menu');
    await projectMenu.waitFor({ state: 'visible' });
    assert(await projectMenu.locator('.execution-project-option', { hasText: '期末复习' }).isVisible(), '项目选择器包含新建主航线项目');
    assert(await projectMenu.locator('.execution-project-option', { hasText: '论文润色' }).isVisible(), '项目选择器包含新建副航线项目');
    assert.equal(await projectMenu.locator('.execution-project-sublabel-btn').count(), 0, '一级项目列表不直接铺开二级分支');
    assert.equal(await projectMenu.locator('.execution-project-menu-group-label').count(), 0, '一级项目列表不堆砌主/副航线分组标题');
    await page.keyboard.press('ArrowDown');
    await projectMenu.locator('.execution-project-option', { hasText: '期末复习' }).click();
    await page.waitForFunction(() => !document.querySelector('#execute-pause').hidden && !document.querySelector('#execute-stop').disabled);
    assert(await playBtn.isHidden(), '计时中隐藏播放按钮');
    assert(await pauseBtn.isVisible() && await stopBtn.isVisible(), '计时中并列显示暂停与停止图标按钮');
    const pauseBox = await pauseBtn.boundingBox();
    const stopBox = await stopBtn.boundingBox();
    assert(pauseBox.width >= 44 && pauseBox.height >= 44 && stopBox.width >= 44 && stopBox.height >= 44, '暂停与停止按钮热区 >= 44×44px');

    const timerLayout = () => page.evaluate(() => Object.fromEntries(
      ['execution-controls', 'execute-current-panel', 'execute-chronology', 'quick-correction-open'].map(id => {
        const { x, y, width, height } = document.getElementById(id).getBoundingClientRect();
        return [id, { x, y, width, height }];
      }),
    ));
    const runningLayout = await timerLayout();

    // 等待 1.2 秒后点击暂停 ⏸
    await page.waitForTimeout(1200);
    let releasePause;
    const pauseGate = new Promise(resolve => { releasePause = resolve; });
    await page.route(`**/api/daily-execution/${today}/pause`, async route => {
      await pauseGate;
      await route.continue();
    }, { times: 1 });
    await pauseBtn.click();
    try {
      await page.waitForFunction(() => document.querySelector('#execute-current-panel').getAttribute('aria-busy') === 'true');
      assert.deepEqual(await timerLayout(), runningLayout, '等待保存时计时卡、时间轴与抽屉保持原位');
    } finally {
      releasePause();
    }
    await page.waitForFunction(() => document.querySelector('#execute-goal-activity').textContent.includes('已暂停'));
    assert(await page.locator('#execution-controls').isVisible(), '点击暂停后手机端抽屉不自动收起');
    assert.deepEqual(await timerLayout(), runningLayout, '暂停后计时卡、时间轴与抽屉保持原位');
    assert(await page.locator('#auto-stop-open').isDisabled());
    assert(await page.locator('#quick-correction-open').isDisabled());
    assert(await playBtn.isVisible(), '暂停态显示继续播放按钮');
    assert(await stopBtn.isVisible() && !(await stopBtn.isDisabled()), '暂停态可点停止彻底结束本轮');
    assert(await pauseBtn.isHidden(), '暂停态隐藏暂停按钮');
    const pausedClock = (await page.locator('#execute-clock').innerText()).trim();
    assert.notEqual(pausedClock, '00:00:00', '暂停态保留本轮累计时长而不归零');
    const stateAfterPause = await api(`daily-execution/${today}`);
    assert.equal(stateAfterPause.active_segment, null);
    assert(stateAfterPause.paused_focus, '后端返回 paused_focus');
    const groupId1 = stateAfterPause.paused_focus.focus_group_id;
    assert(groupId1, '暂停后分配 focus_group_id');
    assert.equal(stateAfterPause.segments.at(-1).stop_reason, 'paused');

    // 暂停态等待 1.1 秒制造真实暂停留白，然后点 ▶ 直接续接同一专注组（不弹项目选择）
    await page.waitForTimeout(1100);
    assert.equal(await page.locator('#execute-clock').innerText(), pausedClock, '暂停期间累计读数保持不变');
    await playBtn.click();
    await page.waitForFunction(() => !document.querySelector('#execute-pause').hidden);
    assert.deepEqual(await timerLayout(), runningLayout, '续接后计时卡、时间轴与抽屉保持原位');
    const resumedClock = await page.locator('#execute-clock').innerText();
    assert(resumedClock >= pausedClock, '续接从本轮累计读数继续，不回到零');
    assert(await projectMenu.isHidden(), '暂停态点 ▶ 直接续接，不弹出项目选择');
    assert.match(await page.locator('#execute-goal-activity').innerText(), /续接第 2 段/);
    const stateAfterResume = await api(`daily-execution/${today}`);
    assert.equal(stateAfterResume.active_segment.focus_group_id, groupId1, '续接段复用同一 focus_group_id');
    assert.equal(stateAfterResume.paused_focus, null);

    // 验证时间轴虚线连接桥与全部时间记录分组标注
    await page.locator('.chronology-pause-bridge').waitFor({ state: 'attached' });
    await page.locator('.chronology-browse').click();
    await page.locator('#execution-records-content .chronology-record').first().waitFor({ state: 'visible' });
    const recordsText = await page.locator('#execution-records-content').innerText();
    assert.match(recordsText, /暂歇续接 1\/2/, '全部记录标注第 1 段');
    assert.match(recordsText, /暂歇续接 2\/2/, '全部记录标注第 2 段');
    await page.locator('#execution-records-content .chronology-dismiss').click();

    // 项目切换器：一级选「数学」进入二级分支，再选「网课」立即切换并计时（开启新的专注组）
    await page.locator('#execute-project-switcher').click();
    await projectMenu.waitFor({ state: 'visible' });
    await projectMenu.locator('.execution-project-option', { hasText: '数学' }).click();
    const mathBranchBtn = projectMenu.locator('.execution-project-sublabel-btn', { hasText: '网课' });
    await mathBranchBtn.waitFor({ state: 'visible' });
    const branchBox = await mathBranchBtn.boundingBox();
    assert(branchBox.height >= 38, `二级分支按钮高度应 >= 38px，实际 ${branchBox.height}`);
    await mathBranchBtn.click();
    await page.waitForFunction(() => document.querySelector('#execute-project-name').textContent.trim() === '数学');
    const stateAfterSwitch = await api(`daily-execution/${today}`);
    assert.notEqual(stateAfterSwitch.active_segment.focus_group_id, groupId1, '切换不同项目开启全新专注组');

    // 彻底停止：回归已停止、时钟 00:00:00、手机端抽屉收起
    await stopBtn.click();
    await page.locator('#execution-controls-fab').waitFor({ state: 'visible' });
    await page.locator('#execution-controls-fab').click();
    await page.locator('#execution-controls').waitFor({ state: 'visible' });
    await page.waitForTimeout(420);
    assert.equal((await page.locator('#execute-clock').innerText()).trim(), '00:00:00');
    assert.equal((await page.locator('#execute-goal-activity').innerText()).trim(), '已停止');

    // 彻底停止后再次点 ▶：弹出项目选择，选有分支的「英语」后点「直接开始」开启新专注组
    await playBtn.click();
    await projectMenu.waitFor({ state: 'visible' });
    await projectMenu.locator('.execution-project-option', { hasText: '英语' }).click();
    await projectMenu.locator('.execution-project-branch-direct').click();
    await page.waitForFunction(() => !document.querySelector('#execute-pause').hidden);
    // 暂停后直接点停止 ■：彻底结束本轮专注
    await pauseBtn.click();
    await page.waitForFunction(() => document.querySelector('#execute-goal-activity').textContent.includes('已暂停'));
    await stopBtn.click();
    await page.locator('#execution-controls-fab').waitFor({ state: 'visible' });
    const stateAfterPausedStop = await api(`daily-execution/${today}`);
    assert.equal(stateAfterPausedStop.active_segment, null);
    assert.equal(stateAfterPausedStop.paused_focus, null);

    // 3. 桌面视口验证：卡片点击选中某课程后再点 ▶ 直接开始计时不弹窗 + 无横向溢出
    await page.setViewportSize({ width: 1280, height: 860 });
    await page.locator('#execution-controls').waitFor({ state: 'visible' });
    await page.locator('.execution-task-card', { hasText: '期末复习' }).locator('h3').click();
    await playBtn.click();
    await page.waitForFunction(() => !document.querySelector('#execute-pause').hidden);
    assert(await projectMenu.isHidden(), '在执行页选中项目后点 ▶ 直接开跑，不反复弹窗');
    assert.equal(await page.locator('#execute-project-name').innerText(), '期末复习');
    await stopBtn.click();
    await page.waitForFunction(() => document.querySelector('#execute-stop').disabled);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), '桌面端无横向溢出');

    // 4. 跨标签页新暂停锚点保护（直接响应 + 丢响应只读核对两条路径）
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('#execution-controls-fab').click();
    await page.locator('#execution-controls').waitFor({ state: 'visible' });
    await page.waitForTimeout(420);
    await playBtn.click();
    await projectMenu.waitFor({ state: 'visible' });
    await projectMenu.locator('.execution-project-option', { hasText: '期末复习' }).click();
    await page.waitForFunction(() => !document.querySelector('#execute-pause').hidden);
    await pauseBtn.click();
    await page.waitForFunction(() => document.querySelector('#execute-goal-activity').textContent.includes('已暂停'));
    // 模拟另一个标签页把同一专注组续接并再次暂停（产生新 paused_segment_id）
    const resumed1 = await api(`daily-execution/${today}/resume`, 'POST', {});
    await api(`daily-execution/${today}/pause`, 'POST', {
      segment_id: resumed1.active_segment.id,
      started_at: resumed1.active_segment.started_at,
      elapsed_seconds: 0,
    });
    // 路径A：旧页面仍持旧锚点点击停止，后端返回 200（同组新锚点仍在暂停），前端不得误报结束或收起抽屉
    await stopBtn.click();
    await page.locator('#execute-operation-feedback').waitFor({ state: 'visible' });
    assert.match(await page.locator('#execute-operation-message').innerText(), /重新暂停|尚未结束/);
    assert(await page.locator('#execution-controls').isVisible(), '同组仍在暂停时不得误关手机抽屉');
    // 路径B：再模拟一次跨页续接+暂停，并让停止请求断网走只读核对
    const resumed2 = await api(`daily-execution/${today}/resume`, 'POST', {});
    await api(`daily-execution/${today}/pause`, 'POST', {
      segment_id: resumed2.active_segment.id,
      started_at: resumed2.active_segment.started_at,
      elapsed_seconds: 0,
    });
    const stopRoute = `**/api/daily-execution/${today}/stop`;
    await page.route(stopRoute, route => route.abort('failed'));
    await stopBtn.click();
    await page.waitForFunction(() => document.querySelector('#execute-operation-message')?.textContent.includes('重新暂停'));
    assert(await page.locator('#execution-controls').isVisible(), '丢响应核对发现同组仍在暂停时不得误关抽屉');
    await page.unroute(stopRoute);
    // 最终以最新锚点正常结束
    await stopBtn.click();
    await page.locator('#execution-controls-fab').waitFor({ state: 'visible' });

    // 5. 非东八区浏览器自动停止弹窗往返不偏移
    const nyPage = await browser.newPage({ viewport: { width: 1280, height: 860 }, timezoneId: 'America/New_York' });
    nyPage.on('pageerror', error => errors.push(error.message));
    await nyPage.goto(`${base}/execute`);
    await nyPage.locator('.execution-task-card', { hasText: '期末复习' }).locator('h3').click();
    await nyPage.locator('#execute-play').click();
    await nyPage.waitForFunction(() => !document.querySelector('#auto-stop-open').hidden);
    await nyPage.locator('#auto-stop-open').click();
    await nyPage.locator('#auto-stop-dialog').waitFor({ state: 'visible' });
    await nyPage.locator('#auto-stop-dialog [data-auto-minutes="25"]').click();
    await nyPage.locator('#auto-stop-form [type="submit"]').click();
    await nyPage.locator('#auto-stop-dialog').waitFor({ state: 'hidden' });
    const firstDue = (await api(`daily-execution/${today}`)).active_segment.auto_stop_at;
    assert(firstDue, '非东八区浏览器成功设置自动停止');
    // 再次打开弹窗不做修改直接保存，deadline 不得因设备时区发生小时偏移
    await nyPage.locator('#auto-stop-open').click();
    await nyPage.locator('#auto-stop-dialog').waitFor({ state: 'visible' });
    await nyPage.locator('#auto-stop-form [type="submit"]').click();
    await nyPage.locator('#auto-stop-dialog').waitFor({ state: 'hidden' });
    const secondDue = (await api(`daily-execution/${today}`)).active_segment.auto_stop_at;
    assert.equal(secondDue, firstDue, `非东八区原样重存自动停止时间不得偏移：${firstDue} vs ${secondDue}`);
    await nyPage.locator('#execute-stop').click();
    await nyPage.waitForFunction(() => document.querySelector('#execute-stop').disabled);
    await nyPage.close();

    assert.deepEqual(errors, [], `不应有前端报错：${errors.join('; ')}`);
    console.log('PASS: 项目切换器、▶/⏸/■ 图标控件与智能直达、暂停续接与时间轴桥接、跨页新暂停锚点保护、非东八区自动停止及副航线底部快捷新建航线项目全部验收通过');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
