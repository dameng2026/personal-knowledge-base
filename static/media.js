const mediaPage=(()=>{
  const root=document.querySelector("#media-view");
  const platforms={
    douyin:["抖音","https://creator.douyin.com/creator-micro/content/upload","https://creator.douyin.com/","抖音 App 扫码"],
    bilibili:["哔哩哔哩","https://member.bilibili.com/platform/upload/video/frame","https://member.bilibili.com/","哔哩哔哩 App 扫码"],
    xhs:["小红书","https://creator.xiaohongshu.com/publish/publish?source=official&target=video","https://creator.xiaohongshu.com/","小红书 App 扫码"],
    channels:["视频号","https://channels.weixin.qq.com/platform/post/create","https://channels.weixin.qq.com/","微信扫码，选择视频号"]
  };
  const logos={
    douyin:'<path fill="#21e9ec" d="M13 3h3a5 5 0 0 0 5 5v3a9 9 0 0 1-5-2v7a6 6 0 1 1-7-6v3a3 3 0 1 0 4 3Z"/><path transform="translate(1 1)" fill="#fa3160" d="M13 3h3a5 5 0 0 0 5 5v3a9 9 0 0 1-5-2v7a6 6 0 1 1-7-6v3a3 3 0 1 0 4 3Z"/><path fill="white" d="M14 4h2a6 6 0 0 0 5 5v2a9 9 0 0 1-5-2v7a6 6 0 0 1-10 5 6 6 0 0 1 3-10v2a3.6 3.6 0 1 0 5 3Z"/>',
    bilibili:'<rect x="2" y="6" width="20" height="15" rx="4"/><path d="M6 2l4 4m4 0 4-4M7 12v3m10-3v3"/>',
    xhs:'<path d="M4 5h6l2 2 2-2h6v14h-6l-2 1-2-1H4zM12 7v13M7 10h2m6 0h2M7 14h2m6 0h2"/>',
    channels:'<path d="M12 11C6 6 9 2 12 2s6 4 0 9C6 16 2 13 2 10s5-4 10 1c5 5 3 11-1 11-3 0-5-5 1-11 6-5 10-3 10 0s-5 5-10 0Z"/>'
  };
  const icons={
    download:"M12 3v13m-6-6 6 6 6-6M3 15v5h18v-5",
    home:"M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
    create:"M21 3 3 10l8 3 3 8 7-18ZM11 13 21 3",
    compare:"M4 20V9m8 11V3m8 17V6", detail:"M3 12h4l3-8 4 16 3-8h4",
    login:"M13 4h7v16h-7M3 12h12m-5-5 5 5-5 5",
    help:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM9 9a3 3 0 1 1 4 3q-1 .5-1 2m0 3h.01",
    external:"M6 18 18 6M7 6h11v11", plus:"M4 12h16M12 4v16", close:"M5 5l14 14M19 5 5 19",
    upload:"M12 16V3M6 9l6-6 6 6M3 15v5h18v-5",film:"M2 5h14v14H2zM16 10l6-4v12l-6-4Z",
    check:"M4 12l5 5L20 6", refresh:"M20 11a8 8 0 1 0-2 7M20 4v7h-7",
    users:"M13 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM2 21v-2a7 5 0 0 1 14 0v2M17 4q6 4 0 7m1 4q4 1 4 6",
    views:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM10 8l6 4-6 4Z",
    likes:"M12 21 3 12C-2 5 7 0 12 7c5-7 14-2 9 5Z",
    comments:"M3 4h18v13H9l-6 4zM8 9h8m-8 4h5",
    shares:"M3 19q1-12 10-11V3l9 9-9 8v-5q-6-1-10 4Z",
    favorites:"m12 2 3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1Z"
  };
  const svg=(body,stroke=1.8)=>`<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${stroke}" stroke-linejoin="round" stroke-linecap="round">${body}</svg>`;
  const icon=k=>svg(`<path d="${icons[k]}"/>`);
  const brand=p=>`<span class="md-brand"><i class="${p}">${svg(logos[p],p==="douyin"?0:2.3)}</i>${platforms[p][0]}</span>`;
  const login=(p,text="")=>`<a class="md-login" data-login="${p}" aria-label="${platforms[p][0]}官方登录" href="${platforms[p][2]}" target="_blank" rel="noopener noreferrer">${text||`<span data-login-label="${p}">去登录</span>`}${icon("external")}</a>`;
  const labels={views:"播放",likes:"点赞",comments:"评论",shares:"分享",favorites:"收藏"};
  const states={pending:"待发布",published:"已发布",failed:"发布失败"};
  const tabs={home:"数据总控",create:"视频分发",compare:"作品对比",detail:"视频分析"};
  const keys=Object.keys(platforms), fields=Object.keys(labels);
  const one=s=>root.querySelector(s);
  const fmt=n=>n==null?"—":n.toLocaleString("zh-CN");
  const date=s=>new Date(s.replace(" ","T")+"Z").toLocaleString("zh-CN",{hour12:false});
  const sum=values=>values.some(x=>x!=null)?values.reduce((a,b)=>a+(b??0),0):null;
  const join=(list,fn)=>list.map(fn).join("");
  const button=(action,text,primary=false)=>`<button type="button" data-do="${action}" class="${primary?"md-main":""}">${text}</button>`;
  const option=(v,t,cur)=>`<option value="${esc(String(v))}" ${cur===v?"selected":""}>${esc(t)}</option>`;
  const panel=(title,content,tools="")=>`<section class="md-box"><div class="md-head"><h2>${title}</h2>${tools}</div>${content}</section>`;
  const stats=p=>p.state==="published"?p.latest:{};
  const totals=(posts,k)=>sum(posts.map(p=>stats(p)[k]));
  const cards=items=>`<div class="md-cards" style="--count:${items.length}">${join(items,([k,v,s])=>`<div><span>${icon(s)}${k}</span><strong>${fmt(v)}</strong></div>`)}</div>`;
  const fieldsFor=rows=>fields.map(k=>[labels[k],totals(rows,k),k]);
  let db,tab="home",filter="",account="",workId,postId,file,preview,busy=false,generation=0;
  let current,posts,selected,draft,taskFile,compareKey="views";
  let paused=localStorage.getItem("mediaSyncPaused")==="1",connected=false,live={},refreshTimer;
  let hours=Number(localStorage.getItem("mediaHours"))||1,nextSync=0,otherTask=false;
  let galleryPage=0,range=7,query="",gallerySort="latest";
  const intervalText=()=>hours%24?"每 "+hours+" 小时":"每 "+hours/24+" 天";
  function configure(){
    const desk=one(".md-wrap");
    localStorage.setItem("mediaSyncPaused",paused?"1":"0");
    localStorage.setItem("mediaHours",hours);
    desk.dataset.sync=paused?"off":"scheduled";
    desk.dataset.hours=hours;
    document.dispatchEvent(new Event("creator-configure"));
    paintSync();
  }
  window.addEventListener("storage",e=>{
    if(!["mediaHours","mediaSyncPaused"].includes(e.key)||!one(".md-wrap"))return;
    hours=Number(localStorage.getItem("mediaHours"))||1;
    paused=localStorage.getItem("mediaSyncPaused")==="1";
    configure();
  });
  const notices={reading:"同步中…",login:"请登录或检查授权",unknown:"未识别昵称，请核对后台",changed:"账号切换中，稍后重试",failed:"读取失败，请重试",denied:"扩展地址不匹配，请重新下载"};
  function paintSync(){
    const bar=one("#md-sync-bar");
    if(!bar||!db)return;
    const count=keys.filter(p=>live[p]?.account).length;
    const active=keys.some(p=>live[p]?.status==="reading"||live[p]?.progress);
    const title=!connected?"需要分发助手 3.0":paused?"已暂停自动同步":active?"正在读取创作者后台":otherTask?"其他标签页正在同步":"自动同步已开启";
    const tip=!connected?"在已登录平台的浏览器安装或更新扩展，然后刷新本页。":
      paused?"保留历史数据，恢复后重新识别。":(count?"本次识别 "+count+" / 4 个平台 · ":"")+
        intervalText()+"同步"+(nextSync?" · 下次 "+new Date(nextSync).toLocaleString("zh-CN",{month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"}):"");
    const info=live.douyin?.info;
    const label=one("#va-sync-title");
    if(label)label.textContent=active?"同步中":paused?"已暂停":"同步";
    bar.innerHTML=`<div><b>${title}</b><small>${tip}</small>${info&&!paused?`<small role="status">${esc(info)}</small>`:""}</div><div class="md-line">
      ${button("schedule","同步设置")}
      ${connected?button("pause",paused?"恢复同步":"暂停"):""}
      ${!connected||!paused&&!active?button("sync",icon(connected?"refresh":"download")+(connected?"立即同步":"安装或更新"),!connected):""}</div>`;
    for(const p of keys){
      const state=live[p],last=db.profiles?.find(r=>r.platform===p);
      const label=one('[data-login-label="'+p+'"]');
      if(label)label.textContent=state?.account?"切换账号":"去登录";
      const box=one('[data-profile="'+p+'"]');
      if(box){
        const nick=state?.account||last?.account;
        const fans=db.fans.find(f=>f.platform===p&&f.account===nick);
        const text=paused?"同步已暂停":state?.message||notices[state?.status]||
          (last?"上次同步 "+date(last.synced):connected?"等待识别":"尚未连接");
        box.innerHTML=(nick?`<b>${esc(nick)}</b><small>粉丝 ${fmt(fans?.followers)}</small>`:"")+
          `<small>${esc(text)}</small>`;
      }
      const input=one('[name="'+p+'Name"]');
      if(input&&!input.dataset.edited&&state&&state.status!=="reading")input.value=state.account||"";
    }
  }
  function reloadSynced(){
    clearTimeout(refreshTimer);
    refreshTimer=setTimeout(()=>{
      if(!db)return;
      if(busy)return reloadSynced();
      load(true).catch(()=>toast("同步已保存，页面刷新失败"));
    },300);
  }
  root.addEventListener("creator-sync",async e=>{
    if(!db||!one("[data-hours]"))return;
    const {platform:p,status,payload,partial,total,done,read,covers,missing,request,next,busy:elsewhere,skip}=JSON.parse(e.detail);
    if(e.target.dataset.bridge!=="3")return;
    connected=true;
    if(status==="saved"){otherTask=false;nextSync=next||nextSync;reloadSynced();return}
    if(status==="ready"){
      nextSync=next||nextSync;otherTask=!!elsewhere;paintSync();return;
    }
    const respond=data=>document.dispatchEvent(new CustomEvent("creator-saved",{detail:JSON.stringify({request,...data})}));
    if(paused||!keys.includes(p)){if(request)respond({ok:false});return}
    if(status==="progress"){
      const info=`抖音 · 详情进度 ${done}/${total} · 读到详情 ${read} · 封面 ${covers}${missing?" · 缺项 "+missing:""}${skip?" · 请检查登录或访问权限":""}`;
      live[p]={...live[p],progress:done<total,info};
      if(done===total||done%10===0&&done>0)reloadSynced();
    }else if(status==="detail"||status==="ok"&&payload?.platform===p){
      const token=getToken();
      try{
        const result=await api(status==="detail"?"/insights":"/sync",payload);
        if(!db||getToken()!==token)return;
        respond(result);
        if(status==="detail"){
          if(tab==="detail"&&selected?.remote_id===payload.remote_id)reloadSynced();
          return;
        }
        const counts=total+" 条作品"+(partial?" · 列表未读全":"")+(payload.followers==null?" · 粉丝数未读到":"");
        live[p]={account:payload.account,message:"已同步 "+counts+" · "+new Date().toLocaleTimeString("zh-CN")};
        reloadSynced();
      }catch(error){
        respond({ok:false});
        live[p]={message:error.message||"同步失败"};
      }
    }else live[p]={status};
    paintSync();
  },true);
  function schedule(){
    showDialog("自动同步",`<form id="md-schedule">
      <div class="md-line">${button("preset:1","每小时一次")}${button("preset:24","每天一次")}</div>
      <label>同步间隔<div class="md-line"><input type="number" name="hours" required min="1" max="720" step="1" value="${hours}"> 小时</div></label>
      <p>可设为 1 至 720 小时。按本机浏览器计时，修改后从现在开始计算。${paused?"当前已暂停，保存后可手动恢复。":""}</p>
      <div class="md-note">保持电脑浏览器运行，知识库和创作者后台需保持登录。关闭此页后，分发助手仍会按时打开临时后台页。浏览器退出或电脑休眠时不会采集，恢复运行后补采一次当前数据。</div>
      <p>每轮先读取作品列表，再逐条读取抖音详情。作品较多时耗时较长，同时只运行一轮。不会自动发布视频。</p>
      <div class="md-actions">${button("close","取消")}<button class="md-main">保存间隔</button></div></form>`);
  }
  const article=p=>db.works.find(w=>w.id===p.work);
  const state=p=>`<span class="md-state ${p.state}">${states[p.state]}</span>`;
  const hint=text=>`<p class="md-hint">${text}</p>`;
  const dialog=()=>one("#md-dialog");
  function showDialog(title,body){
    const d=dialog();
    d.innerHTML=`<div class="md-head"><h2 id="md-dialog-title">${title}</h2><button type="button" aria-label="关闭" data-do="close">${icon("close")}</button></div>${body}`;
    if(!d.open)d.showModal();
    d.scrollTop=0;
  }
  function loginGuide(){
    showDialog("平台登录",`<p>请用电脑上打开知识库的浏览器进入官方后台。若出现二维码，用对应 App 扫码并在手机上确认。已登录时，请核对后台显示的账号。</p>
      ${join(keys,p=>`<div class="md-login-row">${brand(p)}<span>${platforms[p][3]}</span>${login(p,"打开登录页")}</div>`)}
      <div class="md-note">安装分发助手 3.0 后，回到本页即可自动识别昵称、同步粉丝和已发布作品数据。切换账号时请先在平台完成登录。</div>
      <p>批量填表和读取数据需要在同一台电脑、同一浏览器配置中安装扩展。知识库不接收平台密码或验证码。</p>
      <div class="md-actions">${button("guide","安装分发助手") }${button("close","返回工作区",true)}</div>`);
  }
  function guide(){
    showDialog("分发助手 3.0 · 自动同步",`<p>在登录创作者账号的电脑浏览器中安装一次。手机可查看同步结果。</p>
      <ol class="md-guide"><li><b>从当前知识库下载并解压</b><p>扩展仅向本站返回昵称、账号标识、粉丝数、作品信息、抖音封面及数据中心可读取的指标。首次进入本页后默认每小时自动同步，浏览器运行时可在后台同步，可随时暂停。</p>${button("download", "下载分发助手 3.0 ZIP",true)}</li>
      <li><b>安装或更新扩展</b><p>打开 <code>chrome://extensions</code> 或 <code>edge://extensions</code>，停用旧版，开启开发者模式，加载已解压的扩展，选择包含 manifest.json 的新文件夹。</p></li>
      <li><b>刷新知识库，打开新媒体运营</b><p>已登录的账号会自动同步。未登录的平台点「去登录」，完成后返回此页。同步会短暂打开后台标签页，请勿在同步页中操作。</p></li>
      <li><b>需要投稿时再点击扩展</b><p>先准备批量填表，再点击浏览器工具栏的分发助手确认上传，最后在各平台核对并发布。</p></li></ol>
      ${button("login","打开平台登录") }`);
  }
  function fanForm(p,name=""){
    showDialog("记录账号数据",`<form id="md-fans">
      <label>平台<select name="platform">${join(keys,k=>option(k,platforms[k][0],p))}</select></label>
      <div id="md-fan-login">${login(p,"登录"+platforms[p][0])}</div>
      <label>账号昵称<input required name="account" maxlength="48" placeholder="与创作者后台一致" value="${esc(name)}" list="md-names"></label>
      <datalist id="md-names">${join(accounts(p),a=>option(a,a))}</datalist>
      <label>粉丝总数<input type="number" name="followers" min="0" max="10000000000000" required placeholder="手动填写或从平台读取"></label>
      ${hint("读取时请先登录，再点击浏览器工具栏的分发助手，核对数值后保存。")}
      <div id="md-result" role="status"></div><div class="md-actions">${button("fans","从平台读取")}<button class="md-main">保存快照</button></div></form>`);
  }

  async function api(path="",body,method="POST"){
    const response=await fetch("/api/media"+path,body?{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});
    const data=await response.json();
    if(!response.ok)throw Error(typeof data.detail==="string"?data.detail:"请核对填写的内容");
    return data;
  }
  async function load(background=false){
    const version=++generation;
    const result=await api("?compact=true");
    if(version!==generation)return;
    db=result;
    for(const p of db.posts){p.history=[];p.latest={}}
    const map=new Map(db.posts.map(p=>[p.id,p]));
    for(const s of db.snapshots){
      const p=map.get(s.post), data=JSON.parse(s.metrics);
      p.history.push({...s,data});
      for(const k of fields)if(data[k]!=null)p.latest[k]??=data[k];
    }
    if(background){
      if(dialog()?.open||busy||tab==="create"||document.activeElement===one("#md-query")||one("[data-plan]")?.dataset.plan||one("[data-edited]")){
        paintSync();
        return;
      }
      const y=root.scrollTop;
      render();
      root.scrollTop=y;
    }else render();
  }
  function accounts(p){
    return [...new Set([...(db.profiles||[]),...db.fans,...db.posts].filter(r=>r.platform===p).map(r=>r.account))];
  }
  function table(headers,rows){
    return `<div class="md-scroll"><table><thead><tr>${join(headers,h=>`<th>${h}</th>`)}</tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  function history(rows,head,values){
    if(!rows.length)return '<p>还没有快照。可从平台读取或手动填写。</p>';
    return table(["记录时间",...head],join(rows,r=>`<tr><td>${date(r.at)}</td>${join(values(r),v=>`<td>${fmt(v)}</td>`)}</tr>`));
  }
  function platformsPanel(){
    return `<section class="md-hub ${db.posts.length||db.fans.length?"md-compact":""}"><div class="md-head"><h2>平台账号</h2>${button("login",icon("help")+" 怎么登录")}</div>
      <p>用当前浏览器登录平台，分发助手会自动识别账号并同步数据。</p>
      <div class="md-platforms">${join(keys,p=>{
        const names=accounts(p);
        return `<article class="md-platform ${p}">
          <div class="md-head">${brand(p)}${login(p)}</div>
          <p>${platforms[p][3]}</p>
          <div class="md-profile" data-profile="${p}"></div>
          <div class="md-foot">${names.length?button("filter:"+p,"已记录 "+names.length+" 个账号 →"):button("record:"+p,icon("plus")+" 录入账号")}</div>
        </article>`;
      })}</div>
      <span>同步仅保存创作者后台可读取的已发布作品与指标。未读到的数据保留上次记录，— 表示暂无数据。</span></section>`;
  }
  const pub=p=>p.published?new Date(p.published*1000).toLocaleString("zh-CN",{hour12:false}):"";
  const cover=p=>`<div class="md-thumb">${icon("views")}${p?.cover_at?`<img data-cover="${p.id}" alt="">`:""}${p?.duration_ms?`<span>${Math.floor(p.duration_ms/60000)}:${String(Math.floor(p.duration_ms/1000)%60).padStart(2,"0")}</span>`:""}</div>`;
  async function covers(){
    const list=[...root.querySelectorAll("img[data-cover]")];
    async function loadCover(){
      while(list.length){
        const img=list.shift();
        if(!img.isConnected)continue;
        try{
          const res=await fetch("/api/media/covers/"+img.dataset.cover);
          if(!res.ok||!img.isConnected)continue;
          const url=URL.createObjectURL(await res.blob());
          img.src=url;
          try{await img.decode();img.classList.add("loaded")}finally{URL.revokeObjectURL(url)}
        }catch{/* A missing image leaves the placeholder intact. */}
      }
    }
    await Promise.all([loadCover(),loadCover(),loadCover()]);
  }
  function galleryRows(){
    const rows=db.posts.filter(p=>p.state==="published"&&(!filter||p.platform===filter)&&(!account||p.account===account)&&
      (p.remote_title||article(p).title).toLowerCase().includes(query.trim().toLowerCase()));
    const score=p=>gallerySort==="latest"?p.published||0:stats(p)[gallerySort]??-1;
    rows.sort((a,b)=>score(b)-score(a)||b.id-a.id);
    const pages=Math.max(1,Math.ceil(rows.length/12));
    galleryPage=Math.min(galleryPage,pages-1);
    const page=rows.slice(galleryPage*12,galleryPage*12+12);
    return `<div class="md-library">${join(page,p=>{
      const title=p.remote_title||article(p).title;
      return `<button type="button" data-do="post:${p.id}" class="md-video" title="${esc(title)}">
        ${cover(p)}<div class="md-meta"><div class="md-line">${brand(p.platform)}<small>${esc(p.account)}</small></div>
        <b>${esc(title)}</b><small>${p.published?pub(p)+" 发布":p.sampled?date(p.sampled)+" 采集":"发布时间未知"}</small>
        <div class="md-counts">${join(fields,k=>`<span title="${labels[k]}">${icon(k)}${fmt(stats(p)[k])}</span>`)}</div></div>
      </button>`;
    })}</div>${!rows.length?hint("没有符合条件的作品。"):""}
    <div class="md-head md-pager"><small>共 ${rows.length} 条作品 · 点击封面查看数据</small><div class="md-line">
      ${galleryPage?button("page:-1","上一页"):""}${pages>1?`<small>${galleryPage+1} / ${pages}</small>`:""}
      ${galleryPage+1<pages?button("page:1","下一页"):""}</div></div>`;
  }
  function gallery(){
    return panel("作品库",`<div id="md-library">${galleryRows()}</div>`,
      `<div class="md-line"><input id="md-query" type="search" aria-label="搜索作品" placeholder="搜索作品标题" value="${esc(query)}">
      <select id="md-sort" aria-label="作品排序">${option("latest","最新发布",gallerySort)}${join(fields,k=>option(k,labels[k]+"最多",gallerySort))}</select></div>`);
  }
  function updateGallery(){
    const section=one("#md-library");
    section.innerHTML=galleryRows();covers();
  }
  function recent(){
    if(!db.works.length)return `<div class="md-start"><div class="md-art">${icon("film")}</div><div><b>一个视频，分发到多个平台</b><p>选好视频和文案，再勾选要发布的平台。</p></div>${button("create","开始分发 →",true)}</div>`;
    return panel("最近作品",join(db.works.slice(0,4),w=>{
      const group=db.posts.filter(p=>p.work===w.id),n=group.filter(p=>p.state==="published").length;
      return `<div class="md-recent"><div><b>${esc(w.title)}</b><small>${date(w.created)}</small></div>
        <div class="md-stack">${join(group,p=>brand(p.platform))}</div><span>已发 ${n} / ${group.length}</span>
        ${button("work:"+w.id,n===group.length?"查看对比":"继续分发")}</div>`;
    }));
  }
  function home(){
    const visible=filter?[filter]:keys;
    const list=visible.flatMap(p=>accounts(p).map(name=>({
      p,name,history:db.fans.filter(f=>f.platform===p&&f.account===name),
      rows:db.posts.filter(r=>r.platform===p&&r.account===name&&r.state==="published")
    }))).filter(x=>!account||x.name===account);
    const rows=list.flatMap(x=>x.rows);
    const peak=Math.max(1,...list.map(x=>totals(x.rows,"views")||0));
    const entries=join(list,x=>{
      const v=totals(x.rows,"views"),fans=x.history[0]?.followers;
      const id=x.p+":"+accounts(x.p).indexOf(x.name);
      return `<article class="md-row"><div>${brand(x.p)}<b>${esc(x.name)}</b></div>
        <div>粉丝 <b>${fmt(fans)}</b></div><div>已发 <b>${x.rows.length}</b></div>
        <div>播放 <b>${fmt(v)}</b><div class="md-bar ${x.p}"><i style="width:${100*v/peak}%"></i></div></div>
        <div class="md-line">${button("record:"+id,"更新粉丝")}${!account?button("account:"+id,"查看账号 →"):""}</div></article>`;
    });
    const filterBar=`<div class="md-line">
      <select id="md-filter" aria-label="筛选平台">${option("","全部平台",filter)}${join(keys,p=>option(p,platforms[p][0],filter))}</select>
      ${filter?`<select id="md-account" aria-label="筛选账号">${option("","全部账号",account)}${join(accounts(filter),a=>option(a,a,account))}</select>`:""}
      ${list.length?button("record:"+(filter||keys[0]),icon("plus")+" 录入账号"):""}
      ${button("refresh",icon("refresh")+" 刷新")}</div>`;
    const byPost=account?panel("粉丝变化",trend(list[0]?.history||[],"followers")+history(list[0]?.history||[],["粉丝总数"],r=>[r.followers])):"";
    const overview=panel("账号表现",list.length?cards([["粉丝总数",sum(list.map(x=>x.history[0]?.followers)),"users"],["已发条数",rows.length,"film"],...fieldsFor(rows).slice(0,4)])+entries+
      hint("粉丝按账号相加，未去重。互动仅统计已登记的已发布作品，每项取最近一次有效值。"):
      `<div class="md-blank">${icon("compare")}<b>还没有账号数据</b><p>录入第一个账号的粉丝数，即可跟踪变化。</p>${button("record:"+(filter||keys[0]),"录入粉丝数据")}</div>`,filterBar);
    return (!filter?platformsPanel():`<div class="md-head">${button("filter","← 全部平台")}${brand(filter)}${login(filter,"核对登录账号")}</div>`)+
      (db.works.length||filter?overview+(rows.length?gallery():"")+byPost+(!filter&&db.posts.some(p=>p.state!=="published")?recent():""):recent()+overview);
  }
  function chooseFile(){
    return `<div class="md-media"><label class="md-file">
      <input type="file" accept="video/*,.mkv,.mov" id="media-file">
      <span class="md-upload">${icon("upload")}</span><strong>点击选择视频，或拖放到这里</strong>
      <span>MP4、MOV 等视频文件</span>
      <span class="md-file-info"></span></label>
      <video controls playsinline hidden preload="metadata"></video></div>`;
  }
  function create(){
    return `<form id="md-create"><div class="md-grid">
      ${panel("视频与文案",chooseFile()+`<label>作品标题<input required name="title" maxlength="100" placeholder="输入作品标题"></label>
        <label>作品描述<textarea name="caption" rows="5" maxlength="2000" placeholder="介绍内容，添加话题。发布前可在各平台单独调整。"></textarea></label>
        ${hint("原视频保留在本机，知识库只保存文件名、大小和文案。")}`)}
      ${panel("选择平台",`<p>识别成功后自动填入昵称。上传前请核对当前账号，未识别时可手动选择。</p>
        ${join(keys,p=>`<div class="md-target">
          <div class="md-head"><label><input type="checkbox" name="${p}" checked>${brand(p)}</label>${login(p)}</div>
          <input name="${p}Name" aria-label="${platforms[p][0]}账号" value="${esc(live[p]?.account||"")}" placeholder="等待识别或选择账号" maxlength="48" list="names-${p}">
          <datalist id="names-${p}">${join(accounts(p),a=>option(a,a))}</datalist></div>`)}
        <div class="md-note">创建后可批量填表，也可手动投稿。发布前由你在各平台确认。</div>
        <button class="md-main md-wide">创建分发任务 <span id="md-count"></span> →</button>`,button("all","取消全选"))}
    </div></form>`;
  }
  function syncTargets(){
    const form=one("#md-create");
    if(!form)return;
    let n=0;
    for(const p of keys){
      const chosen=form.elements[p].checked;
      form.elements[p+"Name"].disabled=!chosen;
      if(chosen)n++;
    }
    one("#md-count").textContent="（"+n+" 个平台）";
    one("[data-do=all]").textContent=n===4?"取消全选":"全选";
    one(".md-wide").disabled=!n;
  }
  function metricSwitch(id,active){
    return `<select id="${id}" aria-label="查看指标">${join(fields,k=>option(k,labels[k],active))}</select>`;
  }
  function compare(){
    const peak=Math.max(1,...posts.map(p=>stats(p)[compareKey]||0));
    const ready=posts.filter(p=>p.state!=="published");
    const distribution=ready.length?panel("待分发 · "+ready.length+" 个平台",`
      <div class="md-distribute">${chooseFile()}
        <div><p>核对原文件和账号，勾选这次要填表的平台。</p>
        <div class="md-options">${join(ready,p=>`<label><input type="checkbox" name="send" value="${p.id}" checked>${brand(p.platform)}<span>${esc(p.account)}</span></label>`)}</div>
      <div class="md-line">${button("send",icon("create")+" 准备批量填表",true)}${button("copy","复制文案")}</div>
      ${hint("电脑端用分发助手批量上传。手动投稿请在下方选择平台。")}
        <div id="md-result" role="status"></div></div></div>`,button("guide","安装分发助手")):"";
    const chart=panel("平台表现",join(posts,p=>{
      const value=stats(p)[compareKey];
      return `<article class="md-post">
        <div class="md-head"><div class="md-line">${brand(p.platform)}<b>${esc(p.account)}</b>${state(p)}</div>
        <div class="md-line">${p.state!=="published"?`<a target="_blank" rel="noopener noreferrer" href="${platforms[p.platform][1]}">手动投稿 ↗</a>`:""}
        ${button("post:"+p.id,p.state==="published"?"查看明细 →":"登记结果 →")}</div></div>
        <div class="md-value"><div class="md-bar ${p.platform}"><i style="width:${100*(value||0)/peak}%"></i></div><strong>${fmt(value)}</strong></div>
        <div class="md-line md-facts">${join(fields,k=>`<span>${labels[k]} <b>${fmt(stats(p)[k])}</b></span>`)}</div>
        <div data-progress="${p.platform}" role="status"></div></article>`;
    })+hint("未采集的指标显示为 —。各平台发布完成后，请登记发布结果。"),metricSwitch("md-compare-key",compareKey));
    const summary=cards([["已发布",posts.length-ready.length,"film"],...fieldsFor(posts)]);
    const tasks=ready.length&&ready.length<posts.length?
      `<details class="md-pending"><summary>继续分发 · 还有 ${ready.length} 个平台未发布</summary>${distribution}</details>`:distribution;
    return tasks+summary+chart+
      panel("作品文案",`<div class="md-caption">${esc(current.title+"\n"+current.caption)}</div>`,button("copy","复制文案"));
  }
  function trend(rows,k,whole=false){
    const values=rows.map(r=>({value:k==="followers"?r.followers:r.data[k],at:date(r.at),time:Date.parse(r.at.replace(" ","T")+"Z")})).filter(r=>r.value!=null).reverse();
    const series=whole?values:values.slice(-30);
    if(series.length<2)return hint(series.length?"再记录一次该指标，即可查看变化曲线。":"保存两次该指标后显示变化曲线。");
    const nums=series.map(r=>r.value),min=Math.min(...nums),max=Math.max(...nums);
    const delta=nums.at(-1)-nums[0];
    const start=series[0].time,span=series.at(-1).time-start;
    const points=series.map(({value,time},i)=>[12+576*(whole&&span?(time-start)/span:i/(series.length-1)),max===min?70:126-112*(value-min)/(max-min)]);
    const line=points.map(p=>p.join(",")).join(" ");
    return `<div class="md-chart">
      <div class="md-head"><b>${fmt(nums[0])} → ${fmt(nums.at(-1))}</b><span>期间变化 ${delta>0?"+":""}${fmt(delta)}</span></div>
      <svg viewBox="0 0 600 144" role="img" aria-label="最近 ${series.length} 次快照变化">
        <defs><linearGradient id="md-fill" x2="0" y2="1"><stop stop-color="#6557ea" stop-opacity=".24"/><stop offset="1" stop-color="#6557ea" stop-opacity="0"/></linearGradient></defs>
        <path d="M12 14H588M12 70H588M12 126H588" stroke="#dddfea" stroke-dasharray="5 6"/>
        <polygon points="12,140 ${line} 588,140" fill="url(#md-fill)"/>
        <polyline points="${line}" stroke="#6557ea" stroke-width="3" stroke-linejoin="round" fill="none"/>
        ${join(points,([x,y],i)=>points.length>40&&i&&i<points.length-1?"":`<circle cx="${x}" cy="${y}" r="4" fill="white" stroke="#6557ea" stroke-width="2"><title>${series[i].at} · ${fmt(nums[i])}</title></circle>`)}
      </svg><div class="md-head"><span>${series[0].at}</span><span>${series.at(-1).at}</span></div></div>`;
  }
  const views={summary:"总览",traffic:"流量分析",audience:"观众分析",words:"评论热词",archive:"数据明细"};
  const panes={
    flow:{name:"流量",labels:["播放量","点赞量","评论量","分享量","收藏量","弹幕量","封面点击率","平均播放占比"]},
    fans:{name:"粉丝",labels:["涨粉量","掉粉量","粉丝播放占比","主页访问量","涨粉率","掉粉率"]},
    watch:{name:"观看表现",labels:["完播率","5s完播率","2s跳出率","平均播放时长","封面曝光量","封面点击率"]},
    reaction:{name:"互动表现",labels:["点赞率","评论率","分享率","收藏率","下载量","不感兴趣量","不感兴趣率"]}
  };
  const basics=Object.fromEntries(fields.map(k=>[labels[k]+"量",k]));
  const units=key=>/率$|占比$/.test(key)?"%":key==="平均播放时长"?"秒":"";
  const stamp=at=>Date.parse(at.replace(" ","T")+"Z");
  const readable=(n,unit="")=>{
    if(!Number.isFinite(n))return "—";
    if(n!==0&&Math.abs(n)<.01)return (n<0?"−":"")+"<0.01"+unit;
    return n.toLocaleString("zh-CN",{maximumFractionDigits:2})+unit;
  };
  function valueMap(row){
    const values={...row.values};
    for(const item of row.indicators||[])if(!item.period)values[item.label]=item.value;
    for(const [label,key] of Object.entries(basics)){
      const v=(row.metrics||row.data)?.[key];
      if(v!=null)values[label]=v;
    }
    return values;
  }
  let samples=[],sampleVersion=0,reading=null,view="summary",charts={},analysisPost,chosenSample=null,pageBefore=0;
  const official=p=>p.platform==="douyin"&&/^\d+$/.test(p.remote_id||"")?
    "https://creator.douyin.com/creator-micro/work-management/work-detail/"+p.remote_id+"?enter_from=item_data":"";
  function fitTitle(){
    const title=one(".va-copy h1");
    if(title&&!title.classList.contains("expanded"))one('[data-do="expand"]').hidden=title.scrollHeight<=title.clientHeight+1;
  }
  new ResizeObserver(fitTitle).observe(root);
  const commentLink=p=>p.platform==="douyin"?`<a class="va-comments" href="https://creator.douyin.com/creator-micro/interactive/comment" target="_blank" rel="noopener noreferrer" title="打开抖音创作者中心评论管理">评论管理 ${icon("external")}</a>`:"";
  function analysisHeader(p){
    const name=p.remote_title||current.title;
    const dateLine=p.published?pub(p)+" 发布":date(current.created)+(current.size?" 创建":" 首次同步");
    const front=selected.cover_at?selected:posts.find(x=>x.cover_at)||selected;
    return `<div class="va-top">
      <nav aria-label="运营页面">
        <button type="button" data-do="home">${svg('<path d="m15 5-7 7 7 7"/>')}作品库</button>
        <button type="button" data-do="detail" aria-pressed="true">视频分析</button>
        <button type="button" data-do="compare">作品对比</button>
        <button type="button" data-do="create">视频分发</button>
      </nav>
      <div class="va-tools">
        <label class="va-picker">${icon("film")}切换作品${svg('<path d="m6 9 6 6 6-6"/>')}
          <select id="md-work" aria-label="切换作品">${join(db.works,w=>option(w.id,"#"+w.id+" "+w.title.slice(0,80),workId))}</select>
        </label>
        <details class="va-sync"><summary>${icon("refresh")}<span id="va-sync-title">同步</span></summary><div id="md-sync-bar"></div></details>
        ${button("explain",icon("help")+"指标说明")}
      </div>
    </div>
    <section class="va-brief">
      ${cover(front)}
      <div class="va-copy">
        <h1>${esc(name)}</h1>
        <button type="button" data-do="expand" aria-expanded="false" hidden>展开全文</button>
        <div class="va-meta">${brand(p.platform)}<span>${esc(p.account)}</span><span>${dateLine}</span>
        <span class="va-state ${p.state}">${states[p.state]}</span>
        ${p.url?`<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">打开作品 ${icon("external")}</a>`:""}
        ${official(p)?`<a href="${official(p)}" target="_blank" rel="noopener noreferrer">抖音分析详情 ${icon("external")}</a>`:""}${commentLink(p)}</div>
        ${posts.length>1?`<div class="va-platforms">${join(posts,x=>button("post:"+x.id,platforms[x.platform][0],x.id===p.id))}</div>`:""}
      </div>
    </section>`;
  }
  function explain(){
    showDialog("数据指标说明",`<div class="va-help">
      <h3>卡片上的值</h3><p>展示所选采样时刻的平台记录。百分比和时长最多显示两位小数，导出保留原始精度。— 表示该项没有记录，0 表示实际为零。</p>
      <h3>新增与累计</h3><p>累计取每个时段最后一次有效值。新增取相邻两次时段记录的差值，可能因数据修正出现负值。若中间缺少采样，变化覆盖两次记录之间的整个间隔。第一条记录没有基准，不计算新增。</p>
      <h3>比例和时长</h3><p>封面点击率反映封面曝光后发生点击的比例。平均播放占比是平均播放时长占视频时长的比例。粉丝播放占比反映播放中来自粉丝的比例。这些指标直接显示平台记录。</p>
      <h3>时间范围</h3><p>按本地时间分组，曲线截至所选采样。只展示知识库已采集的数据，无法补推初次同步前的变化。</p></div>
      <div class="md-actions">${button("close","知道了",true)}</div>`);
  }
  function insights(p){
    return `<section id="md-insights">
      <div class="va-head"><div class="va-tabs" aria-label="分析分类">
        ${join(Object.entries(views).filter(([k])=>p.platform==="douyin"||!["audience","words"].includes(k)),([k,t])=>
          `<button type="button" data-do="section:${k}" aria-pressed="${view===k}">${t}</button>`)}
        ${commentLink(p)}
      </div>
      <div class="va-period"><div id="va-samples"></div>${p.remote_id?`<select id="md-range" aria-label="采样范围">${option(7,"最近 7 日",range)}${option(30,"最近 30 日",range)}${option(0,"全部时间",range)}</select>`:""}</div></div>
      <div id="md-observation" aria-live="polite">正在加载数据…</div>
    </section>`;
  }
  function useRows(rows){
    samples=rows.map(r=>({id:r.id,at:r.at,time:stamp(r.at),values:valueMap(r)})).reverse();
  }
  async function loadSamples(before=0){
    const version=++sampleVersion,box=one("#md-observation"),picker=one("#va-samples"),p=selected;
    if(!box)return;
    reading=null;pageBefore=before;
    picker.innerHTML="";
    box.innerHTML=hint("正在读取采样记录…");
    if(!p.remote_id){
      useRows(p.history);
      reading={id:samples.at(-1)?.id,at:p.history[0]?.at,metrics:p.latest};
      return drawAnalysis();
    }
    try{
      const data=await api(`/observations?post=${p.id}&days=${range}&full=false&chart=true&limit=200${before?"&before="+before:""}`);
      if(!box.isConnected||version!==sampleVersion)return;
      const page=data.items;
      useRows(data.series);
      if(!page.length){
        if(!p.sampled){
          useRows(p.history);
          reading={id:samples.at(-1)?.id,at:p.history[0]?.at,metrics:p.latest};
          return drawAnalysis();
        }
        box.innerHTML=`<div class="va-empty">所选时间内没有采样记录。${button("entire","查看全部时间")}</div>`;
        return;
      }
      const id=page.some(r=>r.id===chosenSample)?chosenSample:page[0].id;
      picker.innerHTML=`${before?button("newest","最新"):""}
        <select id="md-sample" aria-label="选择采样时间">${join(page,s=>option(s.id,(s.id===samples.at(-1)?.id?"最新 · ":"")+date(s.at),id))}</select>
        ${data.before?button("older:"+data.before,"更早"):""}`;
      showSample(id);
    }catch{if(box.isConnected&&version===sampleVersion)box.innerHTML=hint("采样加载失败，请刷新重试。")}
  }
  async function showSample(id){
    const box=one("#md-observation"),version=++sampleVersion;
    chosenSample=id===samples.at(-1)?.id?null:id;
    reading=null;
    box.innerHTML=hint("正在读取作品指标…");
    try{
      const data=await api(`/observations?post=${selected.id}&before=${id+1}&limit=1`);
      if(!box.isConnected||version!==sampleVersion)return;
      const s=data.items[0];
      if(s?.id!==id)throw Error();
      reading=s;
      drawAnalysis();
    }catch{if(box.isConnected&&version===sampleVersion)box.innerHTML=hint("未能加载这次采样。请刷新重试。")}
  }
  function chartData(group){
    const values=valueMap(reading);
    const keys=panes[group].labels.filter(k=>values[k]!=null||samples.some(r=>r.id<=reading.id&&r.values[k]!=null));
    const setting=charts[group]??={daily:range!==7,delta:false};
    if(!keys.includes(setting.key))setting.key=keys.find(k=>values[k]!=null)||keys[0];
    const key=setting.key,unit=key?units(key):"";
    const bins=new Map();
    for(const r of samples){
      if(r.id>reading.id)continue;
      const bucket=new Date(r.time);
      bucket.setMinutes(0,0,0);
      if(setting.daily)bucket.setHours(0);
      if(!bins.has(+bucket))bins.set(+bucket,{});
      const end=bins.get(+bucket);
      for(const label of keys)if(r.values[label]!=null)end[label]=r;
    }
    const rows=[...bins.values()];
    const seriesFor=label=>{
      const points=[];
      let last;
      for(const row of rows){
        const r=row[label];
        if(!r)continue;
        const value=r.values[label];
        if(!setting.delta||units(label))points.push({time:r.time,value});
        else if(last)points.push({time:r.time,value:value-last.values[label],from:last.time});
        last=r;
      }
      return points;
    };
    return {keys,key,values,setting,unit,seriesFor,points:seriesFor(key)};
  }
  function chartPane(group){
    const {keys,key,values,unit,setting,points}=chartData(group);
    if(!keys.length)return "";
    const toggle=(name,text,on)=>`<button type="button" data-do="plot:${group}:${name}" aria-pressed="${on}">${text}</button>`;
    const card=(label,i)=>`<button type="button" class="va-metric" data-do="pick:${group}:${i}" aria-pressed="${key===label}">
      <span>${label}</span><strong>${readable(values[label])}${values[label]!=null?`<em>${units(label)}</em>`:""}</strong></button>`;
    return `<section class="va-pane" data-pane="${group}">
      <div class="va-pane-head"><h2>${panes[group].name}</h2>
        <button type="button" class="va-export" data-do="csv:${group}" aria-label="导出${panes[group].name}数据">${icon("download")}导出</button>
      </div>
      <div class="va-tiles">${join(keys,card)}</div>
      <div class="va-plotarea">
        <div class="va-switches">
          ${unit?"":`<div>${toggle("delta","新增",setting.delta)}${toggle("total","累计",!setting.delta)}</div>`}
          <div>${toggle("hour","每小时",!setting.daily)}${toggle("day","每天",setting.daily)}</div>
          <span>${key}${unit?"":setting.delta?" · 新增":" · 累计"}</span>
        </div>
        <div class="va-plot" tabindex="0" role="group" aria-label="${key}趋势，使用左右方向键查看采样">${linePlot(group,points,unit)}</div>
      </div>
    </section>`;
  }
  const shortTime=(ms,day=false)=>new Date(ms).toLocaleString("zh-CN",{month:"2-digit",day:"2-digit",
    ...(!day?{hour:"2-digit",minute:"2-digit",hour12:false}:{})});
  function oneReading(group,point,unit){
    const v=valueMap(reading);
    const note=`<p>${shortTime(point.time)} · 仅有一个时段的记录，暂无趋势</p>`;
    if(!point.from&&group==="flow"){
      const counts=["点赞量","评论量","分享量","收藏量","弹幕量"].filter(k=>v[k]!=null);
      const max=Math.max(...counts.map(k=>v[k]),1);
      if(counts.length>1)return `<div class="va-once">${note}<div class="va-mini-bars" aria-label="各类互动次数">
        ${join(counts,k=>`<div><strong>${readable(v[k])}</strong><b style="height:${v[k]/max*46}px"></b><span>${k.slice(0,-1)}</span></div>`)}
      </div></div>`;
    }
    const share=v["粉丝播放占比"];
    if(!point.from&&group==="fans"&&Number.isFinite(share)&&share>=0&&share<=100){
      const net=v["涨粉量"]-v["掉粉量"];
      return `<div class="va-once">${note}<div class="va-mini-fans">
        <i aria-hidden="true" style="--ratio:${share}%"></i>
        <div>粉丝播放占比<strong>${readable(share,"%")}</strong></div>
        ${Number.isFinite(net)?`<div>净增粉丝<strong>${net>0?"+":""}${readable(net)}</strong></div>`:""}
      </div></div>`;
    }
    return `<div class="va-single"><i></i><strong>${shortTime(point.time)} · ${readable(point.value,unit)}</strong>
      <span>当前只有一个数据点，下一时段有记录后将显示趋势。</span></div>`;
  }
  function linePlot(group,points,unit){
    const n=points.length;
    if(!n)return `<div class="va-empty">${icon("detail")}${charts[group].delta&&!unit?"需要两个不同时段的记录才能计算新增。":"所选时段暂无该指标记录。"}</div>`;
    if(n===1)return oneReading(group,points[0],unit);
    const values=points.map(p=>p.value),lo=Math.min(0,...values),hi=Math.max(0,...values);
    const raw=(hi-lo)/4||1,base=10**Math.floor(Math.log10(raw));
    const rounded=[1,2,2.5,5,10].find(n=>n*base>=raw)*base||raw;
    const step=unit?Math.max(.0001,rounded):Math.ceil(rounded);
    const low=Math.floor(lo/step)*step,high=Math.max(low+step*4,Math.ceil(hi/step)*step);
    const ticks=Math.round((high-low)/step);
    const start=points[0].time,span=points.at(-1).time-start;
    const x=ms=>100*(ms-start)/span,y=v=>100*(high-v)/(high-low);
    const coords=points.map(p=>`${(x(p.time)*10).toFixed(2)},${(y(p.value)*1.6).toFixed(2)}`).join(" ");
    const axis=v=>Math.abs(v)>=1e8?readable(v/1e8)+"亿":Math.abs(v)>=1e4?readable(v/1e4)+"万":v&&Math.abs(v)<.01?String(v)+unit:readable(v,unit);
    const tickLabels=Array.from({length:ticks+1},(_,j)=>`<div class="va-gridline" style="top:${100*j/ticks}%"><span>${axis(Number((high-step*j).toPrecision(10)))}</span></div>`);
    const tickCount=Math.min(5,n);
    const marks=Array.from({length:tickCount},(_,i)=>{
      const [d,h]=shortTime(start+span*i/(tickCount-1),charts[group].daily&&span>=4*86400000).split(" ");
      return `<span style="left:${i*100/(tickCount-1)}%">${d}${h?"<br>"+h:""}</span>`;
    });
    return `<div class="va-region">${tickLabels.join("")}
      <svg aria-hidden="true" viewBox="0 0 1000 160" preserveAspectRatio="none">
        <defs><linearGradient id="va-fill-${group}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#4278ff" stop-opacity=".12"/><stop offset="1" stop-color="#4278ff" stop-opacity=".005"/></linearGradient></defs>
        <polygon fill="url(#va-fill-${group})" points="0,${y(0)*1.6} ${coords} 1000,${y(0)*1.6}"/>
        <polyline points="${coords}" stroke="#416fff" vector-effect="non-scaling-stroke" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
      </svg><div class="va-x">${marks.join("")}</div>
      <div class="va-cursor" hidden><i></i><output></output></div>
      <span class="va-end" style="top:${y(points.at(-1).value)}%"></span></div>`;
  }
  function bindPlots(){
    for(const pane of root.querySelectorAll(".va-pane[data-pane]")){
      const area=pane.querySelector(".va-plot"),region=area.querySelector(".va-region");
      if(!region||area.dataset.bound)continue;
      area.dataset.bound="1";
      const cursor=region.querySelector(".va-cursor"),label=cursor.querySelector("output");
      const {points,unit}=chartData(pane.dataset.pane);
      const start=points[0].time,span=points.at(-1).time-start;
      const line=region.querySelector("polyline");
      let index=points.length-1;
      function reveal(i){
        index=Math.max(0,Math.min(i,points.length-1));
        const p=points[index],ratio=(p.time-start)/span;
        cursor.hidden=false;
        cursor.style.left=ratio*100+"%";
        cursor.querySelector("i").style.top=line.points.getItem(index).y/1.6+"%";
        label.style.transform=ratio>.5?"translateX(calc(-100% - 8px))":"translateX(8px)";
        label.textContent=(p.from?shortTime(p.from)+" → ":"")+shortTime(p.time)+"\n"+readable(p.value,unit);
      }
      function move(e){
        const b=region.getBoundingClientRect(),when=start+span*(e.clientX-b.left)/b.width;
        let l=0,r=points.length-1;
        while(l<r){const mid=(l+r)>>1;if(points[mid].time<when)l=mid+1;else r=mid}
        reveal(l&&when-points[l-1].time<points[l].time-when?l-1:l);
      }
      area.onpointermove=area.onpointerdown=move;
      area.onpointerleave=area.onblur=()=>cursor.hidden=true;
      area.onfocus=()=>reveal(index);
      area.onkeydown=e=>{
        if(e.key==="Escape")cursor.hidden=true;
        if(["ArrowRight","ArrowLeft"].includes(e.key)){
          e.preventDefault();reveal(index+(e.key==="ArrowLeft"?-1:1));
        }
      };
    }
  }
  function changePlot(op,group,action){
    const {keys,setting}=chartData(group);
    if(op==="pick")setting.key=keys[Number(action)];
    else if(["delta","total"].includes(action))setting.delta=action==="delta";
    else setting.daily=action==="day";
    const pane=one(`[data-pane="${group}"]`);
    pane.outerHTML=chartPane(group);
    bindPlots();
    one(`[data-do="${op}:${group}:${action}"]`)?.focus({preventScroll:true});
  }
  function exportPane(group){
    const {keys,setting,seriesFor}=chartData(group);
    const rows=[["指标","类型","分组","采样时间","基准时间","数值","单位"]];
    for(const k of keys)for(const point of seriesFor(k)){
      const type=units(k)?"原值":setting.delta?"新增":"累计";
      rows.push([k,type,setting.daily?"天":"小时",date(new Date(point.time).toISOString().slice(0,19)),
        point.from?date(new Date(point.from).toISOString().slice(0,19)):"",point.value,units(k)]);
    }
    if(rows.length===1)return toast("当前没有可导出的数据");
    const csv=rows.map(row=>row.map(cell=>'"'+String(cell).replaceAll('"','""')+'"').join(",")).join("\r\n");
    const a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob(["\ufeff",csv],{type:"text/csv;charset=utf-8"}));
    a.download=`作品${current.id}-${panes[group].name}-${setting.daily?"每日":"每小时"}.csv`;
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  }
  function breakdown(rows){
    const groups=new Map();
    for(const v of rows){
      if(!groups.has(v.group))groups.set(v.group,[]);
      groups.get(v.group).push(v);
    }
    return `<div class="va-breakdowns">${join([...groups],([name,items])=>{
      const title=name.split(" · ").slice(1).join(" · ")||name;
      const max=Math.max(0,...items.map(x=>x.value));
      const bars=join(items,v=>{
        const width=Math.min(100,Math.max(0,v.value*100/(v.unit==="%"?100:max||1)));
        return `<div class="va-share"><span>${esc(v.label)}${v.period?" · "+esc(v.period):""}</span>
          <i><b style="width:${width}%"></b></i><strong>${esc(readable(v.value,v.unit))}</strong></div>`;
      });
      return `<section class="va-pane"><h2>${esc(title)}</h2>${items.length>16?`<details><summary>显示 ${items.length} 条数据</summary>${bars}</details>`:bars}</section>`;
    })}</div>`;
  }
  function rawRows(rows){
    if(!rows.length)return "";
    return table(["分类","指标","平台周期","数值"],join(rows,r=>`<tr><td>${esc(r.group)}</td><td>${esc(r.label)}</td>
      <td class="${r.period?"":"va-no-period"}">${esc(r.period||"—")}</td><td>${fmtPrecise(r.value)}${esc(r.unit)}</td></tr>`));
  }
  const fmtPrecise=value=>Number.isInteger(value)?fmt(value):String(value);
  function drawAnalysis(){
    const box=one("#md-observation");
    if(!box||!reading)return;
    const extra=reading.detail||[],values=valueMap(reading);
    const empty=label=>`<div class="va-empty">${icon("detail")}<b>本次采样没有${label}数据</b>
      ${official(selected)?`<a href="${official(selected)}" target="_blank" rel="noopener noreferrer">在抖音创作者中心查看 ↗</a>`:""}</div>`;
    let html="";
    if(view==="summary"){
      const quality=["2s跳出率","5s完播率","完播率","平均播放时长"].filter(k=>values[k]!=null);
      const panels=chartPane("flow")+chartPane("fans");
      html=panels?`<div class="va-pair">${panels}</div>`:empty("播放和互动");
      if(quality.length)html+=`<section class="va-quality va-pane"><div class="va-pane-head"><h2>观看表现</h2>${button("section:traffic","查看流量分析 →")}</div>
        <div class="va-quality-list">${join(quality,k=>`<div><span>${k}</span><strong>${readable(values[k],units(k))}</strong>
          ${units(k)==="%"?`<i><b style="width:${Math.max(0,Math.min(100,values[k]))}%"></b></i>`:""}</div>`)}</div></section>`;
      const overview=extra.filter(x=>x.group.startsWith("总览")&&values[x.label]==null);
      if(overview.length)html+=breakdown(overview);
    }else if(view==="archive"){
      const list=reading.indicators||[];
      const base=fields.filter(k=>reading.metrics?.[k]!=null&&!list.some(x=>x.label===labels[k]+"量"))
        .map(k=>({group:"累计数据",label:labels[k]+"量",value:reading.metrics[k],unit:""}));
      html=`<div class="va-archive">${reading.title&&reading.title!==selected.remote_title?`<p>采样时标题 · ${esc(reading.title)}</p>`:""}
        ${list.length||base.length?panel("作品指标",rawRows([...list,...base]),`<small>${reading.at?date(reading.at):""}</small>`):""}
        ${extra.length?panel("平台详情",rawRows(extra),`<small>${reading.detail_at?date(reading.detail_at):""}</small>`):""}</div>`;
    }else{
      const name=views[view];
      const items=extra.filter(r=>r.group.startsWith(name));
      if(view==="traffic"){
        const panels=chartPane("watch")+chartPane("reaction");
        if(panels)html+=`<div class="va-pair">${panels}</div>`;
        if(!items.length&&selected.platform==="douyin")html+=empty("流量来源");
      }
      if(items.length)html+=breakdown(items);
      if(!html)html=empty(name);
    }
    const notes={partial:"部分详情暂缺",failed:"详情读取失败，下次同步会重试",login:"请检查抖音登录或作品权限",unavailable:"本次未读取到平台详情"};
    const status=notes[reading.status]||(selected.platform==="douyin"&&selected.remote_id&&!reading.detail_at?"平台详情待同步":"");
    box.innerHTML=html+`<footer class="va-foot"><span>${reading.at?"采样于 "+date(reading.at):"暂无采样"}${status?" · "+status:""}</span>
      ${view!=="archive"?button("section:archive","查看全部指标与历史记录 →"):""}</footer>`;
    bindPlots();
    const edits=one(".va-edits");
    if(edits&&view==="archive")edits.open=true;
  }
  function switchAnalysis(name){
    if(!Object.hasOwn(views,name))return;
    view=name;
    for(const el of root.querySelectorAll(".va-tabs button"))el.setAttribute("aria-pressed",String(el.dataset.do==="section:"+name));
    const edits=one(".va-edits");
    if(edits)edits.open=view==="archive";
    drawAnalysis();
  }
  async function loadChanges(before=0){
    const el=one("#md-changes");
    if(!el)return;
    try{
      const result=await api(`/posts/${selected.id}/history${before?"?before="+before:""}`);
      if(!el.isConnected)return;
      const rows=result.items.map(r=>({...r,data:JSON.parse(r.metrics)}));
      el.innerHTML=history(rows,Object.values(labels),r=>fields.map(k=>r.data[k]))+
        `<div class="md-actions">${before?button("changes","回到最新"):""}${result.before?button("changes:"+result.before,"更早记录"):""}</div>`;
    }catch{el.textContent="加载历史记录失败"}
  }
  function detail(){
    const p=selected;
    const receipt=!current.size?`<div class="md-line">${brand(p.platform)}<b>${esc(p.account)}</b>
      ${p.url?`<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">打开作品 ↗</a>`:login(p.platform,"查看后台")}</div>
      <div class="md-note">作品来自创作者后台。每轮同步保留独立采样，未读到的指标以最近一次有效值为准。</div>`:
      `<form id="md-receipt"><div class="md-line">${brand(p.platform)}<b>${esc(p.account)}</b>${login(p.platform,"核对账号")}</div>
      <label>发布状态<select name="state">${Object.entries(states).map(([s,name])=>option(s,name,p.state)).join("")}</select></label>
      <label>作品链接<input type="url" name="url" placeholder="选填，粘贴该平台的作品链接" maxlength="1000" value="${esc(p.url)}"></label>
      <div class="md-line"><button class="md-main">保存发布结果</button>
      ${p.url?`<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">打开作品 ↗</a>`:""}</div></form>`;
    const metrics=`<form id="md-metrics"><div class="md-inputs">${join(fields,k=>`<label>${labels[k]}<input type="number" name="${k}" min="0" max="10000000000000" placeholder="累计值"></label>`)}</div>
       <p>未知项留空，保留最近一次有效值。</p>
       <div class="md-line">${button("metrics","从平台读取")}<button class="md-main">保存快照</button></div><div id="md-result" role="status"></div></form>`;
    const admin=`<div class="md-grid">${panel("发布结果",receipt,state(p))}
      ${p.state==="published"?panel("更新作品数据",metrics):panel("如何完成发布",`<ol class="md-guide">
        <li>登录后核对平台账号和视频。</li><li>在创作者后台检查标题、封面和分区，确认发布。</li>
        <li>返回此页，将状态改为「已发布」并保存，即可记录数据。</li></ol>
        <div class="md-line"><a href="${platforms[p.platform][1]}" target="_blank" rel="noopener noreferrer">打开投稿页 ↗</a>${button("compare","返回作品对比")}</div>`)}</div>`+
      (p.state==="published"?p.remote_id?panel("指标变更与手动记录",'<div id="md-changes"></div>'):
        panel("历史快照",history(p.history,Object.values(labels),r=>fields.map(k=>r.data[k]))):"");
    if(p.state!=="published")return admin;
    return insights(p)+`<details class="va-edits" ${view==="archive"?"open":""}>
      <summary>发布信息、手动录入与历史记录</summary>${admin}</details>`;
  }

  function assignFile(value){
    file=value;
    if(preview)URL.revokeObjectURL(preview);
    preview=null;
    const video=one("video");
    if(!video)return;
    video.hidden=!file;
    one(".md-media").classList.toggle("has-file",!!file);
    one(".md-file-info").textContent=file?file.name+" · "+(file.size/1048576).toFixed(1)+" MB · 更换文件":"";
    if(file)video.src=preview=URL.createObjectURL(file);
    else video.removeAttribute("src");
  }
  function restoreVideo(value){
    if(!value||!one("#media-file"))return;
    const files=new DataTransfer();files.items.add(value);
    one("#media-file").files=files.files;
    assignFile(value);
  }
  function saveDraft(){
    const form=one("#md-create");
    if(!form)return;
    const data={title:form.elements.title.value,caption:form.elements.caption.value};
    for(const p of keys){
      data[p]=form.elements[p].checked;
      data[p+"Name"]=form.elements[p+"Name"].value;
    }
    draft={data,video:one("#media-file").files[0],edited:keys.filter(k=>form.elements[k+"Name"].dataset.edited)};
  }
  function render(){
    current=db.works.find(w=>w.id===workId)||db.works[0];
    workId=current?.id;
    posts=db.posts.filter(p=>p.work===workId).reverse();
    selected=posts.find(p=>p.id===postId)||posts[0];
    const workTab=tab==="detail"||tab==="compare";
    const analysis=tab==="detail"&&current;
    if(analysis&&analysisPost!==selected.id){
      analysisPost=selected.id;view="summary";charts={};reading=null;chosenSample=null;pageBefore=0;
    }
    const picker=analysis?analysisHeader(selected):workTab&&current?`<section class="md-work">
      ${cover(selected.cover_at?selected:posts.find(p=>p.cover_at))}
      <div><select id="md-work" aria-label="选择作品">${join(db.works,w=>option(w.id,"#"+w.id+"  "+w.title,workId))}</select>
      ${selected.remote_title?`<b class="md-full-title">${esc(selected.remote_title)}</b>`:""}
      <small>${selected.published?pub(selected)+" 发布":esc(current.filename)+" · "+date(current.created)+(current.size?" 创建":" 首次同步")}</small></div>
      <span>${posts.length} 个平台</span></section>`:"";
    const empty=`<div class="md-empty"><div class="md-art">${icon(tab)}</div>
      <h2>${tab==="compare"?"对比一个视频在各平台的表现":"跟踪单个平台的作品数据"}</h2>
      <p>${tab==="compare"?"创建分发任务后，在这里核对各平台的进度和播放、互动数据。":"创建任务后，选择平台并登记发布结果，就能记录数据和查看变化。"}</p>
      ${button("create",icon("plus")+" 分发第一个视频",true)}</div>`;
    const top=analysis?"":`
      <div class="md-title"><h1>新媒体运营</h1><div class="md-line">
        ${tab==="home"&&db.posts.some(p=>p.state==="published"&&(!filter||p.platform===filter)&&(!account||p.account===account))?button("library",icon("film")+" 作品库"):""}
        ${button("login",icon("login")+" 平台登录") }${button("guide",icon("help")+" 分发助手")}
        ${tab!=="create"?button("create",icon("plus")+" 分发视频",true):""}</div></div>
      <nav aria-label="运营页面">${Object.entries(tabs).map(([k,t])=>`<button type="button" data-do="${k}" aria-pressed="${k===tab}">${icon(k)}${t}</button>`).join("")}</nav>
      <div id="md-sync-bar"></div>`;
    root.innerHTML=`<div class="md-wrap${analysis?" md-analysis":""}" data-plan="" data-hours="${hours}" data-sync="${paused?"off":"scheduled"}">
      ${top}${picker}${workTab&&!current?empty:({home,create,compare,detail})[tab]()}
      <dialog id="md-dialog" aria-labelledby="md-dialog-title"></dialog></div>`;
    root.scrollTop=0;
    if(preview){URL.revokeObjectURL(preview);preview=null}
    if(tab==="create"){
      if(draft){
        const form=one("#md-create");
        for(const [key,value] of Object.entries(draft.data)){
          if(keys.includes(key))form.elements[key].checked=value;
          else form.elements[key].value=value;
        }
        for(const k of draft.edited)form.elements[k+"Name"].dataset.edited="true";
        restoreVideo(draft.video);
      }
      syncTargets();
    }else if(tab==="compare"&&taskFile?.work===workId)restoreVideo(taskFile?.file);
    paintSync();
    covers();
    if(analysis)fitTitle();
    if(one("#md-insights")){loadSamples(pageBefore);loadChanges()}
    dialog().onclose=()=>{
      if(one("#md-fans"))one("[data-plan]").dataset.plan="";
      dialog().replaceChildren();
    };
  }

  function plan(kind,targets){
    const send=kind==="send",fans=kind==="fans";
    if(send&&(!file||!one("#media-file").files.length||file.name!==current.filename||file.size!==current.size))throw Error("请重新选择原文件 "+current.filename);
    if(!Object.keys(targets).length)throw Error("至少选择一个平台");
    const job={kind,targets,id:Date.now(),title:fans?"":current.title,url:kind==="metrics"?selected.url:""};
    if(send)Object.assign(job,{filename:file.name,size:file.size,caption:current.caption});
    one("[data-plan]").dataset.plan=JSON.stringify(job);
    one("#md-result").textContent="已准备。请点击浏览器工具栏的「分发助手」确认执行，期间留在本页。首次使用请查看上方安装说明。";
  }
  root.addEventListener("media-result",e=>{
    const {platform,status,values}=JSON.parse(e.detail);
    if(!keys.includes(platform))return;
    const out=one("[data-progress="+platform+"]")||one("#md-result");
    if(out)out.textContent=status;
    if(one("[data-progress]"))one("#md-result").textContent=platforms[platform][0]+" · "+status+"。各平台进度见下方。";
    const form=one("#md-fans")||one("#md-metrics");
    if(values&&form)for(const k of [...fields,"followers"]){
      if(form.elements[k])form.elements[k].value=values[k]??"";
    }
  },true);
  root.ondragover=e=>{
    if(e.target.closest(".md-media"))e.preventDefault();
  };
  root.ondrop=e=>{
    if(!e.target.closest(".md-media"))return;
    e.preventDefault();
    const f=e.dataTransfer.files[0];
    if(!f||!f.type.startsWith("video/")&&!/\.(mov|mkv|mp4|webm|avi)$/i.test(f.name))return toast("请拖入视频文件");
    restoreVideo(f);
    one("#media-file").dispatchEvent(new Event("input",{bubbles:true}));
    one("#media-file").dispatchEvent(new Event("change",{bubbles:true}));
  };
  root.onchange=e=>{
    const el=e.target;
    if(el.id==="md-compare-key"){
      compareKey=el.value;
      const peak=Math.max(1,...posts.map(p=>stats(p)[compareKey]||0));
      root.querySelectorAll(".md-value").forEach((line,i)=>{
        const v=stats(posts[i])[compareKey];
        line.querySelector("strong").textContent=fmt(v);
        line.querySelector("i").style.width=100*(v||0)/peak+"%";
      });
    }
    if(keys.includes(el.name))syncTargets();
    if(el.id==="md-sort"){gallerySort=el.value;galleryPage=0;updateGallery()}
    if(el.id==="md-range"){range=Number(el.value);chosenSample=null;charts={};loadSamples()}
    if(el.id==="md-sample")showSample(Number(el.value));

    if(el.id==="md-filter"||el.id==="md-account"){query="";galleryPage=0}
    if(el.id==="md-filter"){filter=el.value;account="";render()}
    if(el.id==="md-account"){account=el.value;render()}
    if(el.id==="md-work"){workId=Number(el.value);file=null;render()}
    if(el.name==="account")el.form.elements.followers.value="";
    if(el.id==="media-file"){
      assignFile(el.files[0]);
      if(tab==="compare")taskFile={work:workId,file};
      const title=one("#md-create [name=title]");
      if(title&&file&&!title.value)title.value=file.name.replace(/\.[^.]+$/,"").slice(0,100);
    }
    if(el.name==="platform"){
      one("#md-fan-login").innerHTML=login(el.value,"登录"+platforms[el.value][0]);
      el.form.elements.account.value="";
      el.form.elements.followers.value="";
      one("#md-names").innerHTML=join(accounts(el.value),a=>option(a,a));
    }
  };
  root.oninput=e=>{
    if(e.target.id==="md-query"){query=e.target.value;galleryPage=0;updateGallery();return}
    if(e.target.closest("#md-schedule,#md-insights,.va-picker"))return;
    if(e.target.closest("#md-receipt,#md-metrics,.md-distribute,#md-create"))e.target.dataset.edited="true";
    if(e.target.id==="md-compare-key")return;
    const desk=one("[data-plan]");
    if(desk?.dataset.plan){
      desk.dataset.plan="";
      one("#md-result").textContent="内容已变更，原任务已解除关联。";
    }
  };
  async function guard(fn){
    if(busy)return;
    busy=true;
    try{await fn()}catch(e){
      const message=e.message||"操作失败，请重试";
      if(dialog()?.open){
        const out=one("#md-result")||dialog().appendChild(document.createElement("p"));
        out.setAttribute("role","status");out.textContent=message;
      }else toast(message);
    }finally{busy=false}
  }
  root.onclick=e=>{
    if(e.target.closest("[data-login]")){
      const p=e.target.closest("[data-login]").dataset.login;
      toast(platforms[p][0]+" · "+platforms[p][3]+"，确认后返回自动同步。",5000);
      return;
    }
    if(!e.target.closest(".va-sync"))one(".va-sync")?.removeAttribute("open");
    const cmd=e.target.closest("[data-do]")?.dataset.do;
    if(!cmd)return;
    guard(async()=>{
      const [op,key,i]=cmd.split(":");
      if(op==="section")return switchAnalysis(key);
      if(op==="expand"){
        const el=one('[data-do="expand"]');
        const expanded=one(".va-copy h1").classList.toggle("expanded");
        el.setAttribute("aria-expanded",String(expanded));el.textContent=expanded?"收起":"展开全文";return;
      }
      if(op==="pick"||op==="plot")return changePlot(op,key,i);
      if(op==="csv")return exportPane(key);
      if(op==="explain")return explain();
      if(op==="entire"){one("#md-range").value="0";range=0;charts={};chosenSample=null;return loadSamples()}
      if(op==="library"){one("#md-library").closest(".md-box").scrollIntoView({block:"start"});return}
      if(op==="changes"){loadChanges(Number(key)||0);return}
      if(op==="page"){galleryPage+=Number(key);updateGallery();one("#md-library").closest(".md-box").scrollIntoView();return}
      if(op==="filter"||op==="account"){query="";galleryPage=0}
      if(op==="older"){chosenSample=null;loadSamples(Number(key));return}
      if(op==="newest"){chosenSample=null;loadSamples();return}
      if(op==="sync"){
        if(!connected)return guide();
        document.dispatchEvent(new Event("creator-refresh"));
        return;
      }
      if(op==="schedule")return schedule();
      if(op==="preset"){one("#md-schedule [name=hours]").value=key;return}
      if(op==="pause"){
        paused=!paused;live={};configure();return;
      }
      if(op==="login")return loginGuide();
      if(op==="guide")return guide();
      if(op==="close")return dialog().close();
      if(op==="record")return fanForm(key,accounts(key)[i]);
      if(op==="filter"){filter=key||"";account="";return render()}
      if(op==="work"){workId=Number(key);tab="compare";return render()}
      if(op==="all"){
        const targets=keys.map(k=>one("#md-create").elements[k]);
        const checked=!targets.every(el=>el.checked);
        targets.forEach(el=>el.checked=checked);
        return syncTargets();
      }
      if(Object.hasOwn(tabs,op)){
        if(op===tab)return;
        if(tab==="create")saveDraft();
        if(op==="create")file=null;
        const fromDetail=tab==="detail";tab=op;render();
        if(fromDetail&&op==="home")one("#md-library")?.closest(".md-box").scrollIntoView();
      }else if(op==="refresh")await load();
      else if(op==="account"){filter=key;account=accounts(key)[i];render()}
      else if(op==="post"){
        postId=Number(key);workId=db.posts.find(p=>p.id===postId).work;tab="detail";render();
      }else if(op==="download"){
        const r=await fetch("/api/media/bridge.zip");
        if(!r.ok)throw Error("下载失败，请刷新页面");
        const link=document.createElement("a");
        link.href=URL.createObjectURL(await r.blob());link.download="media-bridge.zip";link.click();
        setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      }else if(op==="copy"){
        const text=current.title+"\n"+current.caption;
        try{await navigator.clipboard.writeText(text);toast("已复制")}
        catch{prompt("请手动复制文案",text)}
      }else if(op==="send"){
        const chosen=new FormData();
        for(const input of root.querySelectorAll("[name=send]:checked")){
          const p=posts.find(x=>x.id===Number(input.value));
          chosen.set(p.platform,p.account);
        }
        plan(op,Object.fromEntries(chosen));
      }else if(op==="fans"){
        const {account,platform}=Object.fromEntries(new FormData(one("#md-fans")));
        if(!account.trim())throw Error("请先填写账号昵称");
        plan(op,{[platform]:account.trim()});
      }else if(op==="metrics")plan(op,{[selected.platform]:selected.account});
    });
  };
  root.onsubmit=e=>{
    e.preventDefault();
    const form=e.target,d=Object.fromEntries(new FormData(form));
    guard(async()=>{
      if(form.id==="md-schedule"){
        hours=Number(d.hours);configure();dialog().close();toast("已设置"+intervalText()+"同步");return;
      }
      if(form.id==="md-create"){
        if(!file?.size)throw Error("请选择本机视频");
        const targets={};
        for(const p of keys)if(d[p]){
          if(!d[p+"Name"].trim())throw Error("请填写"+platforms[p][0]+"账号昵称");
          targets[p]=d[p+"Name"];
        }
        if(!Object.keys(targets).length)throw Error("至少选择一个平台");
        const result=await api("/works",{title:d.title,caption:d.caption,filename:file.name,size:file.size,targets});
        workId=result.id;tab="compare";draft=null;taskFile={work:workId,file};
      }else if(form.id==="md-fans"){
        await api("/fans",{...d,followers:Number(d.followers)});
        if(filter){filter=d.platform;account=d.account.trim()}
      }
      else if(form.id==="md-receipt"){
        await api("/posts/"+selected.id,{...d,revision:selected.revision},"PUT");
      }else if(form.id==="md-metrics"){
        const metrics={};
        for(const k of fields)if(d[k]!=="")metrics[k]=Number(d[k]);
        if(!Object.keys(metrics).length)throw Error("请至少填写一项数据");
        await api("/posts/"+selected.id+"/metrics",metrics);
      }
      await load();toast("已保存");
    });
  };
  return {
    open(){if(!db)guard(load)},
    reset(){generation++;clearTimeout(refreshTimer);connected=false;live={};query="";galleryPage=0;samples=[];charts={};reading=null;analysisPost=null;sampleVersion++;assignFile(null);root.replaceChildren();db=current=posts=selected=workId=postId=draft=taskFile=null;tab="home";account=filter="";compareKey="views"}
  };
})();
