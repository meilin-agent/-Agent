"""桌面客户端主页面。"""

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>客服 Agent 控制台</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--line:#252a34;--txt:#e6e9ef;--dim:#8b93a3;
      --ok:#3fb950;--warn:#d29922;--err:#f85149;--accent:#4493f8;--side:#12151b}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);
     font:13px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.layout{display:flex;height:100vh;overflow:hidden}

/* 侧栏 */
.side{width:190px;background:var(--side);border-right:1px solid var(--line);
      display:flex;flex-direction:column;flex-shrink:0}

.brand{padding:16px 16px 12px;font-size:14px;font-weight:600;letter-spacing:.02em;
       border-bottom:1px solid var(--line)}
.brand small{display:block;color:var(--dim);font-size:11px;font-weight:400;margin-top:2px}
.nav{padding:8px 0;flex:1;overflow-y:auto}
.nav a{display:flex;align-items:center;gap:9px;padding:9px 16px;color:var(--dim);
       text-decoration:none;font-size:13px;border-left:2px solid transparent}
.nav a:hover{background:#1a1e26;color:var(--txt)}
.nav a.on{background:#1b2029;color:var(--txt);border-left-color:var(--accent)}
.nav .ico{width:15px;text-align:center;opacity:.8}
.side-foot{padding:10px 16px;border-top:1px solid var(--line);
           color:var(--dim);font-size:11px}

/* 主区 */
.main{flex:1;overflow-y:auto;padding:18px 22px}
.page{display:none}
.page.on{display:block}
h1{font-size:17px;margin:0 0 14px;font-weight:600}
h2{font-size:13px;margin:20px 0 10px;color:var(--dim);font-weight:600;
   letter-spacing:.04em}

/* 卡片 */
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));
       gap:10px;margin-bottom:16px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:7px;
      padding:11px 13px}
.card .k{color:var(--dim);font-size:11px}
.card .v{font-size:20px;font-weight:600;margin-top:2px;
         font-variant-numeric:tabular-nums}
.card .s{color:var(--dim);font-size:11px}

/* 表格 */
table{width:100%;border-collapse:collapse;font-size:12.5px;
      background:var(--panel);border:1px solid var(--line);border-radius:7px;
      overflow:hidden}
th,td{padding:8px 11px;text-align:left;border-bottom:1px solid var(--line);
      vertical-align:top}
