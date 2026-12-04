// 只允许临时数据库；响应式面板、完成页签、历史编辑和全站一致性。
const {chromium}=require('playwright'),assert=require('node:assert/strict');
const base=process.env.DAILY_PLAN_TEST_URL;if(!base||!['127.0.0.1','localhost'].includes(new URL(base).hostname))throw Error('只允许本机隔离测试');
(async()=>{const b=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH});try{
 const p=await b.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true,timezoneId:'Asia/Shanghai'}),errors=[];p.on('pageerror',e=>errors.push(e.message));const api=async(path,method='GET',data)=>{const r=await p.request.fetch(base+'/api/'+path,{method,data});assert(r.ok(),await r.text());return r.json()};assert((await api('system/health')).database_path.startsWith('/tmp/'));
 const today=new Date().toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'}),d=new Date(today+'T12:00:00+08:00');d.setDate(d.getDate()-1);const yesterday=d.toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'});let math;const settings=await api('settings');await api('settings','PUT',{...settings,project_start_date:yesterday});
 for(const day of [today,yesterday]){const plan=await api('daily-plans/draft','POST',{date:day,energy:'normal',day_type:'normal',target_minutes:{math:180,english:45,computer:60}});await api(`daily-plans/${day}/approve`,'POST');const task=plan.tasks.find(t=>t.category==='math');if(day===today)math=task;await api(`daily-execution/${day}/segments`,'POST',{task_id:task.id,segment_kind:'effective',started_at:day+'T08:00:00',ended_at:day+'T08:45:00'});}
 await p.goto(base+'/execute');const card=p.locator(`[data-execution-task-id="${math.id}"]`);await card.waitFor();await card.locator('.task-start-button').click();assert(await p.locator('#execution-controls').isHidden(),'选细分之前不打开面板');await card.locator('[data-start-label-id=effective_math_course]').click();await p.waitForFunction(()=>!document.querySelector('#execute-stop').disabled);await p.locator('#execution-controls').waitFor();assert.equal(await p.locator('#execution-date-note,#execute-date-button').count(),0,'执行页删除日期界面');assert(await p.locator('main').evaluate(e=>e.inert),'手机抽屉明确聚焦，背景不能误操作');
 await p.waitForTimeout(330);const title=await p.locator('.execution-current-title').boundingBox(),label=await p.locator('.execution-current-label').boundingBox();assert(Math.abs(title.y-label.y)<4,'任务和细分在同一行');await p.locator('#execution-controls-close').click();await p.locator('#execution-mini').waitFor();assert(!(await p.locator('main').evaluate(e=>e.inert)));assert.equal(await p.locator('#execution-mini-title').innerText(),math.title+'／网课','迷你条显示当前任务及细分名称');await p.screenshot({path:'/tmp/mobile-execute-mini-390.png'});assert((await api('daily-execution/'+today)).active_segment,'收起不停止');await p.locator('#execution-complete-tab').click();await p.locator('#execute-submit-panel').waitFor();assert(await p.locator('#execute-panel').isHidden(),'完成情况独立页签');await p.locator('#execution-mini-open').click();await p.locator('#execution-controls').waitFor();await p.locator('#execute-stop').click();await p.locator('#execution-controls-fab').waitFor();assert(await p.locator('#execution-mini').isHidden());
 await p.locator('#execution-courses-tab').click();await p.setViewportSize({width:1100,height:844});await p.locator('#execution-controls').waitFor();assert(await p.locator('#execution-controls-fab').isHidden(),'电脑默认常驻，无需展开按钮');assert(await p.locator('#execution-controls-close').isHidden(),'电脑无收起按钮');const sheet=await p.locator('#execution-controls').boundingBox(),tasks=await p.locator('#execute-panel').boundingBox();assert(sheet.x>=tasks.x+tasks.width,'桌面右侧面板不能盖住课程');assert(!(await p.locator('main').evaluate(e=>e.inert)),'桌面保持可操作');await p.keyboard.press('Escape');assert(await p.locator('#execution-controls').isVisible(),'电脑Escape不隐藏常驻区');await p.reload();await p.locator('#execution-controls').waitFor();assert(await p.locator('#execute-stop').isDisabled(),'停止后刷新仍常驻');await p.waitForTimeout(450);await p.screenshot({path:'/tmp/desktop-execute-pinned-1100.png'});
 for(const width of [1000,1024,1280,1920]){await p.setViewportSize({width,height:844});await p.waitForTimeout(60);const right=await p.locator('#execution-controls').boundingBox(),left=await p.locator('#execute-panel').boundingBox();assert(right.x>=left.x+left.width&&right.x+right.width<=width,'宽屏左右布局完整可见 '+width);assert.equal(await p.locator('#execution-controls').getAttribute('role'),'region');assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'宽屏不横溢 '+width);}
 await p.setViewportSize({width:390,height:844});await p.locator('#execution-controls-fab').click();await p.waitForTimeout(430);await p.locator('#execution-controls-close').click();await p.setViewportSize({width:1100,height:844});await p.waitForTimeout(450);assert(await p.locator('#execution-controls').isVisible(),'收起途中切到桌面仍常驻');assert(!(await p.locator('main').evaluate(e=>e.inert)));
 await p.goto(base+'/execute?date='+yesterday);await p.locator('.history-date time').waitFor();await p.locator('#execution-controls').waitFor();assert.equal(await p.locator('#execute-date').inputValue(),yesterday);await p.locator('.chronology-browse').click();await p.locator('#add-segment').click();const dialog=p.locator('#segment-edit-dialog');await dialog.waitFor();assert((await dialog.locator('.segment-start').inputValue()).startsWith(yesterday));await dialog.locator('.segment-start').fill(yesterday+'T07:00');await dialog.locator('.segment-end').fill(yesterday+'T07:15');await dialog.locator('.segment-save').click();await dialog.waitFor({state:'hidden'});assert.equal((await api('daily-execution/'+yesterday)).segments.length,2,'历史页可以补录');await p.waitForFunction(()=>document.querySelector('.history-task').textContent.includes('60'));
 await p.setViewportSize({width:390,height:844});
 const nav=p.locator('.primary-nav');
 for(const [path,selected] of [['/?date='+today,'today'],['/execute','execute'],['/execute?date='+yesterday,'execute'],['/review?date='+today,'review'],['/settings','more'],['/gpt-workbench','more'],['/more','more']]){
  await p.goto(base+path);
  assert.deepEqual(await nav.locator('a').allTextContents().then(labels=>labels.map(label=>label.trim())),['计划','执行','复盘','更多']);
  assert.equal(await nav.locator('[aria-current]').getAttribute('data-nav'), selected);
  const bar=await p.locator('.site-header').boundingBox();
  assert.equal(bar.y+bar.height,844,'手机导航贴住视口底边');
  assert(await p.locator('.brand').isHidden(),'手机顶部交给页面内容');
  const surface=await nav.boundingBox();
  assert(surface.x>0&&surface.x+surface.width<390&&surface.y+surface.height<844,'同一块导航表面留出侧边和底边');
  assert.deepEqual(await nav.locator('use').evaluateAll(icons=>icons.map(icon=>icon.getAttribute('href').split('#').at(-1))),['nav-plan','nav-execute','nav-review','nav-more']);
  for(const link of await nav.locator('a').all()){
   const box=await link.boundingBox();
   assert(box.width>=44&&box.height>=44,'底部入口至少44px');
   assert(await link.locator('svg').isVisible(),'手机显示图标与文字');
   const marker=await link.evaluate(node=>getComputedStyle(node,'::after').content);
   assert.equal(marker!=='none',await link.getAttribute('data-nav')===selected,'陶土短线跟随当前页');
  }
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'页面无横向溢出');
 }
 await p.goto(base+'/execute?date='+yesterday);
 await nav.getByRole('link',{name:'更多'}).tap();
 await p.waitForURL('**/more?date='+yesterday);
 await p.locator('#more-title').waitFor();
 assert.deepEqual((await p.locator('.more-row').allTextContents()).map(label=>label.trim()),['设置','GPT 工作台','安装到桌面']);
 await p.evaluate(async()=>{
  await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  await Promise.all(document.getAnimations().map(animation=>animation.finished.catch(()=>{})));
 });
 await p.screenshot({path:'/tmp/daily-plan-more-390.png'});
 await p.getByRole('link',{name:'设置'}).tap();
 await p.waitForURL('**/settings?date='+yesterday);
 assert.equal(await nav.locator('[aria-current]').getAttribute('data-nav'),'more');
 await p.evaluate(()=>window.scrollTo(0,document.documentElement.scrollHeight));
 const save=await p.locator('.settings-save button[type=submit]').boundingBox();
 const bottomBar=await p.locator('.site-header').boundingBox();
 assert(save.y>=0&&save.y+save.height<=bottomBar.y,'页面末尾的保存按钮能完整滚到底栏上方');
 await nav.getByRole('link',{name:'复盘'}).tap();
 await p.waitForURL('**/review?date='+yesterday+'*');
 for(const width of [320,759,760,1100]){
  await p.setViewportSize({width,height:640});
  const bar=await p.locator('.site-header').boundingBox();
  assert(width<760?bar.y+bar.height===640:bar.y===0,'手机与宽屏导航在断点正确换位');
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 }
 await p.emulateMedia({reducedMotion:'reduce'});assert.equal(await p.locator('main').evaluate(e=>getComputedStyle(e).animationName),'none');assert.deepEqual(errors,[]);console.log('PASS: 手机抽屉、迷你条、独立完成页签、桌面侧栏、历史补录、全站底栏、更多与日期上下文');
}finally{await b.close()}})().catch(e=>{console.error(e);process.exitCode=1});
