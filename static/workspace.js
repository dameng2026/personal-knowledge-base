// 个人工作空间。卡片通过 id 关联后端插件与导航，页面内容仍由原有模块负责。
const catalog = [
  {id:"media",name:"新媒体运营",tag:"内容运营",copy:"一个视频分发至抖音、哔哩哔哩、小红书和视频号，跟踪各账号和作品表现。",features:["视频分发","数据总控","作品对比"]},
  {id:"kb",name:"知识库",tag:"知识管理",copy:"沉淀想法和资料，按来源或主题查找，让对话引用你的知识。",features:["全文搜索","人物思维","知识治理"]},
  {id:"finance",name:"财务",tag:"资产管理",copy:"掌握资产和负债变化，查看未来六个月的还款安排。",features:["资产盘点","分期明细","还款日历"]},
  {id:"sched",name:"日程",tag:"时间管理",copy:"按优先级安排每天的任务，记录真实耗时，回顾每周进展。",features:["优先级看板","时间记录","周月规划"]}
];
let pluginState={}, changingPlugin=false;
function syncPluginNav(){
  if(!pluginState.media)mediaPage.reset();
  for(const {id} of catalog){
    $("#tab-"+id).style.display=(isEnt()?id==="kb":pluginState[id]===true)?"":"none";
  }
  if($("#tab-"+currentTab).style.display==="none")switchTab(isEnt()?"chat":"plugins");
  buildMnav();
  syncMnav(currentTab);
  updateHint();
  if(!isEnt()){
    $("#mode-badge").innerHTML='<span class="status-dot"></span>个人空间';
    if($("#welcome"))welcome();
  }
}
function renderStore(){
  const filter=$("#plugin-filters [aria-pressed=true]").dataset.filter;
  const q=$("#plugin-query").value.trim().toLowerCase();
  const visible=catalog.filter(p=>(filter==="all"||filter===(pluginState[p.id]?"on":"off"))&&
    [p.name,p.tag,p.copy,...p.features].join(" ").toLowerCase().includes(q));
  $("#plugin-count").textContent="已开启 "+catalog.filter(p=>pluginState[p.id]).length+" / "+catalog.length+" 个插件";
  $("#plugin-grid").innerHTML=visible.map(p=>{
    const on=pluginState[p.id]===true;
    return `<article class="plugin ${p.id}">
      <div class="plugin-art"><span>${p.tag}</span><div class="app-icon">${icon(p.id)}</div></div>
      <div class="plugin-body">
        <h2>${p.name}</h2>
        <p>${p.copy}</p>
        <div class="feature-list">${p.features.map(f=>`<span>${f}</span>`).join("")}</div>
        <div class="plugin-actions">
          <button class="switch" role="switch" aria-checked="${on}" aria-label="${p.name}" data-id="${p.id}" ${changingPlugin?"disabled":""}><i></i>${on?"已开启":"未开启"}</button>
          ${on?`<button class="enter" onclick="switchTab('${p.id}')">进入${p.name} ↗</button>`:""}
        </div>
      </div></article>`;
  }).join("")||'<div class="empty">没有符合条件的插件 <button class="ws-secondary" onclick="resetStore()">查看全部</button></div>';
}
function resetStore(){
  $("#plugin-query").value="";
  $("#plugin-filters button").click();
}
$("#plugin-filters").onclick=e=>{
  if(!e.target.dataset.filter)return;
  for(const b of e.currentTarget.children)b.setAttribute("aria-pressed",b===e.target);
  renderStore();
};
$("#plugin-grid").onclick=async e=>{
  const btn=e.target.closest(".switch");
  if(!btn||changingPlugin)return;
  const key=btn.dataset.id,enabled=!pluginState[key];
  changingPlugin=true;
  btn.disabled=true;
  try{
    if(key==="sched"&&!enabled&&!await flushNotes())throw new Error("复盘笔记尚未保存，日程保持开启");
    const r=await fetch("/api/plugins/"+key,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({enabled})});
    const data=await r.json();
    if(!r.ok)throw new Error(data.detail||"插件设置保存失败");
    pluginState=data;
    syncPluginNav();
    toast(catalog.find(p=>p.id===key).name+(enabled?"已开启":"已关闭，原数据已保留"));
  }catch(err){toast(err.message||"未能保存，请重试")}
  finally{
    changingPlugin=false;
    renderStore();
    ($("#plugin-grid [data-id="+key+"]")||$("#plugin-filters [aria-pressed=true]")).focus({preventScroll:true});
  }
};
window.addEventListener("focus",async()=>{
  if(!getToken()||isEnt()||changingPlugin)return;
  try{
    const r=await fetch("/api/plugins");
    if(!r.ok)return;
    const data=await r.json();
    if(changingPlugin||JSON.stringify(data)===JSON.stringify(pluginState))return;
    pluginState=data;
    syncPluginNav();
    renderStore();
  }catch{}
});
const icons={
  kb:"M12 6C10 4 6 3 2 4v15c4-1 8 0 10 2 2-2 6-3 10-2V4c-4-1-8 0-10 2ZM12 6v15",
  media:"M2 5h14v14H2zM16 10l6-4v12l-6-4z",
  sched:"M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM3 10h18M8 3v4m8-4v4M9 15l2 2 4-4",
  memory:"M12 21C10 18 3 15 3 9a5 5 0 0 1 9-3 5 5 0 0 1 9 3c0 6-7 9-9 12Z",
  model:"M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
  voice:"M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4",
  system:"M2 12h5l3-8 4 16 3-8h5",
  data:"M5 6a7 3 0 1 0 14 0 7 3 0 1 0-14 0M5 6v12a7 3 0 1 0 14 0V6M5 12a7 3 0 1 0 14 0",
  choice:"M4 5h4c5 0 3 14 8 14h4m-4-4 4 4-4 4M4 19h3c1 0 2-1 3-3m4-8c1-2 1-3 3-3h3m-4-4 4 4-4 4",
  note:"M15 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-9M17 3l4 4-10 10-5 1 1-5z",
  calendar:"M4 5h16a1 1 0 0 1 1 1v14H3V6zM3 10h18M8 3v4m8-4v4M7 14h3",
  finance:"M3 19V5m0 14h18M7 14l5-5 3 3 6-7m-5 0h5v5",
  panel:"M3 4h18v16H3zM9 4v16",
  brain:"M12 6a4 4 0 0 0-8 1 5 5 0 0 0 0 10 4 4 0 0 0 8 1V6a4 4 0 0 1 8 1 5 5 0 0 1 0 10 4 4 0 0 1-8 1M4 7l3 2m13-2-3 2M4 17l3-2m13 2-3-2",
  web:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M2 12h20M12 2c-6 5-6 15 0 20 6-5 6-15 0-20Z",
  clip:"M20 11 11 20a6 6 0 0 1-8-9l9-9a4 4 0 0 1 6 6l-9 9a2 2 0 0 1-3-3l9-9",
  exit:"M11 4H4v16h7m5-13 5 5-5 5m5-5H9",
  search:"M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0m-2 6 6 6",
  new:"M5 12h14M12 5v14",
  sparkle:"M12 3C11 10 10 11 3 12c7 1 8 2 9 9 1-7 2-8 9-9-7-1-8-2-9-9Z"
};
function icon(name){
  return `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
}
const wideScreen=matchMedia("(min-width:881px)");
function placeNav(){
  toggleFilters(false);
  // 桌面弹层对齐筛选按钮，窄屏保持列表上方的折叠区。
  if(!isEnt()&&wideScreen.matches)$("#kb-filter-btn").after($("#kb-side"));
  else $(".kb-layout").prepend($("#kb-side"));
  const side=$(".sidebar"),header=$("header"),nav=$("#workspace-nav");
  if(!isEnt()&&wideScreen.matches){
    side.prepend($(".logo"));
    $("#session-tools").after(nav);
    $("#space-identity").append($("#tab-set"),$("#logout-btn"));
    $("#conversation-head").prepend($("#menu-btn"));
  }else{
    nav.insertBefore($("#tab-set"),$("#tab-org"));
    header.append($("#menu-btn"),$(".logo"),nav,$(".header-right"));
    $(".header-right").append($("#logout-btn"));
  }
}
wideScreen.addEventListener("change",placeNav);
$("#menu-btn").setAttribute("aria-label","展开或收起侧栏");
$("#menu-btn").innerHTML=icon("panel");
$("#logout-btn").innerHTML=icon("exit");
$("#logout-btn").setAttribute("aria-label","退出登录");
$("#tab-set").title="设置";
$("#tab-set").setAttribute("aria-label","设置");
$("#conversation-head time").textContent=new Date().toLocaleDateString("zh-CN",{month:"long",day:"numeric",weekday:"long"});
$("#deep-mode").insertAdjacentHTML("afterbegin",icon("brain"));
$("#web-mode").innerHTML=icon("web")+"联网搜索";
$("#img-btn").innerHTML=icon("clip");
$(".send-left").prepend($("#img-btn"));
$("#send-btn").setAttribute("aria-label","发送");
$(".new-btn").innerHTML=icon("new")+'新建对话 <kbd>Ctrl I</kbd>';
$("#session-tools").insertAdjacentHTML("beforeend","<kbd>Ctrl K</kbd>");
document.addEventListener("keydown",e=>{
  if(!getToken()||!(e.ctrlKey||e.metaKey)||e.altKey||e.shiftKey||document.querySelector("dialog[open],[id$='-overlay'].show"))return;
  const key=e.key.toLowerCase();
  if(key==="i"){e.preventDefault();newConversation()}
  if(key==="k"){
    e.preventDefault();
    if(!wideScreen.matches){switchTab("chat");document.body.classList.add("side-open")}
    document.body.classList.remove("compact");
    if(batchMode)exitBatch();
    $("#session-search").focus();
  }
});
const starters=[
  ["辅助决策","choice","请帮我比较下面几个选项，先明确目标，再对比收益、代价、风险和可逆性。我的选项是"],
  ["记录灵感","note","帮我记住这条灵感，整理成知识条目。内容是","kb"],
  ["梳理日程","calendar","请看一下我今天的安排，帮我按重要性和紧急度排出优先级。","sched"],
  ["分析财务","finance","请结合资产、负债和未来还款计划，列出本月需要注意的现金流风险。","finance"]
];
function welcome(){
  $("#chat-scroll").innerHTML='<div id="welcome"><img src="/static/flow.svg" alt=""><h1>今天，想聊点什么？</h1></div>';
  $("#starters").innerHTML=starters.map(([name,symbol,,id],i)=>!id||pluginState[id]?`<button onclick="startPrompt(${i})">${icon(symbol)}${name}</button>`:"").join("");
}
function startPrompt(i){
  const box=$("#chat-input");
  if(!box.value.trim())box.value=starters[i][2];
  else box.setRangeText(starters[i][2],box.selectionStart,box.selectionEnd,"end");
  box.dispatchEvent(new Event("input"));
  box.focus();
}

// 分区切换保留已输入内容，避免切换小节时重新请求或丢失表单。
const schedPanels={
  "cal-card":"tasks review","sched-hero":"tasks","quad-grid":"tasks",
  "plan-grid":"plans","note-card":"review"
};
for(const [cls,panels] of Object.entries(schedPanels))$("."+cls).dataset.sched=panels;
function showPanel(section,key){
  const bar=$("#"+section+"-tabs");
  for(const b of bar.children)b.setAttribute("aria-pressed",b.dataset.panel===key);
  for(const el of document.querySelectorAll("[data-"+section+"]")){
    el.hidden=!el.dataset[section].split(" ").includes(key);
  }
  bar.closest(".work-board,.view").scrollTop=0;
  if(section==="sched")$(".sched-wrap").dataset.layout=key;
  if(section==="fin"){
    $(".fin-wrap").dataset.layout=key;
    if(key==="full"&&$("#fin-full").hidden)finOpenFull();
    if(key==="debt")$("#fin-account").focus();
    if(key==="assets")$("#fin-asset-amount").focus();
  }
}
for(const section of ["fin","settings","sched"]){
  const bar=$("#"+section+"-tabs");
  if(section==="settings")for(const btn of bar.children)btn.insertAdjacentHTML("afterbegin",icon(btn.dataset.panel));
  bar.onclick=e=>{if(e.target.dataset.panel)showPanel(section,e.target.dataset.panel)};
  showPanel(section,bar.firstElementChild.dataset.panel);
}
function createTask(){
  showPanel("sched","tasks");
  openSchedEditor(null);
}
function toggleFilters(open=!$("#kb-view").classList.contains("filter-open")){
  $("#kb-view").classList.toggle("filter-open",open);
  $("#kb-filter-btn").setAttribute("aria-expanded",open);
  if(open&&wideScreen.matches)$("#kb-view-toggle .active").focus({preventScroll:true});
}
$("#kb-tree").addEventListener("click",e=>{
  if(e.target.closest(".tree-obj")&&!e.target.closest(".tree-del")){
    toggleFilters(false);
    $("#kb-filter-btn").focus({preventScroll:true});
  }
});
$("#kb-tree").addEventListener("keydown",e=>{
  if(e.target.matches(".tree-obj,.tree-type-head")&&["Enter"," "].includes(e.key)){
    e.preventDefault();e.target.click();
  }
});
function dismissFilters(e){
  if(wideScreen.matches&&$("#kb-view").classList.contains("filter-open")&&!e.target.closest("#kb-side,#kb-filter-btn"))toggleFilters(false);
}
document.addEventListener("pointerdown",dismissFilters);
document.addEventListener("focusin",dismissFilters);
document.addEventListener("keydown",e=>{
  if(e.key==="Escape"&&$("#kb-view").classList.contains("filter-open")){
    toggleFilters(false);$("#kb-filter-btn").focus({preventScroll:true});
  }
});
let kbPage=1,kbPageKey="";
function pageKnowledge(items,q){
  const key=JSON.stringify([q,kbFilter,kbViewMode]);
  if(key!==kbPageKey){kbPage=1;kbPageKey=key;$("#kb-list").scrollTop=0}
  const size=24,total=Math.ceil(items.length/size);
  kbPage=Math.max(1,Math.min(total,kbPage));
  $("#kb-pages").innerHTML=total<=1?"":`<button onclick="goKbPage(${kbPage-1})" ${kbPage===1?"disabled":""}>上一页</button>
    <select aria-label="跳到第几页" onchange="goKbPage(Number(this.value))">${Array.from({length:total},(_,i)=>`<option value="${i+1}" ${kbPage===i+1?"selected":""}>${i+1} / ${total}</option>`).join("")}</select>
    <button onclick="goKbPage(${kbPage+1})" ${kbPage===total?"disabled":""}>下一页</button>`;
  return items.slice((kbPage-1)*size,kbPage*size);
}
function goKbPage(n){
  kbPage=n;
  renderKb();
  $("#kb-list").scrollTop=0;
  $("#kb-view").scrollTop=0;
}
function resetKbFilters(){
  $("#kb-search").value="";
  kbSearchIds=null;
  clearFilter();
}
function renderAssets(assets){
  const host=$("#asset-list");
  host.replaceChildren();
  for(const item of assets){
    const b=document.createElement("button");
    b.className="ws-secondary";
    b.textContent=item.name+" · ¥"+finMoney(item.amount);
    b.onclick=()=>{
      $("#fin-asset-name").value=item.name;
      $("#fin-asset-amount").value=item.amount;
      $("#fin-asset-amount").select();
    };
    host.append(b);
  }
}
for(const label of document.querySelectorAll(".field > label:not([for])")){
  const input=label.parentElement.querySelector("input,select,textarea");
  if(input?.id)label.htmlFor=input.id;
}


function toggleCalendar(open=!$(".sched-wrap").classList.contains("calendar-open")){
  $(".sched-wrap").classList.toggle("calendar-open",open);
  $("#cal-toggle").setAttribute("aria-expanded",open);
  $("#cal-toggle").textContent=(schedDate||todayStr())+(open?"　收起日历 ︿":"　选择日期 ﹀");
}