th{color:var(--dim);font-weight:500;font-size:11px;background:#141821}
tr:last-child td{border-bottom:none}
tbody tr:hover{background:#1b1f27}

/* 标签 */
.tag{display:inline-block;padding:1px 7px;border-radius:20px;font-size:11px;
     border:1px solid transparent;white-space:nowrap}
.t-reply{background:rgba(63,185,80,.15);color:var(--ok);border-color:rgba(63,185,80,.3)}
.t-handoff{background:rgba(210,153,34,.15);color:var(--warn);border-color:rgba(210,153,34,.3)}
.t-skip,.t-start,.t-stop,.t-takeover{background:rgba(139,147,163,.13);color:var(--dim);border-color:var(--line)}
.t-error{background:rgba(248,81,73,.15);color:var(--err);border-color:rgba(248,81,73,.3)}

/* 表单 */
textarea,input,select{background:#0b0d11;border:1px solid var(--line);color:var(--txt);
  border-radius:6px;padding:8px 10px;font:inherit;width:100%;outline:none}
textarea:focus,input:focus,select:focus{border-color:var(--accent)}
textarea{resize:vertical;min-height:120px;font-family:ui-monospace,Consolas,monospace;
         font-size:12px;line-height:1.55}
label{display:block;color:var(--dim);font-size:11px;margin:10px 0 4px}
button{background:var(--accent);color:#fff;border:none;border-radius:6px;
       padding:7px 14px;font:inherit;cursor:pointer}
button:hover{filter:brightness(1.1)}
button.ghost{background:transparent;border:1px solid var(--line);color:var(--dim)}
button.ghost:hover{color:var(--txt);border-color:var(--dim)}
button.danger{background:transparent;border:1px solid rgba(248,81,73,.4);color:var(--err)}
.row{display:flex;gap:10px;align-items:flex-end}
.row>*{flex:1}
.row>button{flex:0 0 auto}
.muted{color:var(--dim);font-size:11.5px}
.empty{padding:26px;text-align:center;color:var(--dim)}
.mono{font-family:ui-monospace,Consolas,monospace;font-variant-numeric:tabular-nums}
.bar{height:5px;background:var(--line);border-radius:3px;overflow:hidden;margin-top:4px}
.bar>i{display:block;height:100%;background:var(--accent)}
pre{background:#0b0d11;border:1px solid var(--line);border-radius:6px;
    padding:11px;overflow:auto;font-size:12px;line-height:1.5;max-height:340px}
.msg{padding:7px 10px;border-radius:6px;margin-bottom:6px;max-width:78%;font-size:12.5px}
.msg.user{background:#1e2631;border:1px solid #2a3646}
.msg.agent{background:#152a1c;border:1px solid #1f4429;margin-left:auto}
.msg.human{background:#2a2416;border:1px solid #4a3d1c;margin-left:auto}
.msg .who{font-size:10.5px;color:var(--dim);margin-bottom:2px}
.toast{position:fixed;right:18px;bottom:18px;background:#1e2430;border:1px solid var(--line);
       padding:10px 15px;border-radius:7px;font-size:12.5px;opacity:0;
       transition:opacity .2s;pointer-events:none;z-index:99}
.toast.on{opacity:1}
.kv{display:grid;grid-template-columns:88px 1fr;gap:5px 12px;font-size:12.5px}
.kv .k{color:var(--dim)}
#kb-drop.on{border-color:var(--accent);background:#182030}
.up-item{display:flex;align-items:center;gap:10px;padding:9px 12px;
         background:var(--panel);border:1px solid var(--line);
         border-radius:7px;margin-bottom:6px;font-size:12.5px}
.up-item .nm{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.up-item .st{font-size:11.5px;white-space:nowrap}
/* ---------- 紧凑/悬挂小窗布局 ----------
   两个触发条件共用一个规则集：
   1) @media 窄窗自动触发（pywebview 小窗 420~460px）
   2) body.force-compact 手动触发（大窗也想紧凑时）
   必须放在样式表末尾，否则会被前面 .side/.brand 的定义覆盖。 */
@media (max-width:740px){
  .layout{flex-direction:column}
  .side{width:100%;flex-direction:row;border-right:none;
        border-bottom:1px solid var(--line);align-items:stretch}
  .brand{display:none}
  .nav{display:flex;flex:1;overflow-x:auto;overflow-y:hidden;padding:0;
       scrollbar-width:none;scroll-behavior:smooth}
  .nav::-webkit-scrollbar{display:none}
  .nav a{flex-direction:column;gap:2px;padding:7px 9px;border-left:none;
         border-bottom:2px solid transparent;font-size:11px;white-space:nowrap}
  .nav a.on{border-bottom-color:var(--accent);background:transparent}
  .nav .ico{width:auto;font-size:14px}
  .side-foot{display:none}
  .main{padding:12px}
  .cards{grid-template-columns:repeat(auto-fit,minmax(104px,1fr));gap:8px}
  .card .v{font-size:17px}
  table{min-width:0}
  .kv{grid-template-columns:76px 1fr}
  #win-ctl{display:flex !important}
}
body.force-compact .layout{flex-direction:column}
body.force-compact .side{width:100%;flex-direction:row;border-right:none;
      border-bottom:1px solid var(--line);align-items:stretch}
body.force-compact .brand{display:none}
body.force-compact .nav{display:flex;flex:1;overflow-x:auto;overflow-y:hidden;
      padding:0;scrollbar-width:none}
body.force-compact .nav::-webkit-scrollbar{display:none}
body.force-compact .nav a{flex-direction:column;gap:2px;padding:7px 9px;
      border-left:none;border-bottom:2px solid transparent;font-size:11px;
      white-space:nowrap}
body.force-compact .nav a.on{border-bottom-color:var(--accent);background:transparent}
body.force-compact .side-foot{display:none}
body.force-compact .main{padding:12px}
body.force-compact .cards{grid-template-columns:repeat(auto-fit,minmax(160px,1fr))}
</style>
</head>
<body>
<div class="layout">
  <aside class="side">
    <div class="brand">客服 Agent<small>控制台</small></div>
    <nav class="nav">
      <a href="#monitor" data-page="monitor" class="on"><span class="ico">◉</span>监控台</a>
      <a href="#outbox" data-page="outbox"><span class="ico">✓</span>待确认<b id="nav-outbox-badge" style="display:none;margin-left:6px;background:var(--warn);color:#000;border-radius:9px;padding:0 6px;font-size:11px"></b></a>
      <a href="#catalog" data-page="catalog"><span class="ico">▦</span>商品库</a>
      <a href="#kb" data-page="kb"><span class="ico">▤</span>知识库</a>
      <a href="#sandbox" data-page="sandbox"><span class="ico">⌕</span>测试沙盒</a>
      <a href="#conv" data-page="conv"><span class="ico">✉</span>会话记录</a>
      <a href="#guard" data-page="guard"><span class="ico">⚠</span>合规规则</a>
      <a href="#settings" data-page="settings"><span class="ico">⚙</span>设置</a>
      <a href="#about" data-page="about"><span class="ico">?</span>关于</a>
    </nav>
    <div class="side-foot" id="foot">连接中…</div>
    <!-- 只在小窗/桌面壳里显示的窗口控制条。
         浏览器直接打开时也可见，方便手动切紧凑模式。 -->
    <div id="win-ctl" style="display:none;position:fixed;top:6px;right:8px;z-index:99;
         gap:6px;align-items:center;font-size:11px">
      <span id="win-pin" title="保持窗口始终在最前（悬挂小窗）"
            onclick="togglePin()"
            style="cursor:pointer;background:#1c2028;border:1px solid var(--line);
                   border-radius:12px;padding:2px 9px;color:var(--dim);
                   user-select:none">📌 置顶</span>
      <span id="win-compact" title="切换紧凑布局"
            onclick="toggleCompact()"
            style="cursor:pointer;background:#1c2028;border:1px solid var(--line);
                   border-radius:12px;padding:2px 9px;color:var(--dim);
                   user-select:none">⇔ 紧凑</span>
    </div>
  </aside>

  <main class="main">
    <div class="page on" id="page-monitor">
      <h1>监控台</h1>
      <div class="cards" id="cards"></div>
      <h2>实时事件</h2>
      <div id="events"></div>
      <h2>轮询心跳</h2>
      <div id="beats"></div>
    </div>

    <div class="page" id="page-outbox">
      <h1>待确认回复</h1>
      <p class="muted">
        系统默认"先生成、再人工确认"。这里看到的每条草稿都还没发给买家，
        确认后由轮询器统一发送（Web 进程不直接操作浏览器，避免两个进程互相踩）。
      </p>
      <div class="row" style="margin-bottom:8px">
        <div class="muted" id="outbox-stat">加载中…</div>
        <button class="ghost" onclick="loadOutbox()">刷新</button>
      </div>
      <div id="outbox-list"></div>
    </div>

    <div class="page" id="page-catalog">
      <h1>商品库</h1>
      <p class="muted">
        商品是结构化数据，不是知识库里的段落。录入后可用于：自动识别买家在问哪件、
        按商品档案报价、用结构化尺码表推理选码。
      </p>

      <h2>批量导入</h2>
      <div id="imp-drop"
           style="border:2px dashed var(--line);border-radius:8px;padding:22px;
                  text-align:center;cursor:pointer;background:#12151b">
        <div style="font-size:22px;opacity:.5;margin-bottom:6px">⬆</div>
        <div style="font-size:13px">拖入商品表，或 <span style="color:var(--accent)">点击选择</span></div>
        <div class="muted" style="margin-top:6px">xlsx / csv / json / md / txt，先预览再确认写入</div>
      </div>
      <input type="file" id="imp-file" style="display:none"
             accept=".xlsx,.csv,.json,.md,.txt">
      <div id="imp-preview" style="margin-top:12px"></div>

      <h2>商品列表</h2>
      <div class="row" style="margin-bottom:8px">
        <div class="muted" id="cat-stat">加载中…</div>
        <button class="ghost" onclick="loadCatalog()">刷新</button>
        <button onclick="newProduct()">新增商品</button>
      </div>
      <div id="cat-list"></div>

      <div id="cat-editor" style="display:none;margin-top:14px">
        <h2 id="cat-editor-title">编辑商品</h2>
        <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px">
          <div><label>商品 ID</label><input id="pf-id" placeholder="例如 P1001"></div>
          <div><label>商品名称</label><input id="pf-name" placeholder="例如 纯棉圆领T恤"></div>
          <div><label>日常价</label><input id="pf-price" type="number" step="0.01"></div>
          <div><label>活动价</label><input id="pf-promo" type="number" step="0.01"></div>
          <div><label>材质</label><input id="pf-material" placeholder="100%纯棉"></div>
          <div><label>版型</label><input id="pf-fit" placeholder="宽松 / 修身"></div>
          <div><label>发货地</label><input id="pf-shipfrom" placeholder="杭州"></div>
          <div><label>发货时效</label><input id="pf-shiptime" placeholder="48小时内"></div>
          <div><label>可选规格</label><input id="pf-skus" placeholder="白色,黑色（逗号分隔）"></div>
          <div><label>洗护说明</label><input id="pf-care" placeholder="30度以下机洗"></div>
        </div>
        <label>尺码表（JSON 数组，留空表示不改动）</label>
        <textarea id="pf-charts" style="min-height:110px;font-family:ui-monospace,Consolas,monospace;font-size:12px"
                  placeholder='[{"size_label":"M","height_min":155,"height_max":160,"weight_min_jin":45,"weight_max_jin":50}]'></textarea>
        <div class="row" style="margin-top:10px">
          <div class="muted" id="pf-tip"></div>
          <button class="ghost" onclick="hideProductEditor()">取消</button>
          <button onclick="saveProduct()" id="pf-save">保存</button>
        </div>
      </div>
    </div>

    <div class="page" id="page-kb">
      <h1>知识库</h1>

      <!-- 上传区放在最上面：这是最高频操作 -->
      <h2>上传文档</h2>
      <div id="kb-drop"
           style="border:2px dashed var(--line);border-radius:8px;padding:26px;
                  text-align:center;cursor:pointer;transition:.15s;background:#12151b">
        <div style="font-size:26px;opacity:.5;margin-bottom:8px">⬆</div>
        <div style="font-size:13px">拖拽文件到这里，或 <span style="color:var(--accent)">点击选择</span></div>
        <div class="muted" style="margin-top:6px">
          支持 txt / md / docx / pdf / csv / xlsx，单文件最大 20MB
        </div>
        <div class="muted" id="kb-drop-note" style="margin-top:4px"></div>
      </div>
      <input type="file" id="kb-file" style="display:none"
             accept=".txt,.md,.docx,.pdf,.csv,.xlsx,.xls" multiple>
      <div id="kb-upload-list" style="margin-top:12px"></div>


      <div class="row" style="margin-bottom:8px">
        <div class="muted" id="kb-stat">加载中…</div>
        <button class="ghost" onclick="loadKb()">刷新</button>
      </div>
      <div id="kb-list"></div>

      <h2>或者粘贴文本</h2>
      <label>名称</label>
      <input id="kb-name" placeholder="例如：新品资料、活动规则">
      <label>资料正文</label>
      <textarea id="kb-text" placeholder="商品：260g纯棉T恤&#10;价格：日常89元，活动69元&#10;颜色：本白、黑、蓝&#10;..."></textarea>
      <div class="row" style="margin-top:10px">
        <div class="muted">由大模型自动拆成问答对，答案只从原文提取</div>
        <button onclick="importKb()" id="kb-import-btn">导入并解析</button>
      </div>
      <div id="kb-import-result" style="margin-top:12px"></div>
    </div>

    <div class="page" id="page-sandbox">
      <h1>测试沙盒</h1>
      <p class="muted">输入一句顾客可能会说的话，看系统会怎么回答。不会真的发出去。</p>
      <label>顾客问题</label>
      <div class="row">
        <input id="sb-query" placeholder="例如：多久发货 / 165cm 55kg 穿什么码 / 能便宜点吗">
        <button onclick="runTest()" id="sb-btn">测试</button>
      </div>
      <div id="sb-result" style="margin-top:14px"></div>
    </div>

    <div class="page" id="page-conv">
      <h1>会话记录</h1>
      <div class="row" style="margin-bottom:8px">
        <div class="muted">点击查看详情，可暂停该会话的自动回复</div>
        <button class="ghost" onclick="loadConvs()">刷新</button>
      </div>
      <div id="conv-list"></div>
      <div id="conv-detail" style="margin-top:14px"></div>
    </div>

    <div class="page" id="page-guard">
      <h1>合规规则</h1>
      <p class="muted">
        这里的规则直接决定"哪些话不许发出去"。改完立即生效（下次生成就用新规则）。
        <b>strict=真</b> 的规则不容否定词豁免（站外导流是平台红线）；
        其余规则在"同一个小句里出现否定词"时放行，避免把"不会起球"误判成承诺。
      </p>

      <h2>话术红线</h2>
      <div id="guard-list"></div>
      <div class="row" style="margin-top:10px">
        <button class="ghost" onclick="addGuardRule()">新增规则</button>
        <div class="muted" id="guard-tip"></div>
        <button onclick="saveGuardRules()" id="guard-save">保存规则</button>
      </div>

      <h2>高危词（命中即转人工）</h2>
      <label>一行一个词</label>
      <textarea id="guard-risk" style="min-height:120px"
                placeholder="12315&#10;投诉&#10;假货"></textarea>
      <div class="row" style="margin-top:10px">
        <div class="muted">这些词出现在买家消息里时，系统不再尝试自动回答</div>
        <button onclick="saveGuardRules()">保存规则</button>
      </div>

      <h2>试一下</h2>
      <label>输入一段话，看会不会被拦</label>
      <div class="row">
        <input id="guard-probe" placeholder="例如：亲，加我微信给您优惠" style="flex:1">
        <button onclick="probeGuard()">检测</button>
      </div>
      <div id="guard-probe-result" style="margin-top:10px"></div>
    </div>

    <div class="page" id="page-settings">
      <h1>设置</h1>

      <h2>大模型（API Key）</h2>
      <div id="llm-status" style="margin-bottom:12px"></div>

      <div class="card" style="padding:16px">
        <label>服务商预设（点击自动填充下面三项）</label>
        <div id="llm-presets" style="display:flex;flex-wrap:wrap;gap:8px;margin-bottom:6px"></div>

        <label>API Key</label>
        <div class="row">
          <input id="st-key" type="password" placeholder="粘贴你的 API Key，例如 sk-...">
          <button class="ghost" onclick="toggleKey()" id="st-key-eye">显示</button>
        </div>
        <div class="muted" id="st-key-hint" style="margin-top:4px"></div>

        <label>接口地址（Base URL）</label>
        <input id="st-base" placeholder="https://api.deepseek.com/v1">

        <label>模型名称</label>
        <input id="st-model" placeholder="deepseek-chat">

        <div class="row" style="margin-top:14px">
          <div class="muted">保存后立即生效，无需重启</div>
          <button class="ghost" onclick="testLlm()" id="st-test-btn">测试连接</button>
          <button onclick="saveLlm()" id="st-save-btn">保存</button>
        </div>
        <div id="st-test-result" style="margin-top:10px"></div>
      </div>

      <h2>运行参数</h2>
      <div class="card" style="padding:16px">
        <label>活跃时轮询间隔（秒）</label>
        <input id="st-interval" type="number" step="0.5" min="0.5">
        <label>空闲退避间隔（秒）</label>
        <input id="st-idle" type="number" step="1" min="1">
        <label>转人工置信度阈值（越低越爱转人工）</label>
        <input id="st-conf" type="number" step="0.05" min="0" max="1">
        <label>检索信号阈值</label>
        <input id="st-signal" type="number" step="0.05" min="0" max="1">
        <div style="margin-top:14px">
          <button onclick="saveParams()">保存参数</button>
        </div>
        <p class="muted">参数保存后需重启轮询器生效。</p>
      </div>
    </div>

    <div class="page" id="page-about">
      <h1>关于</h1>
      <div class="kv">
        <div class="k">系统</div><div>电商客服自动应答 Agent</div>
        <div class="k">架构</div><div>意图识别 → RAG 检索 → LLM 生成 → 护栏校验 → 转人工</div>
        <div class="k">接入</div><div>CDP 驱动拼多多商家网页版客服工作台</div>
        <div class="k">安全</div><div>只发往当前店铺，发送前校验会话 ID，双重回读确认</div>
        <div class="k">发送策略</div><div>默认"先生成、再人工确认"；自动发送需在设置里显式开启</div>
        <div class="k">商品识别</div><div>按商品 ID / 名称 / SKU 自动绑定；得分接近时判歧义转人工，绝不猜</div>
      </div>
      <h2>注意事项</h2>
      <p class="muted">
        · 通过自动化操作网页违反平台协议，存在风控风险，仅建议自用与学习<br>
        · 发送失败不会重发，避免重复打扰顾客<br>
        · 人工介入的会话会自动停止自动回复<br>
        · 买家连发的多条消息会合并成一次提问，避免只回最后一条而丢失信息<br>
        · 转人工时会自动发一条过渡话术（只发一次），保住回复率
      </p>
    </div>
  </main>
</div>
<div class="toast" id="toast"></div>

<script>
const $ = id => document.getElementById(id);
const esc = s => String(s==null?'':s).replace(/[&<>"]/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const t2 = ts => ts ? new Date(ts*1000).toLocaleTimeString('zh-CN',{hour12:false}) : '—';
const d2 = ts => ts ? new Date(ts*1000).toLocaleString('zh-CN',{hour12:false}) : '—';

function toast(msg){
  const el = $('toast'); el.textContent = msg; el.classList.add('on');
  clearTimeout(window._tt); window._tt = setTimeout(()=>el.classList.remove('on'), 2200);
}

async function api(path, opts){
  const r = await fetch(path, opts);
  if(!r.ok) throw new Error('HTTP '+r.status);
  return await r.json();
}
async function post(path, body){
  return api(path, {method:'POST', headers:{'Content-Type':'application/json'},
                    body: JSON.stringify(body||{})});
}

/* ---------------- 导航 ---------------- */
const loaders = {
  monitor: loadMonitor, outbox: loadOutbox, catalog: loadCatalog, kb: loadKb,
  sandbox: ()=>{}, conv: loadConvs, guard: loadGuard, settings: loadSettings,
  about: ()=>{}
};
function go(page){
  document.querySelectorAll('.nav a').forEach(a=>a.classList.toggle('on', a.dataset.page===page));
  document.querySelectorAll('.page').forEach(p=>p.classList.toggle('on', p.id==='page-'+page));
  if(loaders[page]) loaders[page]();
}
document.querySelectorAll('.nav a').forEach(a=>{
  a.addEventListener('click', e=>{ e.preventDefault(); go(a.dataset.page); });
});
if(location.hash) go(location.hash.slice(1));

/* ---------------- 监控台 ---------------- */
function card(k,v,s){ return `<div class="card"><div class="k">${k}</div>`+
  `<div class="v">${v}</div>`+(s?`<div class="s">${s}</div>`:'')+`</div>`; }

async function loadMonitor(){
  try{
    const d = await api('/api/state');
    const hb = d.heartbeat||{}, m = d.metrics||{};
    const age = hb.ts ? Date.now()/1000 - hb.ts : null;
    const alive = d.alive;
    $('foot').textContent = alive ? '运行中' : (hb.ts ? '已停止' : '未启动');
    $('foot').style.color = alive ? 'var(--ok)' : 'var(--dim)';

    let h = '';
    h += card('运行状态', alive?'运行中':(hb.ts?'已停止':'未启动'),
              age!=null?`最后心跳 ${age.toFixed(0)}s 前`:'无记录');
    h += card('轮次', hb.cycle??'—', hb.duration_ms?`本轮 ${Math.round(hb.duration_ms)}ms`:'');
    h += card('已回复', m.replied??0, `转人工 ${m.handoff??0}`);
    h += card('错误', m.errors??0, (m.errors>0)?'需要关注':'正常');
    h += card('首响 P50', m.frt_p50!=null?m.frt_p50.toFixed(1)+'s':'—', '真实会话');
    h += card('自助解决率', m.self_resolved!=null?(m.self_resolved*100).toFixed(1)+'%':'—',
              m.handoff_rate!=null?`转人工 ${(m.handoff_rate*100).toFixed(1)}%`:'');
    const mt = m.methods||{};
    h += card('生成方式', mt.llm?'LLM':(Object.keys(mt).length?'抽取式':'—'),
              Object.entries(mt).map(([k,v])=>`${k} ${v}`).join(' · ') || '—');
    $('cards').innerHTML = h;

    const ev = d.events||[];
    $('events').innerHTML = ev.length ? ('<table><thead><tr><th>时间</th><th>类型</th>'+
      '<th>会话</th><th>详情</th></tr></thead><tbody>'+
      ev.map(e=>`<tr><td class="mono muted">${t2(e.ts)}</td>`+
      `<td><span class="tag t-${esc(e.kind)}">${esc(e.kind)}</span></td>`+
      `<td class="mono muted">${esc(e.conv_id||'—')}</td>`+
      `<td>${esc(e.detail)}</td></tr>`).join('')+'</tbody></table>')
      : '<div class="empty">暂无事件</div>';

    const bt = (d.heartbeats||[]).slice(-20).reverse();
    const mx = Math.max(1, ...bt.map(b=>b.duration_ms||1));
    $('beats').innerHTML = bt.length ? ('<table><thead><tr><th>时间</th><th>轮次</th>'+
      '<th>扫描</th><th>新消息</th><th>回复</th><th>转人工</th><th>错误</th><th>耗时</th>'+
      '</tr></thead><tbody>'+
      bt.map(b=>`<tr><td class="mono muted">${t2(b.ts)}</td><td class="mono">${b.cycle}</td>`+
      `<td class="mono">${b.scanned}</td><td class="mono">${b.new_msgs}</td>`+
      `<td class="mono">${b.replied}</td><td class="mono">${b.handoff}</td>`+
      `<td class="mono" style="color:${b.errors?'var(--err)':'inherit'}">${b.errors}</td>`+
      `<td><span class="mono">${Math.round(b.duration_ms)}ms</span>`+
      `<div class="bar"><i style="width:${Math.min(100,b.duration_ms/mx*100)}%"></i></div></td></tr>`).join('')+
      '</tbody></table>') : '<div class="empty">暂无心跳</div>';
  }catch(e){
    $('foot').textContent = '连接失败';
    $('foot').style.color = 'var(--err)';
  }
}

/* ---------------- 知识库 ---------------- */
async function loadKb(){
  try{
    const d = await api('/api/kb');
    $('kb-stat').textContent = `共 ${d.total} 篇知识`;
    const items = d.items||[];
    $('kb-list').innerHTML = items.length ? ('<table><thead><tr><th>标题</th>'+
      '<th>分类</th><th>来源</th><th>问答数</th><th>字数</th><th></th></tr></thead><tbody>'+
      items.map(x=>`<tr><td>${esc(x.title)}</td><td class="muted">${esc(x.category)}</td>`+
      `<td><span class="tag ${x.origin==='导入'?'t-reply':'t-skip'}">${esc(x.origin)}</span></td>`+
      `<td class="mono">${x.questions}</td><td class="mono">${x.chars}</td>`+
      `<td>${x.origin==='导入'?`<button class="danger" onclick="delKb('${esc(x.doc_id)}')">删除</button>`:'<span class="muted">受保护</span>'}</td>`+
      `</tr>`).join('')+'</tbody></table>')
      : '<div class="empty">还没有知识，先在下面添加</div>';
  }catch(e){ $('kb-stat').textContent = '加载失败'; }
}

async function delKb(id){
  if(!confirm('确定删除这篇导入的知识？')) return;
  const r = await post('/api/kb/delete', {doc_id:id});
  toast(r.ok ? '已删除' : ('删除失败：'+(r.error||'')));
  loadKb();
}

async function importKb(){
  const name = ($('kb-name').value||'').trim() || '导入资料';
  const text = ($('kb-text').value||'').trim();
  if(!text){ toast('请先粘贴资料内容'); return; }
  const btn = $('kb-import-btn'); btn.disabled = true; btn.textContent = '解析中…';
  $('kb-import-result').innerHTML = '<p class="muted">正在调用大模型抽取问答，请稍候…</p>';
  try{
    const r = await post('/api/kb/import', {name, text});
    if(r.ok){
      $('kb-import-result').innerHTML =
        `<p style="color:var(--ok)">✓ 已导入 ${r.pairs} 组问答，重启轮询后生效</p>`;
      $('kb-text').value=''; $('kb-name').value='';
      loadKb();
    }else{
      $('kb-import-result').innerHTML =
        `<p style="color:var(--err)">导入失败：${esc(r.error)}</p>`;
    }
  }catch(e){
    $('kb-import-result').innerHTML = `<p style="color:var(--err)">请求失败：${esc(e.message)}</p>`;
  }finally{
    btn.disabled=false; btn.textContent='导入并解析';
  }
}

/* ---------------- 文档上传 ---------------- */
function initUpload(){
  const drop = $('kb-drop'), fileInput = $('kb-file');
  if(!drop || !fileInput) return;

  drop.addEventListener('click', ()=> fileInput.click());

  ['dragenter','dragover'].forEach(ev=>
    drop.addEventListener(ev, e=>{ e.preventDefault(); drop.classList.add('on'); }));
  ['dragleave','drop'].forEach(ev=>
    drop.addEventListener(ev, e=>{ e.preventDefault(); drop.classList.remove('on'); }));

  drop.addEventListener('drop', e=>{
    const files = e.dataTransfer && e.dataTransfer.files;
    if(files && files.length) handleFiles(files);
  });

  fileInput.addEventListener('change', e=>{
    if(e.target.files.length) handleFiles(e.target.files);
    e.target.value = '';
  });
}

function fmtSize(n){
  if(n < 1024) return n + ' B';
  if(n < 1024*1024) return (n/1024).toFixed(1) + ' KB';
  return (n/1024/1024).toFixed(1) + ' MB';
}

async function handleFiles(files){
  const list = $('kb-upload-list');
  list.innerHTML = '';

  for(const f of Array.from(files)){
    const row = document.createElement('div');
    row.className = 'up-item';
    row.innerHTML = `<span class="nm">${esc(f.name)}</span>
      <span class="muted">${fmtSize(f.size)}</span>
      <span class="st" style="color:var(--dim)">上传中…</span>`;
    list.appendChild(row);
    const st = row.querySelector('.st');

    // 大小检查（前端先挡一层）
    if(f.size > 20*1024*1024){
      st.textContent = '超过 20MB';
      st.style.color = 'var(--err)';
      continue;
    }

    try{
      const b64 = await readAsBase64(f);
      st.textContent = '解析中…';
      const r = await post('/api/kb/upload', {
        filename: f.name, data: b64, use_llm: true
      });
      if(r.ok){
        st.textContent = `✓ ${r.pairs} 组问答`;
        st.style.color = 'var(--ok)';
      }else{
        st.textContent = '✗ 失败';
        st.style.color = 'var(--err)';
        const err = document.createElement('div');
        err.className = 'muted';
        err.style.cssText = 'margin:2px 0 8px 12px;white-space:pre-wrap;color:var(--err)';
        err.textContent = r.error || '未知错误';
        list.appendChild(err);
      }
    }catch(e){
      st.textContent = '✗ ' + e.message;
      st.style.color = 'var(--err)';
    }
  }

  const okCount = [...list.querySelectorAll('.st')]
    .filter(x=>x.textContent.startsWith('✓')).length;
  if(okCount){
    toast(`已导入 ${okCount} 个文件，重启轮询后生效`);
    loadKb();
  }
}

function readAsBase64(file){
  return new Promise((resolve, reject)=>{
    const r = new FileReader();
    r.onload = ()=>{
      // data:...;base64,XXXX  ->  只取 XXXX
      const s = String(r.result);
      const i = s.indexOf(',');
      resolve(i >= 0 ? s.slice(i+1) : s);
    };
    r.onerror = ()=> reject(new Error('读取文件失败'));
    r.readAsDataURL(file);
  });
}

/* ---------------- 测试沙盒 ---------------- */
async function runTest(){
  const q = ($('sb-query').value||'').trim();
  if(!q){ toast('请输入问题'); return; }
  const btn = $('sb-btn'); btn.disabled=true; btn.textContent='测试中…';
  try{
    const r = await post('/api/kb/test', {query:q});
    const rep = r.reply||{};
    let h = `<div class="card" style="margin-bottom:12px">
      <div class="k">系统回复 ${rep.handoff?'（转人工）':'（自动回复）'}</div>
      <div style="font-size:13.5px;margin-top:6px;line-height:1.7">${esc(rep.text)}</div>
      <div class="s" style="margin-top:8px">
        意图 ${esc(rep.intent)} · 置信度 ${rep.confidence} · 方式 ${esc(rep.method)}
        ${rep.reason?(' · 原因 '+esc(rep.reason)):''}
      </div></div>`;
    h += '<h2>命中的知识</h2>';
    const hits = r.hits||[];
    h += hits.length ? ('<table><thead><tr><th>信号</th><th>标题</th><th>问题</th>'+
      '<th>内容</th></tr></thead><tbody>'+
      hits.map(x=>`<tr><td class="mono">${x.signal}</td><td>${esc(x.title)}</td>`+
      `<td class="muted">${esc(x.question)}</td>`+
      `<td class="muted">${esc(x.text)}</td></tr>`).join('')+'</tbody></table>')
      : '<div class="empty">没有命中任何知识</div>';
    $('sb-result').innerHTML = h;
  }catch(e){ toast('测试失败: '+e.message); }
  finally{ btn.disabled=false; btn.textContent='测试'; }
}
$('sb-query') && $('sb-query').addEventListener('keydown', e=>{
  if(e.key==='Enter') runTest();
});

/* ---------------- 会话记录 ---------------- */
async function loadConvs(){
  try{
    const d = await api('/api/conversations');
    const items = d.items||[];
    $('conv-list').innerHTML = items.length ? ('<table><thead><tr><th>会话</th>'+
      '<th>消息数</th><th>最后一条</th><th>最近活动</th><th>自动回复</th><th></th></tr></thead><tbody>'+
      items.map(x=>`<tr><td class="mono">${esc(x.conv_id)}</td><td class="mono">${x.messages}</td>`+
      `<td class="muted">${esc(x.last_text)}</td><td class="mono muted">${d2(x.last_ts)}</td>`+
      `<td><span class="tag ${x.auto_reply?'t-reply':'t-handoff'}">${x.auto_reply?'开启':'已暂停'}</span></td>`+
      `<td><button class="ghost" onclick="showConv('${esc(x.conv_id)}')">详情</button> `+
      `<button class="ghost" onclick="toggleAuto('${esc(x.conv_id)}', ${!x.auto_reply})">${x.auto_reply?'暂停':'恢复'}</button></td></tr>`).join('')+
      '</tbody></table>') : '<div class="empty">暂无会话记录</div>';
  }catch(e){ $('conv-list').innerHTML = '<div class="empty">加载失败</div>'; }
}

async function toggleAuto(id, enabled){
  const r = await post('/api/takeover', {conv_id:id, enabled});
  toast(r.ok ? (enabled?'已恢复自动回复':'已暂停，转人工处理') : '操作失败');
  loadConvs();
}

async function showConv(id){
  const d = await api('/api/conversation?id='+encodeURIComponent(id));
  let h = `<div class="card"><div class="k">会话 ${esc(id)}</div><div style="margin-top:10px">`;
  (d.messages||[]).forEach(m=>{
    const who = m.sender_type==='user'?'客户':(m.sender_type==='human'?'人工':'客服');
    h += `<div class="msg ${m.sender_type==='user'?'user':(m.sender_type==='human'?'human':'agent')}">`+
         `<div class="who">${who} · ${d2(m.recv_ts)}</div>${esc(m.content)}</div>`;
  });
  h += '</div></div>';
  if((d.decisions||[]).length){
    h += '<h2>决策记录</h2><table><thead><tr><th>意图</th><th>置信度</th>'+
         '<th>方式</th><th>结果</th><th>原因</th></tr></thead><tbody>'+
         d.decisions.map(x=>`<tr><td>${esc(x.intent)}</td><td class="mono">${x.confidence}</td>`+
         `<td class="muted">${esc(x.method||'-')}</td>`+
         `<td><span class="tag ${x.handoff?'t-handoff':'t-reply'}">${x.handoff?'转人工':'自动回复'}</span></td>`+
         `<td class="muted">${esc(x.handoff_reason||'')}</td></tr>`).join('')+'</tbody></table>';
  }
  $('conv-detail').innerHTML = h;
}

/* ---------------- 设置 ---------------- */
let _presets = [];

async function loadSettings(){
  try{
    const [llm, st, pre] = await Promise.all([
      api('/api/llm'), api('/api/settings'), api('/api/llm/presets')
    ]);
    _presets = pre.presets || [];

    // 预设按钮
    $('llm-presets').innerHTML = _presets.map((p,i)=>
      `<button class="ghost" onclick="applyPreset(${i})">${esc(p.name)}</button>`).join('');

    // 状态
    const ls = llm;
    $('llm-status').innerHTML = `<div class="kv">
      <div class="k">状态</div><div>${ls.configured?
        '<span style="color:var(--ok)">已配置</span>':'<span style="color:var(--warn)">未配置</span>'}</div>
      ${ls.configured?`<div class="k">当前 Key</div><div class="mono">${esc(ls.masked)}</div>`:''}
      <div class="k">模型</div><div class="mono">${esc(ls.model||'-')}</div>
      <div class="k">接口</div><div class="mono muted">${esc(ls.base_url||'-')}</div>
    </div>`;

    // 表单
    const S = st.settings || {};
    $('st-key').value = '';
    $('st-key-hint').textContent = S.llm_api_key_set
      ? `已保存（${S.llm_api_key_masked}）。留空表示不修改。`
      : '尚未配置。填入后才能使用大模型生成话术。';
    $('st-base').value = S.llm_base_url || '';
    $('st-model').value = S.llm_model || '';
    $('st-interval').value = S.poll_interval;
    $('st-idle').value = S.idle_interval;
    $('st-conf').value = S.min_confidence;
    $('st-signal').value = S.min_signal;
  }catch(e){ console.error(e); }
}

function applyPreset(i){
  const p = _presets[i]; if(!p) return;
  $('st-base').value = p.base_url;
  $('st-model').value = p.model;
  toast(`已填入 ${p.name}，请粘贴对应的 API Key`);
}

function toggleKey(){
  const el = $('st-key');
  const show = el.type === 'password';
  el.type = show ? 'text' : 'password';
  $('st-key-eye').textContent = show ? '隐藏' : '显示';
}

async function saveLlm(){
  const payload = {settings:{
    llm_base_url: $('st-base').value.trim(),
    llm_model: $('st-model').value.trim(),
  }};
  const k = $('st-key').value.trim();
  if(k) payload.settings.llm_api_key = k;

  const btn = $('st-save-btn'); btn.disabled=true; btn.textContent='保存中…';
  try{
    const r = await post('/api/settings', payload);
    if(r.ok){
      toast('已保存，正在测试连接…');
      await testLlm();
      loadSettings();
    }else{
      toast('保存失败');
    }
  }catch(e){ toast('保存失败: '+e.message); }
  finally{ btn.disabled=false; btn.textContent='保存'; }
}

async function testLlm(){
  const btn = $('st-test-btn'); btn.disabled=true; btn.textContent='测试中…';
  $('st-test-result').innerHTML = '<p class="muted">正在请求模型…</p>';
  try{
    const d = await api('/api/llm?test=1');
    if(d.reachable){
      $('st-test-result').innerHTML =
        `<p style="color:var(--ok)">✓ 连接正常，模型回复：${esc(d.sample)}</p>
         <p class="muted">tokens: ${d.tokens.prompt} + ${d.tokens.completion}</p>`;
    }else{
      $('st-test-result').innerHTML =
        `<p style="color:var(--err)">✗ 连接失败</p>
         <pre style="max-height:120px">${esc(d.error||'未配置 API Key')}</pre>`;
    }
  }catch(e){
    $('st-test-result').innerHTML = `<p style="color:var(--err)">请求失败: ${esc(e.message)}</p>`;
  }finally{ btn.disabled=false; btn.textContent='测试连接'; }
}

async function saveParams(){
  const payload = {settings:{
    poll_interval: parseFloat($('st-interval').value),
    idle_interval: parseFloat($('st-idle').value),
    min_confidence: parseFloat($('st-conf').value),
    min_signal: parseFloat($('st-signal').value),
  }};
  const r = await post('/api/settings', payload);
  toast(r.ok?'已保存，重启轮询后生效':'保存失败');
}

/* ---------------- 待确认队列 ---------------- */
async function loadOutbox(){
  try{
    const d = await api('/api/outbox?status=pending');
    const items = d.items || [];
    $('outbox-stat').textContent = items.length
      ? `共 ${items.length} 条待确认` : '暂无待确认回复';
    const badge = $('nav-outbox-badge');
    if(items.length){ badge.textContent = items.length; badge.style.display='inline-block'; }
    else badge.style.display='none';

    $('outbox-list').innerHTML = items.length ? `<table><thead><tr>
      <th>时间</th><th>会话</th><th>建议回复</th><th>意图/置信度</th><th>操作</th>
      </tr></thead><tbody>` + items.map(it=>`<tr>
      <td class="muted mono">${t2(it.ts)}</td>
      <td class="mono">${esc(it.session_id)}</td>
      <td><textarea data-oid="${it.id}" style="min-height:62px;font-size:12px">${esc(it.text)}</textarea>
          <div class="muted" style="font-size:11px">${esc(it.reason||'')}</div></td>
      <td>${esc(it.intent||'-')}<br><span class="muted">${(it.confidence||0).toFixed(2)}</span></td>
      <td style="white-space:nowrap">
        <button onclick="approveOutbox(${it.id})">发送</button>
        <button class="ghost" onclick="saveOutboxDraft(${it.id})">存草稿</button>
        <button class="ghost" onclick="skipOutbox(${it.id})">忽略</button>
      </td></tr>`).join('') + '</tbody></table>'
      : '<div class="empty">暂无待确认回复。系统默认先生成草稿，等你确认。</div>';
  }catch(e){ $('outbox-list').innerHTML = '<div class="empty">加载失败</div>'; }
}

async function approveOutbox(id){
  const ta = document.querySelector(`textarea[data-oid="${id}"]`);
  if(ta){
    const cur = ta.value.trim();
    if(!cur){ toast('内容为空，请先填写'); return; }
    await post('/api/outbox/update', {item_id:id, text:cur});
  }
  const r = await post('/api/outbox/approve', {item_id:id});
  toast(r.ok ? '已确认，轮询器将在下一轮发送' : ('失败：' + (r.error||'')));
  loadOutbox();
}
async function saveOutboxDraft(id){
  const ta = document.querySelector(`textarea[data-oid="${id}"]`);
  if(!ta) return;
  const r = await post('/api/outbox/update', {item_id:id, text:ta.value});
  if(r.ok && r.guard && !r.guard.passed){
    toast('已保存，但触发了护栏：' + r.guard.hits.map(h=>h.label).join('、'));
  } else toast(r.ok ? '草稿已保存' : '保存失败');
  loadOutbox();
}
async function skipOutbox(id){
  const r = await post('/api/outbox/skip', {item_id:id, reason:'人工忽略'});
  toast(r.ok ? '已忽略' : '操作失败');
  loadOutbox();
}

/* ---------------- 商品库 ---------------- */
let catCache = [];
async function loadCatalog(){
  try{
    const d = await api('/api/products');
    catCache = d.items || [];
    $('cat-stat').textContent = catCache.length
      ? `共 ${catCache.length} 个商品` : '商品库为空，先导入或新增一个';
    $('cat-list').innerHTML = catCache.length ? `<table><thead><tr>
      <th>ID</th><th>名称</th><th>价格</th><th>材质/版型</th><th>尺码表</th><th>操作</th>
      </tr></thead><tbody>` + catCache.map(p=>`<tr>
      <td class="mono">${esc(p.product_id)}</td>
      <td>${esc(p.name)}</td>
      <td class="mono">${p.price!=null?p.price:'—'}${p.promo_price!=null?' / '+p.promo_price:''}</td>
      <td class="muted">${esc(p.material||'—')} ${esc(p.fit_type||'')}</td>
      <td class="mono">${(p.size_charts||[]).length} 行</td>
      <td style="white-space:nowrap">
        <button class="ghost" onclick='editProduct("${esc(p.product_id)}")'>编辑</button>
        <button class="ghost" onclick='delProduct("${esc(p.product_id)}")'>删除</button>
      </td></tr>`).join('') + '</tbody></table>'
      : '<div class="empty">商品库为空</div>';
  }catch(e){ $('cat-list').innerHTML = '<div class="empty">加载失败</div>'; }
}

function newProduct(){
  ['pf-id','pf-name','pf-price','pf-promo','pf-material','pf-fit',
   'pf-shipfrom','pf-shiptime','pf-skus','pf-care','pf-charts']
    .forEach(id => { if($(id)) $(id).value = ''; });
  $('pf-id').disabled = false;
  $('cat-editor-title').textContent = '新增商品';
  $('pf-tip').textContent = '商品 ID 保存后不可修改（它是唯一键）';
  $('cat-editor').style.display = 'block';
  $('pf-id').focus();
}
function editProduct(pid){
  const p = catCache.find(x => x.product_id === pid);
  if(!p) return;
  $('pf-id').value = p.product_id; $('pf-id').disabled = true;
  $('pf-name').value = p.name || '';
  $('pf-price').value = p.price == null ? '' : p.price;
  $('pf-promo').value = p.promo_price == null ? '' : p.promo_price;
  $('pf-material').value = p.material || '';
  $('pf-fit').value = p.fit_type || '';
  $('pf-shipfrom').value = p.ship_from || '';
  $('pf-shiptime').value = p.ship_time || '';
  $('pf-skus').value = (p.skus || []).join(',');
  $('pf-care').value = p.care_guide || '';
  $('pf-charts').value = (p.size_charts && p.size_charts.length)
    ? JSON.stringify(p.size_charts.map(c => ({
        size_label:c.size_label, height_min:c.height_min, height_max:c.height_max,
        weight_min_jin:c.weight_min_jin, weight_max_jin:c.weight_max_jin})), null, 0)
    : '';
  $('cat-editor-title').textContent = '编辑商品 ' + p.product_id;
  $('pf-tip').textContent = '尺码表留空表示不改动已有的表';
  $('cat-editor').style.display = 'block';
}
function hideProductEditor(){ $('cat-editor').style.display = 'none'; }

async function saveProduct(){
  const body = {
    product_id: $('pf-id').value.trim(),
    name: $('pf-name').value.trim(),
    price: $('pf-price').value === '' ? null : Number($('pf-price').value),
    promo_price: $('pf-promo').value === '' ? null : Number($('pf-promo').value),
    material: $('pf-material').value.trim(),
    fit_type: $('pf-fit').value.trim(),
    ship_from: $('pf-shipfrom').value.trim(),
    ship_time: $('pf-shiptime').value.trim(),
    skus: $('pf-skus').value.split(/[,，]/).map(s=>s.trim()).filter(Boolean),
    care_guide: $('pf-care').value.trim(),
  };
  const raw = $('pf-charts').value.trim();
  if(raw){
    try{ body.size_charts = JSON.parse(raw); }
    catch(e){ toast('尺码表不是合法 JSON'); return; }
  }
  if(!body.product_id){ toast('商品 ID 不能为空'); return; }
  if(!body.name){ toast('商品名称不能为空'); return; }
  const r = await post('/api/products/save', body);
  toast(r.ok ? '已保存' : ('失败：' + (r.error||'')));
  if(r.ok){ hideProductEditor(); loadCatalog(); }
}
async function delProduct(pid){
  if(!confirm('确定删除商品 ' + pid + '？')) return;
  const r = await post('/api/products/delete', {product_id: pid});
  toast(r.ok ? '已删除' : '删除失败');
  loadCatalog();
}

/* ---------------- 批量导入（两阶段） ---------------- */
let impKind = '', impItems = [];

// 必须是具名函数而不是 IIFE：它由页面末尾的 initImport() 显式调用。
// 之前写成 (function initImport(){…})() 会导致末尾调用抛 ReferenceError，
// 进而中断后面的 startAuto / loadMonitor —— 表现就是"首屏空白，切页才有内容"。
function initImport(){
  const drop = $('imp-drop'), file = $('imp-file');
  if(!drop || !file) return;
  drop.addEventListener('click', ()=>file.click());
  drop.addEventListener('dragover', e=>{ e.preventDefault(); drop.style.borderColor='var(--accent)'; });
  drop.addEventListener('dragleave', ()=>drop.style.borderColor='var(--line)');
  drop.addEventListener('drop', e=>{
    e.preventDefault(); drop.style.borderColor='var(--line)';
    if(e.dataTransfer.files.length) previewImport(e.dataTransfer.files[0]);
  });
  file.addEventListener('change', ()=>{
    if(file.files.length) previewImport(file.files[0]);
    file.value = '';
  });
}

function previewImport(f){
  const reader = new FileReader();
  reader.onload = async () => {
    const b64 = String(reader.result).split(',')[1] || '';
    $('imp-preview').innerHTML = '<div class="muted">解析中…</div>';
    const r = await post('/api/import/preview', {filename: f.name, data: b64});
    if(!r.ok){
      $('imp-preview').innerHTML = `<div class="card" style="border-color:var(--err)">
        <div class="k">解析失败</div><div style="margin-top:6px">${esc(r.error||'')}</div></div>`;
      return;
    }
    impKind = r.kind; impItems = r.items || [];
    const s = r.summary || {};
    const chip = (k,v,c)=>`<span style="background:#1c2028;border:1px solid var(--line);
      border-radius:12px;padding:2px 9px;margin-right:6px;font-size:12px;color:${c}">${k} ${v}</span>`;
    let h = `<div class="card"><div class="k">预览 · ${esc(r.filename)}</div>
      <div style="margin-top:8px">${chip('共',s.total||0,'var(--muted)')}`
      + chip('新增',s.new||0,'var(--ok)') + chip('更新',s.update||0,'var(--accent)')
      + chip('错误',s.error||0,'var(--err)') + `</div>`;
    if((r.errors||[]).length){
      h += '<div style="margin-top:10px;color:var(--err);font-size:12px">'
        + r.errors.slice(0,10).map(e=>`第 ${e.row} 行：${esc(e.message)}`).join('<br>')
        + (r.errors.length>10 ? `<br>…共 ${r.errors.length} 条错误` : '') + '</div>';
    }
    if(impItems.length){
      h += '<div style="margin-top:10px"><table><thead><tr>'
        + '<th>状态</th><th>标识</th><th>标题/名称</th><th>变更字段</th></tr></thead><tbody>'
        + impItems.slice(0,20).map(it=>{
            const badge = it._status === 'new'
              ? '<span style="color:var(--ok)">新增</span>'
              : '<span style="color:var(--accent)">更新</span>';
            const key = it.product_id || it.promo_id || it.doc_id || '';
            const title = it.name || it.title || '';
            const changed = (it._changed||[]).join('、') || (it._status==='new'?'—':'(无变化)');
            return `<tr><td>${badge}</td><td class="mono">${esc(key)}</td>
              <td>${esc(title)}</td><td class="muted">${esc(changed)}</td></tr>`;
          }).join('')
        + '</tbody></table>'
        + (impItems.length>20 ? `<div class="muted">…共 ${impItems.length} 条</div>` : '')
        + `<div class="row" style="margin-top:10px">
             <div class="muted">确认后才会写入，现在还没有任何数据被修改</div>
             <button onclick="commitImport()" id="imp-commit">确认导入</button>
           </div></div>`;
    } else {
      h += '<div class="muted" style="margin-top:10px">没有可导入的行</div></div>';
    }
    $('imp-preview').innerHTML = h;
  };
  reader.readAsDataURL(f);
}

async function commitImport(){
  const btn = $('imp-commit'); if(btn) btn.disabled = true;
  const r = await post('/api/import/commit', {kind: impKind, items: impItems});
  toast(r.ok ? `已导入 ${r.imported} 条` : ('导入完成但有错误：' + (r.errors||[]).length));
  $('imp-preview').innerHTML = '';
  loadCatalog();
}

/* ---------------- 合规规则 ---------------- */
let guardRules = {overpromise_patterns: [], high_risk_handoff_keywords: []};

async function loadGuard(){
  try{
    const d = await api('/api/guard/rules');
    guardRules = d.rules || guardRules;
    renderGuard();
  }catch(e){ $('guard-list').innerHTML = '<div class="empty">加载失败</div>'; }
}
function renderGuard(){
  const pats = guardRules.overpromise_patterns || [];
  $('guard-list').innerHTML = pats.length ? `<table><thead><tr>
    <th>说明</th><th>正则</th><th>严格</th><th>操作</th></tr></thead><tbody>`
    + pats.map((p,i)=>`<tr>
      <td><input data-gi="${i}" data-gf="label" value="${esc(p.label||'')}" style="min-width:140px"></td>
      <td><input data-gi="${i}" data-gf="pattern" value="${esc(p.pattern||'')}"
            style="font-family:ui-monospace,Consolas,monospace;font-size:11.5px;min-width:280px"></td>
      <td><input type="checkbox" data-gi="${i}" data-gf="strict" ${p.strict?'checked':''}></td>
      <td><button class="ghost" onclick="removeGuardRule(${i})">删除</button></td>
    </tr>`).join('') + '</tbody></table>'
    : '<div class="empty">暂无规则</div>';
  $('guard-risk').value = (guardRules.high_risk_handoff_keywords || []).join('\n');
}
function collectGuard(){
  const pats = [];
  document.querySelectorAll('[data-gi]').forEach(el=>{
    const i = Number(el.dataset.gi), f = el.dataset.gf;
    pats[i] = pats[i] || {};
    pats[i][f] = f === 'strict' ? el.checked : el.value;
  });
  return {
    overpromise_patterns: pats.filter(p => p && p.pattern),
    high_risk_handoff_keywords: $('guard-risk').value.split('\n')
      .map(s=>s.trim()).filter(Boolean),
  };
}
function addGuardRule(){
  guardRules = collectGuard();
  (guardRules.overpromise_patterns = guardRules.overpromise_patterns || [])
    .push({label:'新规则', pattern:'', strict:false});
  renderGuard();
}
function removeGuardRule(i){
  guardRules = collectGuard();
  guardRules.overpromise_patterns.splice(i,1);
  renderGuard();
}
async function saveGuardRules(){
  const rules = collectGuard();
  const bad = rules.overpromise_patterns.find(p=>{
    try{ new RegExp(p.pattern); return false; }catch(e){ return true; }
  });
  if(bad){ toast('正则不合法：' + (bad.pattern||'').slice(0,30)); return; }
  const r = await post('/api/guard/rules', {rules});
  toast(r.ok ? '规则已保存，立即生效' : ('保存失败：' + (r.error||'')));
  if(r.ok){ guardRules = r.rules; renderGuard(); }
}
async function probeGuard(){
  const text = $('guard-probe').value.trim();
  if(!text){ toast('请输入一段话'); return; }
  const r = await post('/api/guard/check', {text});
  if(!r.ok){ toast('检测失败'); return; }
  const hits = r.hits || [];
  $('guard-probe-result').innerHTML = `<div class="card"
      style="border-color:${hits.length?'var(--err)':'var(--ok)'}">
    <div class="k">${hits.length?'会被拦截':'可以发出'}</div>
    ${hits.length ? '<div style="margin-top:8px">' + hits.map(h=>
        `<div>• ${esc(h.label)}：<code>${esc(h.matched)}</code>${h.strict?'（严格）':''}</div>`
      ).join('') + '</div>' : ''}
    <div style="margin-top:10px" class="muted">软化后：${esc(r.sanitized_reply||'')}</div>
  </div>`;
}

/* ---------------- 窗口控制（置顶 / 紧凑） ----------------
   桌面壳（pywebview）会注入 window.__DESKTOP__ 对象；
   浏览器直接打开时它不存在，退化为本地 CSS 切换（紧凑）或空操作（置顶）。 */
function desktopBridge(){ return window.pywebview && window.pywebview.api; }

function showWinCtl(){
  const el = $('win-ctl');
  if(el) el.style.display = 'flex';
}

function toggleCompact(){
  const on = document.body.classList.toggle('force-compact');
  localStorage.setItem('compact', on ? '1' : '0');
  const chip = $('win-compact');
  if(chip){
    chip.style.color = on ? 'var(--accent)' : 'var(--dim)';
    chip.textContent = on ? '⇔ 紧凑' : '⇔ 紧凑';
  }
  toast(on ? '已切换紧凑布局' : '已切回常规布局');
}

async function togglePin(){
  const api = desktopBridge();
  const chip = $('win-pin');
  if(!api || !api.set_topmost){
    toast('置顶仅在桌面窗口里可用（浏览器模式不支持）');
    return;
  }
  try{
    const cur = await api.get_topmost();
    const next = !cur;
    const r = await api.set_topmost(next);
    if(chip){
      chip.style.color = (r && r.ok) ? 'var(--accent)' : 'var(--dim)';
      chip.textContent = (r && r.ok) ? '📌 已置顶' : '📌 置顶';
    }
    toast((r && r.ok) ? (next ? '窗口已置顶，始终在最前' : '已取消置顶')
                      : ((r && r.detail) || '系统拒绝了置顶请求'));
  }catch(e){ toast('置顶操作失败：' + e); }
}

async function initWinCtl(){
  // 从本地记忆恢复紧凑偏好
  if(localStorage.getItem('compact') === '1') document.body.classList.add('force-compact');
  const api = desktopBridge();
  if(api && api.set_topmost){
    showWinCtl();
    try{
      const cur = await api.get_topmost();
      const chip = $('win-pin');
      if(chip && cur){ chip.style.color='var(--accent)'; chip.textContent='📌 已置顶'; }
    }catch(e){}
    // 桌面壳里也强制显示紧凑开关
    const c = $('win-compact'); if(c) c.style.display='';
    const p = $('win-pin'); if(p) p.style.display='';
  } else {
    // 浏览器模式：只给紧凑开关，置顶隐藏
    const el = $('win-ctl'); if(el) el.style.display='flex';
    const p = $('win-pin'); if(p) p.style.display='none';
  }
  if(localStorage.getItem('compact') === '1'){
    const chip = $('win-compact');
    if(chip) chip.style.color = 'var(--accent)';
  }
}
document.addEventListener('pywebviewready', initWinCtl);

/* ---------------- 自动刷新 ---------------- */
let timer = null;
function startAuto(){
  clearInterval(timer);
  timer = setInterval(()=>{
    if($('page-monitor').classList.contains('on')) loadMonitor();
  }, 2000);
}
initUpload();
initImport();
initWinCtl();
startAuto();
loadMonitor();
loadOutbox();
</script>
</body>
</html>
"""
