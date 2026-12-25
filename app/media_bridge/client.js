// The isolated script passes only observations and recompressed covers to the bound desk.
(()=>{
  if(location.origin+"/*"!==chrome.runtime.getManifest().content_scripts[0].include_globs[0])return;
  const keys=["douyin","bilibili","xhs","channels"];
  const desk=()=>document.querySelector("#media-view [data-hours][data-sync]");
  const active=()=>desk()?.closest(".active");
  const enabled=()=>desk()?.dataset.sync==="scheduled";
  const send=(type,data={})=>chrome.runtime.sendMessage({type,...data});
  let setting="",working=false,pending="",epoch=0,plan={},retry=0;
  function emit(data){
    if(desk())desk().dataset.bridge="3";
    desk()?.dispatchEvent(new CustomEvent("creator-sync",{detail:JSON.stringify(data)}));
  }
  // Wait for storage acknowledgement before fetching per-video data or closing a relay tab.
  function save(data){
    return new Promise((resolve,reject)=>{
      const request=crypto.getRandomValues(new Uint32Array(4)).join("-");
      const done=e=>{
        const result=JSON.parse(e.detail);
        if(result.request!==request)return;
        cleanup();
        result.ok?resolve(result):reject(Error());
      };
      const cleanup=()=>{clearTimeout(timer);document.removeEventListener("creator-saved",done)};
      const timer=setTimeout(()=>{cleanup();reject(Error())},40000);
      document.addEventListener("creator-saved",done);
      emit({...data,request});
    });
  }
  async function collectOne(platform,run,valid){
    emit({platform,status:"reading"});
    const result=await send("sync",{platform,run});
    if(!valid())return;
    if(result.status!=="ok"){emit({platform,status:result.status});return}
    const {items,...identity}=result.payload;
    const covered=new Set(),deferred=new Set();
    for(let i=0;i<Math.max(1,items.length);i+=500){
      if(!valid())return;
      const batch=items.slice(i,i+500).map(({cover,...item})=>item);
      const res=await save({platform,status:"ok",payload:{...identity,items:batch,run},
        total:items.length,partial:result.partial});
      for(const id of res.covered||[])covered.add(id);
      for(const id of res.recent||[])deferred.add(id);
    }
    if(platform!=="douyin"||!items.length)return;
    let done=0,read=0,covers=0,missing=0,skip=false;
    // Incomplete or interrupted detail runs take priority on the next pass.
    const queue=items.slice().sort((a,b)=>Number(deferred.has(a.remote_id))-Number(deferred.has(b.remote_id)));
    for(const item of queue){
      if(!valid())return;
      const id=item.remote_id;
      emit({platform,status:"progress",done,total:items.length,read,covers,missing});
      const detail=await send("insight",{remote_id:id,cover:covered.has(id)?"":item.cover,run,skip});
      if(!valid())return;
      if(detail.status==="denied")throw Error();
      if(detail.status==="login")skip=true;
      try{
        await save({platform,status:"detail",payload:{account:identity.account,run,remote_id:id,...detail}});
        if(detail.indicators?.length)read++;
        if(detail.cover||covered.has(id))covers++;
        if(detail.status!=="read")missing++;
      }catch{missing++}
      done++;
    }
    emit({platform,status:"progress",done,total:items.length,read,covers,missing,skip});
  }
  async function run(single="",force=false){
    if(working||!enabled())return;
    working=true;
    const version=epoch,valid=()=>version===epoch&&enabled();
    let job;
    try{
      job=await send("begin",{single:!!single,force});
      plan.next=job.next;
      emit({status:"ready",next:plan.next,busy:job.busy});
      if(!job.run)return;
      const queue=single?[single]:keys.slice();
      async function pump(){
        while(queue.length&&valid()){
          const p=queue.shift();
          try{await collectOne(p,job.run,valid)}
          catch{if(valid())emit({platform:p,status:"failed"})}
        }
      }
      await Promise.all([pump(),pump()]);
    }finally{
      if(job?.run)await send("finish",{run:job.run}).catch(()=>{});
      working=false;
      if(version!==epoch&&enabled())run();
      else if(pending){const next=pending;pending="";request(next,1000)}
    }
  }
  function request(platform,delay){
    pending=platform;clearTimeout(retry);
    retry=setTimeout(()=>{
      if(working||!pending)return;
      const p=pending;pending="";
      if(enabled()&&active())run(p,true);
    },delay);
  }
  async function check(){
    const el=desk();
    if(!el){setting="";return}
    if(el.dataset.bridge!=="3"){
      el.dataset.bridge="3";emit({status:"ready",next:plan.next});
    }
    const key=el.dataset.sync+el.dataset.hours;
    if(setting===key)return;
    setting=key;
    if(!enabled()){epoch++;pending="";clearTimeout(retry)}
    try{
      plan=await send("configure",{hours:Number(el.dataset.hours),enabled:enabled()});
      emit({status:"ready",next:plan.next});
      if(enabled()&&active()&&plan.next<=Date.now())run();
    }catch{setting=""}
  }
  document.addEventListener("creator-refresh",()=>{if(active()&&!working)run("",true)});
  document.addEventListener("creator-configure",check);
  chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
    if(msg.type==="creator-saved"){
      plan.next=msg.next;
      emit({status:"saved",next:plan.next});
    }else if(msg.type==="creator-due"){
      reply(!!(enabled()&&active()));
      if(enabled()&&active())run();
    }else if(msg.type==="creator-visit"&&keys.includes(msg.platform)&&active()&&enabled()){
      request(msg.platform,4000);
    }
  });
  document.addEventListener("click",e=>{
    const p=e.target.closest?.("[data-login]")?.dataset.login;
    if(keys.includes(p))request(p,40000);
  },true);
  window.addEventListener("focus",()=>{if(pending)request(pending,900)});
  setInterval(check,1200);check();
})();
