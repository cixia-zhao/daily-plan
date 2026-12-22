// 仅使用本机临时数据库；不要指向独立预览或真实学习数据。
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const baseUrl = process.env.DAILY_PLAN_TEST_URL;
if (!baseUrl || !['127.0.0.1','localhost','[::1]'].includes(new URL(baseUrl).hostname)) throw new Error('请指定本机临时数据库测试服务');

(async () => {
  const browser = await chromium.launch({headless:true, ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ? {executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH} : {})});
  try {
    const date = new Date().toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'});
    const page = await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
    await page.clock.setFixedTime(new Date(`${date}T12:00:00+08:00`));
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    async function api(path, method='GET', data) {
      const response = await page.request.fetch(`${baseUrl}/api/${path}`, {method,data});
      assert(response.ok(), `${method} ${path}: ${await response.text()}`);
      return response.json();
    }
    await api(`daily-data/${date}`, 'DELETE');
    const draft = await api('daily-plans/draft', 'POST', {date,energy:'normal',day_type:'normal',target_minutes:{math:60,english:30,computer:0,rehab:0}});
    await api(`daily-plans/${date}/approve`, 'POST');
    const math = draft.tasks.find(task => !task.is_sub && task.category === 'math');
    await api(`daily-execution/${date}/segments`, 'POST', {task_id:math.id,segment_kind:'effective',label_id:'effective_math_course',started_at:`${date}T09:00:00`,ended_at:`${date}T09:30:00`});
    for (const size of [{width:360,height:640},{width:390,height:844},{width:768,height:1024},{width:1024,height:680}]) {
      await page.setViewportSize(size);
      for (const path of [`/?date=${date}`,`/execute?date=${date}`,'/review','/weekly']) {
        await page.goto(`${baseUrl}${path}`);
        if (path.startsWith('/?')) {
          await page.locator('#plan-section').waitFor();
          const controls = page.locator('#plan-date-button,#reset-day');
          assert.equal(await controls.count(),2);
          assert(await page.locator('#plan-jump-today').isHidden(),'查看今天时收起回到今天');
          const bounds = await Promise.all((await controls.all()).map(button=>button.boundingBox()));
          assert(bounds.every(box=>box.width>=44&&box.height>=44),'计划栏控件保留44px触控区');
          const [dateBox,resetBox]=bounds;
          assert(dateBox.y+dateBox.height<=resetBox.y,'日期在上一行，日期操作单独一行');
          const sheet=await page.locator('#plan-section').boundingBox();
          assert(sheet.y-resetBox.y-resetBox.height>=20,'清单与日期操作之间留有阅读空隙');
          assert.equal(await page.locator('.plan-day-actions #reset-day').innerText(),'重置');
          await page.locator('#reset-day').tap();
          await page.locator('#confirm-modal').waitFor();
          assert((await api(`daily-execution/${date}`)).plan,'点击重置后须先确认');
          await page.locator('#confirm-cancel').tap();
          assert((await api(`daily-execution/${date}`)).plan,'取消后保留计划');
          await page.locator('#plan-date-button').tap();
          await page.locator('#calendar-modal').waitFor();
          await page.locator('#calendar-close').tap();
          if (size.width===390) await page.screenshot({path:'/tmp/daily-plan-toolbar-390.png'});
        } else {
          assert.equal(await page.locator('#reset-day,#plan-jump-today,.hero').count(),0);
          if (path.startsWith('/execute')) {
            await page.locator('#execute-panel').waitFor();
            await page.locator('#plan-date-button').tap();
            await page.locator('.calendar-day.is-selected').waitFor();
            assert(await page.locator('.calendar-dialog').evaluate(n=>n.scrollWidth<=n.clientWidth));
            await page.locator('#calendar-close').tap();
          } else {
            assert.equal(await page.locator('#calendar-modal').count(),0);
            await page.waitForFunction(()=>document.querySelector('#review-workspace-content').getAttribute('aria-busy')==='false');
            assert.equal(await page.locator('.review-week-step.is-active').getAttribute('data-scope'),path==='/weekly'?'weekly':'daily');
            if (size.width===390&&path==='/review') await page.screenshot({path:'/tmp/daily-plan-review-toolbar-390.png'});
          }
        }
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),path+' 横向溢出');
      }
      await page.goto(`${baseUrl}/execute?date=${date}`);
      const card = page.locator(`[data-execution-task-id="${math.id}"]`);
      await card.waitFor({state:'visible'});
      assert(await card.locator('.execution-task-details').isHidden());
      assert(!(await card.locator('.execute-task-type').isVisible()));
      assert(!(await card.locator('.effective-label-button').first().isVisible()));
      assert(await card.locator('.task-start-button').isVisible());
      await card.locator('h3').tap();
      assert.equal(await card.locator('.execute-task-type').count(),0);
      assert(await card.locator('.effective-label-button').first().isVisible(), '点标题展开管理区');
      await page.locator('#execution-complete-tab').tap();await page.locator('#execution-courses-tab').tap();
      await card.locator('h3').tap();
      assert(await card.locator('.effective-label-button').first().isVisible(), '点击卡片应展开管理区');
      await page.locator('#execution-complete-tab').tap();await page.locator('#execution-courses-tab').tap();
      assert(await card.locator('.execution-task-details').isHidden(), '点击卡片外收起');
      assert.equal(await page.locator('#vocabulary-shortcut,#word-count-open').count(),0,'不再有顶部背单词入口');
      assert.equal(await page.locator('.word-count-open').count(),1,'英语卡片保留唯一词数快捷入口');

      await page.goto(`${baseUrl}/review`);
      await page.waitForFunction(() => document.querySelector('#daily-completed').textContent !== '—');
      assert(await page.locator('#review-data-panel').isVisible());
      assert(!(await page.locator('#review-reflection-panel').isVisible()));
      assert(await page.locator('#daily-execution-board').isVisible(), '执行结构应在数据看板中直接展示');
      await page.locator('.review-task-detail>summary').click();
      assert.match(await page.locator('#daily-execution-details').innerText(), /网课/);
      await page.locator('.review-task-detail>summary').click();
      await page.locator('#review-reflection-tab').tap();
      await page.locator('#daily-review-form [name=tomorrow_focus]').fill('开始前写下目标');
      await page.locator('#daily-review-form [name=mood]').selectOption('平稳');
      await page.locator('#review-data-tab').tap();
      assert(!(await page.locator('#daily-review-form').isVisible()));
      await page.locator('#review-reflection-tab').tap();
      assert.equal(await page.locator('[name=tomorrow_focus]').inputValue(), '开始前写下目标');
      await page.locator('#daily-review-form button[type=submit]').tap();
      await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('复盘已保存'));
      assert.equal((await api(`daily-review/${date}`)).review.tomorrow_focus, '开始前写下目标');
      await page.locator('.gpt-collab-panel summary').tap();
      await page.locator('#daily-gpt-response').fill('测试用深聊记录');
      await page.locator('#daily-gpt-adopted').fill('下次先写目标');
      await page.locator('#review-data-tab').tap();
      await page.locator('#review-reflection-tab').tap();
      assert.equal(await page.locator('#daily-gpt-response').inputValue(), '测试用深聊记录');
      await page.locator('#save-daily-gpt-record').tap();
      await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('GPT 协作已保存'));
      assert.equal((await api(`daily-review/${date}`)).gpt_record.adopted_text, '下次先写目标');
      await page.locator('#review-reflection-tab').focus();
      await page.keyboard.press('ArrowLeft');
      assert.equal(await page.locator('#review-data-tab').getAttribute('aria-selected'), 'true');
      await page.keyboard.press('ArrowRight');
      assert(await page.locator('#daily-review-form').isVisible());
      if (process.env.COMPACT_SCREENSHOT_DIR) {
        await page.locator('#review-data-tab').tap();
        await page.screenshot({path:`${process.env.COMPACT_SCREENSHOT_DIR}/review-${size.width}.png`,fullPage:true});
      }
      await page.reload();
      await page.waitForFunction(() => document.querySelector('#review-workspace-content')?.getAttribute('aria-busy') === 'false');
      assert(await page.locator('#review-data-panel').isVisible());
    }
    // 在计划页确认重置，再到复盘核对结果。
    await page.locator('.primary-nav [data-nav=today]').tap();
    await page.locator('.day-line a').click();
    await page.locator('#open-execution-desk').waitFor();
    await page.locator('#reset-day').tap();
    await page.locator('#confirm-accept').tap();
    await page.locator('#restore-reset').waitFor();
    await page.locator('.primary-nav [data-nav=review]').tap();
    await page.waitForFunction(() => document.querySelector('#daily-completed').textContent === '无主任务' && document.querySelector('#review-workspace-content').getAttribute('aria-busy') === 'false');
    assert.equal((await api(`daily-execution/${date}`)).plan, null);
    assert.deepEqual(errors, []);
    console.log('PASS: 四种视口计划工具栏、复盘日周切换、月历、清单日期保留、卡片设置默认折叠与展开保留、按钮一致、复盘页签切换/输入保留/保存/键盘');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
