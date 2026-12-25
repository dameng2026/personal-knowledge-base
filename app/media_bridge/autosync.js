// Only tabs we create, and only while they remain in the background.
const owned=new Set(), reads=new Map();
chrome.tabs.onActivated.addListener(({tabId})=>owned.delete(tabId));
chrome.tabs.onRemoved.addListener(id=>owned.delete(id));

async function releaseTab(id){
  const tab=await chrome.tabs.get(id).catch(()=>null);
  if(owned.delete(id)&&tab&&!tab.active)await chrome.tabs.remove(id).catch(()=>{});
}
async function creatorList(id,host,data){
  const items=new Map((data.items||[]).map(v=>[v.remote_id,v])),seen=new Set();
  const end=Date.now()+135000;
  let cursor="",first=true;
  while(owned.has(id)&&Date.now()<end){
    const [frame]=await chrome.scripting.executeScript({target:{tabId:id},world:"MAIN",func:douyinList,args:[host,cursor]}).catch(()=>[]);
    const page=frame?.result;
    if(!page||first&&!page.items.length&&!page.more)return first?null:{items:[...items.values()],partial:true};
    first=false;
    for(const item of page.items){
      const dom=items.get(item.remote_id);
      if(dom){
        item.cover ||= dom.cover;
        item.published ||= dom.published;
        item.duration_ms ||= dom.duration_ms;
        if(item.title===item.remote_id)item.title=dom.title;
        if(dom.metrics)item.metrics={...dom.metrics,...item.metrics};
      }
      items.set(item.remote_id,item);
    }
    if(!page.more)return {items:[...items.values()]};
    if(!page.next||seen.has(page.next)||!/^\d+$/.test(page.next))break;
    seen.add(page.next);cursor=page.next;
    await wait(450);
  }
  return {items:[...items.values()],partial:true};
}

