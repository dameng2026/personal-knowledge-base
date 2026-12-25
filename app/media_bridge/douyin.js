// Runs on the signed-in creator origin, never returns the response body or authentication data.
async function douyinList(host,cursor){
  if(location.hostname!==host)return;
  const params=new URLSearchParams({fields:"metrics,review,visibility",count:"20",order_by:"1",
    need_cooperation:"true",need_long_article:"true"});
  if(cursor)params.set("max_cursor",cursor);
  const response=await fetch("/web/api/creator/item/list?"+params,{
    credentials:"same-origin",redirect:"error",signal:AbortSignal.timeout(9000)});
  if(!response.ok)return;
  // Preserve decimal IDs on browsers that cannot represent them as Number.
  const raw=(await response.text()).replace(/("(?:id|item_id|max_cursor)"\s*:\s*)(\d{16,})(?=\s*[,}])/g,'$1"$2"');
  const data=JSON.parse(raw);
  if(Number(data.status_code||0)||!Array.isArray(data.items))return;
  const fields={
    "播放表现":{view_count:"播放量",completion_rate:"完播率",completion_rate_5s:"5s完播率",
      bounce_rate_2s:"2s跳出率",avg_view_second:"平均播放时长",avg_view_proportion:"平均播放占比",
      cover_show:"封面曝光量",cover_click_rate:"封面点击率",fan_view_proportion:"粉丝播放占比"},
    "互动表现":{like_count:"点赞量",like_rate:"点赞率",comment_count:"评论量",comment_rate:"评论率",
      favorite_count:"收藏量",favorite_rate:"收藏率",share_count:"分享量",share_rate:"分享率",
      danmaku_count:"弹幕量",download_count:"下载量",dislike_count:"不感兴趣量",dislike_rate:"不感兴趣率"},
    "粉丝转化":{homepage_visit_count:"主页访问量",subscribe_count:"涨粉量",subscribe_rate:"涨粉率",
      unsubscribe_count:"掉粉量",unsubscribe_rate:"掉粉率"}
  };
  const items=[];
  for(const v of data.items){
    const id=String(v.id_str||v.id||v.item_id||"");
    if(!/^\d{1,32}$/.test(id)||v.review?.in_reviewing||[1,4,22,141,144].includes(Number(v.review?.status))||
       v.is_delete||v.is_draft||v.status?.is_delete||v.status?.in_reviewing)continue;
    let stamp=Number(v.publish_time||v.create_time);
    if(stamp>1e11)stamp=Math.floor(stamp/1000);
    if(stamp*1000>Date.now())continue;
    const m=v.metrics||{},indicators=[],metrics={};
    const num=k=>m[k]!=null&&/^\d+(\.\d+)?$/.test(String(m[k]))&&Number(m[k])<=1e13?Number(m[k]):null;
    for(const [key,k] of Object.entries({views:"view_count",likes:"like_count",comments:"comment_count",
      shares:"share_count",favorites:"favorite_count"}))if(Number.isSafeInteger(num(k)))metrics[key]=num(k);
    for(const [group,names] of Object.entries(fields)){
      for(const [k,label] of Object.entries(names)){
        const n=num(k);
        if(n===null)continue;
        const percent=/_rate|_proportion/.test(k);
        indicators.push({group,label,value:percent?Number((n*100).toFixed(6)):n,unit:percent?"%":k==="avg_view_second"?"秒":""});
      }
    }
    const known=new Set(Object.values(fields).flatMap(names=>Object.keys(names)));
    for(const key of Object.keys(m)){
      if(indicators.length>=80)break;
      if(known.has(key)||num(key)===null||!/^[a-z][a-z0-9_]{0,52}_(count|rate|proportion|duration|second)$/.test(key))continue;
      indicators.push({group:"其他平台指标",label:key,value:num(key),unit:""});
    }
    const cover=v.cover?.url_list?.[0]||v.video?.cover?.url_list?.[0]||v.cover_url||"";
    const duration=Math.round(Number(v.video?.duration||v.duration_ms||v.video_info?.duration));
    items.push({remote_id:id,title:String(v.item_title||v.title||v.description||v.desc||id).trim().slice(0,2000)||id,
      metrics:Object.keys(metrics).length?metrics:null,indicators,cover:typeof cover==="string"?cover:"",
      published:stamp>0?Math.floor(stamp):null,duration_ms:duration>0&&duration<1e9?duration:null});
  }
  return {items,next:Number(data.has_more)?String(data.max_cursor||""):"",more:!!Number(data.has_more)};
}

