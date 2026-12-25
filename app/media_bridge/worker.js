importScripts("adapters.js");
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function execute(target,func,...args){
  const [frame]=await chrome.scripting.executeScript({target,func,args});
  return frame.result;
}
async function locate(tabId,host,mode,job){
  for(let i=0;i<28;i++){
    await wait(1000);
    const result=await chrome.scripting.executeScript({
      target:{tabId,allFrames:true},func:prepare,args:[host,mode,job.title,job.caption]
    }).catch(()=>[]);
    const frame=result.find(x=>x.result);
    if(frame)return {tabId,documentIds:[frame.documentId]};
  }
}
// Bounded messages between isolated worlds. No server upload or persistent file cache.
async function transfer(source,target,job,report){
  const block=2*1024*1024;
  let progress=0;
  for(let at=0;at<job.size;at+=block){
    const encoded=await execute(source,(at,n,id)=>new Promise(resolve=>{
      const task=document.querySelector("#media-view.active [data-plan]");
      if(!task?.dataset.plan||JSON.parse(task.dataset.plan).id!==id)return resolve(null);
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result.split(",")[1]);
      reader.onerror=()=>resolve(null);
      reader.readAsDataURL(globalThis.mediaFiles.get(id).slice(at,at+n));
    }),at,block,job.id);
    if(!encoded)throw Error();
    await execute(target,b64=>{
      const s=atob(b64),part=new Uint8Array(s.length);
      for(let i=0;i<s.length;i++)part[i]=s.charCodeAt(i);
      globalThis.mediaUpload.parts.push(new Blob([part]));
    },encoded);
    if(at/job.size>=progress){
      await report("正在传入视频 "+Math.floor(at/job.size*100)+"%");
      progress+=0.1;
    }
  }
  const type=await execute(source,id=>globalThis.mediaFiles.get(id).type,job.id);
  const ok=await execute(target,(name,type,size)=>{
    const {field,parts}=globalThis.mediaUpload;
    delete globalThis.mediaUpload;
    const file=new File(parts,name,{type});
    if(!field.isConnected||field.files.length||file.size!==size)return false;
    const data=new DataTransfer();
    data.items.add(file);
    field.files=data.files;
    field.dispatchEvent(new Event("input",{bubbles:true}));
    field.dispatchEvent(new Event("change",{bubbles:true}));
    return true;
  },job.filename,type,job.size);
  if(!ok)throw Error();
}
async function run({source,job}){
  const fresh=await execute(source,id=>{
    const desk=document.querySelector("#media-view.active [data-plan]");
    if(!desk?.dataset.plan||JSON.parse(desk.dataset.plan).id!==id||globalThis.lastMediaJob===id)return false;
    globalThis.lastMediaJob=id;
    return true;
  },job.id);
  if(!fresh)return;
  for(const platform of Object.keys(sites).filter(k=>Object.hasOwn(job.targets,k))){
    const report=(status,values=null)=>execute(source,(id,platform,status,values)=>{
      const el=document.querySelector("#media-view.active [data-plan]");
      if(!el||JSON.parse(el.dataset.plan||"{}").id!==id)return false;
      el.dispatchEvent(new CustomEvent("media-result",{detail:JSON.stringify({platform,status,values})}));
      return true;
    },job.id,platform,status,values);
    const [host,upload,account,work]=sites[platform];
    try{
      if(!await report("正在打开创作者后台"))break;
      const send=job.kind==="send";
      const path=send?upload:job.kind==="fans"?account:work;
      const {id}=await chrome.tabs.create({url:"https://"+host+path,active:false});
      if(send){
        const target=await locate(id,host,"file",job);
        if(!target){await report("未找到上传框，请登录后重试或手动上传");continue}
        await transfer(source,target,job,report);
        await report("已传入文件，正在查找文案栏");
        const filled=await locate(id,host,"text",job);
        await report(filled?"已填写，请核对上传进度、文案和发布设置":"已传入文件，请手动补全文案并核对");
      }else{
        let values={};
        for(let i=0;i<6;i++){
          await wait(3000);
          const [frame]=await chrome.scripting.executeScript({target:{tabId:id},world:"MAIN",
            func:collect,args:[host,platform,job.kind,job.title||"",job.url||""]}).catch(()=>[]);
          for(const k of ["followers","views","likes","comments","favorites","shares"]){
            const n=frame?.result?.[k];
            if(Number.isSafeInteger(n)&&n>=0)values[k]=n;
          }
          if(Object.keys(values).length)break;
        }
        if(Object.keys(values).length)await report("已读取，请核对账号和数值后保存",values);
        else await report("未匹配，请检查登录、作品链接和标题，或手动录入");
      }
    }catch{await report("任务中断，请到平台检查后再重试").catch(()=>{})}
  }
  await execute(source,id=>{
    globalThis.mediaFiles?.delete(id);
    const desk=document.querySelector("#media-view [data-plan]");
    if(desk?.dataset.plan&&JSON.parse(desk.dataset.plan).id===id)desk.dataset.plan="";
  },job.id).catch(()=>{});
}
let busy=false;
chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
  if(sender.url!==chrome.runtime.getURL("popup.html"))return;
  if(busy||sender.url!==chrome.runtime.getURL("popup.html")){reply(false);return}
  busy=true;
  reply(true);
  run(msg).finally(()=>{busy=false});
});
importScripts("douyin.js","autosync.js");
