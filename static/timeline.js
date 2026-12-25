// 计划时段只共用选中日期。实际计时和优先级事项均由原模块管理。
const renderTimeline = (() => {
  const dialog = $("#block-dialog"), form = $("#block-form"), fields = form.elements;
  const list = $("#block-list"), error = $("#block-error");
  let editing = null, busy = false;
  function open(block) {
    editing = block;
    form.reset();
    error.textContent = "";
    $("#block-heading").textContent = block ? "编辑时间安排" : "安排时间";
    $("#block-remove").hidden = !block;
    fields.title.value = block?.title || "";
    fields.date.value = block?.date || schedDate;
    fields.start.value = block?.start || "";
    fields.end.value = block?.end || "";
    fields.next.checked = !!block && block.date !== block.end_date;
    dialog.showModal();
    fields.title.focus();
  }
  $("#block-add").onclick = () => open(null);
  $("#block-cancel").onclick = () => dialog.close();
  dialog.oncancel = e => { if (busy) e.preventDefault(); };
  document.querySelectorAll(".agenda-jump button").forEach(b => b.onclick = () => {
    document.getElementById(b.dataset.jump).scrollIntoView({block:"start"});
  });
  async function commit(remove) {
    if (busy) return;
    const data = Object.fromEntries(new FormData(form));
    data.title = data.title.trim();
    if (!remove && !data.title) {error.textContent="请填写安排名称";return}
    if (!remove && fields.next.checked && !data.end) {error.textContent="请填写次日结束时间";return}
    delete data.next;
    if (editing) Object.assign(data, {id:editing.id, version:editing.version});
    data.end_date = fields.next.checked && data.date ?
      new Date(Date.parse(data.date+"T00:00:00Z")+86400000).toISOString().slice(0,10) : data.date;
    let url = "/api/schedule/blocks";
    if (remove) url += "/"+encodeURIComponent(editing.id)+"?version="+encodeURIComponent(editing.version);
    busy = true;
    form.querySelectorAll("button").forEach(b=>b.disabled=true);
    try {
      const r = await fetch(url, remove ? {method:"DELETE"} :
        {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
      const result = await r.json();
      if (!r.ok) {error.textContent = typeof result.detail==="string" ? result.detail : "请核对输入";return}
      dialog.close();
      await loadSched();
      toast(remove ? "已删除时间安排" : "时间线已保存 · "+data.date);
    } catch {
      error.textContent="保存结果待核实，请关闭后刷新查看。";
    } finally {
      busy=false;
      form.querySelectorAll("button").forEach(b=>b.disabled=false);
    }
  }
  form.onsubmit = e => {e.preventDefault();commit(false)};
  $("#block-remove").onclick = () => {
    if (editing && confirm("从时间线删除「"+editing.title+"」？日程事项不受影响。")) commit(true);
  };
  const minutes = t => Number(t.slice(0,2))*60+Number(t.slice(3));
  const duration = m => [Math.floor(m/60) ? Math.floor(m/60)+" 小时" : "",m%60 ? m%60+" 分钟" : ""].filter(Boolean).join(" ");
  return (day, blocks) => {
    list.replaceChildren();
    const total = $("#block-total");
    if (!blocks) {total.textContent="时间线加载失败，请刷新";return}
    let sum=0, points=0, covered=0;
    for (const b of blocks) {
      const before=b.date!==day, after=b.end_date!==day;
      const start=before?"00:00":b.start, end=after?"24:00":b.end;
      // 时间线已按开始时间排序，旧记录中重叠的分钟只统计一次。
      if (end) {
        sum+=Math.max(0,minutes(end)-Math.max(covered,minutes(start)));
        covered=Math.max(covered,minutes(end));
      } else points++;
      const row = document.createElement("button");
      row.className="block-row";
      const clock=document.createElement("span"), body=document.createElement("span");
      clock.textContent=start;
      body.textContent=b.title;
      const stamp=document.createElement("small");
      stamp.textContent=(before?"前日 ":"")+b.start+(b.end?" – "+(b.date!==b.end_date?"次日 ":"")+b.end:" · 时点");
      body.append(stamp);
      row.append(clock,body);
      row.setAttribute("aria-label","编辑时间安排 "+b.title+" "+stamp.textContent);
      row.onclick=()=>open(b);
      list.append(row);
    }
    total.textContent=day+" · "+(duration(sum)||"未占用时段")+(points?" · "+points+" 个时点":"");
    if (!blocks.length) list.textContent="还没有时间安排";
  };
})();