// Only the creator's own per-item detail page is visited. Read numeric indicators, not user comments.
function douyinPanel(host,id,action){
  if(location.hostname!==host||location.pathname!=="/creator-micro/work-management/work-detail/"+id)return;
  const roots=[document];
  for(const root of roots)for(const e of root.querySelectorAll("wujie-app,micro-app"))if(e.shadowRoot)roots.push(e.shadowRoot);
  const find=sel=>roots.flatMap(r=>[...r.querySelectorAll(sel)]).filter(e=>e.getClientRects().length);
  const text=roots.map(r=>(r.body||r.host)?.innerText||"").join("\n");
  if(/请先登录|扫码登录|验证码登录|安全验证/.test(text.slice(0,600))||/不允许查看他人作品数据/.test(text))return {login:true};
  if(/该作品已删除|当前作品暂不支持|暂不支持查看详细数据|作品发布时间过久，以下数据暂无记录/.test(text))return {unavailable:true};
  const tabs=["总览","流量分析","观众分析","评论热词"];
  const tabEls=find('[role="tab"],[class*="tabs-tab"],[class*="tab-item"],[class*="tabItem"]');
  const tabFor=name=>tabEls.find(e=>e.innerText?.trim()===name&&!e.closest("a,form"));
  if(action==="tabs")return tabs.filter(tabFor);
  if(action.startsWith("open:")){
    const name=action.slice(5),el=tabs.includes(name)&&tabFor(name);
    if(!el)return false;
    el.click();return true;
  }
  if(action==="scroll"){
    for(const el of find('[class*="scroll"],[class*="container"],main,[role="tabpanel"]'))
      if(el.clientHeight>240&&el.scrollHeight>el.clientHeight)el.scrollTop=el.scrollHeight;
    window.scrollTo(0,document.body.scrollHeight);return true;
  }
  const tab=tabFor(action);
  if(tab?.getAttribute("aria-selected")==="false")return {loading:true};
  const rows=new Map();
  const clean=s=>String(s||"").replace(/\s+/g," ").trim();
  const valid=s=>s.length<=45&&/^[\w\u4e00-\u9fff .+\-·%:：()（）/、~]+$/.test(s)&&!/登录|退出|用户ID|抖音号|昵称|手机|私信|https?|@|\d{12,}/i.test(s);
  const parse=s=>{
    const t=clean(s).replace(/[ ,，]/g,"").replace("％","%").replace("−","-");
    const m=t.match(/^([+-]?\d+(?:\.\d+)?)([万亿]?)(%|次|人|秒|分钟|小时|条|天|个|s|ms|分|人次|倍)?$/);
    if(m)return [Number(m[1])*({"万":1e4,"亿":1e8}[m[2]]||1),m[3]||""];
    if(/^\d{1,3}:\d{2}(:\d{2})?$/.test(t))return [t.split(":").reduce((s,x)=>s*60+Number(x),0),"秒"];
    const duration=t.match(/^(\d+)分(\d+(?:\.\d+)?)秒$/);
    if(duration)return [Number(duration[1])*60+Number(duration[2]),"秒"];
  };
  const period=clean(find('[role="tab"][aria-selected="true"],[class*="active"],[class*="selected"]')
    .map(x=>x.innerText?.trim()).find(x=>/^(?:近|最近|发布后|发布至今|累计|全部时间)\d{0,3}(?:天|日|小时)?$/.test(x)));
  function add(group,label,pair,when=period){
    if(!pair||!valid(label)||!Number.isFinite(pair[0])||Math.abs(pair[0])>1e15||rows.size>=1500)return;
    const key=[group,label,when].join("|");
    if(!rows.has(key))rows.set(key,{group,label,value:pair[0],unit:pair[1],period:when});
  }
  const sections=/^(?:流量来源|渠道来源|来源占比|流量数据|粉丝数据|互动数据|内容吸引力|观众参与度|性别分布|年龄分布|地域分布|受众兴趣分布|活跃分布|观看趋势|互动趋势|留存分析|跳出分析|进度分析|评论热词|核心数据|基础数据|数据概览|播放数据|互动表现|观众画像)$/;
  const metric=/(?:量|次数|时长|率|占比|人数|互动|观看|曝光|播放|粉丝|点赞|评论|转发|分享|收藏|推荐|关注|搜索|朋友|主页|同城|其他|男性|女性|性别|涨粉|掉粉|跳出|留存|弹幕|下载|点击|访问|吸引力|参与度|分布|岁|活跃|人均|转化|净增|新增|粉转|来自|完播|阅读|浏览)/;
  const ignore='nav,aside,header,form,textarea,[class*="comment-list"],[class*="user-info"],[class*="video-title"]';
  const groupAt=e=>{
    for(let parent=e.parentElement,i=0;parent&&i<7;i++,parent=parent.parentElement){
      const title=clean(parent.querySelector('h2,h3,h4,[class*="title"],[class*="heading"]')?.innerText);
      if(sections.test(title))return action===title?action:action+" · "+title;
    }
    return action;
  };
  for(const table of find("table")){
    const heads=[...table.querySelectorAll("thead th")].map(x=>clean(x.innerText));
    if(!heads.some(x=>metric.test(x)||/来源|热词|频次|对比/.test(x)))continue;
    for(const row of table.querySelectorAll("tbody tr")){
      const cells=[...row.cells].map(e=>clean(e.innerText));
      if(!valid(cells[0]||""))continue;
      for(let j=1;j<cells.length;j++)if(heads[j])add(groupAt(table),cells[0]+" · "+heads[j],parse(cells[j]));
    }
  }
  // Dashboards lay out KPI captions and values as siblings, either order.
  for(const el of find('div,li,span,p,section,dt,dd,strong,b,[aria-label]')){
    if(el.closest(ignore+",table")||el.childElementCount>7||el.textContent.length>150)continue;
    const parts=(el.innerText||el.getAttribute("aria-label")||"").split(/[\r\n：]+|:(?!\d{2}(?:$|:))/).map(clean).filter(Boolean);
    if(parts.length===1){
      const m=parts[0].match(/^(.{1,30}?[\u4e00-\u9fff])\s*([+-]?\d[\d,.]*[万亿%％秒人次]*)$/);
      if(el.children.length>=2)parts.splice(0,1,...[...el.children].map(x=>clean(x.innerText)).filter(Boolean));
      else if(m)parts.splice(0,1,m[1],m[2]);
    }
    if(parts.length<2||parts.length>6)continue;
    for(let i=0;i<parts.length;i++){
      const label=parts[i];
      if(!valid(label)||parse(label)||!metric.test(label)||/^(较|相比|高于|低于|对比)/.test(label))continue;
      const pair=parse(parts[i+1])||(i===1&&parts.length===2&&parse(parts[0]));
      if(pair)add(groupAt(el),label,pair);
    }
  }
  // Chart data is read from the displayed chart's series, never from application-wide state.
  const seen=new Set();
  for(const node of find('canvas,svg,table,[class*="chart"],[class*="Chart"],[class*="portrait"]')){
    if(node.closest(ignore))continue;
    let fiber=node[Object.keys(node).find(k=>k.startsWith("__reactFiber"))];
    for(let i=0;i<10&&fiber;i++,fiber=fiber.return){
      if(seen.has(fiber))break;
      seen.add(fiber);
      const props=fiber.memoizedProps||{},option=props.option||props.options||props;
      const group=groupAt(node);
      // The visible table may be collapsed to the five most common traffic sources.
      if(action==="流量分析"&&Array.isArray(props.dataList)&&props.sourceTitle){
        for(const r of props.dataList){
          const label=clean(r.key);
          if(!valid(label))continue;
          const section=action+" · "+clean(props.sourceTitle).slice(0,30);
          for(const [field,title] of [["value","来源占比"],["history_difference","对比7日"]]){
            if(r[field]!=null&&Math.abs(Number(r[field]))<=1)add(section,label+" · "+title,[Number(r[field])*100,"%"]);
          }
        }
      }
      if(action==="观众分析"){
        const names={gender_data:"性别分布",age_data:"年龄分布",province_data:"地域分布",interest_data:"受众兴趣分布",
          active_data:"活跃分布",brand_data:"设备品牌"};
        for(const [k,title] of Object.entries(names)){
          const values=props.data?.[k]||props[k];
          if(!Array.isArray(values))continue;
          for(const r of values){
            const label=k==="gender_data"?({1:"男性",2:"女性"}[r.dimension]||r.dimension):r.dimension;
            add(action+" · "+title+" · 原始值",clean(label),parse(r.value));
          }
        }
      }
      const series=Array.isArray(option.series)?option.series:[option.series||option];
      const axis=(Array.isArray(option.xAxis)?option.xAxis[0]:option.xAxis)?.data;
      for(const line of series){
        if(!Array.isArray(line?.data)||line.data.length>3000)continue;
        const title=clean(line.name||props.title||"");
        for(const [idx,p] of line.data.entries()){
          const dimension=clean(p?.name||p?.dimension||axis?.[idx]||(Array.isArray(p)?p[0]:""));
          const val=p?.value??(Array.isArray(p)?p[1]:p);
          if(!valid(dimension)||(!metric.test(title)&&!metric.test(group)&&!sections.test(group)&&!metric.test(dimension)))continue;
          const dist=/性别|年龄|地域|受众兴趣|活跃分布|流量来源|渠道来源/.test(group);
          const pair=parse(val);
          if(dist&&pair&&option.percentMode&&!pair[1]&&pair[0]>=0&&pair[0]<=1){pair[0]*=100;pair[1]="%"}
          if(dist||!valid(title))add(group,dimension,pair);
          else add(group,title,pair,dimension);
        }
      }
    }
  }
  return {indicators:[...rows.values()],limited:rows.size>=1500,
    loading:!!find('[aria-busy="true"],.semi-spin-spinning').length};
}

