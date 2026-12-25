const sponsorPage=(()=>{
  const art="<svg viewBox=\"0 0 330 202\" xmlns=\"http://www.w3.org/2000/svg\"><defs>\n<filter id=\"sp-shade\" x=\"-10%\" y=\"-10%\" width=\"120%\" height=\"130%\"><feDropShadow dx=\"0\" dy=\"3\" stdDeviation=\"5\" flood-color=\"#262A56\" flood-opacity=\".035\"/></filter>\n<linearGradient id=\"sp-hero\" x1=\"0\" x2=\"1\" y2=\".3\"><stop stop-color=\"#eef4ff\"/><stop offset=\".45\" stop-color=\"#f2efff\"/><stop offset=\".78\" stop-color=\"#eeedff\"/><stop offset=\"1\" stop-color=\"#ffeffb\"/></linearGradient>\n<linearGradient id=\"sp-shine\" x1=\".15\" y1=\".06\" x2=\".86\" y2=\"1\"><stop stop-color=\"#b5f9ff\"/><stop offset=\".25\" stop-color=\"#7495ff\"/><stop offset=\".53\" stop-color=\"#5540cb\"/><stop offset=\".8\" stop-color=\"#a468f6\"/><stop offset=\"1\" stop-color=\"#ffc6e2\"/></linearGradient>\n<linearGradient id=\"sp-ruby\" x1=\".02\" y1=\".78\" x2=\"1\" y2=\".18\"><stop stop-color=\"#50cadf\"/><stop offset=\".24\" stop-color=\"#527ef5\"/><stop offset=\".49\" stop-color=\"#6355dc\"/><stop offset=\".72\" stop-color=\"#c18bff\"/><stop offset=\"1\" stop-color=\"#ffbce0\"/></linearGradient>\n<linearGradient id=\"sp-light\" x2=\"0\" y2=\"1\"><stop stop-color=\"white\" stop-opacity=\".9\"/><stop offset=\"1\" stop-color=\"white\" stop-opacity=\"0\"/></linearGradient>\n<radialGradient id=\"sp-ball\" cx=\".3\" cy=\".18\" r=\".8\"><stop stop-color=\"white\"/><stop offset=\".5\" stop-color=\"#beceff\"/><stop offset=\"1\" stop-color=\"#8b7ae2\"/></radialGradient>\n<radialGradient id=\"sp-shadow\"><stop stop-color=\"#7550eb\" stop-opacity=\".25\"/><stop offset=\"1\" stop-color=\"#9768ec\" stop-opacity=\"0\"/></radialGradient>\n</defs><ellipse cx=\"163\" cy=\"181\" rx=\"119\" ry=\"14\" fill=\"url(#sp-shadow)\"/>\n<g transform=\"rotate(-11 160 95)\">\n<path fill=\"url(#sp-shine)\" d=\"M165 173C103 126 66 98 71 54C77 0 143 5 165 45C183 12 233 0 251 40C277 94 208 152 165 173ZM165 136C213 96 238 48 216 43C202 39 183 60 165 85C146 59 125 31 108 44C83 63 133 111 165 136Z\" fill-rule=\"evenodd\"/>\n<path fill=\"url(#sp-ruby)\" d=\"M165 173C100 122 70 83 85 43C95 20 126 12 147 27C118 12 97 51 126 87C153 120 183 145 198 146Z\"/>\n<path fill=\"url(#sp-ruby)\" d=\"M114 131C168 108 172 3 230 20C251 27 263 46 254 71C249 43 221 29 201 68C188 92 170 130 144 155Z\"/>\n<path fill=\"url(#sp-light)\" opacity=\".72\" d=\"M114 131C168 108 172 3 230 20C250 27 255 43 255 50C222 2 191 64 170 96Q145 137 128 142Z\"/>\n<path fill=\"url(#sp-shine)\" d=\"M71 54C74 97 142 134 199 145L165 173Q68 101 71 54Z\"/>\n<path d=\"M73 45Q97 -16 165 45M114 131C168 108 172 3 230 20\" fill=\"none\" stroke=\"white\" stroke-width=\"2\" opacity=\".63\"/></g>\n<g transform=\"rotate(-18 156 106)\" fill=\"none\" stroke=\"white\"><path d=\"M32 84C-47 108 34 146 208 138S348 98 277 87\" stroke-width=\"1.9\"/><path d=\"M30 98C-29 127 66 150 208 144S361 100 292 92\" opacity=\".7\"/></g>\n<path id=\"sp-spark\" d=\"M40 42q3 16 15 17q-13 2-15 17q-2-15-15-17q12-1 15-17\" fill=\"#9180fa\"/><use href=\"#sp-spark\" transform=\"translate(238 78) scale(.82)\" fill=\"#c580eb\"/><use href=\"#sp-spark\" transform=\"translate(259 -3) scale(.47)\"/>\n<circle cx=\"54\" cy=\"147\" r=\"10\" fill=\"url(#sp-ball)\"/><circle cx=\"274\" cy=\"75\" r=\"6\" fill=\"url(#sp-ball)\"/></svg>", brands={"抖音": "<svg viewBox=\"0 0 24 24\"><path fill=\"currentColor\" d=\"M16 8.245V15.5a6.5 6.5 0 1 1-5-6.326v3.163a3.5 3.5 0 1 0 2 3.163V2h3a5 5 0 0 0 5 5v3a7.97 7.97 0 0 1-5-1.755\"/></svg>", "视频号": "<svg viewBox=\"0 0 24 24\"><path fill=\"currentColor\" d=\"M19.194 3.181c1.162-.47 2.155-.019 2.672 1.277C23.26 7.944 20 21.133 17.441 21.133c-.828 0-1.657-.688-2.624-1.926a23 23 0 0 1-1.357-1.974c-.374-.6-.742-1.232-1.095-1.87L12 14.69l-.018.032a44 44 0 0 1-1.442 2.511c-.467.75-.922 1.416-1.358 1.974c-.966 1.238-1.795 1.926-2.623 1.926C4 21.133.74 7.943 2.133 4.458C2.651 3.162 3.644 2.71 4.806 3.18c.842.34 1.772 1.156 2.81 2.376A32 32 0 0 1 9.548 8.11a59 59 0 0 1 2.137 3.36l.316.538l.316-.538a62 62 0 0 1 1.696-2.71l.44-.65a32 32 0 0 1 1.931-2.553c1.039-1.22 1.968-2.035 2.81-2.376M4.324 4.353c-.49-.199-.743-.084-1.005.57c-.457 1.145-.265 4.028.413 7.264l.158.724l.174.733c.856 3.46 2.087 6.224 2.495 6.224c.28 0 .889-.506 1.615-1.436c.405-.518.835-1.148 1.28-1.863c.362-.581.72-1.194 1.063-1.816l.415-.767l.348-.671l-.364-.638l-.332-.566a58 58 0 0 0-2.09-3.287a31 31 0 0 0-1.852-2.45c-.916-1.077-1.716-1.778-2.318-2.021m16.356.57c-.261-.654-.514-.769-1.005-.57c-.602.243-1.402.944-2.317 2.02a31 31 0 0 0-1.852 2.45a56 56 0 0 0-1.687 2.615l-.574.962l-.527.915l.181.35l.245.465a43 43 0 0 0 1.401 2.438a22 22 0 0 0 1.28 1.864c.727.93 1.336 1.436 1.616 1.436c.408 0 1.639-2.763 2.494-6.224l.174-.733c.805-3.523 1.063-6.758.571-7.987\"/></svg>", "小红书": "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"1em\" height=\"1em\" viewBox=\"0 0 24 24\"><path fill=\"currentColor\" d=\"M22.405 9.879c.002.016.01.02.07.019h.725a.797.797 0 0 0 .78-.972a.794.794 0 0 0-.884-.618a.795.795 0 0 0-.692.794c0 .101-.002.666.001.777m-11.509 4.808c-.203.001-1.353.004-1.685.003a2.5 2.5 0 0 1-.766-.126a.025.025 0 0 0-.03.014L7.7 16.127a.025.025 0 0 0 .01.032c.111.06.336.124.495.124c.66.01 1.32.002 1.981 0q.017 0 .023-.015l.712-1.545a.025.025 0 0 0-.024-.036zM.477 9.91c-.071 0-.076.002-.076.01l-.01.08c-.027.397-.038.495-.234 3.06c-.012.24-.034.389-.135.607c-.026.057-.033.042.003.112c.046.092.681 1.523.787 1.74c.008.015.011.02.017.02c.008 0 .033-.026.047-.044q.219-.282.371-.606c.306-.635.44-1.325.486-1.706c.014-.11.021-.22.03-.33l.204-2.616l.022-.293c.003-.029 0-.033-.03-.034zm7.203 3.757a1.4 1.4 0 0 1-.135-.607c-.004-.084-.031-.39-.235-3.06a.4.4 0 0 0-.01-.082c-.004-.011-.052-.008-.076-.008h-1.48c-.03.001-.034.005-.03.034l.021.293q.114 1.473.233 2.946c.05.4.186 1.085.487 1.706c.103.215.223.419.37.606c.015.018.037.051.048.049c.02-.003.742-1.642.804-1.765c.036-.07.03-.055.003-.112m3.861-.913h-.872a.126.126 0 0 1-.116-.178l1.178-2.625a.025.025 0 0 0-.023-.035l-1.318-.003a.148.148 0 0 1-.135-.21l.876-1.954a.025.025 0 0 0-.023-.035h-1.56q-.017 0-.024.015l-.926 2.068c-.085.169-.314.634-.399.938a.5.5 0 0 0-.02.191a.46.46 0 0 0 .23.378a1 1 0 0 0 .46.119h.59c.041 0-.688 1.482-.834 1.972a.5.5 0 0 0-.023.172a.47.47 0 0 0 .23.398c.15.092.342.12.475.12l1.66-.001q.017 0 .023-.015l.575-1.28a.025.025 0 0 0-.024-.035m-6.93-4.937H3.1a.032.032 0 0 0-.034.033c0 1.048-.01 2.795-.01 6.829c0 .288-.269.262-.28.262h-.74c-.04.001-.044.004-.04.047c.001.037.465 1.064.555 1.263c.01.02.03.033.051.033c.157.003.767.009.938-.014c.153-.02.3-.06.438-.132c.3-.156.49-.419.595-.765c.052-.172.075-.353.075-.533q.003-3.495-.007-6.991a.03.03 0 0 0-.032-.032zm11.784 6.896q-.002-.02-.024-.022h-1.465c-.048-.001-.049-.002-.05-.049v-4.66c0-.072-.005-.07.07-.07h.863c.08 0 .075.004.075-.074V8.393c0-.082.006-.076-.08-.076h-3.5c-.064 0-.075-.006-.075.073v1.445c0 .083-.006.077.08.077h.854c.075 0 .07-.004.07.07v4.624c0 .095.008.084-.085.084c-.37 0-1.11-.002-1.304 0c-.048.001-.06.03-.06.03l-.697 1.519s-.014.025-.008.036s.013.008.058.008q2.622.003 5.243.002c.03-.001.034-.006.035-.033zm4.177-3.43q0 .021-.02.024c-.346.006-.692.004-1.037.004q-.021-.003-.022-.024q-.006-.651-.01-1.303c0-.072-.006-.071.07-.07l.733-.003c.041 0 .081.002.12.015c.093.025.16.107.165.204c.006.431.002 1.153.001 1.153m2.67.244a1.95 1.95 0 0 0-.883-.222h-.18c-.04-.001-.04-.003-.042-.04V10.21q.001-.198-.025-.394a1.8 1.8 0 0 0-.153-.53a1.53 1.53 0 0 0-.677-.71a2.2 2.2 0 0 0-1-.258c-.153-.003-.567 0-.72 0c-.07 0-.068.004-.068-.065V7.76c0-.031-.01-.041-.046-.039H17.93s-.016 0-.023.007q-.008.008-.008.023v.546c-.008.036-.057.015-.082.022h-.95c-.022.002-.028.008-.03.032v1.481c0 .09-.004.082.082.082h.913c.082 0 .072.128.072.128v1.148s.003.117-.06.117h-1.482c-.068 0-.06.082-.06.082v1.445s-.01.068.064.068h1.457c.082 0 .076-.006.076.079v3.225c0 .088-.007.081.082.081h1.43c.09 0 .082.007.082-.08v-3.27c0-.029.006-.035.033-.035l2.323-.003a.7.7 0 0 1 .28.061a.46.46 0 0 1 .274.407c.008.395.003.79.003 1.185c0 .259-.107.367-.33.367h-1.218c-.023.002-.029.008-.028.033q.276.655.57 1.303a.05.05 0 0 0 .04.026c.17.005.34.002.51.003c.15-.002.517.004.666-.01a2 2 0 0 0 .408-.075c.59-.18.975-.698.976-1.313v-1.981q.001-.191-.034-.38c0 .078-.029-.641-.724-.998\"/></svg>", "哔哩哔哩": "<svg viewBox=\"0 0 24 24\"><path fill=\"currentColor\" d=\"M18.223 3.086a1.25 1.25 0 0 1 0 1.768L17.08 5.996h1.17A3.75 3.75 0 0 1 22 9.747v7.5a3.75 3.75 0 0 1-3.75 3.75H5.75A3.75 3.75 0 0 1 2 17.247v-7.5a3.75 3.75 0 0 1 3.75-3.75h1.166L5.775 4.855a1.25 1.25 0 0 1 1.767-1.768l2.652 2.652q.119.119.198.257h3.213q.08-.14.199-.258l2.651-2.652a1.25 1.25 0 0 1 1.768 0m.027 5.42H5.75a1.25 1.25 0 0 0-1.247 1.157l-.003.094v7.5c0 .659.51 1.198 1.157 1.246l.093.004h12.5a1.25 1.25 0 0 0 1.247-1.157l.003-.093v-7.5c0-.69-.56-1.25-1.25-1.25m-10 2.5c.69 0 1.25.56 1.25 1.25v1.25a1.25 1.25 0 1 1-2.5 0v-1.25c0-.69.56-1.25 1.25-1.25m7.5 0c.69 0 1.25.56 1.25 1.25v1.25a1.25 1.25 0 1 1-2.5 0v-1.25c0-.69.56-1.25 1.25-1.25\"/></svg>", "GitHub": "<svg viewBox=\"0 0 24 24\"><path fill=\"currentColor\" d=\"M12.001 2c-5.525 0-10 4.475-10 10a9.99 9.99 0 0 0 6.837 9.488c.5.087.688-.213.688-.476c0-.237-.013-1.024-.013-1.862c-2.512.463-3.162-.612-3.362-1.175c-.113-.288-.6-1.175-1.025-1.413c-.35-.187-.85-.65-.013-.662c.788-.013 1.35.725 1.538 1.025c.9 1.512 2.337 1.087 2.912.825c.088-.65.35-1.087.638-1.337c-2.225-.25-4.55-1.113-4.55-4.938c0-1.088.387-1.987 1.025-2.687c-.1-.25-.45-1.275.1-2.65c0 0 .837-.263 2.75 1.024a9.3 9.3 0 0 1 2.5-.337c.85 0 1.7.112 2.5.337c1.913-1.3 2.75-1.024 2.75-1.024c.55 1.375.2 2.4.1 2.65c.637.7 1.025 1.587 1.025 2.687c0 3.838-2.337 4.688-4.562 4.938c.362.312.675.912.675 1.85c0 1.337-.013 2.412-.013 2.75c0 .262.188.574.688.474A10.02 10.02 0 0 0 22 12c0-5.525-4.475-10-10-10\"/></svg>"}, icons={"users": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\"><path d=\"M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M16 3.128a4 4 0 0 1 0 7.744M22 21v-2a4 4 0 0 0-3-3.87\"/><circle cx=\"9\" cy=\"7\" r=\"4\"/></g>", "heart": "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M2 9.5a5.5 5.5 0 0 1 9.591-3.676a.56.56 0 0 0 .818 0A5.49 5.49 0 0 1 22 9.5c0 2.29-1.5 4-3 5.5l-5.492 5.313a2 2 0 0 1-3 .019L5 15c-1.5-1.5-3-3.2-3-5.5\"/>", "copy": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\"><rect width=\"14\" height=\"14\" x=\"8\" y=\"8\" rx=\"2\" ry=\"2\"/><path d=\"M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2\"/></g>", "hourglass": "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M5 22h14M5 2h14m-2 20v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2\"/>", "maximize-2": "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M15 3h6v6m0-6l-7 7M3 21l7-7m-1 7H3v-6\"/>", "upload": "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M12 3v12m5-7l-5-5l-5 5m14 7v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4\"/>", "sparkles": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\"><path d=\"M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594zM20 2v4m2-2h-4\"/><circle cx=\"4\" cy=\"20\" r=\"2\"/></g>", "calendar-clock": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\"><path d=\"M16 2v3m1 10.5v1.7l1 .625m3-8.889V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3.935M3 9h9.873M8 2v3\"/><circle cx=\"17\" cy=\"17\" r=\"5\"/></g>", "cloud-upload": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\"><path d=\"M12 13v8m-7-4.25A7 7 0 1 1 15.71 9h1.79a4.5 4.5 0 0 1 1.5 8.742\"/><path d=\"m9 16l3-3l3 3\"/></g>", "eye": "<g fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\"><path d=\"M2.062 12.348a1 1 0 0 1 0-.696a10.75 10.75 0 0 1 19.876 0a1 1 0 0 1 0 .696a10.75 10.75 0 0 1-19.876 0\"/><circle cx=\"12\" cy=\"12\" r=\"3\"/></g>", "check": "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M20 6L9 17l-5-5\"/>", "bell": "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"M10.268 21a2 2 0 0 0 3.464 0m-10.47-5.674A1 1 0 0 0 4 17h16a1 1 0 0 0 .74-1.673C19.41 13.956 18 12.499 18 8A6 6 0 0 0 6 8c0 4.499-1.411 5.956-2.738 7.326\"/>", "chevron-down": "<path fill=\"none\" stroke=\"currentColor\" stroke-linecap=\"round\" stroke-linejoin=\"round\" stroke-width=\"2\" d=\"m6 9l6 6l6-6\"/>", "wechat-fill": "<path fill=\"currentColor\" d=\"M18.575 13.711a.91.91 0 0 0 .898-.898a.895.895 0 0 0-.898-.898a.894.894 0 0 0-.898.898c0 .5.4.898.898.898m-4.425 0a.91.91 0 0 0 .898-.898c0-.498-.4-.898-.898-.898a.894.894 0 0 0-.898.898c0 .5.399.898.898.898m6.567 5.04a.35.35 0 0 0-.172.37c0 .048 0 .098.025.147c.098.417.294 1.081.294 1.106c0 .073.025.122.025.172a.22.22 0 0 1-.221.22c-.05 0-.074-.024-.123-.048l-1.449-.836a.8.8 0 0 0-.344-.098c-.073 0-.147 0-.196.024c-.688.197-1.4.295-2.161.295c-3.66 0-6.607-2.457-6.607-5.505s2.947-5.505 6.607-5.505c3.659 0 6.606 2.458 6.606 5.505c0 1.647-.884 3.146-2.284 4.154M16.674 8.099a9 9 0 0 0-.28-.005c-4.174 0-7.606 2.86-7.606 6.505c0 .554.08 1.09.228 1.6h-.089a10 10 0 0 1-2.584-.368c-.074-.025-.148-.025-.222-.025a.83.83 0 0 0-.419.123l-1.747 1.005a.35.35 0 0 1-.148.05a.273.273 0 0 1-.27-.27c0-.074.024-.123.049-.197c.024-.024.246-.834.369-1.324c0-.05.024-.123.024-.172a.56.56 0 0 0-.221-.441C2.059 13.376 1 11.586 1 9.599C1.001 5.944 4.571 3 8.951 3c3.765 0 6.93 2.169 7.723 5.098m-5.154.418c.573 0 1.026-.477 1.026-1.026c0-.573-.453-1.026-1.026-1.026s-1.026.453-1.026 1.026s.453 1.026 1.026 1.026m-5.26 0c.573 0 1.027-.477 1.027-1.026c0-.573-.454-1.026-1.027-1.026c-.572 0-1.026.453-1.026 1.026s.454 1.026 1.026 1.026\"/>"};
  const mark=name=>'<svg aria-hidden="true" viewBox="0 0 24 24">'+icons[name]+'</svg>';
  const names=['personal','group','qq'], labels=['个人微信','微信群聊','QQ 群聊'];
  const date=ts=>new Date(ts*1000).toLocaleDateString('zh-CN',{timeZone:'Asia/Shanghai',month:'long',day:'numeric'});
  const freshFor=5*60*1000, retryAfter=30000;
  let timer,selected=0,request=null,refreshAt=0,checkExpiry=null,shown=null;
  function render(root,d,preview=false){
    const expired=()=>Date.now()>=d.expires*1000||!d.images.group;
    const choose=slot=>{root.querySelectorAll('[data-slot]').forEach(el=>el.setAttribute('aria-selected',el.dataset.slot===slot))};
    if(!d.visible&&!preview){root.textContent='赞助页暂未开放';return}
    const text=(tag,value)=>{root.querySelector(tag).textContent=value};
    root.innerHTML=`<div class="sp-page">
      <h1>赞助与交流</h1>
      <div class="sp-offline" hidden>本地赞助资料暂时无法读取</div>
      <div class="sp-hero"><div class="sp-art">${art}</div>
        <div class="sp-head"><h2></h2><button title="复制微信号">${mark('wechat-fill')}<b></b>${mark('copy')}</button></div>
        <strong></strong><div class="sp-bio"></div>
      </div>
      <div class="sp-grid"><div class="sp-card sp-support">
        <h3>${mark('heart')}支持项目<button class="sp-full">${mark('maximize-2')} 查看原图</button></h3>
        <p class="sp-note"></p><button class="sp-poster"><img alt="赞助码原图"></button>
        <small><span>请使用支付宝或微信扫描对应的赞赏码</span><span>点开原图后，可长按保存到相册</span></small>
      </div><div class="sp-card sp-contacts"><h3>${mark('users')}联系与入群<small>点击二维码可放大</small></h3>
        <div class="sp-tabs"></div><div class="sp-codes"></div></div>
      <div class="sp-card sp-social"><h3>在这些平台关注我</h3><div></div></div></div></div>`;
    const find=s=>root.querySelector(s);
    find('.sp-offline').hidden=!d.offline;
    text('h2',d.name);text('.sp-head b',d.wechat);
    const [first,...rest]=d.bio.split('\n');
    text('.sp-hero strong',first);text('.sp-bio',rest.join('\n'));text('.sp-note',d.note);
    find('.sp-head button').onclick=async()=>{
      let ok=false;
      try{await navigator.clipboard.writeText(d.wechat);ok=true}catch{
        const input=document.createElement('textarea');input.value=d.wechat;root.append(input);input.select();
        try{ok=document.execCommand('copy')}finally{input.remove()}
      }
      if(!ok)return window.prompt('请复制微信号',d.wechat);
      const b=find('.sp-head b');b.textContent='已复制';setTimeout(()=>b.textContent=d.wechat,1400);
    };
    function zoom(slot,alt){
      if(slot==='group'&&expired())return;
      const modal=document.createElement('dialog');modal.className='sp-zoom';modal.dataset.image=slot;
      modal.innerHTML='<button aria-label="关闭">×</button><img>';
      const img=modal.querySelector('img');img.alt=alt;img.src=d.images[slot];
      modal.onclick=()=>modal.close();modal.onclose=()=>modal.remove();root.append(modal);modal.showModal();
    }
    find('.sp-poster img').src=d.images.poster;
    find('.sp-full').onclick=find('.sp-poster').onclick=()=>zoom('poster','赞助码');
    function contacts(){
      find('.sp-codes').replaceChildren();find('.sp-tabs').replaceChildren();
      names.forEach((slot,i)=>{
        const tab=document.createElement('button');tab.dataset.slot=slot;tab.textContent=labels[i];
        tab.onclick=()=>{selected=i;choose(slot)};find('.sp-tabs').append(tab);
        const el=document.createElement('div');el.dataset.slot=slot;
        const stale=i===1&&expired();
        el.innerHTML=(stale?'<div class="sp-expired">'+mark('hourglass')+'群码已过期<small>请使用其他联系方式</small></div>':'<button><img></button>')+'<b>'+labels[i]+'</b><small></small>';
        if(!stale){
          const img=el.querySelector('img');img.src=d.images[slot];img.alt=labels[i]+'二维码';
          el.querySelector('button').onclick=()=>zoom(slot,img.alt);
        }
        el.lastElementChild.textContent=[d.wechat,stale?'可先加个人微信，或加入 QQ 群':date(d.expires)+'前有效','使用 QQ 扫码'][i];
        find('.sp-codes').append(el);
      });choose(names[selected]);
    }
    contacts();
    if(!preview){
      checkExpiry=()=>{
        clearTimeout(timer);
        if(!d.images.group)return;
        if(expired()){
          find('dialog[data-image="group"]')?.close();
          delete d.images.group;
          contacts();
        }else timer=setTimeout(checkExpiry,Math.min(60000,d.expires*1000-Date.now()+20));
      };
      checkExpiry();
    }
    const links=find('.sp-social div');
    for(const [key,svg] of Object.entries(brands)){
      const url=d.links[key];if(!url||!/^https:\/\//i.test(url))continue;
      const a=document.createElement('a');a.dataset.brand=key;a.href=url;a.target='_blank';a.rel='noopener noreferrer';
      a.innerHTML='<span>'+svg+'</span>'+key+' ↗';links.append(a)
    }
    if(!links.childElementCount)find('.sp-social').hidden=true;
  }
  function reset(){
    request?.abort();request=null;
    clearTimeout(timer);checkExpiry=null;shown=null;refreshAt=0;selected=0;
    document.getElementById('sponsor-view')?.replaceChildren();
  }
  async function open(){
    const root=document.getElementById('sponsor-view');
    // 切换栏目时保留页面和放大前的选择，群码按独立的有效期处理。
    checkExpiry?.();
    if(request||Date.now()<refreshAt)return;
    const active=request=new AbortController();
    if(!shown)root.textContent='正在读取本地赞助资料…';
    try{
      const r=await fetch('/api/sponsor',{cache:'no-store',signal:active.signal});
      if(!r.ok)throw Error();
      const d=await r.json();
      if(request!==active)return;
      if(!shown||d.version==null||shown.version!==d.version||shown.visible!==d.visible||
          !!shown.images?.group!==!!d.images?.group){
        clearTimeout(timer);checkExpiry=null;
        render(root,d);shown=d;
      }
      const hint=root.querySelector('.sp-offline');
      if(hint)hint.hidden=!d.offline;
      refreshAt=Date.now()+(d.offline?retryAfter:freshFor);
    }catch{
      if(request!==active)return;
      if(shown){
        const hint=root.querySelector('.sp-offline');
        if(hint)hint.hidden=false;
        refreshAt=Date.now()+retryAfter;
        return;
      }
      root.innerHTML='<div class="sp-offline">无法读取本地赞助资料。 <button>重试</button></div>';root.querySelector('button').onclick=open;
    }finally{
      if(request===active)request=null;
    }
  }
  return {render,open,reset,brands,mark};
})();
