// Creator dashboard readers adapted from mdldm-maitian (MIT, see LICENSE).
const sites={
  douyin:["creator.douyin.com","/creator-micro/content/upload","/creator-micro/home","/creator-micro/content/manage"],
  bilibili:["member.bilibili.com","/platform/upload/video/frame","/platform/home","/platform/upload-manager/article"],
  xhs:["creator.xiaohongshu.com","/publish/publish?source=official&target=video","/statistics/fans-data","/new/note-manager"],
  channels:["channels.weixin.qq.com","/platform/post/create","/platform/statistic/follower","/platform/post/list"]
};

// Injected on a fixed creator origin. Return only display identity and public work statistics.
async function collect(host,platform,kind,title="",url="",page=1){
  if(location.hostname!==host)return;
  const api=async path=>{
    try{
      return await (await fetch(path,{credentials:path.startsWith("/")?"same-origin":"include",redirect:"error",
        signal:AbortSignal.timeout(6500)})).json();
    }catch{return {}}
  };
  const number=v=>{
    const m=String(v).replaceAll(",","").trim().match(/^(\d+(?:\.\d+)?)\s*([万亿kKmMwW]?)$/);
    if(!m)return null;
    const n=Math.round(Number(m[1])*({"万":1e4,"亿":1e8,k:1e3,m:1e6,w:1e4}[m[2].toLowerCase()]||1));
    return Number.isSafeInteger(n)&&n<=1e13?n:null;
  };
  const shadow=document.querySelector("wujie-app")?.shadowRoot||document;
  const text=document.body?.innerText||"";
  if(/\/login(?:[/?#]|$)/.test(location.href||"")||/扫码登录|验证码登录|登录后查看|请先登录|登录后继续/.test(text.slice(0,500)))return {login:true};
  const fromPage=()=>{
    const selectors=["[data-testid='user-name']", ".creator-name",".header-nickname",".account-nickname",
      ".user-info .name",".user-name",".user_name",".user-nickname",".user-nick",".account-name",
      ".header-user-name",".nickname",".nick-name",".nick_name",".finder-nickname",
      ".weui-desktop-account__nickname",".finder-name",".user-info-name",".account-info .name",
      ".avatar-name",".account-nick-name",".account-info__name",".creator-info .name",
      '[class*="user-info"] [class*="name"]','[class*="accountInfo"] [class*="name"]',
      '[class*="userName"]','[class*="user-name-"]','[class*="nickName"]','[class*="nickname-"]',
      '.header .name','.user .name','.user-info .username','.user .userName','.user-info .nick'];
    for(const root of new Set([document,shadow])){
      for(const selector of selectors){
        const el=root.querySelector?.(selector);
        if(!el||el.closest?.(".note-card,.post-feed-item,[class*=video-card-],.comment-item"))continue;
        const name=(el.getAttribute?.("title")||el.innerText||el.textContent||"").trim();
        if(name&&name.length<=48&&!/[\r\n]|登录|退出|切换账号/.test(name))return name;
      }
    }
    return "";
  };
  let account="",uid="",followers=null,more=false,empty=false;
  const items=[];
  function add(id,name,raw,meta={}){
    const metrics={};
    for(const key of Object.keys(raw)){
      const value=number(raw[key]);
      if(value!==null)metrics[key]=value;
    }
    if(!id||!/^[A-Za-z0-9_-]{1,128}$/.test(String(id))||typeof id==="number"&&!Number.isSafeInteger(id))return;
    if(!Object.keys(metrics).length&&(!auto||platform!=="douyin"))return;
    items.push({remote_id:String(id),title:(String(name||"").trim()||String(id)).slice(0,2000),
      metrics:Object.keys(metrics).length?metrics:null,...meta});
  }
  const auto=kind==="auto",profile=kind==="profile";
  const readProfile=profile||kind==="fans"||(auto&&page===1);
  const works=auto||kind==="metrics";
  if(platform==="bilibili"){
    if(readProfile){
      const info=(await api("/x/web/index/stat")).data||{};
      followers=number(info.total_fans);
      account=info.uname||info.nickname;
      uid=info.mid;
      if((auto||profile)&&!account){
        const user=(await api("https://api.bilibili.com/x/web-interface/nav")).data||{};
        account=user.uname||user.nickname;
        uid=user.mid||uid;
      }
    }
    if(works){
      const data=await api("/x/web/archives?status=pubed&pn="+page+"&ps=50&coop=1");
      if(data.code===-101)return {login:true};
      const list=data.data?.arc_audits;
      if(Array.isArray(list)){
        empty=!list.length;
        more=page*50<data.data?.page?.count;
        for(const {Archive:a,stat:s} of list){
          if(!a?.bvid||a.state<0||!s)continue;
          if(!account&&a.owner?.name&&a.owner.mid&&String(a.owner.mid)===String(a.mid)){
            account=a.owner.name;uid=a.owner.mid;
          }
          add(a.bvid,a.title,{views:s.view,likes:s.like,comments:s.reply,shares:s.share,favorites:s.favorite},
            {published:Number(a.pubdate)||null});
        }
      }
    }
  }
  if(platform==="douyin"){
    if(readProfile){
      const u=(await api("/web/api/media/user/info/")).user||{};
      account=u.nickname||u.nick_name;uid=u.uid_str||u.uid;
      followers=number(u.follower_count);
    }
    if(works)for(const card of document.querySelectorAll("[class*=video-card-]")){
      let node=card[Object.keys(card).find(k=>k.startsWith("__reactFiber"))];
      for(let i=0;i<25&&node;i++,node=node.return){
        const v=Object.values(node.memoizedProps||{}).find(x=>x?.aweme_id&&x.desc!==undefined);
        if(!v)continue;
        let stamp=Number(v.publish_time||v.create_time);
        if(stamp>1e11)stamp=Math.floor(stamp/1000);
        if(v.status?.in_reviewing||v.status?.is_delete||stamp*1000>Date.now())break;
        const s=v.statistics||{};
        const video=v.video||{};
        const cover=video.cover?.url_list?.[0]||video.origin_cover?.url_list?.[0]||v.cover?.url_list?.[0]||
          card.querySelector?.('img[class*="cover"],[class*="cover"] img,img')?.src||"";
        add(v.aweme_id,v.item_title||v.desc,{views:s.play_count,likes:s.digg_count,comments:s.comment_count,
          favorites:s.collect_count,shares:s.share_count},
          {cover,published:stamp>0?Math.floor(stamp):null,duration_ms:Number(video.duration)||null});
        break;
      }
    }
  }
  if(platform==="xhs"){
    if(readProfile){
      const [summary,info]=await Promise.all([api("/api/galaxy/creator/data/fans/overall_new"),
        kind==="fans"?{}:api("/api/galaxy/user/info")]);
      const user=info.data?.user_info||info.data?.userInfo||info.data||{};
      account=user.nickname||user.nickName||user.nick_name||user.name||user.user_name;
      uid=user.user_id||user.userId;
      followers=number(summary.data?.thirty?.fans_count??user.fans_count);
    }
    if(works)for(const card of document.querySelectorAll(".note-card")){
      if(/审核中|未通过|定时发布|未发布|草稿|已删除/.test(card.innerText))continue;
      let id;
      try{id=JSON.parse(card.getAttribute("data-impression")).noteTarget.value.noteId}catch{}
      id=id||card.dataset?.noteId||card.querySelector("a[href*='/explore/']")?.href.match(/explore\/([\w-]+)/)?.[1];
      const name=card.querySelector(".note-card__title")?.innerText;
      const nums=[...card.querySelectorAll(".note-card__stat")].map(e=>e.innerText);
      if(nums.length>=5)add(id,name,{views:nums[0],comments:nums[1],likes:nums[2],favorites:nums[3],shares:nums[4]});
    }
  }
  if(platform==="channels"){
    if(readProfile){
      let body=text;
      if(shadow!==document){
        const parts=[],walker=document.createTreeWalker(shadow,NodeFilter.SHOW_TEXT);
        let node;
        while((node=walker.nextNode()))if(!/STYLE|SCRIPT/.test(node.parentElement?.tagName))parts.push(node.textContent.trim());
        body=parts.filter(Boolean).join(" | ");
      }
      followers=number(body.match(/关注者总数[\s|]*([\d,.]+[万亿]?)/)?.[1]);
    }
    if(works)for(const card of shadow.querySelectorAll(".post-feed-item")){
      const summary=card.innerText.trim();
      if(/审核中|未通过|定时发布|未发布|草稿|已删除/.test(summary))continue;
      const name=card.querySelector?.(".post-title,.title,.desc,.feed-desc")?.innerText||summary.split("\n")[0];
      const values={};
      for(const node of card.querySelectorAll(".data-item")){
        const key=Object.entries({eyes:"views","outlined-like":"likes",comment:"comments","icon-share":"shares"}).find(([icon])=>node.innerHTML.includes(icon))?.[1];
        if(key)values[key]=node.innerText;
      }
      let id=card.dataset?.objectId||card.dataset?.feedId||card.dataset?.id;
      if(!id&&name){
        const stamp=summary.match(/\d{4}[-/]\d{1,2}[-/]\d{1,2}(?: \d\d:\d\d)?/)?.[0]||"";
        const digest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(name+"\n"+stamp));
        id="wx_"+Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,"0")).join("");
      }
      add(id,name,values);
    }
  }
  if(kind==="fans")return {followers};
  if(kind==="metrics"){
    const id=url.match(/\/(?:video|explore|item)\/([\w-]+)/)?.[1];
    const found=items.filter(it=>id?it.remote_id===id:it.title===title);
    return found.length===1?found[0].metrics:undefined;
  }
  if(typeof account!=="string"||!account.trim())account=fromPage();
  if(typeof uid==="number"&&!Number.isSafeInteger(uid))uid="";
  uid=String(uid||"");
  return {account:account.trim(),uid:/^[\w.-]{1,128}$/.test(uid)?uid:"",followers,items,more,
    empty:empty||/暂无作品|暂无视频|暂无笔记|还没有发布|暂无内容/.test(text)};
}


