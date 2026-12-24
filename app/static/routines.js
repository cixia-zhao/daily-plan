/* 清单独立于计时计划。所有操作都由显式提交触发。 */
window.Light = (() => {
  const params = new URLSearchParams(location.search);
  const hub = params.get('mode') === 'light' && params.get('from_hub') === '1';
  const direct = hub || params.has('routine');
  const names = {todo:'待办',habit:'习惯'};
  const states = {done:'已完成',skipped:'已跳过',rest:'主动休息',deferred:'已延期',pending:'未完成'};
  const days = '一二三四五六日';
  const list = $('#light-list');
  let data, sequence=0, opened=false, busy=false, composing=false;
  function protectForm(){
    let last, key;
    return payload=>{
      const text=JSON.stringify(payload);
      if(text!==last){last=text;key=generateRequestId();}
      return {...payload,request_id:key};
    };
  }
  const post = (url,body) => api('/api/'+url,{method:'POST',body:JSON.stringify(body)});
  const info = text => `<button type="button" class="light-info" aria-label="${esc(text)}"><i>i</i><span>${esc(text)}</span></button>`;
  document.addEventListener('keydown',event=>{
    if(event.key!=='Escape')return;
    const shown=$$('.light-info').find(b=>$('span',b).getClientRects().length);
    if(!shown)return;
    event.preventDefault();
    event.stopPropagation();
    shown.classList.add('dismissed');
  },true);
  function reviveInfo(event){
    event.target.closest?.('.light-info')?.classList.remove('dismissed');
  }
  for(const type of ['focusin','pointerover','click'])document.addEventListener(type,reviveInfo);
  const btn = (key,label,id='',css='ghost-button') => `<button type="button" class="${css}" data-act="${key}" data-rid="${id}">${label}</button>`;
  const dialog = document.createElement('dialog');
  dialog.className='light-dialog';
  dialog.setAttribute('aria-labelledby','light-title');
  document.body.append(dialog);
  dialog.addEventListener('compositionstart',()=>{composing=true;});
  dialog.addEventListener('compositionend',()=>{composing=false;});
  // 软键盘通常只改变视觉视口，固定外框应始终落在可见区内。
  const viewport=window.visualViewport;
  function fitFrame(){
    if(!viewport||!dialog.open)return;
    dialog.style.setProperty('--visible-height',viewport.height+'px');
    dialog.style.setProperty('--visible-top',viewport.offsetTop+'px');
  }
  viewport?.addEventListener('resize',fitFrame);
  viewport?.addEventListener('scroll',fitFrame);
  dialog.addEventListener('close',()=>{composing=false;});
  dialog.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
  dialog.addEventListener('keydown',e=>{e.stopPropagation();if((e.isComposing||composing) && e.key==='Enter')e.preventDefault();});
  bindDialogBackdropClose(dialog,()=>busy);
  function show(title,body,hint='') {
    dialog.classList.remove("fixed-frame");
    dialog.innerHTML=`<header><h2 id="light-title">${esc(title)}</h2>${hint?info(hint):''}${btn('close',uiIcon('close'),'','ui-icon-button ui-icon-button-close')}</header>
      ${body}<p role="alert" hidden></p>`;
    $('[data-act=close]',dialog).setAttribute('aria-label','关闭');
    if(!dialog.open) dialog.showModal();
    dialog.scrollTop=0;
    const heading=$('#light-title',dialog);
    heading.tabIndex=-1;
    heading.focus({preventScroll:true});
  }
  async function run(fn) {
    if(busy||composing)return;
    busy=true;
    try{await fn();}
    catch(err){
      const alertNode=$('[role=alert]',dialog);
      if(dialog.open && alertNode){alertNode.hidden=false;alertNode.textContent=err.message;alertNode.scrollIntoView({block:'nearest'});}
      else toast(err.message);
    }finally{busy=false;}
  }
  function cycle(x) {
    switch(x.schedule_type){
      case 'weekly':return '周'+x.weekdays.map(n=>days[n-1]).join('、');
      case 'every_n_days':return '每隔 '+x.interval+' 天'+(x.from_completion?'　完成后顺延':'　固定周期');
      case 'weekly_goal':return '本周 '+(x.week_count||0)+' / '+x.weekly_goal+' 次';
      case 'once_date':return x.anchor_date===data.date?'':x.anchor_date;
      default:return '每天';
    }
  }
  const line=(label,value='')=>`<div class="paper-line">${label}<span>${value}</span></div>`;
  const choice=(key,title,description,id='')=>btn(key,`<div>${title}<small>${description}</small></div>${uiIcon('next')}`,id,'paper-line');
  const switcher=(name,label,on)=>`<label class="paper-line">${label}<input type="checkbox" role="switch" name="${name}" ${on?'checked':''}></label>`;
  function itemRow(x,manage=false) {
    const pending=x.status==='pending', failed=x.sync==='failed';
    const sub=failed?(x.status==='done'?'已完成，':'')+'暂未同步到 Hub':
      manage?[cycle(x),x.remind_time||'不提醒'].join('　'):
      x.sync==='synced'?'已同步到 Hub':!pending?states[x.status]+(x.moved_to||''):
      x.schedule_type==='daily'?'':x.from_completion&&data.date>todayIso()?'预计　'+cycle(x):cycle(x);
    const right=failed?btn('retry','重试同步',x.id,'paper-link'):
      manage?(x.enabled?pencil(x):btn('pause','恢复',x.id,'paper-link'))+trash(x,true):
      x.sync==='synced'&&!pending&&data.date===todayIso()?btn('toggle','撤销',x.id,'paper-link'):
      `<span>${x.hub_item_id?'来自 Hub':x.remind_time||''}</span>`;
    return `<div class="light-row" data-item="${x.id}">
      ${!manage&&data.date===todayIso()&&x.status!=='deferred'?btn('toggle',pending?'':x.status==='done'?'✓':'−',x.id,'light-mark'):''}
      ${btn(manage?'edit':'detail',`<strong>${esc(x.title)}</strong>${sub?`<small>${esc(sub)}</small>`:''}`,x.id,'light-name')}
      ${right}</div>`;
  }
  function paint(){
    const items=data.items;
    const finished=items.filter(x=>x.status!=='pending'&&x.sync!=='failed');
    const remaining=items.filter(x=>x.status==='pending').length;
    const count=$('#light-count');
    if(count)count.textContent=remaining||'';
    list.innerHTML=(page==='today'?'<div class="plan-pending">还有 '+remaining+' 项</div>':'')+'<div class="light-sheet">'+Object.entries(names).map(([k,label])=>{
      const pending=items.filter(x=>x.kind===k&&(x.status==='pending'||x.sync==='failed'));
      return `<section><header><h3>${label}</h3>
        ${data.date>=todayIso()?btn('add',uiIcon('plus'),k,'ui-icon-button'):''}</header>
        ${pending.map(x=>itemRow(x)).join('')||'<p class="muted">'+(data.counts[k].total?'已处理':'暂无'+label)+'</p>'}</section>`;
    }).join('')+(finished.length?`<details><summary>已处理<small>${finished.length} 项</small>${uiIcon('down')}</summary>${finished.map(x=>itemRow(x)).join('')}</details>`:'')+'</div>'
      +(data.date===todayIso()?btn('manage','管理规则 '+uiIcon('next'),'','paper-link'):'');
    $$('[data-act=add]',list).forEach(b=>b.setAttribute('aria-label','新增'+names[b.dataset.rid]));
    $$('.light-mark',list).forEach(b=>b.setAttribute('aria-label',(b.textContent?'撤销':'完成')+b.nextElementSibling.firstElementChild.textContent));
  }
  async function load(date=todayIso()){
    if(!list)return;
    const seq=++sequence;
    if(date!==data?.date) list.textContent='正在读取…';
    try{
      const result=await api('/api/routines?day='+date);
      if(seq!==sequence)return;
      data=result;paint();
      if(!opened&&direct){
        opened=true;
        if(hub){
          history.replaceState(null,'',location.pathname+'?date='+date);
          const id=Number(params.get('hub_item_id'));
          const title=params.get('title')||params.get('origin_title');
          if(!Number.isSafeInteger(id)||id<=0||!title||(params.get('bucket')||'A')!=='A')return toast('请从 Hub 重新选择 A 类事务');
          show(title,'<p class="muted">来自 Hub　简单事项</p>'+line('加入日期','今天　'+date.slice(5).replace('-','/'))+
            switcher('notify','微信提醒',false)+'<label class="paper-line" hidden>提醒时间<input type="time" value="20:00"></label><p class="light-detail">'+esc(params.get('detail')||'')+'</p><p>勾选完成后，Hub 中的这件事也会完结。</p>'+btn('import','加入今日待办',id,'primary'));
          const toggle=$('[name=notify]',dialog);
          toggle.onchange=()=>toggle.parentElement.nextElementSibling.hidden=!toggle.checked;
        }else{
          const x=data.items.find(x=>x.id===Number(params.get('routine')));
          if(x)detail(x);
        }
      }
    }catch(e){if(seq===sequence){list.innerHTML=btn('reload','读取失败，重新加载');$('[data-act=reload]',list).onclick=()=>load(date);}}
  }
  const weekday=value=>(new Date(value+'T12:00:00').getDay()+6)%7;
  const reduced=()=>matchMedia('(prefers-reduced-motion: reduce)').matches;
  const pencil=x=>`<button type="button" class="paper-link pencil" data-act="edit" data-rid="${x.id}" aria-label="编辑${esc(x.title)}">${uiIcon('edit')}</button>`;
  const trash=(x,management=false)=>`<button type="button" class="paper-link rule-trash" data-act="${management?'remove-rule':'remove'}" data-rid="${x.id}" aria-label="删除${esc(x.title)}">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M9 6V3h6v3M5 6l1 14q0 1 1 1h10q1 0 1-1l1-14M10 10v7M14 10v7"/></svg></button>`;
  function confirmRemove(x,management){
    const note=x.hub_item_id?'仅移除今日航线中的待办和提醒，Hub 原事务会保留。':
      x.schedule_type==='once_date'?'这条事项将从清单中移除，相关提醒也会取消。':
      '从今天起不再安排或提醒，已有的打卡和复盘记录会保留。';
    show('删除这条'+names[x.kind]+'？',`<p class="delete-name"><strong>${esc(x.title)}</strong></p><p class="muted">${note}</p>
      <div class="delete-actions">${btn(management?'manage-back':'detail','取消',x.id)}${btn('confirm-remove','确认删除',x.id,'primary')}</div>`);
  }
  function segments(options,value,key){
    const keys=Object.keys(options);
    return `<div class="paper-segments" style="--cols:${keys.length};--idx:${keys.indexOf(value)}">${keys.map(v=>`<button type="button" data-${key}="${v}" aria-pressed="${v===value}">${options[v]}</button>`).join('')}</div>`;
  }
  function selectSegment(button){
    const bar=button.parentElement;
    Array.from(bar.children).forEach((b,i)=>{
      b.setAttribute('aria-pressed',String(b===button));
      if(b===button)bar.style.setProperty('--idx',i);
    });
  }
  function fixedFrame(direction=1){
    dialog.classList.add('fixed-frame');
    fitFrame();
    const body=$('.frame-body',dialog);
    if(body&&!reduced())body.animate([{opacity:.55,transform:'translateX('+direction*10+'px)'},{opacity:1,transform:'none'}],{duration:180,easing:'ease-out'});
  }
  let lastFilter='all';
  function manage(filter='all'){
    const rows=data.rules.concat(data.failed.filter(x=>!data.rules.some(r=>r.id===x.id)));
    const groups=[true,false].map(on=>{
      const group=rows.filter(x=>x.enabled===on);
      return group.length?`<section><p class="muted">${on?'已启用':'已暂停'}</p>${group.map(x=>itemRow(x,true)).join('')}</section>`:'';
    }).join('');
    const legacy=data.legacy.length?`<section data-legacy><h3>旧计划未处理　${data.legacy.length}</h3><p>需计时的项目保留原记录，仅将无需计时的加入今天。</p>`+
      data.legacy.map(x=>`<div class="light-row">${esc(x.plan_date)}　${esc(x.title)}　${x.estimated_minutes} 分 ${btn('legacy','加入待办',x.id)}</div>`).join('')+'</section>':'';
    show('管理规则',segments({all:'全部',...names},filter,'filter')+'<div class="frame-body rule-list">'+groups+legacy+'</div>'+btn('add','添加规则','','primary'));
    fixedFrame();
    const area=$('.rule-list',dialog),nodes=$$('[data-item]',area);
    let generation=0;
    async function apply(value,animate){
      const id=++generation;
      lastFilter=value;
      $('[data-act=add]',dialog).dataset.rid=value==='habit'?'habit':'todo';
      const before=new Map(),out=[];
      for(const node of nodes){
        const rule=rows.find(x=>x.id===+node.dataset.item);
        const hide=value!=='all'&&value!==rule.kind;
        node.getAnimations().forEach(a=>a.cancel());
        if(!node.hidden)before.set(node,node.getBoundingClientRect().top);
        if(animate&&hide&&!node.hidden)out.push(node.animate([{opacity:1},{opacity:0}],{duration:120,fill:'forwards'}).finished);
      }
      if(out.length)await Promise.allSettled(out);
      if(id!==generation||!area.isConnected)return;
      for(const node of nodes){
        node.getAnimations().forEach(a=>a.cancel());
        node.hidden=value!=='all'&&rows.find(x=>x.id===+node.dataset.item).kind!==value;
      }
      $$('section',area).forEach(group=>group.hidden=group.hasAttribute('data-legacy')?value==='habit':!$('[data-item]:not([hidden])',group));
      if(!animate)return;
      for(const node of nodes.filter(n=>!n.hidden)){
        const delta=before.get(node)-node.getBoundingClientRect().top;
        if(!before.has(node))node.animate([{opacity:0},{opacity:1}],{duration:160,easing:'ease-out'});
        else if(delta)node.animate([{transform:'translateY('+delta+'px)'},{transform:'none'}],{duration:230,easing:'ease-out'});
      }
    }
    apply(filter,false);
    $$('[data-filter]',dialog).forEach(b=>b.onclick=()=>{selectSegment(b);apply(b.dataset.filter,!reduced());});
  }
  function dots(x,week=false){
    const start=shiftDays(data.date,week?-weekday(data.date):-6);
    return '<div class="paper-dots">'+Array.from(days,(_,i)=>{
      const day=shiftDays(start,i), status=x.recent?.[day];
      return `<span class="${status||''}" title="${day} ${states[status]||'未记录'}">${status==='rest'?'休':days[weekday(day)]}</span>`;
    }).join('')+'</div>';
  }
  function detail(x){
    const editable=data.date===todayIso()&&x.status==='pending';
    const delivery={simulated:'已模拟提醒',expired:'提醒已过期',sent:'提醒已受理',failed:'提醒未确认'};
    show(x.title,`<div class="paper-line muted">${names[x.kind]}　${cycle(x)}${editable?'<span class="rule-tools">'+pencil(x)+trash(x)+'</span>':states[x.status]}</div>
      ${x.detail?`<p class="light-detail">${esc(x.detail)}</p>`:''}
      ${line('微信提醒'+info('仅发送脱敏标题和站内链接。'),[delivery[x.delivery],x.remind_time||'关闭'].filter(Boolean).join(' '))}
      ${x.kind==='habit'?'<p>近 7 天</p>'+dots(x):editable?btn('move','这次延期<span>明天</span>'+uiIcon('next'),x.id,'paper-line'):''}
      ${editable?btn('skip',(x.kind==='habit'?'今天休息':'跳过这次')+uiIcon('next'),x.id,'paper-line')+btn('toggle',x.kind==='habit'?'完成打卡':'完成这次',x.id,'primary'):''}`);
  }
  function spec(x){
    const keys=['kind','title','detail','schedule_type','anchor_date','interval','weekdays','weekly_goal','enabled','from_completion','smart','remind_time','push_title'];
    return Object.fromEntries(keys.map(k=>[k,x[k]]));
  }
  function subpage(title,body,back){
    show(title,body);
    const header=$('header',dialog);
    header.insertAdjacentHTML('afterbegin',btn('back','<svg width="26" height="26" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="2"><path d="M20 12H4m7-7-7 7 7 7"/></svg>','','paper-link'));
    const button=header.firstElementChild;
    button.setAttribute('aria-label','返回');
    button.onclick=()=>{if(!composing&&!busy)back();};
  }
  function repeatPage(x,back){
    const r={...x};
    let form;
    function paintMode(selector){
      const weekly=['weekly','weekly_goal'].includes(r.schedule_type);
      const step=(key,max,unit)=>`<div class="paper-step">${btn('less','−')}<label>每${unit==='次'?'周':''} <input type="number" name="${key}" value="${r[key]}" min="1" max="${max}" required> ${unit}</label>${btn('more','＋')}</div>`;
      let body='';
      if(weekly){
        if(r.kind==='habit')body+=segments({weekly:'指定星期',weekly_goal:'自由完成'},r.schedule_type,'mode');
        if(r.schedule_type==='weekly'){
          body+=`<div class="light-days">${Array.from(days,(d,i)=>`<label><input type="checkbox" value="${i+1}" ${r.weekdays.includes(i+1)?'checked':''}><span>${d}</span></label>`).join('')}</div>`;
        }else{
          body+='<div>每周目标'+info('每天至多一次，周一重新计算。')+'</div>'+step('weekly_goal',7,'次')+
            line('本周进度','已完成 '+(r.week_count||0)+' / <b data-target></b> 次')+dots(r,true)+
            '<div>提醒方式'+info('智能提醒只在本周剩余天数不多于剩余次数时触发。')+'</div>'+segments({daily:'每日提醒',smart:'智能提醒'},r.smart?'smart':'daily','smart');
        }
      }else if(r.schedule_type==='every_n_days'){
        body='<p>间隔</p>'+step('interval',3650,'天')+'<div>计算方式'+info('固定日期从首次安排推算，顺延从上次完成或跳过时推算。')+'</div>'+
          segments({fixed:'固定日期',rolling:'按完成日顺延'},r.from_completion?'rolling':'fixed','basis')+
          line('首次安排',r.anchor_date.slice(5).replace('-','/'))+line('上次完成',r.last_completed?.slice(5).replace('-','/')||'暂无')+
          line(r.from_completion?'预计日期':'接下来','<small data-dates></small>');
      }
      if(!form){
        subpage(weekly?'每周安排':'每隔几天',`<form class="frame-body repeat-form">${objectName(x)}${body}</form>`,()=>form.requestSubmit());
        fixedFrame();
        form=$('form',dialog);
      }else{
        const template=document.createElement('template');
        template.innerHTML=body;
        const replacement=$('.paper-segments',template.content);
        while(selector.nextSibling)selector.nextSibling.remove();
        while(replacement.nextSibling)form.append(replacement.nextSibling);
        $('[role=alert]',dialog).hidden=true;
      }
      const input=$('input[type=number]',form);
      if(input){
        function sync(){
          if(!input.validity.valid)return;
          const n=r[input.name]=Number(input.value);
          if(input.name==='weekly_goal')return $('[data-target]',form).textContent=n;
          let start=r.anchor_date;
          if(r.from_completion){
            if(r.last_completed)start=[start,shiftDays(r.last_completed,n)].sort().pop();
            if(start<data.date)start=data.date;
          }else if(start<data.date){
            start=shiftDays(start,n*Math.ceil((Date.parse(data.date)-Date.parse(start))/86400000/n));
          }
          $('[data-dates]',form).textContent=[0,1,2].map(i=>shiftDays(start,n*i).slice(5).replace('-','/')).join('　');
        }
        input.oninput=sync;
        $('[data-act=less]',form).onclick=()=>{input.stepDown();sync();};
        $('[data-act=more]',form).onclick=()=>{input.stepUp();sync();};
        sync();
      }
      form.onchange=()=>{if($('.light-days',form))r.weekdays=$$('input:checked',form).map(b=>+b.value);};
      $$('[data-mode],[data-basis],[data-smart]',form).forEach(b=>b.onclick=()=>{
        if(b.dataset.mode)r.schedule_type=b.dataset.mode;
        if(b.dataset.basis)r.from_completion=b.dataset.basis==='rolling';
        if(b.dataset.smart){r.smart=b.dataset.smart==='smart';selectSegment(b);return;}
        selectSegment(b);
        paintMode(b.parentElement);
      });
      form.onsubmit=e=>{
        e.preventDefault();
        if(composing)return;
        if(r.schedule_type==='weekly'&&!r.weekdays.length){
          const alert=$('[role=alert]',dialog);alert.hidden=false;alert.textContent='请选择星期';return;
        }
        Object.assign(x,r);back();
      };
    }
    paintMode();
  }
  function picker(input){
    if(!input?.showPicker)return;
    const value=document.createElement('span');
    input.before(value);
    input.classList.add('picker-input');
    const refresh=()=>{value.textContent=input.value===todayIso()?'今天':input.value||'请选择';};
    input.addEventListener('input',refresh);refresh();
    input.onclick=()=>{try{input.showPicker();}catch{input.classList.remove('picker-input');value.remove();}};
  }
  function objectName(x){
    return x.title?.trim()?'<h3 class="object-name">'+esc(x.title)+'</h3>':'';
  }
  function notePage(x,back){
    subpage('详细说明',`<div class="frame-body note-body">${objectName(x)}<textarea aria-label="详细说明" maxlength="3000" placeholder="写下具体步骤或备注">${esc(x.detail||'')}</textarea><small>仅在站内显示</small></div>`,()=>{
      x.detail=$('textarea',dialog).value;back();
    });
    fixedFrame();
  }
  function reminderPage(x,back){
    let custom=!!x.push_title;
    subpage('微信提醒',`<form class="frame-body reminder-form">${objectName(x)}
      <div class="paper-line">开启提醒${info('只发送提醒标题和站内链接。事项名称和详细说明留在站内。')}<input aria-label="开启提醒" type="checkbox" name="notify" role="switch" ${x.remind_time?'checked':''}></div>
      <div data-options><label class="paper-line">提醒时间<input name="remind_time" type="time" value="${x.remind_time||x.lastTime||'20:00'}">${uiIcon('next')}</label>
      <p>微信标题</p>${segments({generic:'通用文案',custom:'自定义'},custom?'custom':'generic','caption')}
      <input name="push_title" aria-label="微信标题" maxlength="48" placeholder="填写脱敏标题" value="${esc(x.push_title||x.lastCaption||'')}">
      <p>发送预览</p><div class="send-preview"><small>今日航线</small><div></div><span>查看${names[x.kind]}</span></div></div></form>`,()=>{
        if(!form.reportValidity())return;
        x.lastTime=f.remind_time.value;x.lastCaption=f.push_title.value.trim();
        x.remind_time=f.notify.checked?x.lastTime:null;
        x.push_title=custom?x.lastCaption:'';
        back();
      });
    fixedFrame();
    const form=$('form',dialog),f=form.elements;
    picker(f.remind_time);
    function refresh(){
      const enabled=f.notify.checked;
      $('[data-options]',form).hidden=!enabled;
      f.remind_time.required=enabled;
      f.push_title.hidden=!custom;
      f.push_title.disabled=!enabled||!custom;
      f.push_title.setCustomValidity(custom&&enabled&&(!f.push_title.value.trim()||/[<>]/.test(f.push_title.value))?'请填写不含尖括号的脱敏标题':'');
      $('.send-preview div',form).textContent=custom?f.push_title.value.trim()||'填写脱敏标题':'例行提醒时间到了';
    }
    form.onsubmit=e=>e.preventDefault();
    f.notify.onchange=f.push_title.oninput=refresh;
    $$('[data-caption]',form).forEach(b=>b.onclick=()=>{selectSegment(b);custom=b.dataset.caption==='custom';refresh();});
    refresh();
  }
  function editor(original){
    const x={week_count:0,anchor_date:data.date,weekdays:[],weekly_goal:3,interval:4,enabled:true,...original};
    const protect=protectForm();
    const defaults={todo:'once_date',habit:'daily'};
    let chosen=!!original.id,free=false;
    function draw(returning=false){
      const mode=()=>x.schedule_type==='weekly_goal'?'weekly':x.schedule_type;
      const body=`<form class="light-form rule-form">
        ${x.id?'':segments(names,x.kind,'kind')}
        <div class="frame-body">
        <label class="paper-name">名称<input name="title" value="${esc(x.title||'')}" required maxlength="200"></label>
        ${x.hub_item_id?'':`<label class="paper-line">开始日期<input name="anchor_date" type="date" required value="${x.anchor_date}">${uiIcon('next')}</label>
        <div class="repeat-bar">重复${segments({once_date:'不重复',daily:'每天',weekly:'每周',every_n_days:'每隔几天'},mode(),'mode')}</div>`}
        ${btn('reminder','微信提醒<span>'+(x.remind_time||'关闭')+'</span>'+uiIcon('next'),'','paper-line')}
        ${btn('note','详细说明<span>'+(x.detail?'已填写':'')+'</span>'+uiIcon('next'),'','paper-line')}
        ${x.id?switcher('enabled','启用规则',x.enabled):''}
        <small class="muted" data-transfer>逾期未完成时，仅将标题转交 Hub。详情留在站内。</small>
        </div><button class="primary" type="submit">${x.id?'保存修改':'添加'}</button></form>`;
      if(x.id)subpage('编辑规则',body,()=>manage(lastFilter));else show('添加事项',body);
      fixedFrame(returning?-1:1);
      const form=$('form',dialog),f=form.elements;
      picker(f.anchor_date);
      function read(){
        x.title=f.title.value;
        if(f.anchor_date)x.anchor_date=f.anchor_date.value;
        x.enabled=f.enabled?.checked??true;
      }
      function update(){
        $('[data-transfer]',form).style.visibility=!x.hub_item_id&&x.kind==='todo'&&mode()==='once_date'?'visible':'hidden';
        const selected=$('[data-mode="'+mode()+'"]',form);
        if(selected)selectSegment(selected);
      }
      update();
      $$('[data-kind]',form).forEach(b=>b.onclick=()=>{
        if(x.kind===b.dataset.kind||composing)return;
        selectSegment(b);
        x.kind=b.dataset.kind;
        if(!chosen)x.schedule_type=defaults[x.kind];
        else if(x.schedule_type==='weekly_goal'){free=true;x.schedule_type='once_date';}
        else if(free&&x.kind==='habit')x.schedule_type='weekly_goal';
        update();
      });
      const back=()=>draw(true);
      $('[data-act=reminder]',form).onclick=()=>{read();reminderPage(x,back);};
      $('[data-act=note]',form).onclick=()=>{read();notePage(x,back);};
      $$('[data-mode]',form).forEach(b=>b.onclick=()=>{
        if(!f.anchor_date.reportValidity()||composing)return;
        read();chosen=true;free=false;
        if(b.dataset.mode!==mode())x.schedule_type=b.dataset.mode;
        update();
        if(['weekly','every_n_days'].includes(mode()))repeatPage(x,back);
      });
      form.onsubmit=e=>{
        e.preventDefault();
        if(composing||busy)return;
        read();
        const commit=once=>run(()=>save('routines',protect({rule:spec(x),id:x.id,once})));
        if(x.id&&x.enabled&&original.enabled&&x.schedule_type!=='once_date'&&
          ['schedule_type','anchor_date','interval','weekdays','weekly_goal','from_completion','smart'].every(k=>JSON.stringify(original[k])===JSON.stringify(x[k]))&&
          data.items.some(item=>item.id===x.id&&item.status==='pending')){
          const previous=original.remind_time||'不提醒',next=x.remind_time||'不提醒';
          const change=previous===next?'':'　'+previous+' 改为 '+next;
          subpage('修改哪一次？','<p>'+esc(x.title)+change+'</p>'+choice('today','仅今天','下次仍按原规则安排。')+choice('future','今天及以后','从今天起使用修改后的规则。'),draw);
          $('[data-act=today]',dialog).onclick=()=>commit(true);
          $('[data-act=future]',dialog).onclick=()=>commit(false);
        }else commit(false);
      };
    }
    draw();
  }
  let undoBar;
  function offerUndo(message,title,undo){
    undoBar?.remove();
    const bar=undoBar=document.createElement('div');
    bar.className='undo-bar';
    bar.setAttribute('role','status');
    bar.innerHTML='<span>'+esc(message)+'<small>'+esc(title)+'</small></span><button type="button">撤回</button>';
    (dialog.open?dialog:document.body).append(bar);
    const timer=setTimeout(()=>bar.remove(),6000);
    $('button',bar).onclick=()=>run(async()=>{
      clearTimeout(timer);
      bar.remove();
      await undo();
    });
  }
  async function save(path,body,stay=false){
    const result=await post(path,body);
    undoBar?.remove();
    const id=body.id||Number(path.split('/')[1]);
    const item=data.rules.find(r=>r.id===id)||data.items.find(r=>r.id===id);
    const label=path.endsWith('/delete')?'已删除'+names[item.kind]:body.move?'已延期':
      body.status?({skipped:'已跳过这次',rest:'今天休息',done:'已完成',pending:'已恢复未完成'})[body.status]:
      body.rule?.enabled===false?'已暂停规则':item?.enabled===false?'已恢复规则':'已修改规则';
    dialog.close();
    await load(data.date);
    if(stay)manage(lastFilter);
    if(result.undo&&item){
      offerUndo(label,item.title,async()=>{
        await post('routines/'+id+'/undo',{token:result.undo});
        await load(data.date);
        if(dialog.open)manage(lastFilter);else toast('已撤回');
      });
    }else if(item?.hub_item_id&&body.status==='done'){
      const linked=data.items.find(r=>r.id===id);
      offerUndo(linked?.sync==='failed'?'本地已完成，Hub 同步失败':label,item.title,()=>{
        if(data.date!==body.day||data.items.find(r=>r.id===id)?.status!=='done')return toast('事项已变化，请刷新查看');
        return action({dataset:{act:'toggle',rid:id}});
      });
    }else if(data.failed.length)toast('本地已保存，管理规则中可重试同步');
  }
  async function action(b){
    const {act,rid}=b.dataset;
    if(act==='close')return dialog.close();
    if(act==='reload')return;
    if(act==='manage')return manage();
    if(act==='add')return editor({kind:rid,schedule_type:rid==='habit'?'daily':'once_date'});
    if(act==='import')return save('routines',{hub_item_id:+rid,hub_origin_title:params.get('origin_title')||params.get('title'),rule:{remind_time:$('[name=notify]',dialog).checked?$('input[type=time]',dialog).value||null:null,title:params.get('title')||params.get('origin_title'),detail:params.get('detail')||''}});
    if(act==='legacy')return save('routines/legacy/'+rid,{},true);
    if(act==='retry')return save('routines/'+rid+'/retry',{},dialog.open);
    if(!rid)return;
    const rule=data.rules.find(r=>r.id===+rid);
    const x=data.items.find(r=>r.id===+rid)||rule||data.failed.find(r=>r.id===+rid);
    const mark=(status,extra={})=>save('routines/'+rid+'/check',{day:data.date,status,...extra});
    if(act==='manage-back')return manage(lastFilter);
    if(act==='remove'||act==='remove-rule')return confirmRemove(rule||x,act==='remove-rule');
    if(act==='confirm-remove')return save('routines/'+rid+'/delete',{title:(rule||x).title});
    if(act==='detail')return detail(x);
    if(act==='edit'&&x.sync==='failed')return show(x.title,'<p>请先在 Hub 核对状态，再重试同步。重试会先读取对端状态。</p>'+btn('retry','重试同步',rid));
    if(act==='edit')return editor(rule||x);
    if(act==='pause')return save('routines',{id:+rid,rule:{...spec(rule),enabled:!rule.enabled}},true);
    if(act==='skip')return mark(x.kind==='habit'?'rest':'skipped');
    if(act==='move'){
      const next=shiftDays(data.date,1);
      return show('仅延期这一次',`<label>改到<input type="date" min="${next}" value="${next}"></label>${btn('defer','确认延期',rid,'primary')}`);
    }
    if(act==='defer')return mark('pending',{move:$('input',dialog).value});
    if(act==='toggle'){
      if(x.status==='done'&&x.hub_item_id)return show('撤销完成？','<p>'+esc(x.title)+'</p>'+choice('reopen','同时恢复 Hub 事务','这里恢复为待办，Hub 中也重新打开。',rid)+choice('local','仅撤销今日勾选','Hub 中的事务保持完结。',rid));
      return mark(x.status==='pending'?'done':'pending');
    }
    if(act==='reopen'||act==='local')return mark('pending',{reopen:act==='reopen'});
  }
  for(const root of [dialog,list])root?.addEventListener('click',e=>{
    const b=e.target.closest('[data-act]');
    if(b)run(()=>action(b));
  });
  function railContent(t,b,extra=0,effective=false) {
    const goal=t.estimated_minutes*60, total=(b?.total_seconds||0)+extra, eff=(b?.effective_seconds||0)+(effective?extra:0);
    const percent=n=>Math.min(100,Math.max(0,goal?n/goal*100:0))+'%';
    const reached=goal>0&&total>=goal;
    const perfect=t.total_goal&&t.completion_override!==false&&goal>0&&eff>goal;
    return `<span class="rail-amount">${Math.floor(total/60)} 分${perfect?'<em>✓</em>':(reached&&t.total_goal&&t.completion_override!==false)||t.completed?' ✓':''}</span>
      <span class="rail-base"><i style="width:${percent(total)}"></i><i style="width:${percent(eff)}"></i><i class="rail-gold" style="width:${percent(total-goal)}"></i></span>
      <span class="rail-goal">${reached?'':goal?t.estimated_minutes+' 分':'不限'}</span>
      <span class="rail-tip">有效 ${Math.floor(eff/60)} 分　总计 ${Math.floor(total/60)} 分　计划 ${t.estimated_minutes} 分${perfect?'　完美完成':''}</span>`;
  }
  function rail(t,b){
    return `<button type="button" class="goal-rail" data-rail="${t.id}">${railContent(t,b)}</button>`;
  }
  function tick(t,b,elapsed,running,effective){
    const node=$('[data-rail="'+t.id+'"]');
    if(!node)return;
    node.classList.toggle('glow',running&&t.estimated_minutes>0&&(b?.total_seconds||0)+elapsed>t.estimated_minutes*60);
    const text=railContent(t,b,elapsed,effective);
    if(node._last===text)return;
    node._last=text;
    const template=document.createElement('template');
    template.innerHTML=text;
    for(const selector of ['.rail-amount','.rail-goal','.rail-tip']){
      const src=template.content.querySelector(selector), dest=$(selector,node);
      if(dest.innerHTML!==src.innerHTML)dest.innerHTML=src.innerHTML;
    }
    $$('i',node).forEach((el,i)=>el.style.width=template.content.querySelectorAll('i')[i].style.width);
  }
  function check(state,submit,undo=null){
    const sorted=[...state.tasks].sort((a,b)=>Number(a.completed)-Number(b.completed)||b.estimated_minutes-a.estimated_minutes);
    const board=t=>state.task_execution_board.find(b=>b.task_id===t.id);
    const extra=sorted.filter(t=>!t.completed&&!t.estimated_minutes);
    const group=done=>sorted.filter(t=>!!t.completed===done);
    const pending=group(false).filter(t=>t.estimated_minutes);
    const row=t=>`<section class="check-row" data-task="${t.id}"></section>`;
    show('核对完成情况',(undo?`<div class="undo-line" role="status">${esc(undo.title)}${btn('undo','撤销','','paper-link')}</div>`:'')+
      pending.map(row).join('')+
      '<details><summary class="paper-line">已达标<span>'+group(true).length+' 项</span>'+uiIcon('down')+'</summary>'+group(true).map(row).join('')+'</details>'+(extra.length?'<details><summary class="paper-line">未设目标<span>'+extra.length+' 项</span>'+uiIcon('down')+'</summary>'+extra.map(row).join('')+'</details>':''));
    async function apply(id,payload,quick=null,keep=false){
      const old=$$('.check-row',dialog).filter(el=>+el.dataset.task!==id);
      const pos=dialog.scrollTop;
      const result=await submit(id,payload);
      if(!dialog.open)return;
      check(result,submit,quick);
      for(const el of old){
        const next=$('[data-task="'+el.dataset.task+'"]',dialog);
        if(next)next.replaceWith(el);
      }
      if(keep)dialog.scrollTop=pos;
    }
    if(undo)$('[data-act=undo]',dialog).onclick=()=>run(()=>apply(undo.id,undo.payload));
    sorted.forEach(t=>{
      const section=$('[data-task="'+t.id+'"]',dialog);
      const records=state.manual_records.filter(r=>r.task_id===t.id);
      const labels=settings?.effective_labels_by_category?.[t.category] || [];
      section.innerHTML=`<div class="check-head"><button type="button" class="paper-line" aria-expanded="false" aria-controls="correction-${t.id}"><strong>${esc(t.title)}</strong>
        <span>总计 ${board(t)?.total_minutes||0} 分　计划 ${t.estimated_minutes} 分</span>${uiIcon('down')}</button>
        <label class="quick-mark"><input type="checkbox" aria-label="${t.completed?'取消完成':'完成'}${esc(t.title)}" ${t.completed?'checked':''}></label></div>
        <div class="check-body" id="correction-${t.id}" inert><form class="light-form">
        ${t.completion_override!=null?btn('auto','恢复自动判定','','paper-link'):''}
        ${records.length?`<label>补记记录<select name="record"><option value="">新增补记</option>${records.map(r=>`<option value="${r.id}">${esc(r.label_name)} ${r.minutes} 分</option>`).join('')}</select></label>`:''}
        ${labels.length?`<label>有效细分<select name="detailLabel"><option value="">未细分</option>${labels.map(l=>`<option value="${esc(l.id)}">${esc(l.name)}</option>`).join('')}</select></label>`:''}
        <div>补计有效时间 ${info('留空不加时。修正旧补记时清空分钟并保存可撤销该笔。带起止时间的补记可在时间轴修正。')}</div>
        <div class="light-minutes"><input aria-label="补计有效时间" name="minutes" type="number" min="1" max="1440" placeholder="新增分钟">分${btn('plus','+15',15)}${btn('plus','+60',60)}</div>
        ${btn('range','＋ 添加起止时间','','paper-link')}
        <div class="light-grid" hidden><label>开始<input type="time" name="start"></label><label>结束<input type="time" name="end"></label></div>
        <button type="submit" class="primary">保存</button></form></div>`;
      const header=$('.check-head button',section),quick=$('.quick-mark input',section);
      function expand(row,open){
        row.toggleAttribute('open',open);
        $('.check-head button',row).setAttribute('aria-expanded',String(open));
        $('.check-body',row).inert=!open;
      }
      header.onclick=()=>{
        const opening=!section.hasAttribute('open');
        $$('.check-row[open]',dialog).forEach(row=>expand(row,false));
        expand(section,opening);
      };
      const form=$('form',section), f=form.elements,m=f.minutes,a=f.start,z=f.end;
      let override=t.completion_override??null;
      const directSave=protectForm();
      quick.onchange=()=>{
        const value=quick.checked;
        quick.checked=!!t.completed;
        if(m.value||a.value||z.value||f.record?.value||override!==(t.completion_override??null)){
          if(!section.hasAttribute('open')) header.click();
          m.focus();
          toast('请先保存这项补记或修正');
          return;
        }
        run(()=>apply(t.id,directSave({day:state.date,completed:value}),{
          id:t.id,title:t.title+(value?' 已完成':' 已取消完成'),
          payload:{day:state.date,completed:t.completion_override??null,request_id:generateRequestId()}
        }));
      };
      const auto=$('[data-act=auto]',form);
      if(auto)auto.onclick=()=>{override=null;auto.textContent='保存后按总计判定';};
      const compute=()=>{
        if(a.value&&m.value){
          const end=a.valueAsNumber+Number(m.value)*60000;
          z.value=end<86400000?new Date(end).toISOString().slice(11,16):'';
        }
      };
      if(f.record)f.record.onchange=()=>{
        const prior=records.find(r=>r.id===Number(f.record.value));
        m.value=prior?.minutes||'';
        if(f.detailLabel){
          f.detailLabel.querySelector('[data-original]')?.remove();
          const id=prior && prior.label_id!=='manual_duration'?prior.label_id:'';
          if(id && !labels.some(l=>l.id===id)){
            const option=new Option(prior.label_name+'（原记录）',id);
            option.dataset.original='';f.detailLabel.add(option);
          }
          f.detailLabel.value=id;
        }
        compute();
      };
      $$('[data-act=plus]',form).forEach(b=>b.onclick=()=>{m.value=Number(m.value)+Number(b.dataset.rid);compute();});
      const toggle=$('[data-act=range]',form);
      toggle.onclick=()=>{
        const grid=$('.light-grid',form);
        grid.hidden=!grid.hidden;
        a.required=z.required=!grid.hidden;
        if(grid.hidden)a.value=z.value='';
        toggle.textContent=grid.hidden?'＋ 添加起止时间':'移除起止时间';
      };
      m.oninput=compute;
      a.oninput=z.oninput=()=>{if(a.value&&z.value)m.value=(z.valueAsNumber-a.valueAsNumber)/60000;else compute();};
      const protect=protectForm();
      form.onsubmit=e=>{
        e.preventDefault();
        run(async()=>{
          await apply(t.id,protect({day:state.date,completed:override,
            ...(f.detailLabel?{label_id:f.detailLabel.value||null}:{}),
            record_id:Number(f.record?.value)||null,minutes:Number(m.value)||null,start:a.value||null,end:z.value||null}),null,true);
        });
      };
    });
  }
  function review(result,weekly=false){
    const counts=weekly?result.routine_summary?.counts:result.routine_counts;
    if(!counts)return;
    const route={done:weekly?result.completed_count:result.main_completed_count,total:weekly?result.task_count:result.main_task_count};
    const ratio=x=>x.done+' / '+x.total;
    const bar=(done,total,eff=done)=>{
      const width=n=>Math.min(100,total?100*Math.max(0,n)/total:0)+'%';
      return `<div class="rail-base"><i style="width:${width(done)}"></i><i style="width:${width(eff)}"></i><i class="rail-gold" style="width:${width(done-total)}"></i></div>`;
    };
    const bars='<div class="progress-bars">'+[route,counts.todo,counts.habit].map((v,i)=>
      `<div>${line(['航线','待办','习惯'][i],ratio(v))}${bar(v.done,v.total)}</div>`).join('')+'</div>';
    const block=(title,count,html)=>`<section class="progress-block">${line('<h3>'+title+'</h3>',count)}${html||'<p class="muted">暂无安排</p>'}</section>`;
    let body;
    if(!weekly){
      $('#review-plan-link').href='/?date='+result.date;
      $('#review-execute-link').href='/execute?date='+result.date;
      body=block('航线进度',ratio(route)+' 项',result.routes.map(t=>
        '<div class="progress-item">'+line(esc(t.title),t.total+' / '+t.planned+' 分'+(t.completed?` <b class="${t.perfect?'gold':''}" title="${t.perfect?'完美完成':'已完成'}">✓</b>`:''))+bar(t.total,t.planned,t.effective)+'</div>').join(''))+
        Object.keys(names).map(k=>block(names[k],ratio(counts[k])+' 项',result.routines.filter(x=>x.kind===k).map(x=>
          line(esc(x.title),(x.kind==='habit'&&x.status==='done'?'已打卡':states[x.status])+
            (x.schedule_type==='weekly_goal'?'　本周 '+x.week_count+' / '+x.weekly_goal+' 次':''))).join(''))).join('');
    }else{
      const groups=result.routine_summary.groups;
      const habits=groups.filter(x=>x.kind==='habit');
      const matrix=`<div class="light-week"><small></small>${Array.from(days,d=>'<small>'+d+'</small>').join('')}<small>完成</small></div>`+
        habits.map(x=>`<div class="light-week"><div>${esc(x.title)}</div>${result.days.map(d=>{
          const status=x.free&&x.days[d.date]==='pending'?null:x.days[d.date];
          return `<span class="${status||''}" title="${d.date} ${states[status]||'未安排'}">${status==='rest'?'休':status==='skipped'?'放':status?'':'–'}</span>`;
        }).join('')}<small>${ratio(x)} ${x.free?'次':'天'}</small></div>`).join('')+
        '<div class="week-key"><i></i>完成 <i></i>未完成　休 主动休息　– 未指定</div>';
      const fold=(title,count,rows)=>`<details><summary class="paper-line">${title}<span>${ratio(count)} 项</span>${uiIcon('down')}</summary>${rows||'暂无安排'}</details>`;
      body=block('习惯记录',result.start_date.slice(5).replace('-','/')+' – '+result.end_date.slice(5).replace('-','/'),habits.length?matrix:'')+
        fold('待办明细',counts.todo,groups.filter(x=>x.kind==='todo').map(x=>line(esc(x.title),ratio(x))).join(''))+
        fold('航线明细',route,result.days.filter(d=>d.date<=todayIso()).map(d=>(d.routes||[]).map(t=>line(d.date.slice(5)+'　'+esc(t.title),t.total+' / '+t.planned+' 分'+(t.completed?' ✓':''))).join('')).join(''));
      const efficiency=result.time_summary.effective_ratio;
      $('#week-efficiency').textContent=efficiency==null?'—':Math.round(efficiency*1000)/10+'%';
    }
    $(weekly?'#routine-week':'#routine-daily').innerHTML=(weekly?block('本周完成',info('航线按总计达标或核对结果统计，习惯按安排或每周目标统计。'),bars):'')+body;
    $(weekly?'#routine-week-close':'#routine-close').innerHTML=`<details class="progress-close"><summary>${line('<h3>'+(weekly?'本周':result.date===todayIso()?'今天':'当天')+'的进度</h3>','查看明细 '+uiIcon('down'))}${bars}</summary>${body}</details>`;
  }
  if(page==='settings'){
    const box=document.createElement('form');
    box.className='light-form panel';
    box.innerHTML=`<header><h3>Hub 到期确认</h3>${info('仅推送到期数量和 Hub 链接，无到期项时静默。')}</header>
      <label><input type="checkbox" name="enabled"> 每天汇总提醒</label><input aria-label="汇总时间" type="time" name="summary" required value="09:00"><button class="ghost-button" disabled>保存汇总设置</button>`;
    $('#settings-form').after(box);
    api('/api/routines').then(x=>{
      box.elements.enabled.checked=!!x.hub_time;
      box.elements.summary.value=x.hub_time||'09:00';
      $('button:last-child',box).disabled=false;
      box.querySelector('button[disabled]')?.removeAttribute('disabled');
    }).catch(e=>toast(e.message));
    box.onsubmit=e=>{e.preventDefault();run(async()=>{
      await post('routines/options',{hub_time:box.elements.enabled.checked?box.elements.summary.value:''});
      toast('已保存汇总设置');
    });};
  }
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden && list && data && !busy && !dialog.open && data.date===todayIso())load(data.date);
  });
  window.addEventListener('online',()=>{if(list&&!dialog.open)load(data?.date);});
  return {info, direct, load, rail, tick, check, review};
})();
