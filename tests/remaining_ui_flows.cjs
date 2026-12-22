// 仅本机临时库：稳定执行区、计时请求反馈、错误恢复、日周范围及成果草稿。
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const base=process.env.DAILY_PLAN_TEST_URL;
if(!base || !['127.0.0.1','localhost'].includes(new URL(base).hostname)) throw Error('只允许本机临时数据库');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH});
 try {
  const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  const api=async(path,method='GET',data)=>{const r=await page.request.fetch(`${base}/api/${path}`,{method,data});assert(r.ok(),await r.text());return r.json();};
  const health=await api('system/health');assert(health.database_path.startsWith('/tmp/')&&!health.ai_enabled);
  const settings=await api('settings');await api('settings','PUT',{...settings,project_start_date:'2026-10-01'});
  const day=new Date().toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'});const previous=new Date(day+'T12:00:00+08:00');previous.setDate(previous.getDate()-1);const other=previous.toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'});
  const plan=await api('daily-plans/draft','POST',{date:day,energy:'normal',day_type:'normal',target_minutes:{math:60,english:20,computer:0,rehab:0}});
  await api(`daily-plans/${day}/approve`,'POST');
  const math=plan.tasks.find(task=>task.category==='math'&&!task.is_sub);
  for(let index=0;index<8;index++) await api(`daily-execution/${day}/segments`,'POST',{task_id:math.id,segment_kind:'effective',started_at:`${day}T08:${String(index*2).padStart(2,'0')}:00`,ended_at:`${day}T08:${String(index*2+1).padStart(2,'0')}:00`});
  await page.goto(`${base}/execute?date=${day}`);
  await page.locator('#execute-panel').waitFor({state:'visible'});
  const card=page.locator(`[data-execution-task-id="${math.id}"]`);
  const start=async()=>{if(await page.locator('#execution-controls').isVisible()){if(!await page.locator('#execution-controls').evaluate(e=>e.classList.contains('is-closing')))await page.locator('#execution-controls-close').click();await page.locator('#execution-controls').waitFor({state:'hidden'});}await card.locator('.task-start-button').click();await card.locator('[data-start-label-id=""]').click();};
  await start();await page.waitForFunction(()=>document.querySelector('#execute-active-badge').textContent.includes('数学'));
  await page.locator('.chronology-browse').click();
  assert.equal(await page.locator('.chronology-record').count(),9,'全部记录页包含历史段与运行段');
  await page.locator('.chronology-dismiss').click();
  await page.locator('#execution-workpage').evaluate(n=>{const spacer=document.createElement('div');spacer.dataset.testSpacer='';spacer.style.height='700px';n.append(spacer);});
  for(const [width,height] of [[360,640],[390,844],[768,1024],[1024,680]]) {
   await page.setViewportSize({width,height});await page.waitForTimeout(350);await page.locator('.execution-sheet-body').evaluate(e=>e.scrollTop=e.scrollHeight);
   const header=await page.locator('.site-header').boundingBox(),current=await page.locator('#execute-current-panel').boundingBox(),stop=await page.locator('#execute-stop').boundingBox();
   const body=await page.locator('.execution-sheet-body').boundingBox();assert(current.y>=body.y-1&&current.y<body.y+20,'记录列表滚动时计时卡仍固定在面板内');
   assert(stop.y>=0&&stop.y+stop.height<=height&&stop.height>=44,'滚动后仍可停止');
   assert(await page.evaluate(width=>document.documentElement.scrollWidth<=width,width),'无横向溢出');
   if(width===390||width===768) await page.screenshot({path:`/tmp/daily-plan-sticky-${width}.png`});
  }
  await page.setViewportSize({width:390,height:844});
  await page.locator('[data-test-spacer]').evaluate(n=>n.remove());
  assert.equal(await page.locator('#execute-choose-task').count(),0);
  await page.locator('#execution-controls-close').click();await card.scrollIntoViewIfNeeded();await page.locator('#execution-mini-open').click();
  const taskBox=await card.boundingBox(),currentBox=await page.locator('#execute-current-panel').boundingBox();
  assert(await page.locator('#execution-controls').isVisible(),'切课后可重新唤出同一计时面板');
  let release,entered;const gate=new Promise(r=>release=r),arrived=new Promise(r=>entered=r);
  const stateRoute=`**/api/daily-execution/${day}`;
  const stopRoute=`${stateRoute}/stop`;
  let stopWrites=0;
  await page.route(stopRoute,async route=>{stopWrites++;entered();await gate;await route.continue();});
  await page.locator('#execute-stop').click();await arrived;
  assert.equal(await page.locator('#execute-current-panel').getAttribute('aria-busy'),'true');
  assert.match(await page.locator('#execute-record-status').innerText(),/正在停止/);
  assert.match(await page.locator('#execute-stop').innerText(),/正在停止/);
  assert(await page.locator('#execute-stop').isVisible(),'请求中不能隐藏停止按钮');
  assert(await page.locator('#execute-stop').isDisabled());
  assert(await card.locator('.task-start-button').isDisabled());
  await page.locator('#execute-stop').dispatchEvent('click');assert.equal(stopWrites,1);
  const frozenClock=await page.locator('#execute-clock').innerText();
  await page.waitForTimeout(2200);
  assert.equal(await page.locator('#execute-clock').innerText(),frozenClock,'停止请求等待期间读数冻结');
  release();await page.waitForFunction(()=>document.querySelector('#execute-clock').textContent==='00:00:00'&&document.querySelector('#execute-current-panel').getAttribute('aria-busy')==='false');
  const saved=(await api(`daily-execution/${day}`)).segments.at(-1);
  const clickSeconds=frozenClock.split(':').reduce((seconds,part)=>seconds*60+Number(part),0);
  assert.equal(saved.seconds,clickSeconds,'请求传输延迟不计入本段');
  await page.unroute(stopRoute);
  // 写入已提交但响应不回来，等待超时后只读核对，不再写一次。
  await start();await page.waitForFunction(()=>!document.querySelector('#execute-stop').disabled);
  let releaseResponse, committed;
  const responseGate=new Promise(resolve=>releaseResponse=resolve);
  const committedStop=new Promise(resolve=>committed=resolve);
  let readsAfterCommit=0;
  await page.route(stateRoute,route=>{readsAfterCommit++;return route.continue();});
  await page.route(stopRoute,async route=>{
   stopWrites++;
   const response=await route.fetch();
   assert(response.ok(),await response.text());
   committed();
   await responseGate;
   await route.abort().catch(()=>{});
  });
  await page.locator('#execute-stop').click();await committedStop;
  await page.waitForFunction(()=>document.querySelector('#execute-active-badge').textContent==='当前空闲',null,{timeout:12000});
  assert(readsAfterCommit>0,'超时会只读核对停止结果');
  assert.equal(stopWrites,2,'超时不重发停止写入');
  assert(await page.locator('#execute-operation-feedback').isHidden());
  releaseResponse();
  await page.unroute(stopRoute);
  await page.unroute(stateRoute);
  // 写入未送达、读请求也失败时保留冻结状态，核对确认仍在计时后才允许再次停止。
  await start();await page.waitForFunction(()=>!document.querySelector('#execute-stop').disabled);
  const healthRoute='**/api/system/health';
  const abort=route=>route.abort('failed');
  await page.route(healthRoute,abort);
  await page.route(stateRoute,abort);
  await page.route(stopRoute,abort);
  await page.locator('#execute-stop').click();
  await page.waitForFunction(()=>document.querySelector('#execute-operation-message').textContent==='停止尚未确认，请联网后核对记录。');
  assert(await page.locator('#execute-stop').isDisabled());
  assert.match(await page.locator('#execute-goal-activity').innerText(),/待核对/);
  assert((await api(`daily-execution/${day}`)).active_segment);
  await page.unroute(stateRoute);
  await page.locator('#execute-sync-retry').click();
  await page.waitForFunction(()=>document.querySelector('#execute-operation-message').textContent==='计时仍在进行，可以再次停止。');
  await page.unroute(stopRoute);
  await page.unroute(healthRoute);
  await page.locator('#execute-stop').click();
  await page.waitForFunction(()=>document.querySelector('#execute-active-badge').textContent==='当前空闲');
  // 开始失败不伪装运行，能核对后重试。
  await page.route('**/api/daily-execution/*/tasks/start',route=>route.fulfill({status:503,contentType:'application/json',body:'{"detail":"测试开始失败"}'}));
  await start();await page.locator('#execute-operation-feedback').waitFor({state:'visible'});
  assert.equal(await page.locator('#execute-clock').innerText(),'00:00:00');
  assert.match(await page.locator('#execute-operation-message').innerText(),/测试开始失败/);
  await page.unroute('**/api/daily-execution/*/tasks/start');
  await page.locator('#execute-sync-retry').click();await page.locator('#execute-operation-feedback').waitFor({state:'hidden'});
  await start();await page.waitForFunction(()=>!document.querySelector('#execute-stop').disabled);
  // 长任务名不能把当前细分和停止按钮挤掉；只改变测试响应，不改真实记录。
  await page.route(`**/api/daily-execution/${day}`,async route=>{const response=await route.fetch();const body=await response.json();body.active_segment.task_title='数学线性代数第二讲及配套练习'.repeat(5);body.active_segment.label_name='第二讲与错题整理';await route.fulfill({response,json:body});});
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await page.waitForFunction(()=>document.querySelector('.execution-current-label')?.textContent.includes('错题整理'));
  await page.waitForTimeout(450);
  const labelBox=await page.locator('.execution-current-label').boundingBox();
  assert(labelBox.x>=0&&labelBox.x+labelBox.width<=390&&labelBox.height>0);
  assert((await page.locator('#execute-stop').boundingBox()).y+44<=844);
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=390&&innerWidth===390),'长标题不能撑宽手机布局视口');
  await page.locator('.execution-sheet-body').evaluate(e=>e.scrollTop=e.scrollHeight);
  const longHeader=await page.locator('.site-header').boundingBox(),longCurrent=await page.locator('#execute-current-panel').boundingBox();
  assert(longHeader.y>=0&&longCurrent.y>=0&&longCurrent.y+longCurrent.height<=844);
  await page.screenshot({path:'/tmp/daily-plan-current-long-name.png'});
  await page.unroute(`**/api/daily-execution/${day}`);
  // 历史执行页读取失败显示重试入口，不残留今天的时钟。
  await page.route(`**/api/daily-execution/${other}`,route=>route.fulfill({status:503,contentType:'application/json',body:'{"detail":"测试读取失败"}'}));
  await page.goto(`${base}/execute?date=${other}`);await page.locator('#history-error').waitFor();assert(await page.locator('#execute-current-panel').isHidden());assert.match(await page.locator('#history-error').innerText(),/读取失败/);
  await page.unroute(`**/api/daily-execution/${other}`);await page.locator('#history-retry').click();await page.locator('#history-empty').waitFor();assert.match(await page.locator('#history-empty').innerText(),/没有计划/);
  await api(`daily-execution/${day}/stop`,'POST');
  await api('daily-reviews','POST',{date:day,effective_method:'旧方法',tomorrow_focus:'',reflection_text:'保留原有复盘正文'});
  const ready=()=>page.waitForFunction(()=>document.querySelector('#review-workspace-content')?.getAttribute('aria-busy')==='false'&&!document.querySelector('#review-workspace-content').classList.contains('is-loading'));
  await page.goto(`${base}/review?date=${day}&scope=daily`);await ready();
  await page.locator('#review-reflection-tab').click();
  const outcome=page.locator('[name=learning_outcome]');await outcome.fill('线代第二讲完成');
  await page.reload();await ready();await page.locator('#review-reflection-tab').click();assert.equal(await outcome.inputValue(),'线代第二讲完成');
  let saveRelease,saveEntered;const saving=new Promise(r=>saveRelease=r),saveArrived=new Promise(r=>saveEntered=r);
  await page.route('**/api/daily-reviews',async route=>{saveEntered();await saving;await route.continue();});
  await page.locator('#daily-review-form button[type=submit]').click();await saveArrived;
  await outcome.fill('线代第二讲完成，错题归纳3条');saveRelease();
  await page.waitForFunction(()=>!document.querySelector('#daily-review-form button[type=submit]').disabled);
  await page.unroute('**/api/daily-reviews');await page.reload();await ready();await page.locator('#review-reflection-tab').click();
  assert.equal(await outcome.inputValue(),'线代第二讲完成，错题归纳3条','保存中输入不能丢失');
  await page.locator('#daily-review-form button[type=submit]').click();await page.waitForFunction(()=>document.querySelector('#daily-review-state').textContent==='复盘已保存');
  const stored=await api(`daily-review/${day}`);assert.equal(stored.review.reflection_text,'保留原有复盘正文');assert.equal(stored.review.learning_outcome,'线代第二讲完成，错题归纳3条');
  await page.locator('#review-data-tab').click();assert.match(await page.locator('#daily-outcome-summary').innerText(),/错题归纳3条/);
  for(const [width,height] of [[360,640],[390,844],[768,1024],[1024,680]]) {
   await page.setViewportSize({width,height});
   await page.waitForFunction(()=>{
    const active=document.querySelector('.review-week-step.is-active').getBoundingClientRect();
    const strip=document.querySelector('#review-week-steps').getBoundingClientRect();
    return active.left>=strip.left-1&&active.right<=strip.right+1;
   });
   assert(await page.evaluate(width=>document.documentElement.scrollWidth<=width,width),
     await page.evaluate(()=>JSON.stringify([innerWidth,document.documentElement.scrollWidth,...Array.from(document.querySelectorAll('body *')).filter(n=>n.getBoundingClientRect().right>innerWidth&&!n.closest('#review-week-steps')).slice(0,8).map(n=>[n.id,n.className,n.getBoundingClientRect().right])])));
  }
  // 复盘错误有持久重试入口；重试成功后恢复草稿。
  await page.route(`**/api/daily-review/${other}`,route=>route.fulfill({status:503,contentType:'application/json',body:'{"detail":"测试读取失败"}'}));
  await page.goto(`${base}/review?date=${other}&scope=daily`);await page.locator('#review-retry').waitFor({state:'visible'});
  await page.unroute(`**/api/daily-review/${other}`);await page.locator('#review-retry').click();await ready();
  await page.locator('#review-reflection-tab').click();assert.equal(await outcome.inputValue(),'','不同日期不串成果');
  await page.goto(`${base}/review?date=${day}&scope=weekly`);await ready();
  assert.match(await page.locator('#weekly-outcomes').innerText(),/错题归纳3条/);
  for(const [width,height] of [[390,844],[768,1024]]) {
   await page.setViewportSize({width,height});await page.evaluate(()=>scrollTo(0,0));
   assert(await page.evaluate(width=>document.documentElement.scrollWidth<=width,width),
     await page.evaluate(()=>JSON.stringify([innerWidth,document.documentElement.scrollWidth,...Array.from(document.querySelectorAll('body *')).filter(n=>n.getBoundingClientRect().right>innerWidth&&!n.closest('#review-week-steps')).slice(0,8).map(n=>[n.id,n.className,n.getBoundingClientRect().right])])));
   await page.screenshot({path:`/tmp/daily-plan-outcomes-${width}.png`,fullPage:true});
  }
  await page.locator('.weekly-outcome-link').click();await ready();await page.locator('#review-reflection-tab').click();assert.equal(await outcome.inputValue(),'线代第二讲完成，错题归纳3条');
  assert.deepEqual(errors,[]);
  console.log('PASS: 滚动时计时与停止可见、请求中防重复/反馈、失败核对/重试、跨日无旧计时、成果草稿/保存竞态/日期隔离、日周范围、日周成果及四视口');
 } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
