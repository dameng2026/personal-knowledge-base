/* 财务记录的两个独立口径。按分累计，盘点差额归入后一次记录所在月。 */
window.financeMonthly = (() => {
  const card = document.querySelector("#fin-monthly");
  const body = card.querySelector(".fm-body");
  const note = card.querySelector("p");
  const modes = card.querySelectorAll("[data-mode]");
  const [prev, next] = card.querySelectorAll("[data-step]");
  const month = date => {
    const match = /^(\d{4})-(0[1-9]|1[0-2])-\d{2}$/.exec(date);
    return match ? Number(match[1])*12 + Number(match[2])-1 : NaN;
  };
  const label = m => Math.floor(m/12)+"年"+(m%12+1)+"月";
  const cents = value => Math.round(Number(value)*100);
  let records, request, end, selected, mode, series;

  // 两个接口均按日期倒序返回。多读到窗口前一条，才能计算首月第一笔盘点差。
  async function readWindow(path, start, signal) {
    for (let limit=128; ; limit*=2) {
      const response = await fetch("/api/finance/"+path+"?limit="+limit, {signal});
      if (!response.ok) throw new Error(path);
      const {items} = await response.json();
      if (items.length < limit || month(items.at(-1).date) < start) return items;
    }
  }

  function summarize(transactions, snapshots, start) {
    const cash = new Map(), assets = new Map();
    function add(map, m, up, down) {
      if (!(m >= start && m <= end)) return;
      const entry = map.get(m) || {up:0, down:0, count:0};
      entry.up += up;
      entry.down += down;
      entry.count++;
      map.set(m, entry);
    }
    for (const t of transactions) {
      const value = cents(t.amount);
      if (t.txn_type === "income") add(cash, month(t.date), value, 0);
      if (t.txn_type === "expense") add(cash, month(t.date), 0, value);
    }
    // 与 records 一致，同日只取最新一次，首次盘点仅作基准。
    const days = new Map();
    for (const row of snapshots) {
      if (!days.has(row.date) && Number.isFinite(month(row.date))) days.set(row.date, row);
    }
    const rows = [...days.values()];
    for (let i=0; i+1<rows.length; i++) {
      const delta = cents(rows[i].net_asset) - cents(rows[i+1].net_asset);
      add(assets, month(rows[i].date), Math.max(delta,0), Math.max(-delta,0));
    }
    return {cash, assets};
  }

  async function load() {
    if (!records || card.hidden) return;
    request?.abort();
    const {signal} = request = new AbortController();
    const start = end-5;
    const sameYear = Math.floor(start/12)===Math.floor(end/12);
    card.querySelector(".fm-range span").textContent = label(start)+" – "+(sameYear ? end%12+1+"月" : label(end));
    next.disabled = end >= month(finToday());
    prev.disabled = true;
    series = null;
    body.textContent = "正在读取月度记录…";
    note.textContent = "";
    try {
      const [transactions, snapshots] = await Promise.all([
        readWindow("transactions", start, signal),
        records.total > records.items.length && !(month(records.items.at(-1)?.date) < start)
          ? readWindow("snapshots", start, signal) : records.items
      ]);
      if (signal.aborted) return;
      prev.disabled = ![transactions,snapshots].some(rows => rows.some(r => month(r.date)<start));
      series = summarize(transactions,snapshots,start);
      if (!mode) mode = series.cash.size || !snapshots.length ? "cash" : "assets";
      render();
    } catch (error) {
      if (signal.aborted) return;
      body.innerHTML = '月度统计加载失败 <button type="button">重试</button>';
      body.querySelector("button").onclick = load;
    }
  }

  function render() {
    const cash = mode==="cash", data = series[mode];
    modes.forEach(b => b.setAttribute("aria-pressed", b.dataset.mode===mode));
    note.textContent = cash
      ? "按流水日期统计，不含借款和还款。"
      : "相邻盘点的净资产变化计入后一次盘点所在月，无法拆分为实际收入和支出。";
    if (!data.size) {
      body.innerHTML = '<div class="fin-empty">'+(cash
        ? "这段时间没有收支流水，可在财务助手中记录收入和支出。"
        : "这段时间没有可比较的盘点记录，至少需要两个不同日期的记录。")+'</div>';
      return;
    }
    if (!data.has(selected)) selected = Math.max(...data.keys());
    note.textContent = "点选月份查看金额。"+note.textContent;
    const names = cash ? ["收入","支出","结余"] : ["净资产增加","净资产减少","净变动"];
    const max = Math.max(1,...[...data.values()].flatMap(d=>[d.up,d.down]));
    const unit = 10**Math.floor(Math.log10(max/3));
    const step = Math.max(1,Math.ceil(max/3/unit)*unit);
    const tick = n => n>=10000000000 ? n/10000000000+"亿" : n>=1000000 ? n/1000000+"万" : String(n/100);
    const grid = [3,2,1,0].map(i =>
      '<span style="bottom:'+i*100/3+'%"><small>'+tick(i*step)+'</small></span>').join("");
    const money = n => finMoney(n/100);
    function bar(n) {
      return '<i style="height:'+Math.max(0,n)*100/(step*3)+'%"></i>';
    }
    const columns = Array.from({length:6},(_,i)=>{
      const m = end-5+i, d = data.get(m);
      const desc = d ? names[0]+money(d.up)+"，"+names[1]+money(d.down)+"，"+names[2]+money(d.up-d.down) : "无记录";
      return `<button data-month="${m}" aria-label="${label(m)}，${desc}" ${d?"":"disabled"}>
        <span>${d ? bar(d.up)+bar(d.down) : "–"}</span><b>${m%12+1}月</b>
      </button>`;
    }).join("");
    body.innerHTML = `<div class="fm-summary" aria-live="polite"></div>
      <div class="fm-chart"><div class="fm-grid" aria-hidden="true">${grid}</div>
      <div class="fm-bars">${columns}</div></div>`;
    const buttons = body.querySelectorAll("[data-month]");
    function select(m) {
      selected = m;
      const d = data.get(m), net = d.up-d.down;
      buttons.forEach(b => b.setAttribute("aria-pressed", Number(b.dataset.month)===m));
      body.querySelector(".fm-summary").innerHTML = `
        <div>${label(m)} · ${names[2]}<strong class="${net<0?"negative":""}">¥ ${finSigned(net/100)}</strong></div>
        <div>${names[0]}<b>${money(d.up)}</b></div>
        <div>${names[1]}<b>${money(d.down)}</b></div>`;
    }
    buttons.forEach(b => b.onclick = () => select(Number(b.dataset.month)));
    select(selected);
  }

  modes.forEach(b => b.onclick = () => {
    if (series) { mode = b.dataset.mode; render(); }
  });
  for (const b of [prev,next]) b.onclick = () => {
    end += Number(b.dataset.step);
    load();
  };
  // 只在打开财务记录时查询流水，包括全景盘点保存后自动打开的情况。
  new MutationObserver(() => { if (!series && !card.hidden) load(); })
    .observe(card,{attributes:true,attributeFilter:["hidden"]});
  return {refresh(rc) {
    request?.abort();
    records = rc;
    end = month(finToday());
    mode = selected = series = null;
    body.replaceChildren();
    load();
  }};
})();
