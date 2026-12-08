const assert = require('node:assert/strict');
const { chromium } = require('playwright');

const base = process.env.DAILY_PLAN_TEST_URL;
assert(base && new URL(base).hostname === '127.0.0.1');
const dateFormat = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' });
const day = dateFormat.format(new Date());
const next = dateFormat.format(new Date(Date.now() + 24 * 60 * 60 * 1000));
const first = { hub_item_id: 41, hub_block_id: 51, title: '复习第一章 & 核对', goal: '提炼三个考点',
  scheduled_date: next, bucket: 'B', slot: 2 };
const second = { ...first, hub_item_id: 42, hub_block_id: 52, title: '整理错题', scheduled_date: day };
const third = { ...second, hub_item_id: 43, hub_block_id: 53, title: '阅读原文', goal: null };
const link = item => base + '/execute?' + new URLSearchParams({ source: 'preview', from_hub: '1', ...item });

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true,
      hasTouch: true, timezoneId: 'Asia/Shanghai', reducedMotion: 'reduce' });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const api = async (path, method = 'GET', data) => {
      const response = await page.request.fetch(base + '/api/' + path, { method, data });
      assert(response.ok(), await response.text());
      return response.json();
    };
    assert((await api('system/health')).database_path.startsWith('/tmp/'));
    const settings = await api('settings');
    const subject = 'custom_exam';
    await api('settings', 'PUT', { ...settings,
      main_project_categories: [subject, 'english'],
      task_titles: { ...settings.task_titles, [subject]: '期末复习' },
    });
    const dialog = page.getByRole('dialog', { name: '准备执行', exact: true });
    await page.goto(link(first));
    await dialog.waitFor();
    assert(await dialog.getByText('提前至今日执行', { exact: true }).isVisible());
    assert(await dialog.getByText(first.goal, { exact: true }).isVisible());
    assert.equal((await api('daily-execution/' + day)).plan, null);
    const select = dialog.getByLabel('归属科目');
    const box = await select.boundingBox();
    assert(box.height >= 44 && box.width <= 390);
    assert.equal(await select.evaluate(node => getComputedStyle(node).fontSize), '16px');
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    await page.waitForURL(url => url.search === '?source=preview');
    assert.equal((await api('daily-execution/' + day)).plan, null);

    await page.goto(link(first));
    await select.selectOption(subject);
    await dialog.getByRole('button', { name: '开始执行', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    await page.locator('.hub-execution-section h3').getByText(first.title, { exact: true }).waitFor();
    const active = (await api('daily-execution/' + day)).active_segment;
    assert.equal(active.task_title, first.title);
    await page.waitForURL(url => url.search === '?source=preview');

    await page.goto(link(first));
    await dialog.waitFor();
    assert.equal(await select.inputValue(), subject);
    assert(await select.isDisabled());
    assert(await dialog.getByText('开始后将切换当前计时').isHidden());
    await dialog.getByRole('button', { name: '关闭', exact: true }).click();

    await page.goto(link(second));
    await dialog.getByText('开始后将切换当前计时', { exact: true }).waitFor();
    await dialog.getByRole('button', { name: '仅加入今日清单', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    await page.locator('.hub-execution-section h3').getByText(second.title, { exact: true }).waitFor();
    const state = await api('daily-execution/' + day);
    assert.equal(state.active_segment.id, active.id);

    const schedule = [second, third, { ...third, hub_block_id: 54, slot: 3 }].map(item => ({
      ...item, slot_label: item.slot === 2 ? '3–4' : '5–6', done: false, category: null, category_locked: false,
      task_id: state.tasks.find(task => task.hub_item_id === item.hub_item_id)?.id || null,
    }));
    await page.route('**/api/hub/schedule', route => route.fulfill({ json: { date: day, items: schedule } }));
    await page.setViewportSize({ width: 1100, height: 880 });
    await page.goto(base + '/');
    const schedulePanel = page.locator('#hub-schedule');
    await schedulePanel.locator('summary').click();
    assert.equal(await schedulePanel.getByText('已加入', { exact: true }).count(), 1);
    assert.equal(await schedulePanel.getByText(third.title, { exact: true }).count(), 2);
    const importedEvent = page.waitForResponse(response => response.url().endsWith('/api/hub/import'));
    await schedulePanel.getByRole('button', { name: '全部引入今日清单' }).click();
    assert((await importedEvent).ok());
    await page.waitForFunction(() => document.querySelectorAll('#hub-schedule .hub-added').length === 3);
    assert.equal((await api('daily-execution/' + day)).tasks.filter(task => task.hub_item_id === third.hub_item_id).length, 1);
    assert.equal((await api('daily-execution/' + day)).active_segment.id, active.id);
    assert.deepEqual(errors, []);
    console.log('PASS: 移动确认卡、Esc 清理链接、动态科目、即时开始、仅加入保留计时、今天排程一键去重引入');

    const liveHub = process.env.DAILY_PLAN_TEST_HUB_PREVIEW;
    if (liveHub) {
      assert.equal(liveHub, 'http://127.0.0.1:18766');
      const response = await page.request.get(liveHub + '/api/daily-schedule?date=' + day);
      assert(response.ok());
      const item = (await response.json()).items.find(entry => entry.title === '联动示例：整理复习提纲');
      assert(item, 'Hub 独立预览中应有当日联动示例');
      const weekday = new Date(day + 'T00:00:00Z').getUTCDay() || 7;
      await page.goto(liveHub);
      const cell = page.locator('[data-week-cell="' + weekday + '-' + item.slot + '"]');
      await cell.filter({ has: page.getByText(item.title, { exact: true }) }).click();
      const link = page.getByRole('dialog').getByRole('link', { name: '去执行', exact: true });
      const url = new URL(await link.getAttribute('href'));
      assert.equal(url.origin, 'http://127.0.0.1:8765');
      assert.equal(url.searchParams.get('hub_block_id'), String(item.hub_block_id));
      assert.equal(url.searchParams.get('scheduled_date'), day);
      await page.unroute('**/api/hub/schedule');
      const schedule = await api('hub/schedule');
      assert(schedule.items.some(entry => entry.hub_block_id === item.hub_block_id));
      await page.goto(base + url.pathname + url.search);
      await dialog.getByText(item.title, { exact: true }).waitFor();
      await dialog.getByRole('button', { name: '仅加入今日清单', exact: true }).click();
      await dialog.waitFor({ state: 'hidden' });
      const result = await api('daily-execution/' + day);
      assert(result.tasks.some(task => task.hub_item_id === item.hub_item_id));
      assert.equal(result.active_segment.id, active.id);
      console.log('PASS: 实际 Hub 周编排链接、真实只读排程拉取、隔离库引入');
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
