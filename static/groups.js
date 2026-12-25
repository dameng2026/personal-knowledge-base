let kbLoaded=false, filteredKnowledge=[];
const batchPath="/api/knowledge/bulk-delete";
async function localJson(url,data){
  const r=await fetch(url,data===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  const d=await r.json().catch(()=>({}));
  if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"请求失败，请刷新查看记录");
  return d;
}
function panel(title,html="",cancel="关闭"){
  const el=document.createElement("dialog");
  el.className="work-dialog";
  el.innerHTML=`<div class="work-top"><h2>${esc(title)}</h2><button class="ws-secondary" autofocus>${esc(cancel)}</button></div>
    <section>${html}</section><div class="work-error" role="alert"></div><footer></footer>`;
  const find=q=>el.querySelector(q);
  find(".work-top button").onclick=()=>el.close();
  el.onclose=()=>el.remove();
  document.body.append(el);
  el.showModal();
  function button(label,fn,style="ws-secondary"){
    const b=document.createElement("button");
    b.className=style;b.textContent=label;
    b.onclick=async()=>{
      b.disabled=true;find(".work-error").textContent="";
      try{await fn(b)}catch(e){find(".work-error").textContent=e.message}finally{b.disabled=false}
    };
    find("footer").append(b);return b;
  }
  return {el,find,button,close:()=>el.close()};
}
function groupLabel(g){
  return g.kind==="theme"?"主题 · "+g.name:(SRC_LABELS[g.type]||g.type)+(g.name?" · "+g.name:"（全部）");
}
function matchesGroup(x,g){
  if(g.kind==="theme")return (x.category||"未整理")===g.name;
  return x.source_type===g.type&&(g.kind==="type"||(g.type==="other"?x.category||"未整理":x.source_name)===g.name);
}
function groupIds(groups){
  return kbData.filter(x=>groups.some(g=>matchesGroup(x,g))).map(x=>x.id);
}
function renderScope(items,q){
  filteredKnowledge=items.map(x=>x.id);
  const root=$("#scope-tools");
  root.replaceChildren();
  const enabled=canDeleteKb()&&kbLoaded;
  $("#groups-open").hidden=$("#group-log").hidden=!enabled;
  $("#pick-results").disabled=!items.length||!!q&&!kbSearchIds;
  if(!enabled||q&&!kbSearchIds)return;
  const {stype:type,sname,cat}=kbFilter;
  const groups=type?[sname||cat?{kind:"source",type,name:sname||cat}:{kind:"type",type}]:cat?[{kind:"theme",name:cat}]:[];
  const add=(label,params)=>{
    const b=document.createElement("button");b.textContent=label;
    b.onclick=()=>previewBatch(params,label);
    root.append(b);
  };
  if(q&&items.length)add(`删除这 ${items.length} 条搜索结果`,{groups,q,expected:filteredKnowledge});
  if(groups.length){
    const expected=groupIds(groups);
    if(expected.length)add(`删除本${type?"来源":"主题"}全部 ${expected.length} 条`+(q?`，含未命中搜索的 ${expected.length-items.length} 条`:""),{groups,expected});
  }
}
function selectResults(){filteredKnowledge.forEach(id=>KB_SEL.add(id));renderKb()}
function showPicked(){
  const d=panel("已选清单 · "+KB_SEL.size);
  for(const x of kbData.filter(x=>KB_SEL.has(x.id))){
    const b=document.createElement("button");b.className="ws-secondary";
    b.textContent="移除 · "+x.title+" / "+x.source_name;
    b.onclick=()=>{KB_SEL.delete(x.id);b.remove();renderKb()};
    d.find("section").append(b);
  }
  d.button("清空选择",()=>{KB_SEL.clear();renderKb();d.close()});
}
function manageGroups(){
  const all=[], selected=new Set();
  for(const [type,node] of Object.entries(kbOverview.overview.types)){
    all.push([{kind:"type",type},node.count]);
    for(const o of node.objects)all.push([{kind:"source",type,name:o.name},o.count]);
  }
  for(const c of kbOverview.categories)all.push([{kind:"theme",name:c.name},c.count,c.removable]);
  const d=panel("管理分类",`<input type="search" placeholder="搜索来源或主题" aria-label="搜索来源或主题"><div class="group-rows"></div>`);
  const footer=d.find("footer");
  footer.innerHTML=`<div class="batch-picks"></div><strong></strong><select aria-label="分类操作">
    <option value="entries">删除所选整类的全部知识</option>
    <option value="detach">只移除分类，保留内容</option>
    <option value="both">删除分类及其全部知识</option></select>`;
  const action=d.find("select");
  const groups=()=>[...selected].map(i=>all[i][0]);
  d.button("清空选择",()=>{selected.clear();draw()});
  const submit=d.button("预览范围",async()=>{
    await previewBatch({groups:groups(),expected:groupIds(groups()),action:action.value},action.selectedOptions[0].text,d);
  },"danger-action");
  function update(){
    const n=groupIds(groups()).length;
    action.options[1].disabled=action.options[2].disabled=![...selected].every(i=>all[i][2]);
    if(action.selectedOptions[0].disabled)action.value="entries";
    submit.disabled=!selected.size||(!n&&action.value==="entries");
    d.find("strong").textContent=`已选 ${selected.size} 组 · 去重后 ${n} 条`;
    const picks=d.find(".batch-picks");picks.replaceChildren();
    for(const i of selected){
      const b=document.createElement("button");b.textContent=groupLabel(all[i][0])+" ×";
      b.onclick=()=>{selected.delete(i);draw()};picks.append(b);
    }
  }
  function draw(){
    const rows=d.find(".group-rows");rows.replaceChildren();
    all.forEach(([g,n,removable],i)=>{
      const title=groupLabel(g);
      if(!title.toLowerCase().includes(d.find("input").value.toLowerCase()))return;
      const row=document.createElement("label");
      row.innerHTML=`<input type="checkbox" ${selected.has(i)?"checked":""}><span>${esc(title)}${removable?" · 可移除定义":""}</span><b>${n}</b>`;
      row.firstChild.onchange=e=>{if(e.target.checked)selected.add(i);else selected.delete(i);update()};
      rows.append(row);
    });
    update();
  }
  d.find("input").oninput=draw;action.onchange=update;draw();
}
function kbDeleteFlow(ids,label){if(ids.length)return previewBatch({ids},label)}
const batchItems=items=>`<details><summary>查看完整清单（${items.length}）</summary>${items.map(x=>`<p>${esc(x.title)} · ${esc(x.category)} · ${esc(x.source_name)} · ${esc(x.id)} ${esc(x.reason)}</p>`).join("")}</details>`;
async function refreshBatch(){
  KB_SEL.clear();KB_SELECT=false;kbSearchIds=null;
  $("#kb-search").value="";kbFilter={stype:"",sname:"",cat:""};kbPage=1;
  memoryMap.close();GOV.ops=null;
  await loadKb();
}
async function previewBatch(params,label,previous){
  if(!kbLoaded||!canDeleteKb())return;
  try{
    const p=await localJson(batchPath+"/preview",params);
    const move=p.action==="detach";
    const d=panel(move?"确认移除分类":"确认删除范围",`<p>${esc(label)}</p>
      <div class="batch-summary">${move?"移到默认主题":"将删除"} <b>${p.count}</b> 条 · 重复 ${p.duplicates} 条已去重</div>
      ${p.groups.map(x=>`<p>${esc(groupLabel(x.group))} · ${x.count} 条</p>`).join("")}
      <p>重要条目 ${p.protected_count} · 图片 ${p.items.reduce((n,x)=>n+x.images,0)} · 历史版本 ${p.items.reduce((n,x)=>n+x.versions,0)}</p>
      <p>涉及主题 · ${esc(Object.keys(p.by_category).join("、"))}</p>
      <p>${p.definitions.length?"同时移除定义 · "+esc(p.definitions.join("、")):"保留主题定义。清空的来源会自动消失。"}</p>
      <p>${esc(p.items.slice(0,3).map(x=>x.title).join("、"))}</p>${batchItems(p.items)}
      <p>确认后先保存快照。可从删除记录恢复。</p>`,"取消");
    d.button(move?"确认移除":`确认删除 ${p.count} 条`,async b=>{
      b.textContent="正在核对范围…";
      const r=await localJson(batchPath,{confirmed:true,op_id:p.op_id,token:p.token,data_version:p.data_version});
      d.close();previous?.close();
      if(r.status==="running")return deleteRecords();
      await refreshBatch();
      const receipt=panel("操作结果",`<p>已删除 ${r.deleted} 条，移入默认主题 ${r.moved} 条，失败 ${r.failed_count} 条。</p>`);
      receipt.button("查看删除记录",()=>{receipt.close();deleteRecords()});
      receipt.button("恢复本批",()=>restoreBatch(p.op_id,receipt),"ws-primary");
    },"danger-action");
  }catch(e){toast(e.message)}
}
async function deleteRecords(){
  const d=panel("删除记录");
  async function poll(){
    if(!d.el.open)return;
    const {items}=await localJson(batchPath+"/ops");
    const rows=d.find("section");rows.replaceChildren();
    let running=false;
    for(const op of items.filter(x=>x.status!=="pending")){
      const row=document.createElement("div");row.className="record-row";
      const state=({executed:"已完成",restored:"已恢复",running:"处理中",partial:"部分完成",failed:"已停止",restoring:"恢复中"})[op.status]||"已失效";
      row.innerHTML=`<div><b>${state} · ${op.progress??op.result?.deleted??0} / ${op.ids.length} 条</b><p>${esc(op.created_at)} ${esc(op.error)}</p></div>`;
      if(["executed","partial"].includes(op.status)){
        const b=document.createElement("button");b.className="ws-secondary";b.textContent="恢复本批";b.onclick=()=>restoreBatch(op.op_id,d);row.append(b);
      }
      if(["running","restoring"].includes(op.status))running=true;
      rows.append(row);
    }
    if(!rows.children.length)rows.textContent="暂无删除记录";
    if(running)setTimeout(()=>poll().catch(e=>d.find(".work-error").textContent=e.message),1500);
    else await refreshBatch();
  }
  d.button("刷新",poll);
  await poll().catch(e=>d.find(".work-error").textContent=e.message);
}
async function restoreBatch(id,previous){
  try{
    const url=batchPath+"/"+id+"/restore";
    const p=await localJson(url+"/preview",{});
    const d=panel("恢复预览",`<div class="batch-summary">可恢复 ${p.restore_count} 条 · 跳过冲突 ${p.conflicts.length} 条</div>
      <p>按照快照还原正文、分类、历史版本与图片。保留后来新增或修改的数据。</p>
      <p>恢复定义 · ${esc(p.definitions.join("、"))||"无"}</p>${batchItems(p.items)}${p.conflicts.length?batchItems(p.conflicts):""}`,"取消");
    if(p.restore_count||p.definitions.length)d.button("确认恢复",async()=>{
      const r=await localJson(url,{token:p.token,confirmed:true});
      d.close();previous?.close();await refreshBatch();
      toast(`恢复 ${r.restored} 条，跳过 ${r.skipped.length} 条，失败 ${r.failed.length} 条`);
    },"ws-primary");
  }catch(e){toast(e.message)}
}
function learnAt(index){
  const frame=$("#lessons");
  frame.src="/static/learn.html?open="+Date.now()+"#"+index;
  switchTab("guide");
}
window.addEventListener("message",e=>{
  if(e.origin!==location.origin||e.source!==$("#lessons").contentWindow)return;
  const t=e.data?.lesson;
  if(!["chat","plugins","kb","set","sched","finance"].includes(t))return;
  if($("#tab-"+t).style.display==="none")return toast("请先在插件中心开启该功能");
  switchTab(t);
});
async function versionList(kid){
  const url="/api/knowledge/"+encodeURIComponent(kid)+"/versions";
  try{
    const {items}=await localJson(url);
    const d=panel("历史版本",items.length?"":"暂无历史版本");
    for(const v of items){
      const row=document.createElement("p");
      row.textContent=v.updated_at+" · "+v.preview;
      const b=document.createElement("button");b.className="ws-secondary";b.textContent="还原";
      b.onclick=async()=>{
        if(!confirm("用此版本还原当前正文？当前正文将留档。"))return;
        try{await localJson(url+"/restore",{version:v.version});d.close();await loadKb()}catch(e){toast(e.message)}
      };
      row.append(b);d.find("section").append(row);
    }
  }catch(e){toast(e.message)}
}
