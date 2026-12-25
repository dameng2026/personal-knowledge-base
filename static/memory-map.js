/* Perspective 3D map. Every visible star represents a real knowledge entry. */
const memoryMap=(()=>{
  const root=$("#memory-map"),canvas=$("#map-canvas"),ctx=canvas.getContext("2d");
  const panel=$("#map-info"),query=$("#map-query"),results=$("#map-results"),topic=$("#map-topic");
  const reduced=matchMedia("(prefers-reduced-motion: reduce)").matches;
  const palette=["#82c6ff","#b79aff","#49ebcf","#ffb87e","#ff90c8","#92ee91","#fcdd6a","#9ba8ff","#ff7990","#60dcff","#e8a8ff","#a5dcee"];
  const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
  const tau=2*Math.PI;
  let nodes=[],edges=[],colors,selected=null,hover=null,trail=[],targetMode=false,playing=0,controller;
  let yaw=.35,pitch=.17,zoom=1,auto=!reduced,frame,last=0,time=0,drag=null,labels=[],velocityX=0,velocityY=0;
  let W=0,H=0,dpr=1;
  // Keep importance on the radial axis. Use angles for subject and association.
  let flat=false,blend=0,flight=null,panX=0,panY=0;
  const origin={x:0,y:0,z:0,fx:0,fy:0};
  const center={...origin};
  function layout(){
    const sorted=[...nodes].sort((a,b)=>b.score-a.score||a.id.localeCompare(b.id));
    const ranks=new Map(),groups=new Map();
    for(const [i,n] of sorted.entries()){
      if(!ranks.has(n.score))ranks.set(n.score,i);
      if(!groups.has(n.category))groups.set(n.category,[]);
      groups.get(n.category).push(n);
    }
    const hi=sorted[0].score,range=hi-sorted.at(-1).score;
    // In a large library with many ties, distribute each score over its share
    // of the sphere. Non-overlapping bands preserve strict importance ordering.
    const bands=new Map(),scores=[...ranks.keys()];
    const spread=clamp((sorted.length-scores.length)/120,0,1);
    scores.forEach((score,i)=>{
      const start=ranks.get(score),end=ranks.get(scores[i+1])??sorted.length;
      const rel=range?(hi-score)/range:1-score/100;
      const radius=.095+.89*Math.pow(.63*rel+.37*(1-score/100),.55);
      bands.set(score,{start,count:end-start,radius});
    });
    let offset=0,index=0;
    for(const group of groups.values()){
      const width=tau*group.length/sorted.length;
      group.forEach((n,i)=>{
        const {start,count,radius}=bands.get(n.score);
        const sample=(index*.41421356+.5)%1;
        const fraction=(start+count*sample)/sorted.length;
        n.radius=(1-spread)*radius+spread*(.075+.91*Math.pow(fraction,.42));
        n.rank=ranks.get(n.score)+1;
        const angle=offset+width*(.02+.96*((i*.61803399+.5)%1))-.36;
        const z=2*((index*.73205081+.5)%1)-1;
        index++;
        const side=Math.sqrt(1-z*z);
        n.fx=Math.cos(angle);n.fy=Math.sin(angle);
        n.x=n.fx*side;n.y=n.fy*side;n.z=z;
      });
      offset+=width;
    }
    // Pull related notes together without changing their distances to the core.
    for(const n of nodes){
      let x=0,y=0,z=0,s=0;
      for(const [m,e] of n.links){
        const k=e.verified?1:.32;
        x+=m.x*k;y+=m.y*k;z+=m.z*k;s+=k;
      }
      const k=(.38-.17*spread)/Math.max(1,s);
      n.direction=[n.x+x*k,n.y+y*k,n.z+z*k];
    }
    for(const n of nodes){
      const [x,y,z]=n.direction,k=n.radius/Math.hypot(x,y,z);
      Object.assign(n,{x:x*k,y:y*k,z:z*k,fx:n.fx*n.radius,fy:n.fy*n.radius});
    }
  }
  function flyTo(route,instant=false){
    const target={...origin},keys=Object.keys(origin);
    for(const n of route)for(const k of keys)target[k]+=n[k]/route.length;
    let scale=route.length?(route.length===1&&!flat?2.5:1.95):1;
    if(route.length>1){
      for(const n of route){
        const dist=flat?Math.hypot(n.fx-target.fx,n.fy-target.fy):Math.hypot(n.x-target.x,n.y-target.y,n.z-target.z);
        scale=Math.min(scale,.84/Math.max(dist,.01));
      }
    }
    velocityX=velocityY=0;
    flight={from:{...center},target,scale,startZoom:zoom,px:panX,py:panY,
      angle:yaw,turn:flat?0:route.length===1?.25:0,start:performance.now(),duration:instant||reduced?0:880};
    request();
  }
  function animateCamera(now){
    if(flight){
      const f=flight,t=f.duration?clamp((now-f.start)/f.duration,0,1):1,k=t*t*(3-2*t);
      for(const key of Object.keys(origin))center[key]=f.from[key]*(1-k)+f.target[key]*k;
      zoom=f.startZoom*(1-k)+f.scale*k-.13*Math.sin(Math.PI*k);
      yaw=f.angle+f.turn*k;panX=f.px*(1-k);panY=f.py*(1-k);
      if(t===1)flight=null;else request();
    }
    const diff=Number(flat)-blend;
    if(diff){
      blend+=reduced||Math.abs(diff)<.002?diff:diff*.135;
      request();
    }
  }
  function setup(data){
    const topics=[...new Set(data.nodes.map(n=>n.category))].sort();
    colors=new Map(topics.map((v,i)=>[v,palette[i%palette.length]]));
    topic.replaceChildren(new Option("全部主题",""),...topics.map(t=>new Option(t,t)));
    nodes=data.nodes.map((n,i)=>({...n,i,color:colors.get(n.category),links:new Map(),warnings:[],
      label:n.title.replace(/^《[^》]+》\s*[｜|·：:]\s*/,"")||n.title}));
    const ids=new Map(nodes.map(n=>[n.id,n]));
    edges=data.edges.map(e=>{
      const a=ids.get(e.a),b=ids.get(e.b);
      a.links.set(b,e);b.links.set(a,e);
      return {...e,a,b};
    });
    for(const e of data.conflicts){
      const a=ids.get(e.a),b=ids.get(e.b);
      a.warnings.push([b,e.reason]);b.warnings.push([a,e.reason]);
    }
    layout();
    const growth=Number.isInteger(data.added_today)?"　·　今日新增 "+data.added_today:"";
    $("#map-stats").textContent=nodes.length+" 个知识点"+growth+"　·　"+edges.filter(e=>e.verified).length+" 条高置信关联";
    $("#map-key").innerHTML=topics.map((t,i)=>`<button data-topic="${i}"><i style="background:${colors.get(t)}"></i>${esc(t)}</button>`).join("");
    $("#map-key").onclick=e=>{
      const b=e.target.closest("button");if(!b)return;
      const t=topics[b.dataset.topic];topic.value=topic.value===t?"":t;topic.onchange();
    };
    $("#map-walk").disabled=!edges.length;
    reset();flyTo([],true);
  }
  function size(){
    W=canvas.clientWidth;H=canvas.clientHeight;hint();
    dpr=Math.min(devicePixelRatio,2);
    canvas.width=Math.floor(W*dpr);canvas.height=Math.floor(H*dpr);
    ctx.setTransform(dpr,0,0,dpr,0,0);
  }
  new ResizeObserver(()=>{if(!root.hidden){size();request()}}).observe(canvas);
  function request(){if(!frame&&!root.hidden&&nodes.length)frame=requestAnimationFrame(draw)}
  function circle(x,y,r,fill){
    ctx.fillStyle=fill;ctx.beginPath();ctx.arc(x,y,r,0,tau);ctx.fill();
  }
  function ring(x,y,r,color,ry=r,rot=0){
    ctx.beginPath();ctx.ellipse(x,y,r,ry,rot,0,tau);ctx.strokeStyle=color;ctx.stroke();
  }
  const sprites=new Map();
  function glow(n,r){
    if(!sprites.has(n.color)){
      const c=document.createElement("canvas");c.width=c.height=90;
      const g=c.getContext("2d"),grad=g.createRadialGradient(45,45,0,45,45,45);
      grad.addColorStop(0,n.color);grad.addColorStop(.19,n.color+"9a");
      grad.addColorStop(.48,n.color+"35");grad.addColorStop(1,n.color+"00");
      g.fillStyle=grad;g.fillRect(0,0,90,90);sprites.set(n.color,c);
    }
    ctx.drawImage(sprites.get(n.color),n.u-r,n.v-r,r*2,r*2);
  }
  function draw(now){
    frame=0;
    if(root.hidden||!W||!H||!nodes.length)return;
    if(!flight&&!drag&&!hover&&Math.abs(Number(flat)-blend)<.002&&auto&&now-last<15){request();return}
    const dt=Math.min(50,now-last);last=now;
    animateCamera(now);
    const moving=!flight&&!flat&&auto&&!drag&&!hover&&!selected&&!$("#map-help").open;
    if(moving)yaw+=dt*.000074;
    if(auto&&!reduced&&!drag&&!$("#map-help").open)time+=dt;
    if(!drag&&Math.abs(velocityX)+Math.abs(velocityY)>.00025){
      yaw+=velocityX;pitch+=velocityY;
      const decay=Math.pow(.90,dt/16.66);velocityX*=decay;velocityY*=decay;
      request();
    }
    const cx=W*.5+panX,cy=H*.5+panY;
    const R=Math.max(24,Math.min(W*.446,(H-156)*.47))*zoom;
    const a=Math.sin(yaw),b=Math.cos(yaw),c=Math.sin(pitch),d=Math.cos(pitch);
    const project=p=>{
      const x=p.x-center.x,y=p.y-center.y,z=p.z-center.z;
      const rz=z*b-x*a;
      const depth=(rz*d+y*c)*(1-blend),perspective=3.4/(3.4-depth);
      p.u=cx+R*((x*b+z*a)*perspective*(1-blend)+(p.fx-center.fx)*blend);
      p.v=cy+R*((y*d-rz*c)*perspective*(1-blend)+(p.fy-center.fy)*blend);
      p.depth=depth;p.factor=perspective;
    };
    ctx.clearRect(0,0,W,H);
    const focus=hover||selected,route=new Set(trail);
    nodes.forEach(n=>{
      project(n);
      n.dim=!!topic.value&&topic.value!==n.category;
      n.r=Math.max(1.35,(2.2+n.score*.037)*n.factor*clamp(425/nodes.length,.42,1)*clamp(zoom,.86,1.35)*clamp(R/230,.64,1));
    });
    const density=Math.min(1,1600/Math.max(1,edges.length));
    for(let i=0;i<edges.length;i++){
      const {a:x,b:y,verified}=edges[i],hot=(trail.length<2||hover)&&(focus===x||focus===y);
      if(!hot&&(x.dim||y.dim||(i*.61803399)%1>=density))continue;
      const curved=hot&&trail.length<2&&!flat;
      const dx=y.u-x.u,dy=y.v-x.v;
      const bend=curved?.115:0;
      const color=hot?(x===focus?y.color:x.color):verified?(x.category===y.category?x.color:"#a7bcec"):"#c2baff";
      ctx.globalAlpha=hot?.86:(focus?.06:verified?.4:.14);
      ctx.strokeStyle=color;ctx.lineWidth=hot?1.5:verified?1:.8;
      if(!verified)ctx.setLineDash([3,5]);
      ctx.beginPath();ctx.moveTo(x.u,x.v);
      if(curved){
        ctx.quadraticCurveTo(x.u+dx*.5-dy*bend,x.v+dy*.5+dx*bend,y.u,y.v);
        ctx.shadowBlur=7;ctx.shadowColor=color;
      }else ctx.lineTo(y.u,y.v);
      ctx.stroke();ctx.shadowBlur=0;
      if(!verified)ctx.setLineDash([]);
    }
    // Trace the active path by lighting an entire link, never with extra dots.
    const phase=time/1100%Math.max(1,trail.length-1);
    for(let i=1;i<trail.length;i++){
      const x=trail[i-1],y=trail[i];
      const pulse=auto&&!reduced&&i===Math.floor(phase)+1?Math.sin(Math.PI*(phase%1)):0;
      ctx.globalAlpha=1;ctx.strokeStyle=pulse>.5?"#ffefc9":"#ffda93";ctx.lineWidth=2.4+1.5*pulse;
      ctx.shadowColor="#ffc06e";ctx.shadowBlur=10*pulse;
      if(!x.links.get(y)?.verified)ctx.setLineDash([6,5]);
      ctx.beginPath();ctx.moveTo(x.u,x.v);ctx.lineTo(y.u,y.v);ctx.stroke();ctx.setLineDash([]);
      ctx.shadowBlur=0;
    }
    const ordered=nodes.slice().sort((x,y)=>Number(route.has(x))-Number(route.has(y))||x.depth-y.depth);
    for(const n of ordered){
      const hot=focus===n||route.has(n),related=(trail.length<2||hover)&&focus?.links.has(n);
      ctx.globalAlpha=hot?1:n.dim?.08:focus?(related?1:.24):clamp(.82+n.depth*.22,.45,1);
      const r=n.r+(hot?(trail.length===1?5:2):0);
      if(!n.dim||hot){
        glow(n,r*(hot?7:5));
        if((hot||n.score>84)&&(!focus||related||hot)){
          ctx.lineWidth=.85;ctx.strokeStyle=n.color;
          ctx.beginPath();ctx.moveTo(n.u-3*r,n.v);ctx.lineTo(n.u+3*r,n.v);
          ctx.moveTo(n.u,n.v-2*r);ctx.lineTo(n.u,n.v+2*r);ctx.stroke();
        }
      }
      circle(n.u,n.v,r,n.color);circle(n.u,n.v,r*.52,"#ffffffdf");
      if(hot){
        ctx.lineWidth=1.5;ring(n.u,n.v,r+5,route.has(n)?"#ffda93":"white");
        if(focus===n){
          ctx.globalAlpha=.38;
          ring(n.u,n.v,r+11+3*Math.sin(time/340),n.color);
          ctx.globalAlpha=1;
        }
        if(trail.length>1&&route.has(n)){
          circle(n.u,n.v,9,"#ffe5a9");ctx.fillStyle="#19173b";
          ctx.font="bold 11px system-ui";ctx.textAlign="center";
          ctx.fillText(trail.indexOf(n)+1,n.u,n.v+4);ctx.textAlign="left";
        }
      }
    }
    ctx.globalAlpha=1;
    labels=[];
    const short=W<550;
    ctx.font=(short?"12":"13")+'px "Microsoft YaHei",sans-serif';
    const preferred=[focus,...trail.slice().reverse(),...Array.from(focus?.links.keys()||[]),
      ...(focus?[]:nodes.filter(n=>!n.dim).sort((x,y)=>(y.score+y.depth*41)-(x.score+x.depth*41)))];
    for(const n of new Set(preferred)){
      if(!n||n.dim&&n!==focus&&!route.has(n))continue;
      if(labels.length>=Math.max(Math.min(trail.length,10),short?4:flat?12:8))break;
      if(focus&&n!==focus&&!route.has(n)&&(trail.length>1&&!hover||!focus.links.has(n)))continue;
      const limit=short?9:15;
      const text=(n.label.length>limit?n.label.slice(0,limit)+"…":n.label)+(n===hover?" · "+n.score+" 分":"");
      const w=ctx.measureText(text).width+18,h=26;
      if(n.u<0||n.u>W||n.v<52||n.v>H-48)continue;
      const gap=n===selected?21:13;
      const options=[[gap,-h/2],[-w-gap,-h/2],[-w/2,-h-gap],[-w/2,gap]];
      if(n.u<cx)[options[0],options[1]]=[options[1],options[0]];
      const pos=options.map(([dx,dy])=>[n.u+dx,n.v+dy]).find(([x,y])=>
        x>=5&&x+w<W-5&&y>=65&&y+h<H-96&&
        !labels.some(l=>x<l.x+l.w+4&&x+w+4>l.x&&y<l.y+h+4&&y+h+4>l.y)&&
        !trail.some(m=>m!==n&&m.u>x-12&&m.u<x+w+12&&m.v>y-12&&m.v<y+h+12));
      if(!pos)continue;
      const [x,y]=pos;
      if(!focus&&labels.some(l=>Math.hypot(n.u-l.n.u,n.v-l.n.v)<Math.min(R*.39,105)))continue;
      labels.push({n,x,y,w,h});
      if(!focus){
        ctx.shadowColor="#01020b";ctx.shadowBlur=6;
        ctx.fillStyle="#e2ebff";ctx.fillText(text,x+9,y+17);ctx.shadowBlur=0;
        continue;
      }
      ctx.beginPath();ctx.roundRect(x,y,w,h,7);ctx.fillStyle="#0a1631de";ctx.fill();
      ctx.lineWidth=1;ctx.strokeStyle=n===focus?n.color:"#afc6ff38";ctx.stroke();
      ctx.fillStyle="#f2f6ff";ctx.fillText(text,x+9,y+17);
    }
    if(moving||auto&&!reduced&&focus&&(!flat||trail.length>1)&&!$("#map-help").open)request();
  }

  function hit(e){
    const rect=canvas.getBoundingClientRect(),x=e.clientX-rect.left,y=e.clientY-rect.top;
    const label=labels.find(l=>x>=l.x&&x<=l.x+l.w&&y>=l.y&&y<=l.y+l.h);
    let result=null,min=e.pointerType==="touch"?23:13;
    for(const n of nodes){
      if(n.dim)continue;
      const distance=Math.hypot(n.u-x,n.v-y);
      if(distance<min){result=n;min=distance}
    }
    // A text label can overlap another star in projection. A direct hit wins.
    return label&&(!result||min>result.r+1)?label.n:result;
  }
  const pointers=new Map();
  const span=()=>{const [a,b]=pointers.values();return Math.hypot(a.x-b.x,a.y-b.y)};
  canvas.onpointerdown=e=>{
    velocityX=velocityY=0;
    flight=null;
    pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});canvas.setPointerCapture(e.pointerId);
    drag={x:e.clientX,y:e.clientY,hit:hit(e),moved:false};
    if(pointers.size===2){drag.span=span();drag.moved=true}
  };
  canvas.onpointermove=e=>{
    if(drag&&pointers.has(e.pointerId)){
      const prev=pointers.get(e.pointerId),dx=e.clientX-prev.x,dy=e.clientY-prev.y;
      pointers.set(e.pointerId,{x:e.clientX,y:e.clientY});
      if(pointers.size===2){
        const s=span();zoom=clamp(zoom*s/(drag.span||s||1),.5,3);drag.span=s;
      }else if(drag.moved||Math.hypot(e.clientX-drag.x,e.clientY-drag.y)>4){
        drag.moved=true;hover=null;
        if(flat){panX+=dx;panY+=dy;request();return}
        yaw+=dx*.009;pitch-=dy*.009;
        if(auto&&!reduced){velocityX=clamp(dx*.004,-.08,.08);velocityY=clamp(-dy*.004,-.08,.08)}
      }
    }else if(e.pointerType!=="touch"){
      hover=flight?null:hit(e);if(hover)velocityX=velocityY=0;canvas.style.cursor=hover?"pointer":"grab";
    }
    request();
  };
  canvas.onpointerup=e=>{
    pointers.delete(e.pointerId);
    if(drag&&!drag.moved)choose(drag.hit);
    if(!pointers.size)drag=null;
    request();
  };
  canvas.onpointerleave=()=>{hover=null;request()};
  canvas.onpointercancel=()=>{pointers.clear();drag=null;request()};
  canvas.onwheel=e=>{e.preventDefault();flight=null;zoom=clamp(zoom*Math.exp(-e.deltaY*.001),.5,3);hover=null;request()};
  canvas.onkeydown=e=>{
    if(flat&&["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)){
      panX+=e.key==="ArrowLeft"?-25:e.key==="ArrowRight"?25:0;
      panY+=e.key==="ArrowUp"?-25:e.key==="ArrowDown"?25:0;
    }else if(e.key==="ArrowLeft")yaw-=.14;
    else if(e.key==="ArrowRight")yaw+=.14;
    else if(e.key==="ArrowUp")pitch+=.14;
    else if(e.key==="ArrowDown")pitch-=.14;
    else if(e.key==="+")zoom=Math.min(3,zoom+.15);
    else if(e.key==="-")zoom=Math.max(.5,zoom-.15);
    else return;
    e.preventDefault();flight=null;request();
  };

  function neighbors(n){
    return [...n.links.keys()].sort((a,b)=>Number(n.links.get(b).verified)-Number(n.links.get(a).verified)||b.score-a.score);
  }
  // Breadth first, with a preference for verified paths over suggested ones.
  function path(start,end,verifiedOnly){
    const seen=new Map([[start,null]]),queue=[start];
    for(let i=0;i<queue.length;i++){
      const n=queue[i];
      if(n===end){
        const route=[];
        for(let p=end;p;p=seen.get(p))route.unshift(p);
        return route;
      }
      for(const m of neighbors(n)){
        if(seen.has(m)||verifiedOnly&&!n.links.get(m).verified)continue;
        seen.set(m,n);queue.push(m);
      }
    }
    return null;
  }
  function stop(){
    clearInterval(playing);playing=0;$("#map-walk").textContent="✦　漫游联想";
  }
  function describe(edge){
    return (edge.verified?"高置信 · ":"线索 · ")+edge.reason+(edge.evidence?"（"+edge.evidence+"）":"");
  }
  function hint(){
    query.placeholder=targetMode?"搜索终点":W<630?"搜索知识":"搜索知识点、来源或标签";
    $("#map-hint").textContent=targetMode?"请点选或搜索终点":selected?(trail.length>1?"金色标出联想路径":"实线为高置信关联 · 虚线为联想线索"):(flat?"拖动平移":"拖动旋转")+(W<540?" · 双指缩放 · 轻点查看":"　·　滚轮缩放　·　点击星点飞近");
  }
  function update(){
    hint();request();
    $("#map-key").querySelectorAll("button").forEach(b=>b.classList.toggle("active",b.textContent===topic.value));
    const n=selected;
    panel.hidden=!n;panel.replaceChildren();
    if(!n)return;
    const scoreHelp=n.manual?"手动指定":`来源 ${n.base} × 70% ＋ 高置信关联 ${Math.min(3,n.verified)} × 10`;
    const go=(m,caption,kind="select")=>`<button class="map-link" data-${kind}="${m.i}"><i style="background:${m.color}"></i><span>${esc(m.title)}<small>${esc(caption)}</small></span>›</button>`;
    panel.innerHTML=`
      <button class="map-x" id="map-clear" aria-label="取消选择">×</button>
      <div style="color:${n.color}">${esc(n.category)}</div>
      <h2>${esc(n.title)}</h2>
      <div class="map-source">${esc(n.source)}　${n.tags.map(t=>"#"+esc(t)).join(" ")}</div>
      <details class="map-score"><summary>重要度　<b>${n.score}</b> / 100　·　第 ${n.rank} 位</summary>
        <p>${scoreHelp}</p><label>指定重要度 <input id="map-weight" type="number" min="0" max="100" value="${n.score}" required></label>
        <button id="map-save">保存</button><small>将写入知识条目，并影响检索排序。</small>
      </details>
      <details id="map-note"><summary>查看原文</summary><p>正在读取…</p></details>
      <div class="map-actions"><button id="map-connect">${targetMode?"取消连接":"寻找连接"}</button><button id="map-ask">带到对话 ↗</button></div>
      ${trail.length>1?`<h3>联想路径 · ${trail.length} 个点</h3>
        ${trail.map((m,i)=>go(m,i?describe(trail[i-1].links.get(m)):"起点","step")).join("")}`:""}
      ${n.warnings.length?"<h3>待核对</h3>"+n.warnings.map(([m,r])=>go(m,r)).join(""):""}
      <h3>相邻知识 · ${n.links.size}</h3>
      ${neighbors(n).map(m=>go(m,describe(n.links.get(m)),"next")).join("")||"<p>暂无关联。可在知识列表中添加有意义的共同标签。</p>"}`;
    $("#map-note").ontoggle=async e=>{
      const note=e.target;
      if(!note.open||note.dataset.loaded)return;
      try{
        const r=await fetch("/api/knowledge/"+encodeURIComponent(n.id),{signal:controller.signal});
        if(!r.ok)throw new Error();
        note.querySelector("p").textContent=(await r.json()).content||"无正文";note.dataset.loaded="true";
      }catch{note.querySelector("p").textContent="未能读取原文，重新展开可重试。"}
    };
    $("#map-clear").onclick=()=>choose(null);
    $("#map-save").onclick=saveScore;
    $("#map-connect").onclick=()=>{
      stop();targetMode=!targetMode;topic.value="";
      if(targetMode)trail=[n];
      flyTo(targetMode?[]:trail);
      update();if(targetMode)query.focus();
    };
    $("#map-ask").onclick=()=>{
      const prompt=trail.map((m,i)=>`${i+1}. 《${m.title}》${i?" · "+describe(trail[i-1].links.get(m)):""}`).join("\n");
      const box=$("#chat-input");
      box.value+=(box.value?"\n\n":"")+"请结合以下知识条目的原文，分析它们的联系、分歧与可用场景。区分证据和推测，指出缺失的信息。\n"+prompt;
      switchTab("chat");box.dispatchEvent(new Event("input"));box.focus();
    };
    panel.scrollTop=0;
  }
  function choose(n,route){
    stop();hover=null;results.hidden=true;query.value="";
    if(targetMode&&n&&!route){
      route=path(selected,n,true)||path(selected,n,false);
      if(n===selected){toast("请选择另一个知识点");return}
      if(!route){toast("未找到连接路径，请另选终点");return}
    }
    targetMode=false;selected=n;trail=route||(n?[n]:[]);
    if(n){
      velocityX=velocityY=0;
      query.blur();
      if(topic.value!==n.category)topic.value="";
    }
    flyTo(trail);
    update();
  }
  panel.addEventListener("click",e=>{
    const btn=e.target.closest(".map-link");if(!btn)return;
    const {step,next,select}=btn.dataset;
    const n=nodes[Number(step??next??select)];
    if(step!=null||next!=null&&trail.includes(n))choose(n,trail.slice(0,trail.indexOf(n)+1));
    else if(next!=null&&!targetMode)choose(n,[...trail,n]);
    else choose(n);
  });
  async function saveScore(){
    const field=$("#map-weight"),n=selected,btn=$("#map-save");
    if(!field.reportValidity())return;
    const score=field.valueAsNumber;
    btn.disabled=true;
    try{
      const r=await fetch("/api/knowledge/"+encodeURIComponent(n.id),{method:"PUT",
        headers:{"Content-Type":"application/json"},body:JSON.stringify({importance:score/100}),signal:controller.signal});
      if(!r.ok)throw new Error();
      n.score=n.base=score;n.manual=true;layout();flyTo(trail);update();toast("重要度已更新");
    }catch(e){if(e.name!=="AbortError")toast("未能保存重要度，请重试")}
    finally{btn.disabled=false}
  }
  $("#map-walk").onclick=()=>{
    if(playing){stop();return}
    const seeds=nodes.filter(n=>n.links.size&&(!topic.value||n.category===topic.value));
    if(!seeds.length){toast("当前主题暂无可漫游的关联");return}
    const start=selected?.links.size?selected:seeds[Math.floor(Math.random()*seeds.length)];
    topic.value="";choose(start);
    $("#map-walk").textContent="Ⅱ　停止漫游";
    playing=setInterval(()=>{
      const options=neighbors(selected).filter(m=>!trail.includes(m));
      if(!options.length||trail.length>=5){stop();return}
      selected=options[0];trail.push(selected);flyTo(trail);update();
      if(trail.length>=5)stop();
    },2100);
  };
  function search(){
    const q=query.value.toLowerCase().trim();
    const items=nodes.filter(n=>(!topic.value||topic.value===n.category)&&
      [n.title,n.source,...n.tags].some(s=>s.toLowerCase().includes(q))).sort((a,b)=>Number(b.title.toLowerCase()===q)-Number(a.title.toLowerCase()===q)||b.score-a.score);
    results.innerHTML=items.slice(0,60).map(n=>`<button data-index="${n.i}"><i style="background:${n.color}"></i>${esc(n.title)}<small>${n.score}</small></button>`).join("")||"<p>没有匹配的知识</p>";
    results.hidden=false;
  }
  query.onfocus=query.oninput=search;
  results.onclick=e=>{
    const b=e.target.closest("button");if(b)choose(nodes[Number(b.dataset.index)]);
  };
  query.onkeydown=e=>{if(e.key==="Enter"&&!e.isComposing)results.querySelector("button")?.click()};
  root.addEventListener("pointerdown",e=>{if(!e.target.closest(".map-find"))results.hidden=true});
  root.addEventListener("focusin",e=>{if(!e.target.closest(".map-find"))results.hidden=true});
  topic.onchange=()=>choose(null);
  function rotation(){
    $("#map-rotate").textContent=auto?"Ⅱ":"▷";
    $("#map-rotate").setAttribute("aria-label",auto?"暂停旋转":"继续旋转");request();
  }
  $("#map-rotate").onclick=()=>{
    auto=!auto;velocityX=velocityY=0;rotation();
  };
  function reset(){
    yaw=.35;pitch=.17;topic.value="";topic.onchange();rotation();
  }
  $("#map-mode").onclick=()=>{
    flat=!flat;
    $("#map-mode").textContent=flat?"3D":"2D";
    $("#map-mode").title=flat?"切换三维星图":"切换二维关系图";
    $("#map-rotate").hidden=flat;
    hover=null;flyTo(trail);hint();
  };
  $("#map-fit").onclick=reset;
  $("#map-expand").onclick=()=>document.body.classList.toggle("map-wide");
  $("#map-exit").onclick=close;
  $("#map-guide").onclick=()=>{stop();$("#map-help").showModal()};
  $("#map-help").onclose=request;
  document.addEventListener("keydown",e=>{
    if(root.hidden||e.key!=="Escape"||document.querySelector("dialog[open]"))return;
    if(!results.hidden)results.hidden=true;
    else if(document.body.classList.contains("map-wide"))document.body.classList.remove("map-wide");
    else if(selected)choose(null);
    else close();
  });
  async function open(){
    if(pluginState.kb!==true||isEnt())return;
    toggleFilters(false);closePersonaPanel();closeMergePanel();close();
    root.hidden=false;$("#kb-view").classList.add("mapping");
    const state=$("#map-loading");state.hidden=false;state.textContent="正在整理关联…";
    controller=new AbortController();
    const signal=controller.signal;
    try{
      const r=await fetch("/api/knowledge/graph/map",{signal});
      if(!r.ok)throw new Error();
      const data=await r.json();
      if(signal.aborted)return;
      if(!data.nodes.length){
        state.innerHTML='<p>还没有知识点</p><button id="map-create">写下第一条知识</button>';
        $("#map-create").onclick=()=>{close();openEditor(null)};return;
      }
      state.hidden=true;size();setup(data);
    }catch(e){
      if(!signal.aborted){
        state.innerHTML='星图加载失败　<button id="map-retry">重试</button>';
        $("#map-retry").onclick=open;
      }
    }
  }
  function close(){
    if(root.hidden)return;
    controller?.abort();stop();cancelAnimationFrame(frame);frame=0;
    $("#map-help").close();document.body.classList.remove("map-wide");
    root.hidden=true;$("#kb-view").classList.remove("mapping");
    flight=null;targetMode=false;nodes=[];edges=[];labels=[];trail=[];selected=hover=drag=null;pointers.clear();
    panel.hidden=true;panel.replaceChildren();results.hidden=true;results.replaceChildren();topic.replaceChildren();
    query.value="";$("#map-key").replaceChildren();$("#map-stats").textContent="";
    ctx.clearRect(0,0,W,H);
  }
  return {open,close};
})();
