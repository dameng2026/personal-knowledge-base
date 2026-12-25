// 仅展示服务器核实的学习结果。确认时只提交预览凭证，不能夹带正文或目标变更。
const learningUI=(()=>{
  const root="/api/knowledge/care";
  const dlg=document.createElement("dialog");
  dlg.id="care-dialog";
  dlg.setAttribute("aria-labelledby","care-title");
  document.body.append(dlg);
  let generation=0,report,tab="",busy=false,limit=30;
  const labels={clean:"清洗正文",organize:"整理分类与标签",review:"保存复盘笔记",undo:"撤回上次处理"};
  const field={content:"正文",category:"分类",tags:"标签",type:"类型"};
  const text=s=>esc(String(s??""));
  async function api(url,body,method="POST"){
    const res=await fetch(url,body?{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{cache:"no-store"});
    const data=await res.json();
    if(!res.ok)throw Error(typeof data.detail==="string"?data.detail:"操作未完成，请刷新后重试");
    return data;
  }
  function settings(cache){
    $("#learning-settings").hidden=isEnt()||!isAdmin()||!cache.learning_available;
    $("#learning-switch").checked=!!cache.learning_enabled;
  }
  $("#learning-switch").onchange=async e=>{
    const input=e.target;
    input.disabled=true;
    try{
      const result=await api("/api/memories/learning/settings",{enabled:input.checked},"PUT");
      input.checked=result.enabled;
      toast(input.checked?"已开启对话学习":"已暂停对话学习和自动记忆召回");
    }catch(err){input.checked=!input.checked;toast(err.message)}
    finally{input.disabled=false}
  };
  function reviewButton(item){
    return !isEnt()&&isAdmin()&&MEM_CACHE.learning_available&&item.status==="active"&&!item.needs_confirm&&!item.sensitive&&
      ["decision","outcome","lesson"].includes(item.type)?`<button data-review="${text(item.id)}">整理成复盘笔记</button>`:"";
  }
  $("#mem-list").addEventListener("click",async e=>{
    const {review,reject}=e.target.dataset;
    if(review)return preview("review",review);
    if(!reject)return;
    try{
      await api("/api/memories/"+encodeURIComponent(reject)+"/reject",{});
      await loadMemories();toast("已拒绝这条新记忆");
    }catch(err){toast(err.message)}
  });
  function receipt(bubble,ev){
    if(!ev.care&&!ev.learned?.length)return;
    const area=document.createElement("div");
    area.className="learn-receipt";
    function add(copy,click){
      const b=document.createElement("button");
      b.textContent=copy;b.type="button";b.onclick=click;area.append(b);
    }
    if(ev.care)add("查看整理与清洗建议 →",()=>open());
    for(const item of ev.learned||[]){
      const failed=item.status==="failed";
      const label=failed?"本轮学习未能核实，查看记忆":(item.status==="active"?"已记住":"待确认")+" · "+item.content;
      add(label+" →",()=>{
        $("#mem-search").value=failed?"":item.content;
        $("#mem-status").value="all";
        switchTab("set");showPanel("settings","memory");
      });
    }
    const review=(ev.learned||[]).find(x=>x.status==="active"&&["outcome","lesson"].includes(x.type));
    if(review)add("预览复盘笔记 →",()=>preview("review",review.id));
    bubble.append(area);
  }
  dlg.addEventListener("cancel",e=>{if(busy)e.preventDefault()});
  dlg.addEventListener("close",()=>{generation++;report=null;dlg.replaceChildren()});
  function shell(title,body,footer=""){
    dlg.innerHTML=`<div class="care-head"><h2 id="care-title">${text(title)}</h2>
      <button data-close aria-label="关闭">×</button></div>
      <div class="care-scroll">${body}</div><div class="care-alert" role="alert"></div>
      <div class="care-foot">${footer}</div>`;
    if(!dlg.open)dlg.showModal();
    dlg.querySelector("[data-close]").onclick=()=>{if(!busy)dlg.close()};
    dlg.querySelector("[data-back]")?.addEventListener("click",()=>{if(!busy)list()});
    dlg.querySelector("[data-refresh]")?.addEventListener("click",()=>open(tab));
    dlg.querySelector("[data-close]").focus({preventScroll:true});
  }
  const back='<button data-back>返回列表</button>';
  function showError(err,review=false){
    shell("未完成",`<p>${text(err.message)}</p>`,review?"":'<button data-refresh>重新检查</button>');
  }
  async function open(preferred="",notice=""){
    const id=++generation;
    shell("整理与清洗","<p>正在检查原文、分类和重复内容…</p>");
    try{
      const data=await api(root+"/report");
      if(id!==generation)return;
      report=data;
      tab=preferred||["clean","conflict","same","near","organize","undo"].find(k=>report.counts[k])||"clean";
      limit=30;list(notice);
    }catch(err){if(id===generation)showError(err)}
  }
  function list(notice=""){
    const {counts:c,labels:names,groups}=report,rows=groups[tab];
    const tabs=["clean","organize","same","conflict","near","undo"].map(k=>
      `<button data-tab="${k}" aria-pressed="${k===tab}">${text(names[k])} <b>${c[k]}</b></button>`).join("");
    const cards=rows.slice(0,limit).map(({items,reason},i)=>`<article>
      <div>${items.map(x=>`<strong>${text(x.title)}</strong><small>${text(x.category)} · ${x.chars} 字符 · ${text(x.updated_at)}</small>`).join("")}
      <p>${text(reason)}</p></div><button class="care-link" data-row="${i}">${items.length>1?"比对原文":"预览"} →</button></article>`).join("");
    shell("整理与清洗",`${notice?`<p class="care-success">${text(notice)}</p>`:""}
      <div class="care-info">共 ${c.total} 条知识 · ${c.protected} 条仅供核对 · ${c.skipped} 条未完整检查</div>
      <div class="care-tabs">${tabs}</div>
      <div class="care-items">${cards||'<p class="care-empty">当前没有这类建议</p>'}</div>
      ${rows.length>limit?'<button data-more>显示更多</button>':""}`,
      '<span>检查只读，逐条确认后才会修改。</span><button data-refresh>重新检查</button>');
    dlg.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{tab=b.dataset.tab;limit=30;list()});
    dlg.querySelectorAll("[data-row]").forEach(b=>b.onclick=()=>{
      const row=rows[Number(b.dataset.row)];
      if(row.items.length>1)compare(row);else preview(tab,row.items[0].id);
    });
    dlg.querySelector("[data-more]")?.addEventListener("click",()=>{
      const y=dlg.querySelector(".care-scroll").scrollTop;limit+=30;list();dlg.querySelector(".care-scroll").scrollTop=y;
    });
  }
  async function compare({items,reason}){
    const id=++generation;
    shell("比对原文","<p>正在读取原文…</p>");
    try{
      const pair=await Promise.all(items.slice(0,2).map(x=>api("/api/knowledge/"+encodeURIComponent(x.id))));
      if(id!==generation)return;
      const cols=pair.map((x,i)=>`<section><b>${text(x.title)}</b>
        <small>${text(x.source_name||x.source)} · ${text(x.category)}</small>
        <pre>${text(x.content)}</pre><button data-edit="${i}">打开编辑器</button></section>`).join("");
      const more=items.slice(2).map((x,i)=>`<p><button data-other="${i+2}">与「${text(x.title)}」对照</button></p>`).join("");
      shell("比对原文",`<p>${text(reason)}。已保留各条原文。</p><div class="care-cols">${cols}</div>${more}`,back);
      dlg.querySelectorAll("[data-edit]").forEach(b=>b.onclick=()=>{dlg.close();switchTab("kb");openEditor(pair[b.dataset.edit].id)});
      dlg.querySelectorAll("[data-other]").forEach(b=>b.onclick=()=>compare({items:[items[0],items[b.dataset.other]],reason}));
    }catch(err){if(id===generation)showError(err)}
  }
  function values(obj){
    return Object.entries(obj).map(([k,v])=>`<small>${field[k]}</small><pre>${text((Array.isArray(v)?v.join(" · "):v)||"未设置")}</pre>`).join("");
  }
  async function preview(mode,key){
    const id=++generation,review=mode==="review";
    shell(labels[mode],"<p>正在核对版本…</p>");
    try{
      const plan=await api(root+"/preview/"+mode+"/"+encodeURIComponent(key));
      if(id!==generation)return;
      const copy=review?"按主题匹配的本人原话，请核对是否属于同一件事。确认后将另存到知识库。":
        "只修改下方列出的内容，保留处理前版本。";
      const detail=review?values(plan.after):`<div class="care-cols"><section><b>当前版本</b>${values(plan.before)}</section>
        <section><b>确认后</b>${values(plan.after)}</section></div>`;
      shell(labels[mode],`<h3>${text(plan.title)}</h3><p>${copy}</p>${detail}`,
        (review?"":back)+`<button class="care-primary" data-apply>确认${text(labels[mode])}</button>`);
      dlg.querySelector("[data-apply]").onclick=()=>apply(plan);
    }catch(err){if(id===generation)showError(err,review)}
  }
  async function apply({mode,id,expires,signature}){
    if(busy)return;
    busy=true;
    dlg.querySelectorAll("button").forEach(b=>b.disabled=true);
    try{
      const r=await api(root+"/apply",{mode,id,expires,signature,confirmed:true});
      const msg=(r.created===false?"已存在相同笔记，没有重复新增":mode==="review"?"复盘笔记已保存":mode==="undo"?"已撤回上次处理":"已保存并核对，可在「可撤回」中还原")+
        (r.indexed?"":"。检索索引暂未就绪");
      if(typeof GOV!=="undefined")GOV.report=null;
      loadKb();
      if(mode==="review"){dlg.close();toast(msg)}
      else await open(mode,msg);
    }catch(err){showError(err,mode==="review")}
    finally{busy=false}
  }
  return {open,receipt,settings,reviewButton};
})();