async function jpegCover(url){
  if(!url)return "";
  const u=new URL(url,"https://creator.douyin.com");
  if(u.protocol!=="https:"||u.port||u.username||u.password||
    !/(^|\.)(douyinpic|byteimg|douyinvod|douyinstatic)\.com$/.test(u.hostname))return "";
  const res=await fetch(u.href,{credentials:"omit",redirect:"error",signal:AbortSignal.timeout(8500)});
  if(!res.ok||!/^image\/(webp|png|jpeg|avif)/i.test(res.headers.get("content-type")||""))return "";
  const reader=res.body.getReader(),parts=[];
  let total=0;
  for(;;){
    const {done,value}=await reader.read();
    if(done)break;
    if((total+=value.length)>6*1024*1024){await reader.cancel();return ""}
    parts.push(value);
  }
  const bitmap=await createImageBitmap(new Blob(parts,{type:res.headers.get("content-type")}));
  const scale=Math.min(1,480/Math.max(bitmap.width,bitmap.height));
  const canvas=new OffscreenCanvas(Math.max(1,Math.round(bitmap.width*scale)),Math.max(1,Math.round(bitmap.height*scale)));
  canvas.getContext("2d").drawImage(bitmap,0,0,canvas.width,canvas.height);
  bitmap.close();
  const buf=new Uint8Array(await (await canvas.convertToBlob({type:"image/jpeg",quality:.8})).arrayBuffer());
  if(buf.length>192000)return "";
  let encoded="";
  for(let i=0;i<buf.length;i+=8192)encoded+=String.fromCharCode(...buf.subarray(i,i+8192));
  return btoa(encoded);
}

