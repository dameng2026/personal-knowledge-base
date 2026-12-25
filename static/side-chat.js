// 只按实际可用宽度切换。移动同一个时间线节点，保留时段、事件和编辑状态。
function initSchedulePanes(view,board){
  const daily=board.querySelector(".agenda-view");
  const timeline=daily.querySelector("#agenda-timeline");
  const observer=new ResizeObserver(([entry])=>{
    const width=entry.contentRect.width;
    if(!width)return;
    const next=width>=1440?"three":width>=1020?"two":"inline";
    const prev=view.dataset.panes;
    if(next===prev)return;
    view.dataset.panes=next;
    if(next==="inline")daily.append(timeline);
    else if(timeline.parentNode!==view)view.insertBefore(timeline,board);
    if(prev==="three"||next==="three"){
      view.classList.remove("rail-folded","rail-expanded");
    }
  });
  observer.observe(view);
}

// Independent conversations share one rail layout and the existing streamed chat endpoint.
function createSideChat(pageKey){
  const schedule=pageKey==="sched",scope=schedule?"schedule":"finance";
  const name=schedule?"日程":"财务",prefix=schedule?"sai":"fai",storageKey=pageKey+"_cid";
  const view=$("#"+pageKey+"-view");
  const board=document.createElement("div");
  board.className="work-board";
  board.append(view.firstElementChild);
  const rail=document.createElement("aside");
  rail.className="assistant-rail";
  rail.dataset.page=pageKey;
  rail.setAttribute("aria-label",name+" AI 助手");
  const prompts=schedule?[
    ["梳理当天安排","分别列出所选日期的事项与计划时间线。只检查时间线的时段冲突，不替事项分配时间。"],
    ["查看事项用时","查询所选日期每项日程的累计用时"],
    ["回顾当天时间","读取所选日期的日程与时间记录，分析时间花在哪、哪些安排可以优化。"],
    ["拆解本周目标","先看我的本周规划，建议一份未来七天的每日任务清单，等我确认后再写入。"],
    ["时间价值复盘","逐条回顾所选日期的耗时，依次问我产生了什么价值、能否交办、不做有何后果。根据回答写入批注和评级。"],
    ["精简任务","统计近七天的时间，分析哪些事可以减少或交办，并给出具体动作。"],
    ["近七日分析","查看我近七天的日程、时间记录与复盘笔记，给出改进建议。"],
    ["规划下个月","根据近三十天的投入和本月规划，制定下月三到六个可衡量的目标，等我确认后再保存。"]
  ]:[
    ["梳理本月还款","列出本月尚未还清的款项，按到期日排列，计算合计并标出日期缺失项。"],
    ["分析资产负债","根据已记录的数据汇总资产、负债和净资产，说明需要留意的变化。"],
    ["查看未来现金流","根据未来六个月的还款计划和当前余额，指出还款压力较大的月份。不假设未记录的收入。"],
    ["回顾财务变化","比较最近两次财务记录，说明净资产的变化来自哪些项目。"]
  ];
  const suggest=prompts.map(([label],i)=>`<button data-prompt="${i}">${label}<span aria-hidden="true">↗</span></button>`).join("");
  const placeholder=schedule?"添加事项，或调整安排…":"询问账单、余额或还款计划…";
  rail.innerHTML=`
    <div class="rail-head">
      <img src="/static/flow.svg" width="34" height="32" alt="">
      <div><h2>${name} AI 助手</h2><small class="rail-context"></small></div>
      <button class="rail-new" title="新对话" aria-label="新建${name}对话">${icon("new")}</button>
      <button class="rail-hide" title="收起助手" aria-label="收起${name}助手">${icon("panel")}</button>
    </div>
    <div class="rail-log" id="${prefix}-msgs" role="log" aria-label="${name}对话"></div>
    <div class="rail-compose">
      <div class="rail-presets" hidden>${suggest}</div>
      <div class="rail-entry">
        <textarea rows="2" id="${prefix}-text" aria-label="向${name}助手提问" placeholder="${placeholder}"></textarea>
        <div class="rail-tools">
          ${schedule?'<span id="sai-voice-status" role="status"></span>':""}
          <button class="rail-quick" aria-expanded="false">${icon("sparkle")}快捷提问</button>
          ${schedule?'<button type="button" id="sai-mic" title="语音输入" aria-label="语音输入" aria-pressed="false"></button>':""}
          <button class="rail-send" id="${prefix}-send" aria-label="发送" title="发送 (Enter)">
            <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10 16V4m-5 5 5-5 5 5"/></svg>
          </button>
        </div>
      </div>
    </div>`;
  const opener=document.createElement("button");
  opener.className="rail-open";
  opener.innerHTML=icon("sparkle")+name+"助手";
  const backdrop=document.createElement("div");
  backdrop.className="rail-backdrop";
  view.append(board,opener,backdrop,rail);
  if(schedule)initSchedulePanes(view,board);
  const usesOverlay=()=>schedule?view.dataset.panes!=="three":!wideScreen.matches;
  const find=s=>rail.querySelector(s),log=find(".rail-log"),input=find("textarea"),sendBtn=find(".rail-send");
  // 日程对话只在本次停留期间续聊，首条消息由后端创建独立的 schedule 会话。
  if(schedule)localStorage.removeItem(storageKey);
  let cid="",historyJob=null,controller=null,epoch=0,busy=false;
  function context(){
    find(".rail-context").textContent=schedule?(schedDate||todayStr())+" · "+(schedDate===todayStr()?"今天":"所选日期"):"资产、负债与还款";
  }
  function welcome(){
    log.innerHTML=`<div class="rail-intro">
      <h3>${schedule?"想怎么安排这一天？":"想了解哪一笔账？"}</h3>
      <p>${schedule?"本次对话从这里开始，离开日程后再进入会自动新建对话。":"我可以帮你核对余额、梳理还款日期，或比较两次盘点的变化。"}</p>
      ${prompts.slice(0,3).map(([title],i)=>`<button data-prompt="${i}">${title}<span aria-hidden="true">↗</span></button>`).join("")}
    </div>`;
  }
  const scroll=()=>{log.scrollTop=log.scrollHeight};
  function shortcuts(open){
    find(".rail-presets").hidden=!open;
    find(".rail-quick").setAttribute("aria-expanded",String(open));
  }
  function expand(){
    view.classList.remove("rail-folded");
    if(usesOverlay())view.classList.add("rail-expanded");
    requestAnimationFrame(scroll);
  }
  if(schedule){
    const mic=find("#sai-mic");
    mic.append($("#mic-btn svg").cloneNode(true));
    mic.onclick=()=>{
      expand();shortcuts(false);
      toggleVoice(input,mic,find("#sai-voice-status"));
    };
  }
  function close(){
    if(schedule)cancelVoice(input);
    shortcuts(false);input.blur();
    view.classList.remove("rail-expanded");
    if(!usesOverlay())view.classList.add("rail-folded");
  }
  function append(user,text){
    find(".rail-intro")?.remove();
    const message=document.createElement("div");
    message.className=user?"rail-user":"rail-reply";
    if(user)message.textContent=text;
    else{
      message.innerHTML='<div class="rail-status"></div><div class="md-body"></div>';
      if(text)paintMarkdown(message.lastElementChild,text);
    }
    log.append(message);scroll();
    return message;
  }
  function reset(){
    if(schedule)cancelVoice(input);
    epoch++;controller?.abort();controller=null;
    input.blur();
    cid="";historyJob=null;busy=false;input.value="";
    sendBtn.disabled=false;find(".rail-new").disabled=false;
    view.classList.remove("rail-expanded","rail-folded");shortcuts(false);welcome();
  }
  async function history(){
    context();
    if(schedule)return;
    if(historyJob)return historyJob;
    cid=localStorage.getItem(storageKey)||"";
    if(!cid)return;
    const id=epoch;
    historyJob=(async()=>{
      const r=await fetch("/api/"+scope+"/chat/history?conversation_id="+encodeURIComponent(cid));
      if(id!==epoch)return;
      if(r.status===404){cid="";localStorage.removeItem(storageKey);return}
      if(!r.ok)throw Error();
      const data=await r.json();
      if(id!==epoch)return;
      for(const m of (data.messages||[]).slice(-40)){
        if(m.content&&["assistant","user"].includes(m.role))append(m.role==="user",m.content);
      }
      if(data.pending_actions?.length)mountPendingActions(append(false,""),data.pending_actions);
      scroll();
    })().catch(()=>{
      if(id===epoch){historyJob=null;toast(name+"对话记录加载失败，可稍后重试")}
    });
    return historyJob;
  }
  async function refresh(){
    if(!getToken()||!pluginState[pageKey])return;
    try{
      if(schedule)await Promise.all([loadSched(),loadCal(),loadPlans()]);
      else{
        for(const id of Object.keys(FIN_PAY_CACHE))delete FIN_PAY_CACHE[id];
        await loadFinance();
      }
    }catch{toast(name+"数据刷新失败，请重新打开页面")}
  }
  async function send(preset){
    if(schedule&&activeVoice?.input===input){toast("请先结束语音输入，确认文字后再发送");return}
    const text=(preset||input.value).trim();
    if(!text||busy)return;
    expand();shortcuts(false);
    const id=epoch,date=schedDate;
    busy=true;sendBtn.disabled=true;find(".rail-new").disabled=true;
    controller=new AbortController();
    let reply,body,status,raw="",done=false,error="",paintTimer;
    const paint=()=>{
      clearTimeout(paintTimer);paintTimer=null;
      if(id!==epoch)return;
      const follow=log.scrollHeight-log.clientHeight-log.scrollTop<80;
      paintMarkdown(body,raw);
      if(follow)scroll();
    };
    try{
      await history();
      if(id!==epoch)return;
      if(schedule&&!await flushNotes()){toast("复盘笔记还未保存，请重试");return}
      if(id!==epoch)return;
      if(!preset&&input.value.trim()===text)input.value="";
      append(true,text);
      reply=append(false,"");body=reply.querySelector(".md-body");status=reply.firstElementChild;
      status.textContent="正在查看"+name+"…";
      const r=await fetch("/api/chat/stream",{method:"POST",signal:controller.signal,
        headers:{"Content-Type":"application/json"},
        body:JSON.stringify({message:text,scope,conversation_id:cid||null,...(schedule?{scope_date:date}:{})})});
      if(!r.ok||!r.body)throw Error("请求失败 ("+r.status+")");
      const reader=r.body.getReader(),decoder=new TextDecoder();
      let buf="";
      while(!done){
        const chunk=await reader.read();
        if(id!==epoch)return;
        buf+=decoder.decode(chunk.value,{stream:!chunk.done});
        const lines=buf.split("\n");buf=chunk.done?"":lines.pop();
        for(const line of lines){
          if(!line.startsWith("data:"))continue;
          const data=line.slice(5).trim();
          if(!data||data==="[DONE]")continue;
          const ev=JSON.parse(data);
          if(ev.status)status.textContent=ev.status;
          if(ev.reset_content){raw="";body.replaceChildren()}
          if(ev.content){
            status.textContent="";raw+=ev.content;
            if(!paintTimer)paintTimer=setTimeout(paint,85);
          }
          if(ev.error)error=ev.error;
          if(ev.done){
            done=true;
            if(ev.conversation_id){
              cid=ev.conversation_id;
              if(!schedule){localStorage.setItem(storageKey,cid);historyJob=Promise.resolve()}
            }
            if(typeof ev.response==="string")raw=ev.response;
            status.textContent="";paint();
            const follow=log.scrollHeight-log.clientHeight-log.scrollTop<80;
            mountActionReceipt(reply,ev.action_receipt);
            mountPendingActions(reply,ev.pending_actions||[]);
            if(follow)scroll();
            if(!raw&&!error&&!ev.pending_actions?.length)error="暂时没有收到回复。";
            break;
          }
        }
        if(chunk.done)break;
      }
      if(!done&&!error)error="连接中断，请先核对操作结果。";
      if(done)await refresh();
    }catch(e){
      if(e.name!=="AbortError")error=e.message||"网络异常";
    }finally{
      clearTimeout(paintTimer);
      if(id===epoch){
        if(error&&reply){
          paint();status.textContent=String(error);
          if(!input.value)input.value=text;
        }
        busy=false;sendBtn.disabled=false;find(".rail-new").disabled=false;
        controller=null;
      }
    }
  }
  opener.onclick=()=>{expand();input.focus()};
  backdrop.onclick=close;
  find(".rail-hide").onclick=close;
  find(".rail-new").onclick=()=>{
    if(busy)return;
    reset();if(!schedule)localStorage.removeItem(storageKey);expand();input.focus();
  };
  find(".rail-quick").onclick=()=>shortcuts(find(".rail-presets").hidden);
  rail.addEventListener("click",e=>{
    const button=e.target.closest("[data-prompt]");
    if(button)send(prompts[button.dataset.prompt][1]);
  });
  rail.addEventListener("keydown",e=>{
    if(e.key==="Escape"){
      if(!find(".rail-presets").hidden)shortcuts(false);
      else if(usesOverlay())close();
    }
  });
  input.onfocus=()=>{shortcuts(false);if(usesOverlay())expand()};
  input.onkeydown=e=>{
    if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing&&!IS_TOUCH){e.preventDefault();send()}
  };
  sendBtn.onclick=()=>send();
  if(!schedule)wideScreen.addEventListener("change",()=>{view.classList.remove("rail-expanded","rail-folded");shortcuts(false)});
  welcome();context();
  return {send,refresh,expand,history,context,reset};
}
const sideChats={sched:createSideChat("sched"),finance:createSideChat("finance")};

