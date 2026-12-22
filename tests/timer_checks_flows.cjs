const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { chromium } = require('playwright');

const base = process.env.DAILY_PLAN_TEST_URL;
assert(base && new URL(base).hostname === '127.0.0.1');
const yesterday = '2026-12-09';
const today = '2026-12-10';
assert.equal(process.env.DAILY_PLAN_TEST_CLOCK, today + 'T16:30:00+08:00');

function fixture(database, task, day, start, end = '') {
  return Number(execFileSync('.venv-preview/bin/python', ['-c', `
import sqlite3, sys
from pathlib import Path
database, task, day, start, end = sys.argv[1:]
assert Path(database).resolve().is_relative_to('/tmp')
with sqlite3.connect(database) as db:
    db.execute('BEGIN IMMEDIATE')
    row = db.execute("""INSERT INTO task_execution_segments(plan_date, task_id, segment_kind, time_category,
                         started_at, ended_at, timer_check_reason, stop_reason, stopped_automatically)
                       VALUES (?,?,'effective','learning',?,?,?,?,?)""",
                     (day, int(task), start, end or None, 'midnight' if end else None,
                      'midnight' if end else None, int(bool(end))))
    print(row.lastrowid)
`, database, String(task), day, start, end], { encoding: 'utf8' }));
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, isMobile: true,
      hasTouch: true, timezoneId: 'Asia/Shanghai', reducedMotion: 'reduce' });
    await page.clock.install({ time: new Date(process.env.DAILY_PLAN_TEST_CLOCK) });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const api = async (path, method = 'GET', data) => {
      const response = await page.request.fetch(base + '/api/' + path, { method, data });
      assert(response.ok(), await response.text());
      return response.json();
    };
    const { database_path: db } = await api('system/health');
    async function plan(date) {
      await api('daily-plans/draft', 'POST', { date, energy: 'normal', day_type: 'normal' });
      return api('daily-plans/' + date + '/approve', 'POST');
    }
    const prior = (await plan(yesterday)).tasks[0];
    const current = (await plan(today)).tasks[0];
    const midnightId = fixture(db, prior.id, yesterday, yesterday + 'T21:30:00', yesterday + 'T23:59:59');
    const activeId = fixture(db, current.id, today, today + 'T11:30:00');
    const dialog = page.getByRole('dialog', { name: '核对计时', exact: true });

    await page.goto(base + '/?view=plan');
    await dialog.getByText('跨过午夜，已自动停在 23:59。', { exact: true }).waitFor();
    const input = dialog.getByLabel('实际结束时间');
    assert.equal(await input.evaluate(node => getComputedStyle(node).fontSize), '16px');
    for (const element of await dialog.locator('button, input').all()) {
      const box = await element.boundingBox();
      assert(box && box.height >= 43.99 && box.x + box.width <= 390.01, JSON.stringify(box));
    }
    await page.keyboard.press('Escape');
    await dialog.waitFor({ state: 'hidden' });
    const notice = page.locator('#timer-check-open');
    await notice.click();
    await dialog.getByRole('button', { name: '+30分', exact: true }).click();
    assert((await input.inputValue()).startsWith('22:00'));
    await dialog.getByRole('button', { name: '保存实际结束', exact: true }).click();
    await dialog.getByText('已连续计时满 4 小时，还在学吗？', { exact: true }).waitFor();
    assert.equal((await api('daily-execution/' + yesterday)).segments.find(row => row.id === midnightId).seconds, 1800);
    await dialog.getByRole('button', { name: '稍后处理', exact: true }).click();

    await page.goto(base + '/execute');
    await dialog.getByRole('button', { name: '还在学，确认继续' }).click();
    await dialog.waitFor({ state: 'hidden' });
    assert.equal((await api('daily-execution/' + today)).active_segment.id, activeId);
    assert.deepEqual((await api('timer-checks')).items, []);

    const mistaken = fixture(db, prior.id, yesterday, yesterday + 'T23:55:00', yesterday + 'T23:59:59');
    await page.setViewportSize({ width: 1100, height: 880 });
    await page.goto(base + '/review');
    await dialog.waitFor();
    assert.equal(await dialog.getByRole('button', { name: '+30分', exact: true }).count(), 0);
    await page.mouse.click(8, 8);
    await dialog.waitFor({ state: 'hidden' });
    await notice.click();
    await dialog.getByRole('button', { name: '删除误触记录' }).click();
    assert((await api('daily-execution/' + yesterday)).segments.some(row => row.id === mistaken));
    await dialog.getByRole('button', { name: '确认删除这段' }).click();
    await dialog.waitFor({ state: 'hidden' });
    assert(!(await api('daily-execution/' + yesterday)).segments.some(row => row.id === mistaken));
    assert.deepEqual(errors, []);
    console.log('PASS: 三主页面、44px 手机控件、快捷结束、继续计时、稍后处理、二次确认删除');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
