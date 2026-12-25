// Offline fixtures for the four creator backends. Run with node tests/media_adapters.cjs.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const host = "fixture.invalid";
const context = vm.createContext({location:{hostname:host},AbortSignal,NodeFilter:{SHOW_TEXT:4}});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../app/media_bridge/adapters.js"),"utf8"),context);
const read = async (p,k="metrics",link="") => {
  const data=await context.collect(host,p,k,"demo",link);
  return data && JSON.parse(JSON.stringify(data));
};
(async()=>{
  const rows={};
  context.document={querySelector:()=>null,querySelectorAll:q=>rows[q]||[]};
  context.fetch=async path=>({json:async()=>({
    user:{nickname:"抖音用户",follower_count:0},
    data:{nickname:"测试账号",thirty:{fans_count:61},total_fans:23,arc_audits:[{Archive:{title:"demo",bvid:"BV12345"},stat:{view:8,like:0}}]}
  })});
  assert.deepEqual(await read("bilibili"),{views:8,likes:0});
  assert.deepEqual(await read("bilibili","fans"),{followers:23});
  assert.deepEqual(await read("douyin","fans"),{followers:0});
  const clip={aweme_id:"123",item_title:"demo",desc:"",statistics:{play_count:46,digg_count:0}};
  const card={__reactFiber1:{memoizedProps:{clip}}};
  rows["[class*=video-card-]"]=[card];
  assert.deepEqual(await read("douyin"),{views:46,likes:0});
  assert.equal(await read("douyin","metrics","https://www.douyin.com/video/456"),undefined);
  rows["[class*=video-card-]"].push(card);
  assert.equal(await read("douyin"),undefined);
  rows[".note-card"]=[{dataset:{noteId:"abc"},querySelector:()=>({innerText:"demo"}),
    querySelectorAll:()=>["2万","0","7","8","9"].map(innerText=>({innerText}))}];
  assert.deepEqual(await read("xhs","metrics","https://www.xiaohongshu.com/explore/abc"),
    {views:20000,likes:7,comments:0,favorites:8,shares:9});
  assert.deepEqual(await read("xhs","fans"),{followers:61});
  assert.equal((await read("xhs","auto")).account,"测试账号");
  assert.equal((await read("douyin","auto")).account,"抖音用户");
  const item={dataset:{objectId:"wx123"},innerText:"demo",querySelectorAll:()=>[{innerHTML:"eyes",innerText:"1.2万"},{innerHTML:"comment",innerText:"0"}]};
  context.document.querySelector=()=>({shadowRoot:{querySelectorAll:()=>[item]}});
  context.document.createTreeWalker=()=>{const nodes=[{textContent:"关注者总数 | 1,293"}];return {nextNode:()=>nodes.pop()}};
  assert.deepEqual(await read("channels"),{views:12000,comments:0});
  assert.deepEqual(await read("channels","fans"),{followers:1293});
  console.log("Four offline adapters passed");
})()
