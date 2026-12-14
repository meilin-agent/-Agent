"""监控页 HTML（单文件，无外部依赖）。"""

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>客服 Agent 监控台</title>
<style>
  :root{--bg:#0f1115;--panel:#171a21;--line:#252a34;--txt:#e6e9ef;
        --dim:#8b93a3;--ok:#3fb950;--warn:#d29922;--err:#f85149;--accent:#4493f8}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--txt);
       font:14px/1.55 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
  header{display:flex;align-items:center;gap:12px;padding:13px 20px;
         border-bottom:1px solid var(--line);background:var(--panel);
         position:sticky;top:0;z-index:10}
  h1{font-size:15px;margin:0;font-weight:600}
  .dot{width:9px;height:9px;border-radius:50%;background:var(--dim);display:inline-block}
  .dot.alive{background:var(--ok);box-shadow:0 0 8px var(--ok)}
  .dot.stale{background:var(--warn)}
  .dot.dead{background:var(--err)}
  .muted{color:var(--dim);font-size:12px}
  main{padding:18px 20px;max-width:1280px;margin:0 auto}
  .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(148px,1fr));
         gap:12px;margin-bottom:16px}
  .card{background:var(--panel);border:1px solid var(--line);border-radius:8px;
        padding:12px 14px}
  .card .k{color:var(--dim);font-size:11px;letter-spacing:.05em}
  .card .v{font-size:21px;font-weight:600;margin-top:3px;
           font-variant-numeric:tabular-nums}
  .card .s{color:var(--dim);font-size:11px;margin-top:2px}
  section{background:var(--panel);border:1px solid var(--line);border-radius:8px;
          margin-bottom:16px;overflow:hidden}
  section>h2{font-size:12px;margin:0;padding:10px 14px;
             border-bottom:1px solid var(--line);color:var(--dim);
             font-weight:600;letter-spacing:.05em}
  table{width:100%;border-collapse:collapse;font-size:13px}
  th,td{padding:8px 14px;text-align:left;border-bottom:1px solid var(--line);
        vertical-align:top}
  th{color:var(--dim);font-weight:500;font-size:11px;letter-spacing:.04em}
  tr:last-child td{border-bottom:none}
  tbody tr:hover{background:#1b1f27}
  .tag{display:inline-block;padding:1px 7px;border-radius:20px;font-size:11px;
       border:1px solid transparent;white-space:nowrap}
  .t-reply{background:rgba(63,185,80,.15);color:var(--ok);border-color:rgba(63,185,80,.3)}
  .t-handoff{background:rgba(210,153,34,.15);color:var(--warn);border-color:rgba(210,153,34,.3)}
  .t-skip{background:rgba(139,147,163,.13);color:var(--dim);border-color:var(--line)}
  .t-error{background:rgba(248,81,73,.15);color:var(--err);border-color:rgba(248,81,73,.3)}
  .t-start,.t-stop,.t-takeover{background:rgba(68,147,248,.13);color:var(--accent);
       border-color:rgba(68,147,248,.3)}
  .bar{height:5px;background:var(--line);border-radius:3px;overflow:hidden;margin-top:5px}
  .bar>i{display:block;height:100%;background:var(--accent)}
  .empty{padding:22px 14px;color:var(--dim);text-align:center;font-size:13px}
  .mono{font-variant-numeric:tabular-nums;font-family:ui-monospace,Consolas,monospace}
</style>
</head>
<body>
<header>
  <span class="dot" id="dot"></span>
  <h1>客服 Agent 监控台</h1>
  <span class="muted" id="status">连接中…</span>
  <span style="flex:1"></span>
  <span class="muted" id="clock"></span>
</header>
<main>
  <div class="cards" id="cards"></div>
  <section><h2>实时事件流</h2><div id="events"><div class="empty">暂无事件</div></div></section>
  <section><h2>轮询心跳（最近 40 轮）</h2><div id="beats"><div class="empty">暂无心跳</div></div></section>
</main>
<script>
const $=id=>document.getElementById(id);
const fmtTime=ts=>new Date(ts*1000).toLocaleTimeString('zh-CN',{hour12:false});
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function card(k,v,s){return `<div class="card"><div class="k">${k}</div>`+
  `<div class="v">${v}</div>`+(s?`<div class="s">${s}</div>`:'')+`</div>`;}
function renderCards(d){
  const hb=d.heartbeat||{},m=d.metrics||{};
  const age=hb.ts?(Date.now()/1000-hb.ts):null;
  let h='';
  h+=card('运行状态',d.alive?'运行中':(hb.ts?'已停止':'未启动'),
          age!==null?`最后心跳 ${age.toFixed(0)}s 前`:'无记录');
  h+=card('轮次',hb.cycle??'—',`本轮 ${Math.round(hb.duration_ms||0)}ms`);
  h+=card('已回复',m.replied??0,`转人工 ${m.handoff??0}`);
  h+=card('错误',m.errors??0,m.errors>0?'需要关注':'正常');
  h+=card('首响 P50',m.frt_p50!=null?m.frt_p50.toFixed(1)+'s':'—','来自真实会话');
  h+=card('自助解决率',m.self_resolved!=null?(m.self_resolved*100).toFixed(1)+'%':'—',
          m.handoff_rate!=null?`转人工 ${(m.handoff_rate*100).toFixed(1)}%`:'');
  const mt = m.methods || {};
  const mtxt = Object.entries(mt).map(([k,v])=>`${k} ${v}`).join(' · ') || '—';
  h+=card('生成方式', mt.llm ? 'LLM' : (Object.keys(mt).length?'抽取式':'—'), mtxt);
  $('cards').innerHTML=h;
}
function renderEvents(rows){
  if(!rows.length){$('events').innerHTML='<div class="empty">暂无事件</div>';return;}
  let h='<table><thead><tr><th>时间</th><th>类型</th><th>会话</th><th>详情</th></tr></thead><tbody>';
  for(const r of rows){
    h+=`<tr><td class="mono muted">${fmtTime(r.ts)}</td>`+
       `<td><span class="tag t-${esc(r.kind)}">${esc(r.kind)}</span></td>`+
       `<td class="mono muted">${esc(r.conv_id||'—')}</td>`+
       `<td>${esc(r.detail)}</td></tr>`;
  }
  $('events').innerHTML=h+'</tbody></table>';
}
function renderBeats(rows){
  if(!rows.length){$('beats').innerHTML='<div class="empty">暂无心跳</div>';return;}
  const max=Math.max(1,...rows.map(r=>r.duration_ms||1));
  let h='<table><thead><tr><th>时间</th><th>轮次</th><th>扫描</th><th>新消息</th>'+
        '<th>回复</th><th>转人工</th><th>错误</th><th>耗时</th></tr></thead><tbody>';
  for(const r of [...rows].reverse()){
    h+=`<tr><td class="mono muted">${fmtTime(r.ts)}</td>`+
       `<td class="mono">${r.cycle}</td><td class="mono">${r.scanned}</td>`+
       `<td class="mono">${r.new_msgs}</td><td class="mono">${r.replied}</td>`+
       `<td class="mono">${r.handoff}</td>`+
       `<td class="mono" style="color:${r.errors?'var(--err)':'inherit'}">${r.errors}</td>`+
       `<td><span class="mono">${Math.round(r.duration_ms)}ms</span>`+
       `<div class="bar"><i style="width:${Math.min(100,r.duration_ms/max*100)}%"></i></div></td></tr>`;
  }
  $('beats').innerHTML=h+'</tbody></table>';
}
async function tick(){
  try{
    const d=await (await fetch('/api/state')).json();
    const hb=d.heartbeat||{};
    const age=hb.ts?Date.now()/1000-hb.ts:null;
    $('dot').className='dot '+(d.alive?'alive':(hb.ts?'stale':'dead'));
    $('status').textContent=d.alive
      ?`运行中 · 第 ${hb.cycle} 轮 · ${age.toFixed(0)}s 前心跳`
      :(hb.ts?`已停止 · 最后心跳 ${age.toFixed(0)}s 前`:'未启动');
    renderCards(d);renderEvents(d.events||[]);renderBeats(d.heartbeats||[]);
  }catch(e){
    $('dot').className='dot dead';$('status').textContent='监控服务异常: '+e.message;
  }
  $('clock').textContent=new Date().toLocaleString('zh-CN',{hour12:false});
}
tick();setInterval(tick,2000);
</script>
</body>
</html>
"""
