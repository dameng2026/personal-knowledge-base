(async()=>{
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true});
  const [{result:job,documentId}]=await chrome.scripting.executeScript({
    target:{tabId:tab.id},func:()=>{
      const desk=document.querySelector("#media-view.active [data-plan]");
      if(!desk?.dataset.plan)return null;
      const plan=JSON.parse(desk.dataset.plan);
      const file=document.querySelector("#media-file")?.files[0];
      if(plan.kind==="send"){
        if(!file||file.size!==plan.size||file.name!==plan.filename)return null;
        globalThis.mediaFiles??=new Map();
        globalThis.mediaFiles.set(plan.id,file);
      }
      return plan;
    }
  });
  if(!job)return;
  const names={douyin:"抖音",bilibili:"哔哩哔哩",xhs:"小红书",channels:"视频号"};
  const sending=job.kind==="send",btn=document.querySelector("#start");
  document.querySelector("#info").textContent=[
    new URL(tab.url).origin,
    sending?"上传并填表，需另行确认发布":"读取当前登录账号的"+(job.kind==="fans"?"粉丝数":"作品数据")+"，返回上述网站核对",
    job.title, sending?job.filename:"",
    ...Object.entries(job.targets).map(([p,a])=>names[p]+" · "+a),
    "请确认网站可信，且各平台当前登录账号与上方一致。"
  ].filter(Boolean).join("\n");
  btn.hidden=false;
  btn.onclick=async()=>{
    btn.disabled=true;
    btn.textContent=await chrome.runtime.sendMessage({job,source:{tabId:tab.id,documentIds:[documentId]}})?"已启动，回到页面查看":"已有任务运行";
  };
})().catch(()=>{document.querySelector("#info").textContent="无法访问任务。请在个人知识库重新准备，然后点击扩展图标。"});