// Inject into matching creator frames only. Never click submit or overwrite existing text.
function prepare(host,mode,title,caption){
  if(location.hostname!==host)return;
  const roots=[document];
  for(const root of roots){
    for(const el of root.querySelectorAll("*"))if(el.shadowRoot)roots.push(el.shadowRoot);
  }
  const find=selector=>roots.flatMap(r=>[...r.querySelectorAll(selector)]);
  if(mode==="file"){
    const inputs=find('input[type="file"]:not(:disabled)').filter(el=>!el.files.length);
    const field=inputs.find(el=>/video|mp4|mov|webm/i.test(el.accept))||
      (inputs.length===1&&!inputs[0].accept?inputs[0]:null);
    if(!field)return false;
    globalThis.mediaUpload={field,parts:[]};
    return true;
  }
  const fields=find('input:not([type]),input[type=text],textarea,[contenteditable=true]').filter(el=>el.getClientRects().length&&!el.disabled);
  const hint=el=>["placeholder","data-placeholder","aria-label"].map(k=>el.getAttribute(k)).join(" ");
  const heading=fields.find(el=>/标题/.test(hint(el)));
  const description=fields.find(el=>el!==heading&&/描述|简介|文案|作品介绍|说点|添加话题/.test(hint(el)))||
    fields.find(el=>el!==heading&&el.isContentEditable);
  function fill(el,value){
    if(!el||!value)return false;
    if((el.value||el.textContent||"").trim())return (el.value||el.textContent).trim()===value;
    if(el.maxLength>0&&value.length>el.maxLength)return false;
    el.focus();
    if(el.isContentEditable)document.execCommand("insertText",false,value);
    else Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),"value").set.call(el,value);
    el.dispatchEvent(new Event("input",{bubbles:true}));
    el.dispatchEvent(new Event("change",{bubbles:true}));
    return (el.value||el.innerText||"").trim()===value.trim();
  }
  const a=fill(heading,title),b=fill(description,heading?caption:[title,caption].filter(Boolean).join("\n"));
  return heading?a&&(!caption||b):b;
}