function advancePage(host,platform){
  if(location.hostname!==host||document.visibilityState==="visible")return false;
  const root=document.querySelector("wujie-app")?.shadowRoot||document;
  const next=root.querySelector('[aria-label="下一页"],[title="下一页"],[aria-label="Next Page"],.btn-next,.pagination-next,[class*="page-next"]');
  if(next){
    if(next.disabled||next.getAttribute("aria-disabled")==="true"||/disabled/.test(next.className))return false;
    if(!next.closest("a[href],button,[role=button],li"))return false;
    next.click();
    return true;
  }
  const box=root.querySelector('[class*="list-scroll"],.note-list,.post-list');
  if(box&&box.scrollHeight>box.clientHeight){box.scrollTop=box.scrollHeight;return true}
  if(platform==="douyin"||platform==="xhs"){
    window.scrollTo(0,document.body.scrollHeight);
    return true;
  }
  return false;
}
async function readDashboard(platform,kind){
  const [host,,accountPath,workPath]=sites[platform];
  const path=kind==="profile"?accountPath:workPath;
  const {id}=await chrome.tabs.create({url:"https://"+host+path,active:false});
  owned.add(id);
  const target={tabId:id};
  const read=async page=>{
    if(!owned.has(id))throw Error();
    const [frame]=await chrome.scripting.executeScript({target,world:"MAIN",func:collect,
      args:[host,platform,kind,"","",page]}).catch(()=>[]);
    return frame?.result;
  };
  try{
    let data;
    for(let attempt=0;attempt<6;attempt++){
      await wait(attempt===0?1200:1600);
      const result=await read(1);
      if(!result)continue;
      data=result;
      if(data.login)return data;
      if(platform==="douyin"&&kind==="auto"&&(data.account||data.items.length||attempt===2)){
        const list=await creatorList(id,host,data);
        if(list){
          const check=await read(1);
          if(check?.login||data.uid&&check?.uid&&data.uid!==check.uid||
            data.account&&check?.account&&data.account!==check.account)throw Error();
          return {...data,...list};
        }
      }
      if(kind==="profile"?data.account&&data.followers!=null:
        (data.items?.length||data.empty)&&(data.account||attempt>=2))break;
    }
    if(!data||kind==="profile"||!data.items?.length)return data;
    const all=new Map(data.items.map(x=>[x.remote_id,x]));
    let latest=data;
    const deadline=Date.now()+150000;
    for(let page=2;page<=200;page++){
      if(Date.now()>deadline){data.partial=true;break}
      if(!owned.has(id))throw Error();
      if(platform==="bilibili"){
        if(!latest.more)break;
      }else if(!await execute(target,advancePage,host,platform))break;
      const n=all.size;
      for(let attempt=0;attempt<3;attempt++){
        await wait(platform==="bilibili"?350:1250);
        latest=await read(page);
        if(!latest||latest.login)break;
        if(latest.account&&data.account&&latest.account!==data.account)throw Error();
        for(const item of latest.items||[])all.set(item.remote_id,item);
        if(all.size>n||platform==="bilibili")break;
      }
      if(n===all.size){data.partial=true;break}
    }
    data.items=[...all.values()];
    if(platform==="bilibili"&&latest?.more)data.partial=true;
    return data;
  }finally{await releaseTab(id)}
}
async function syncPlatform(platform){
  const data=await readDashboard(platform,"auto");
  if(!data||data.login)return {status:"login"};
  if(!data.account||data.followers==null){
    const profile=await readDashboard(platform,"profile").catch(()=>null);
    if(profile?.login)return {status:"login"};
    if(profile){
      if(profile.account&&data.account&&profile.account!==data.account)return {status:"changed"};
      if(profile.uid&&data.uid&&profile.uid!==data.uid)return {status:"changed"};
      data.account ||= profile.account;
      data.uid ||= profile.uid;
      data.followers ??= profile.followers;
    }
  }
  if(!data.account)return {status:"unknown"};
  const {account,uid,followers,items}=data;
  return {status:"ok",payload:{platform,account,uid,followers,items},
    partial:!!data.partial||(!items.length&&!data.empty)};
}
const bound=chrome.runtime.getManifest().content_scripts?.[0];
const alarmName="creator-due";
const schedule=async()=>{
  const {plan}=await chrome.storage.local.get("plan");
  if(!plan?.enabled){await chrome.alarms.clear(alarmName);return}
  chrome.alarms.create(alarmName,{when:Math.max(Date.now()+3000,plan.next),periodInMinutes:plan.hours*60});
};
chrome.runtime.onStartup.addListener(schedule);
chrome.runtime.onInstalled.addListener(schedule);
chrome.alarms.onAlarm.addListener(async alarm=>{
  if(alarm.name!==alarmName||!bound)return;
  const {plan}=await chrome.storage.local.get("plan");
  if(!plan?.enabled||plan.next>Date.now()+500)return;
  const desks=await chrome.tabs.query({url:bound.matches});
  for(const d of desks){
    if(!d.url||new URL(d.url).origin+"/*"!==bound.include_globs[0])continue;
    if(await chrome.tabs.sendMessage(d.id,{type:"creator-due"}).catch(()=>false))return;
  }
  const {id}=await chrome.tabs.create({url:bound.include_globs[0].slice(0,-1)+"?panel=media",active:false});
  owned.add(id);
  await chrome.storage.session.set({relay:id});
  // Expired knowledge session or disabled plugin. Never leave a stack of login tabs.
  await wait(20000);
  const {lease}=await chrome.storage.session.get("lease");
  if(lease?.tab!==id)await releaseTab(id);
});
let serial=Promise.resolve();
async function control(msg,tab){
  const {plan}=await chrome.storage.local.get("plan"),now=Date.now();
  if(msg.type==="configure"){
    const hours=msg.hours;
    if(!Number.isInteger(hours)||hours<1||hours>720)return {};
    const changed=plan?.hours!==hours||plan.enabled!==msg.enabled;
    if(changed){
      const next=plan?.enabled&&msg.enabled?now+hours*3600000:now;
      await chrome.storage.local.set({plan:{enabled:msg.enabled,hours,next}});
      await schedule();
    }
    return (await chrome.storage.local.get("plan")).plan;
  }
  const {lease,relay}=await chrome.storage.session.get(["lease","relay"]);
  if(msg.type==="finish"){
    if(lease?.tab===tab&&lease.id===msg.run)await chrome.storage.session.remove("lease");
    const others=await chrome.tabs.query({url:bound.matches});
    for(const other of others){
      if(other.id!==tab&&other.url&&new URL(other.url).origin+"/*"===bound.include_globs[0])
        chrome.tabs.sendMessage(other.id,{type:"creator-saved",next:plan?.next}).catch(()=>{});
    }
    if(relay===tab){
      await chrome.storage.session.remove("relay");
      await releaseTab(tab);
    }
    return {};
  }
  if(!plan?.enabled||(!msg.force&&plan.next>now+500))return {next:plan?.next};
  if(lease&&lease.expires>now&&lease.tab!==tab&&await chrome.tabs.get(lease.tab).catch(()=>null)){
    return {busy:true,next:plan.next};
  }
  const id=crypto.randomUUID();
  await chrome.storage.session.set({lease:{tab,id,expires:now+360000}});
  if(!msg.single){
    plan.next=now+plan.hours*3600000;
    await chrome.storage.local.set({plan});
    await schedule();
  }
  return {run:id,next:plan.next};
}
async function command(msg,tab){
  if(["configure","begin","finish"].includes(msg.type)){
    serial=serial.catch(()=>{}).then(()=>control(msg,tab));
    return serial;
  }
  const {lease}=await chrome.storage.session.get("lease");
  if(!lease||lease.tab!==tab||lease.id!==msg.run)return {status:"denied"};
  await chrome.storage.session.set({lease:{...lease,expires:Date.now()+360000}});
  if(msg.type==="insight"){
    const [detail,cover]=await Promise.all([
      msg.skip?{status:"login"}:readDouyinDetail(msg.remote_id).catch(()=>({status:"failed"})),
      jpegCover(msg.cover).catch(()=>"")]);
    return {...detail,cover};
  }
  const p=msg.platform;
  if(!Object.hasOwn(sites,p))return {status:"denied"};
  if(!reads.has(p))reads.set(p,syncPlatform(p).catch(()=>({status:"failed"})).finally(()=>reads.delete(p)));
  return reads.get(p);
}
chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
  if(!bound||sender.origin+"/*"!==bound.include_globs[0]||sender.frameId!==0||!sender.tab||
    !["sync","configure","begin","finish","insight"].includes(msg?.type))return;
  command(msg,sender.tab.id).then(reply,()=>reply({status:"failed"}));
  return true;
});

// A creator login can complete in a different tab. Notify only the bound desk.
chrome.tabs.onUpdated.addListener(async (id,change,tab)=>{
  if(change.status!=="complete"||!tab.active||!tab.url||owned.has(id))return;
  const platform=Object.keys(sites).find(k=>tab.url.startsWith("https://"+sites[k][0]+"/"));
  const spec=chrome.runtime.getManifest().content_scripts?.[0];
  if(!platform||!spec)return;
  const desks=await chrome.tabs.query({url:spec.matches});
  for(const d of desks)if(d.url&&new URL(d.url).origin+"/*"===spec.include_globs[0]){
    chrome.tabs.sendMessage(d.id,{type:"creator-visit",platform}).catch(()=>{});
  }
});