async function readDouyinDetail(id){
  if(!/^\d{1,32}$/.test(id))return {status:"unavailable"};
  const host=sites.douyin[0],path="/creator-micro/work-management/work-detail/"+id+"?enter_from=item_data";
  const tab=await chrome.tabs.create({url:"https://"+host+path,active:false});
  owned.add(tab.id);
  const read=async action=>{
    if(!owned.has(tab.id)||(await chrome.tabs.get(tab.id)).active)throw Error();
    const result=await chrome.scripting.executeScript({target:{tabId:tab.id},world:"MAIN",
      func:douyinPanel,args:[host,id,action]}).catch(()=>[]);
    return result[0]?.result;
  };
  try{
    let tabs;
    for(let i=0;i<9;i++){
      await wait(1050);
      tabs=await read("tabs");
      if(tabs?.login)return {status:"login"};
      if(tabs?.unavailable)return {status:"unavailable"};
      if(tabs?.length)break;
    }
    let partial=!tabs?.includes("流量分析")||!tabs?.includes("观众分析");
    const indicators=[];
    for(const name of tabs?.length?tabs:["总览"]){
      if(tabs?.length&&await read("open:"+name)!==true){partial=true;continue}
      await wait(850);
      await read("scroll");
      let result;
      for(let i=0;i<4;i++){
        await wait(780);
        result=await read(name);
        if(result?.login)return {status:"login"};
        if(result?.indicators?.length&&!result.loading)break;
      }
      if(!result?.indicators?.length||result.loading||result.limited)partial=true;
      indicators.push(...(result?.indicators||[]));
    }
    return {indicators:indicators.slice(0,1500),
      status:!indicators.length?"unavailable":partial||indicators.length>1500?"partial":"read"};
  }finally{await releaseTab(tab.id)}
}
