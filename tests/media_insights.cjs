// Synthetic fixtures only. node tests/media_insights.cjs
const fs=require("node:fs"),vm=require("node:vm"),assert=require("node:assert/strict");
const host="creator.douyin.com";
const one="7563123456789012345",two="7563123456789012346";
const pages=[
  '{"items":[{"id":'+one+',"description":"same","metrics":{"view_count":0,"like_count":20,"completion_rate":"0.135","avg_view_second":"10.5"},"cover":{"url_list":["https://p3.douyinpic.com/demo.jpg"]}}],"max_cursor":7890123456789012345,"has_more":true}',
  JSON.stringify({items:[{id:two,description:"same",video_info:{duration:5656},metrics:{view_count:11}},
    {id:"123",is_draft:true},{id:"345",review:{status:1}},{id:"222",review:{status:4}},
    {id:"456",create_time:2900000000}],has_more:false})
];
let calls=0;
const context=vm.createContext({
    location:{hostname:host},URLSearchParams,URL,AbortSignal,wait:async()=>{},
    fetch:async(url,opts)=>{
      assert.equal(opts.credentials,"same-origin");
      if(calls===1)assert.match(url,/max_cursor=7890123456789012345/);
      assert.match(url,/^\/web\/api\/creator\/item\/list\?/);
      return {ok:true,text:async()=>pages[calls++]};
    },
    chrome:{tabs:{onActivated:{addListener(){}},onRemoved:{addListener(){}},onUpdated:{addListener(){}}},
      runtime:{getManifest:()=>({}),onMessage:{addListener(){}},onStartup:{addListener(){}},onInstalled:{addListener(){}}},
      alarms:{onAlarm:{addListener(){}}},scripting:{executeScript:async({func,args})=>[{result:await func(...args)}]}}
});
for(const f of ["douyin","autosync"])vm.runInContext(fs.readFileSync(__dirname+"/../app/media_bridge/"+f+".js","utf8"),context);
(async()=>{
  vm.runInContext("owned.add(7)",context);
  const result=await context.creatorList(7,host,{items:[]});
  assert.equal(result.items.length,2);
  const [a,b]=result.items;
  assert.equal(a.remote_id,one);
  assert.equal(b.remote_id,two);
  assert.equal(a.metrics.views,0);
  assert.equal(b.duration_ms,5656);
  assert.equal(a.indicators.find(x=>x.label==="完播率").value,13.5);
  assert.equal(a.indicators.find(x=>x.label==="平均播放时长").unit,"秒");
  assert.equal(a.metrics.favorites,undefined);
  assert.equal(context.douyinPanel(host,two,"总览"),undefined);
  assert.equal(await context.jpegCover("https://douyinpic.com.example.net/fake"),"");
  assert.equal(await context.jpegCover("http://p3.douyinpic.com/demo"),"");
  assert.equal(calls,2);
  console.log("Douyin list, pagination, precise IDs, units, unavailable fields and cover restrictions passed");
})();
