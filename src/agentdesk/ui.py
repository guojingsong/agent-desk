# -*- coding: utf-8 -*-
"""单页管理界面 —— 只服务「web 版 agent 管理」，不掺项目管理。

设计取舍（与 V1.0 的 11,838 行单文件页面对照）：
    · 六个页签，每个页签只做一件事：概览 / 名册 / 通道 / 批量 / 产物 / 痕迹；
    · 服务端只渲染一次骨架，数据一律从 `/api/state` 现取 —— 页面不持有第二份状态；
    · 所有写动作走 `/api/action`，按钮只传动作名与参数，判断全在服务端。

主题跟随系统浅/深色（`prefers-color-scheme`），避免在深色 IDE 里出现白板刺眼。
"""

from __future__ import annotations

import json

_CSS = """
:root{
  --bg:#f6f7f9; --panel:#ffffff; --ink:#1b1f24; --dim:#5c6672; --line:#dde1e6;
  --brand:#1f4f8f; --ok:#137a4b; --warn:#9a6400; --bad:#a62a2a; --chip:#eef1f5;
}
@media (prefers-color-scheme: dark){
  :root{ --bg:#14171b; --panel:#1b1f25; --ink:#e6e9ee; --dim:#9aa4b2; --line:#2c323a;
         --brand:#7aa7e0; --ok:#4fb783; --warn:#d5a13a; --bad:#e0736f; --chip:#232830; }
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.55 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:16px 22px 0;border-bottom:1px solid var(--line);background:var(--panel)}
h1{margin:0 0 2px;font-size:17px;font-weight:650;letter-spacing:.2px}
.sub{color:var(--dim);font-size:12px;margin-bottom:12px}
.badges{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}
.b{font-size:12px;padding:2px 9px;border-radius:11px;background:var(--chip);color:var(--dim)}
.b.on{color:var(--ok)} .b.off{color:var(--bad)} .b.warn{color:var(--warn)}
.tabs{display:flex;gap:2px}
.tabs button{border:0;background:transparent;color:var(--dim);padding:9px 14px;
  font-size:13px;cursor:pointer;border-bottom:2px solid transparent}
.tabs button.on{color:var(--brand);border-bottom-color:var(--brand);font-weight:600}
main{padding:20px 22px 60px;max-width:1180px}
.sec{display:none} .sec.on{display:block}
.card{background:var(--panel);border:1px solid var(--line);border-radius:9px;
  padding:14px 16px;margin-bottom:14px}
.card h2{margin:0 0 10px;font-size:14px;font-weight:650}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--dim);font-weight:600;font-size:12px}
td.mono,.mono{font-family:ui-monospace,Consolas,monospace;font-size:12px}
button.act{background:var(--brand);color:#fff;border:0;border-radius:6px;
  padding:5px 10px;font-size:12px;cursor:pointer;margin:1px 3px 1px 0}
button.act.ghost{background:transparent;color:var(--brand);border:1px solid var(--brand)}
button.act:disabled{opacity:.45;cursor:not-allowed}
input,select,textarea{background:var(--bg);color:var(--ink);border:1px solid var(--line);
  border-radius:6px;padding:6px 8px;font:inherit;font-size:13px;width:100%}
textarea{min-height:76px;resize:vertical;font-family:ui-monospace,Consolas,monospace}
.row{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:8px}
.row>div{flex:1;min-width:150px}
label{display:block;font-size:12px;color:var(--dim);margin-bottom:3px}
pre{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:9px;
  font-size:12px;max-height:300px;overflow:auto;white-space:pre-wrap;margin:6px 0 0}
.tag{font-size:11px;padding:1px 7px;border-radius:9px;background:var(--chip);color:var(--dim)}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:5px}
.dot.g{background:var(--ok)} .dot.r{background:var(--bad)} .dot.y{background:var(--warn)}
.hint{color:var(--dim);font-size:12px}
.ev-ok{color:#7ddc9a;font-size:12px}
.ev-bad{color:#ff9d9d;font-size:12px}
.foot{color:var(--dim);font-size:11px;padding:0 22px 26px;max-width:1180px}

/* ── 异常优先驾驶舱 ── */
.kpis{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.kpi{flex:1;min-width:118px;background:var(--panel);border:1px solid var(--line);
  border-radius:9px;padding:12px 14px;cursor:pointer;transition:border-color .15s}
.kpi:hover{border-color:var(--brand)}
.kpi .n{font-size:26px;font-weight:650;line-height:1.1}
.kpi .l{font-size:12px;color:var(--dim);margin-top:3px}
.kpi.bad .n{color:var(--bad)} .kpi.warn .n{color:var(--warn)} .kpi.ok .n{color:var(--ok)}
.att-row{display:flex;align-items:center;gap:10px;padding:8px 4px;border-bottom:1px solid var(--line)}
.att-row:last-child{border-bottom:0}
.att-row .nm{font-weight:600;min-width:150px;cursor:pointer}
.att-row .nm:hover{color:var(--brand);text-decoration:underline}
.att-row .wy{color:var(--dim);font-size:12px;flex:1}
.pill{font-size:11px;padding:1px 8px;border-radius:9px;background:var(--chip);color:var(--dim)}
.pill.bad{color:var(--bad)} .pill.warn{color:var(--warn)} .pill.ok{color:var(--ok)}
.empty-ok{color:var(--ok);padding:14px 4px}

/* ── 名册筛选栏 ── */
.filters{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.filters input,.filters select{width:auto;min-width:118px}
.filters input.search{flex:1;min-width:200px}
.filters .cnt{font-size:12px;color:var(--dim);margin-left:auto}

/* ── 单执行体工作台抽屉 ── */
.mask{position:fixed;inset:0;background:rgba(0,0,0,.38);display:none;z-index:40}
.mask.on{display:block}
.drawer{position:fixed;top:0;right:0;bottom:0;width:min(560px,94vw);z-index:41;
  background:var(--panel);border-left:1px solid var(--line);box-shadow:-8px 0 30px rgba(0,0,0,.18);
  transform:translateX(100%);transition:transform .2s ease;display:flex;flex-direction:column}
.drawer.on{transform:translateX(0)}
.dw-head{padding:16px 20px;border-bottom:1px solid var(--line);display:flex;align-items:flex-start;gap:12px}
.dw-head h2{margin:0;font-size:17px;flex:1}
.dw-head .x{border:0;background:transparent;color:var(--dim);font-size:22px;cursor:pointer;line-height:1}
.dw-body{padding:16px 20px 40px;overflow:auto;flex:1}
.dw-sec{margin-bottom:18px}
.dw-sec h3{font-size:12px;color:var(--dim);margin:0 0 7px;text-transform:uppercase;letter-spacing:.4px}
.kv{display:grid;grid-template-columns:96px 1fr;gap:4px 10px;font-size:13px}
.kv .k{color:var(--dim)}
.dw-acts{display:flex;gap:4px;flex-wrap:wrap}
.dw-loading{color:var(--dim);font-size:12px}

/* ── 通道按钮收敛 ── */
.more-wrap{position:relative;display:inline-block}
.more-menu{display:none;position:absolute;right:0;top:26px;z-index:20;min-width:132px;
  background:var(--panel);border:1px solid var(--line);border-radius:7px;
  box-shadow:0 6px 20px rgba(0,0,0,.16);padding:4px}
.more-menu.on{display:block}
.more-menu button{display:block;width:100%;text-align:left;border:0;background:transparent;
  color:var(--ink);padding:6px 9px;font-size:12px;border-radius:5px;cursor:pointer}
.more-menu button:hover{background:var(--chip)}
.more-menu button.danger{color:var(--bad)}

/* ── 本轮优化：通道筛选栏 / 异常行标记 / 联动跳转 ── */
.ch-tools{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:10px}
.ch-tools select{width:auto;min-width:158px}
.ch-tools .cnt{font-size:12px;color:var(--dim);margin-left:auto}
tr.row-bad td:first-child{box-shadow:inset 3px 0 0 var(--bad)}
tr.row-warn td:first-child{box-shadow:inset 3px 0 0 var(--warn)}
tr.roster-bad td:first-child{box-shadow:inset 3px 0 0 var(--bad)}
tr.roster-warn td:first-child{box-shadow:inset 3px 0 0 var(--warn)}
.b.clickable{cursor:pointer} .b.clickable:hover{color:var(--brand)}
.kpi .n.go{font-size:24px}

/* ═══════════════ v2：专业管理台布局 ═══════════════ */
body{display:grid;grid-template-columns:230px minmax(0,1fr);
  grid-template-rows:54px minmax(0,1fr);min-height:100vh}

/* ── 侧栏 ── */
header{grid-column:1;grid-row:1 / span 2;display:flex;flex-direction:column;
  padding:16px 12px 12px;border-bottom:0;border-right:1px solid var(--line);
  background:var(--panel);position:sticky;top:0;height:100vh;overflow:auto}
.brand{display:flex;gap:10px;align-items:center;padding:2px 6px 16px}
.logo{width:34px;height:34px;border-radius:9px;background:var(--brand);color:#fff;
  display:grid;place-items:center;font-weight:700;font-size:12.5px;letter-spacing:.4px;flex:none}
.bname{font-size:13.5px;font-weight:650;line-height:1.2}
.bsub{font-size:11px;color:var(--dim);margin-top:2px}
header .badges{display:flex;gap:5px;flex-wrap:wrap;margin:0 0 10px;padding:0 4px}
header .b{font-size:10.5px;padding:2px 7px}
header .tabs{display:flex;flex-direction:column;gap:2px;flex:none}
header .tabs button{border:0;background:transparent;color:var(--dim);padding:8px 10px;
  font-size:13px;cursor:pointer;border-radius:7px;text-align:left;border-left:0;
  display:flex;align-items:center;gap:9px;width:100%}
header .tabs button:hover{background:var(--chip);color:var(--ink)}
header .tabs button.on{color:var(--brand);background:var(--chip);font-weight:600;
  box-shadow:inset 2px 0 0 var(--brand)}
header .tabs button .ic{font-size:14px;width:16px;text-align:center;opacity:.9}
.side-foot{margin-top:auto;padding-top:12px;border-top:1px solid var(--line)}
.side-tools{display:flex;gap:4px;flex-wrap:wrap;padding:0 4px}
.tool{border:1px solid var(--line);background:transparent;color:var(--dim);
  border-radius:6px;padding:5px 8px;font-size:11.5px;cursor:pointer;flex:1;min-width:0}
.tool:hover{color:var(--brand);border-color:var(--brand)}

/* ── 顶栏 ── */
.topbar{grid-column:2;grid-row:1;display:flex;align-items:center;justify-content:space-between;
  gap:12px;padding:0 24px;border-bottom:1px solid var(--line);background:var(--panel);
  position:sticky;top:0;z-index:30}
.pt{font-size:15px;font-weight:650;line-height:1.1}
.ps{font-size:11.5px;color:var(--dim);margin-top:2px}
.tb-right{display:flex;gap:8px;align-items:center}
.kbtn{display:flex;align-items:center;gap:8px;background:var(--bg);border:1px solid var(--line);
  color:var(--dim);border-radius:7px;padding:6px 10px;font-size:12px;cursor:pointer}
.kbtn:hover{border-color:var(--brand);color:var(--brand)}
kbd{font-family:ui-monospace,Consolas,monospace;font-size:10.5px;background:var(--chip);
  border:1px solid var(--line);border-radius:4px;padding:1px 5px;color:var(--dim)}

/* ── 主区 ── */
main{grid-column:2;grid-row:2;padding:20px 24px 70px;max-width:none;width:100%}
.foot{display:none}

/* ── 概览可视化 ── */
.viz{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:14px}
.viz .card{margin:0}
.distbar{display:flex;height:12px;border-radius:6px;overflow:hidden;background:var(--chip);margin:8px 0}
.distbar span{display:block;height:100%}
.legend{display:flex;gap:12px;flex-wrap:wrap;font-size:11.5px;color:var(--dim)}
.legend i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.cov{height:9px;border-radius:5px;background:var(--chip);overflow:hidden;margin:8px 0 6px}
.cov>i{display:block;height:100%;background:var(--ok)}

/* ── 告警分区 ── */
.att-group{margin-bottom:14px}
.att-h{display:flex;align-items:center;gap:8px;font-size:12.5px;font-weight:650;margin:0 0 6px}
.p0h{color:var(--bad)} .p1h{color:var(--warn)} .p2h{color:var(--dim)}
.pbadge{font-size:10px;font-weight:700;padding:1px 6px;border-radius:5px;color:#fff}
.pbadge.P0{background:var(--bad)} .pbadge.P1{background:var(--warn)} .pbadge.P2{background:var(--dim)}

/* ── 可排序表头 ── */
th.sortable{cursor:pointer;user-select:none;white-space:nowrap}
th.sortable:hover{color:var(--brand)}
th .si{font-size:9px;opacity:.55;margin-left:3px}

/* ── 命令面板 ── */
.cmdk{position:fixed;inset:0;z-index:60;display:none;background:rgba(0,0,0,.42);
  padding-top:12vh;justify-content:center}
.cmdk.on{display:flex}
.cmdk-box{width:min(620px,92vw);height:fit-content;max-height:70vh;background:var(--panel);
  border:1px solid var(--line);border-radius:12px;box-shadow:0 24px 60px rgba(0,0,0,.32);
  display:flex;flex-direction:column;overflow:hidden}
.cmdk-box input{border:0;border-bottom:1px solid var(--line);border-radius:0;
  padding:14px 16px;font-size:14px;background:transparent}
.cmdk-box input:focus{outline:none}
.cmdk-list{overflow:auto;padding:6px}
.cmdk-item{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:7px;
  cursor:pointer;font-size:13px}
.cmdk-item.sel{background:var(--chip)}
.cmdk-item .sub{color:var(--dim);font-size:11.5px;margin-left:auto}

/* ── Toast ── */
#toasts{position:fixed;right:18px;bottom:18px;z-index:80;display:flex;flex-direction:column;gap:8px}
.toast{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--brand);
  border-radius:8px;padding:9px 13px;font-size:12.5px;box-shadow:0 8px 24px rgba(0,0,0,.2);
  max-width:340px;animation:tin .18s ease}
.toast.ok{border-left-color:var(--ok)} .toast.bad{border-left-color:var(--bad)}
@keyframes tin{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}

/* ── 密度 ── */
html[data-density=compact] td,html[data-density=compact] th{padding:4px 7px}
html[data-density=compact] .card{padding:11px 13px;margin-bottom:10px}
html[data-density=compact] body{font-size:13px}

/* ── 显式主题（覆盖跟随系统） ── */
html[data-theme=light]{--bg:#f6f7f9;--panel:#fff;--ink:#1b1f24;--dim:#5c6672;--line:#dde1e6;
  --brand:#1f4f8f;--ok:#137a4b;--warn:#9a6400;--bad:#a62a2a;--chip:#eef1f5;color-scheme:light}
html[data-theme=dark]{--bg:#14171b;--panel:#1b1f25;--ink:#e6e9ee;--dim:#9aa4b2;--line:#2c323a;
  --brand:#7aa7e0;--ok:#4fb783;--warn:#d5a13a;--bad:#e0736f;--chip:#232830;color-scheme:dark}

/* ── 窄屏：侧栏折叠为顶部横向 ── */
@media (max-width:900px){
  body{grid-template-columns:1fr;grid-template-rows:auto auto 1fr}
  header{grid-column:1;grid-row:1;height:auto;position:static;border-right:0;
    border-bottom:1px solid var(--line)}
  header .tabs{flex-direction:row;overflow-x:auto}
  header .tabs button{border-left:0;border-bottom:2px solid transparent;border-radius:0;
    white-space:nowrap;width:auto}
  header .tabs button.on{box-shadow:none;border-bottom-color:var(--brand)}
  .side-foot{margin-top:8px} .brand{padding-bottom:8px}
  .topbar{grid-column:1;grid-row:2;padding:0 16px}
  main{grid-column:1;grid-row:3;padding:16px}
  .viz{grid-template-columns:1fr}
}

/* ── v2.1：抽屉分页 / 时间线 / 批量选择 / 窄屏收列 ── */
.dw-tabs{display:flex;gap:2px;border-bottom:1px solid var(--line);padding:0 20px;
  background:var(--panel);position:sticky;top:0;z-index:2}
.dw-tabs button{border:0;background:transparent;color:var(--dim);padding:10px 12px;
  font-size:12.5px;cursor:pointer;border-bottom:2px solid transparent}
.dw-tabs button.on{color:var(--brand);border-bottom-color:var(--brand);font-weight:600}
.dw-pane{display:none} .dw-pane.on{display:block}

.tl{list-style:none;margin:0;padding:0}
.tl li{display:flex;gap:10px;align-items:baseline;padding:7px 2px;
  border-bottom:1px solid var(--line);font-size:12.5px}
.tl li:last-child{border-bottom:0}
.tl .t{color:var(--dim);font-size:11.5px;white-space:nowrap;margin-left:auto;
  font-family:ui-monospace,Consolas,monospace}
.tl .k{font-size:10px;padding:1px 6px;border-radius:5px;background:var(--chip);
  color:var(--dim);flex:none}

.pickbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.pickbar input[type=search]{width:auto;min-width:180px;flex:1}
.picklist{display:flex;flex-wrap:wrap;gap:6px 14px}
.picklist label{display:inline-flex;align-items:center;gap:6px;color:inherit;
  font-size:13px;margin:0}
.picklist input{width:auto}
.selcnt{font-size:12px;color:var(--dim);white-space:nowrap}

@media (max-width:760px){ .col-opt{display:none} }

/* ── v2.2：导航徽标 / 更新时间 / 复制 / 行悬停 ── */
.nb{margin-left:auto;font-size:10.5px;padding:0 6px;border-radius:8px;
  background:var(--chip);color:var(--dim);min-width:18px;text-align:center;line-height:17px}
.nb.bad{background:var(--bad);color:#fff}
.nb:empty{display:none}
.upd{font-size:11.5px;color:var(--dim);white-space:nowrap;
  font-family:ui-monospace,Consolas,monospace}
table tr:hover>td{background:var(--chip)}
.cpy{border:0;background:transparent;color:var(--dim);cursor:pointer;font-size:11px;
  padding:0 3px;opacity:0;transition:opacity .12s}
tr:hover .cpy{opacity:1}
.subh{font-size:12.5px;margin:0 0 6px;display:flex;align-items:center;gap:8px}
.subh .hint{font-weight:400}
tr.sel>td{background:var(--chip)}
tr.sel>td:first-child{box-shadow:inset 3px 0 0 var(--brand)}
td:last-child{white-space:nowrap}
tr.grp-row>td{background:var(--chip);font-size:11.5px;color:var(--dim);
  font-weight:650;letter-spacing:.3px;padding-top:10px}
.cmdk-grp{font-size:10.5px;color:var(--dim);padding:6px 10px 2px;
  text-transform:uppercase;letter-spacing:.4px}
"""

_BODY = """
<header>
  <div class="brand"><div class="logo">AD</div>
    <div><div class="bname">元工具·AgentDesk</div><div class="bsub">web agent 管理面</div></div></div>
  <div class="tabs">
    <button id="tb-ov" onclick="go('ov')"><span class="ic">◧</span>概览<span class="nb" id="nb-ov"></span></button>
    <button id="tb-ag" onclick="go('ag')"><span class="ic">☰</span>名册<span class="nb" id="nb-ag"></span></button>
    <button id="tb-ch" onclick="go('ch')"><span class="ic">⇄</span>通道<span class="nb" id="nb-ch"></span></button>
    <button id="tb-ops" onclick="go('ops')"><span class="ic">⚙</span>管控</button>
    <button id="tb-ps" onclick="go('ps')"><span class="ic">⌕</span>解析</button>
    <button id="tb-gv" onclick="go('gv')"><span class="ic">⚖</span>治理</button>
    <button id="tb-bt" onclick="go('bt')"><span class="ic">⊞</span>批量</button>
    <button id="tb-ar" onclick="go('ar')"><span class="ic">▤</span>产物</button>
    <button id="tb-tr" onclick="go('tr')"><span class="ic">◷</span>痕迹</button>
  </div>
  <div class="side-foot">
    <div class="badges" id="badges"></div>
    <div class="side-tools">
      <button class="tool" onclick="openCmdk()" title="搜索执行体（Ctrl+K）">⌕ 搜索</button>
      <button class="tool" onclick="cycleTheme()" title="主题：跟随系统 / 浅色 / 深色">◐ 主题</button>
      <button class="tool" onclick="cycleDensity()" title="密度：舒适 / 紧凑">≡ 密度</button>
    </div>
  </div>
</header>
<div class="topbar">
  <div><div class="pt" id="page-title">概览</div>
    <div class="ps" id="page-sub">异常优先：先看待处理，再看全貌</div></div>
  <div class="tb-right">
    <span class="upd" id="upd-at">—</span>
    <button class="kbtn" onclick="refresh(true)" title="重新取一次 /api/state">刷新</button>
    <button class="kbtn" onclick="openCmdk()">搜索执行体 <kbd>Ctrl K</kbd></button>
  </div>
</div>
<main>
  <section id="ov" class="sec">
    <div class="kpis" id="ov-kpis"></div>
    <div class="viz" id="ov-viz"></div>
    <div class="card"><h2>需要处理 <span class="hint" id="att-cnt"></span></h2>
      <div id="att-list"></div></div>
    <div class="card"><h2>全局一览</h2><div id="ov-body"></div></div>
    <div class="card"><h2>最近活动 <span class="hint">（会话落盘 / 产物 / 痕迹，按时间倒序）</span></h2>
      <div id="ov-tl"></div></div>
  </section>

  <section id="ag" class="sec">
    <div class="card">
      <h2>新增 / 更新执行体</h2>
      <div class="row">
        <div><label>id（字母数字 . _ -）</label><input id="ag-id" placeholder="dev-1"></div>
        <div><label>名称</label><input id="ag-name" placeholder="开发一号"></div>
        <div><label>角色</label><select id="ag-role"></select></div>
        <div><label>模型</label><input id="ag-model" value="deepseek-chat"></div>
      </div>
      <div class="row"><div><label>长期约束（进系统提示）</label>
        <textarea id="ag-note" placeholder="例：只改 data/work 内的文件；回答先给结论。"></textarea></div></div>
      <button class="act" onclick="saveAgent()">保存</button>
      <span class="hint" id="ag-out"></span>
    </div>
    <div class="card"><h2>名册</h2>
      <div class="filters">
        <input id="ag-search" class="search" placeholder="搜 id / 名称 / 角色 / 功能…" oninput="renderRoster()">
        <select id="f-status" onchange="renderRoster()"><option value="">全部状态</option>
          <option value="active">在岗</option><option value="standby">待命</option>
          <option value="paused">暂停</option><option value="offline">离线</option></select>
        <select id="f-kind" onchange="renderRoster()"><option value="">全部类型</option>
          <option value="web">网页</option><option value="api">API</option>
          <option value="hybrid">组合</option><option value="external">外部</option></select>
        <select id="f-ev" onchange="renderRoster()"><option value="">全部证据态</option>
          <option value="__bad">异常（需复验/已否掉）</option>
          <option value="verified">已验证</option><option value="seed">种子</option>
          <option value="stale">需复验</option><option value="rejected">已否掉</option>
          <option value="none">无证据</option></select>
        <select id="f-grp" onchange="renderRoster()"><option value="">不分组</option>
          <option value="status">按状态分组</option><option value="kind">按类型分组</option></select>
        <span class="cnt" id="ag-cnt"></span>
        <button class="act ghost" onclick="exportRoster()" title="导出当前筛选/排序结果（CSV）">导出 CSV</button>
      </div>
      <div id="ag-list"></div>
      <div id="ev-out" class="hint" style="margin-top:8px;white-space:pre-wrap"></div>
    </div>

    <div class="card"><h2>执行体设定（状态 / 特殊设定 / 特别功能）</h2>
      <div class="hint" style="margin-bottom:8px">
        类型与角色对齐 V1：董事会/总经理/教官，title 即 CC-*-INST 分身码，brain 为思/做/省。
        特殊设定逐行一条；特别功能也会写回名册，便于检索。
      </div>
      <div class="row">
        <div><label>执行体</label><select id="set-id" onchange="fillSettings()"></select></div>
        <div><label>状态</label><select id="set-status">
          <option value="active">在岗 active</option>
          <option value="standby">待命 standby</option>
          <option value="paused">暂停 paused</option>
          <option value="offline">离线 offline</option>
        </select></div>
        <div><label>温度</label><input id="set-temp" value="0.7"></div>
        <div><label>max_tokens</label><input id="set-max" value="1600"></div>
      </div>
      <div class="row">
        <div><label>特殊设定（逐行）</label><textarea id="set-special" placeholder="例：回答先给结论，再给证据&#10;禁止替用户拍板"></textarea></div>
        <div><label>特别功能（逐行）</label><textarea id="set-functions" placeholder="例：代码审查&#10;需求拆解"></textarea></div>
      </div>
      <div class="row">
        <div><label>系统提示补充</label><textarea id="set-extra" placeholder="追加到系统提示的长期口径"></textarea></div>
        <div><label>并发上限</label><input id="set-conc" value="1"></div>
        <div><label>日限额（0=不限）</label><input id="set-quota" value="0"></div>
      </div>
      <button class="act" onclick="saveSettings()">保存设定</button>
      <button class="act ghost" onclick="fillSettings()">读取</button>
      <pre id="set-out" class="mono"></pre>
    </div>

    <div class="card"><h2>生成分身</h2>
      <div class="hint" style="margin-bottom:8px">同类型可多分身：复制角色/类型/能力/设定，instance_of 指向基础体。</div>
      <div class="row">
        <div><label>基础执行体</label><select id="clone-base"></select></div>
        <div><label>新分身 id</label><input id="clone-id" placeholder="workbuddy-2"></div>
        <div><label>名称（可空）</label><input id="clone-name"></div>
      </div>
      <button class="act" onclick="cloneAgent()">生成分身</button>
      <span class="hint" id="clone-out"></span>
    </div>

    <div class="card"><h2>新建 API 执行体</h2>
      <div class="hint" style="margin-bottom:8px">
        只入名册并尝试切 API 通道；未配置 DEEPSEEK_API_KEY 时会明确提示，不会删名册、不会伪造成功。
      </div>
      <div class="row">
        <div><label>id</label><input id="api-id" placeholder="api-dev-1"></div>
        <div><label>名称</label><input id="api-name" placeholder="API 开发一号"></div>
        <div><label>角色</label><select id="api-role"></select></div>
        <div><label>模型</label><select id="api-model">
          <option value="deepseek-chat">deepseek-chat（快）</option>
          <option value="deepseek-reasoner">deepseek-reasoner（推理）</option>
        </select></div>
      </div>
      <button class="act" onclick="addApiAgent()">新建 API 执行体</button>
      <pre id="api-out" class="mono"></pre>
    </div>
  </section>

  <section id="ch" class="sec">
    <div class="card"><h2>通道</h2>
      <div class="hint" style="margin-bottom:10px">
        激活会新开一个网页会话并发送开场白（唯一会真的往网页发消息的动作）。
        手工绑定不碰浏览器。API 通道需要 DEEPSEEK_API_KEY。
      </div>
      <div class="ch-tools">
        <select id="ch-filter" onchange="renderChannels()">
          <option value="">全部通道</option>
          <option value="todo">需处理（未绑定 / 健康异常）</option>
          <option value="unbound">未绑定</option>
          <option value="bad">健康异常</option>
          <option value="bound">已绑定</option>
        </select>
        <span class="cnt" id="ch-cnt"></span>
      </div>
      <div id="ch-list"></div>
    </div>
    <div class="card"><h2>对当前执行体发消息</h2>
      <div class="row"><div><label>执行体</label><select id="ch-target"></select></div>
        <div><label>等待秒数（网页版）</label><input id="ch-wait" value="150"></div></div>
      <div class="row"><div><label>内容</label><textarea id="ch-text"></textarea></div></div>
      <button class="act" onclick="doSend(false)">只发</button>
      <button class="act" onclick="doSend(true)">发并等回复</button>
      <button class="act ghost" onclick="doPull()">拉全文</button>
      <button class="act ghost" onclick="doHealth()">健康检查</button>
      <pre id="ch-out" class="mono"></pre>
    </div>
  </section>

  <section id="ops" class="sec">
    <div class="card"><h2>受管单元（六个马维斯 + 三个 WorkBuddy + DeepSeek API）</h2>
      <div class="hint" style="margin-bottom:10px">
        启动 = 槽位置为在岗（本机宿主客户端没开时尝试拉起）；停止 = 槽位置为暂停（不杀客户端进程）；
        重启 = 停止后启动；验证 = 逐项核对 名册 / 通道 / 派工目录 / 工作包 / 交付目录 / 宿主客户端，
        并追加一条证据。启停真值是名册状态，验证缓存与事件落 <span class="mono">data/lifecycle.json</span>。
      </div>
      <div id="ops-units"></div>
      <div style="margin-top:10px">
        <button class="act" onclick="opsVerifyAll()">全部验证</button>
        <span class="hint" id="ops-msg"></span>
      </div>
    </div>
    <div class="card" id="ops-rules-card"><h2>启动提示词与能力规则</h2>
      <div class="hint" style="margin-bottom:10px">
        每个受管单元一份<b>能力规则</b>（逐条写、可多行）；改完点「保存规则」，该单元的启动提示词随之更新。
        点单元行的「复制提示词」或下方「复制该单元启动提示词」，把提示词整段粘贴到对应聊天即可启动：
        提示词包含<b>管理路径</b>，路径下面紧跟<b>智能体名称</b>与<b>能力规则</b>，以及工作包 / 交付路径。
        自定义规则存 <span class="mono">data/lifecycle.json</span>，「恢复默认」回到内置模板。
      </div>
      <div class="row">
        <div><label>受管单元</label><select id="ops-rule-unit" onchange="opsLoadRules()"></select></div>
        <div><label>规则状态</label><div><span class="pill" id="ops-rule-badge">—</span></div></div>
      </div>
      <div class="row"><div><label>能力规则（逐条，可多行）</label><textarea id="ops-rule-text" style="min-height:150px"></textarea></div></div>
      <div class="dw-acts">
        <button class="act" onclick="opsSaveRules()">保存规则</button>
        <button class="act ghost" onclick="opsResetRules()">恢复默认</button>
        <button class="act ghost" onclick="opsCopyPrompt(document.getElementById('ops-rule-unit').value)">复制该单元启动提示词</button>
      </div>
      <pre id="ops-rule-out" class="mono"></pre>
    </div>
    <div class="card"><h2>DeepSeek API</h2>
      <div id="ops-api"></div>
      <div class="dw-acts" style="margin-top:8px">
        <button class="act" onclick="apiVerify()">验证 API（真实调用）</button>
        <button class="act ghost" onclick="opsAct('deepseek-api','lifecycle_start')">启动</button>
        <button class="act ghost" onclick="opsAct('deepseek-api','lifecycle_stop')">停止</button>
      </div>
      <pre id="ops-api-out" class="mono"></pre>
    </div>
    <div class="card"><h2>宿主客户端进程（按机器）</h2>
      <div id="ops-hosts"></div>
      <pre id="ops-host-out" class="mono"></pre>
    </div>
    <div class="card"><h2>最近管控事件</h2><div id="ops-events"></div></div>
  </section>

  <section id="ps" class="sec">
    <div class="card"><h2>站点解析方式（选择器）</h2>
      <div class="hint" style="margin-bottom:8px">
        与 pro5 通用适配器同口径：9 类选择器。默认值在代码里；本站覆盖存
        <span class="mono">data/parsers/&lt;site&gt;.json</span>，只存差异。
        「探测」只读：只计数与取样，不点击、不发送、不滚动。
      </div>
      <div class="row">
        <div><label>站点</label><select id="ps-site" onchange="fillParser()"></select></div>
        <div><label>来源</label><input id="ps-source" readonly placeholder="default / custom"></div>
        <div><label>URL</label><input id="ps-url" readonly></div>
      </div>
      <div id="ps-fields"></div>
      <div class="row"><div><label>备注</label><input id="ps-note" placeholder="例：2026-11-17 实测回复容器改版"></div></div>
      <button class="act" onclick="saveParser()">保存解析</button>
      <button class="act ghost" onclick="probeParser()">只读探测</button>
      <button class="act ghost" onclick="fillParser()">读取</button>
      <pre id="ps-out" class="mono"></pre>
    </div>
  </section>

  <section id="gv" class="sec">
    <div class="card">
      <h2>项目治理（只读投影）</h2>
      <div class="hint" style="margin-bottom:10px">
        阶段机 / 评审票 / 签收状态来自工程库，<b>只读</b>：本页不建票、不投票、不签收。
        签收权永远在 owner；要处置请到项目原生管理台。数据不可用时如实标注，不伪造进度。
      </div>
      <div id="gv-body"></div>
    </div>
    <div class="card"><h2>评审票（待签收优先）</h2><div id="gv-reviews"></div></div>
    <div class="card"><h2>最近治理事件</h2><div id="gv-events"></div></div>
  </section>

  <section id="bt" class="sec">
    <div class="card"><h2>批量派发</h2>
      <div class="hint" style="margin-bottom:8px">最多 5 个执行体、3 并发；先「预检」确认谁可发（只读、不发消息），再开始。每份回复各自落盘到 data/sessions/。</div>
      <div class="pickbar">
        <input type="search" id="bt-q" placeholder="搜执行体…" oninput="renderBatch()">
        <button class="act ghost" onclick="pickAll(true)">全选</button>
        <button class="act ghost" onclick="pickAll(false)">清空</button>
        <span class="selcnt" id="bt-cnt"></span>
      </div>
      <div class="picklist" id="bt-pick" style="margin-bottom:8px"></div>
      <div class="row"><div><label>同一个问题</label><textarea id="bt-text"></textarea></div></div>
      <button class="act" onclick="manySend()">开始</button>
      <button class="act ghost" onclick="preflightAll()">预检（只读）</button>
      <button class="act ghost" onclick="manyStatus()">刷新进度</button>
      <div id="bt-result" style="margin-top:8px"></div>
      <pre id="bt-out" class="mono"></pre>
    </div>
  </section>

  <section id="ar" class="sec">
    <div class="card"><h2>产物</h2>
      <div class="hint" style="margin-bottom:8px">
        把某个执行体的最后一次回复落成文件。默认只预览；确认后写入 data/artifacts/，并标注「未经评审」。
      </div>
      <div class="row"><div><label>执行体</label><select id="ar-target"></select></div>
        <div><label>标题（可空）</label><input id="ar-title"></div></div>
      <div class="row"><div><label>正文（留空则用该执行体 last_reply）</label>
        <textarea id="ar-text"></textarea></div></div>
      <button class="act ghost" onclick="artifact(true)">预览</button>
      <button class="act" onclick="artifact(false)">写入</button>
      <pre id="ar-out" class="mono"></pre>
      <h2 style="margin-top:16px">已落盘</h2><div id="ar-list"></div>
    </div>
  </section>

  <section id="tr" class="sec">
    <div class="card"><h2>痕迹 <span class="hint">（会话落盘 / 其它痕迹，按时间倒序）</span></h2>
      <div class="pickbar"><input type="search" id="tr-q" placeholder="搜文件名…" oninput="renderTrace()"></div>
      <div id="tr-body"></div></div>
  </section>
</main>
<div class="mask" id="dw-mask" onclick="closeWorkbench()"></div>
<aside class="drawer" id="drawer" aria-label="执行体工作台">
  <div class="dw-head"><h2 id="dw-title">执行体工作台</h2>
    <button class="x" onclick="closeWorkbench()" title="关闭">×</button></div>
  <div class="dw-body" id="dw-body"></div>
</aside>
<div class="cmdk" id="cmdk" onclick="if(event.target===this)closeCmdk()">
  <div class="cmdk-box">
    <input id="cmdk-q" placeholder="搜索执行体：id / 名称 / 功能…（↑↓ 选择，Enter 打开，Esc 关闭）"
      oninput="cmdkRender()" onkeydown="cmdkKey(event)">
    <div class="cmdk-list" id="cmdk-list"></div>
  </div>
</div>
<div class="cmdk" id="help" onclick="if(event.target===this)closeHelp()">
  <div class="cmdk-box" style="padding:18px 22px">
    <h2 style="margin:0 0 4px;font-size:15px">快捷键</h2>
    <div class="hint" style="margin-bottom:12px">按 Esc 关闭</div>
    <div class="kv" style="grid-template-columns:150px 1fr">
      <div class="k mono">Ctrl / ⌘ + K</div><div>命令面板（搜执行体 / 跳页签）</div>
      <div class="k mono">j / k</div><div>名册：上下移动选中行</div>
      <div class="k mono">Enter</div><div>名册：打开选中的执行体</div>
      <div class="k mono">/</div><div>名册：聚焦搜索框</div>
      <div class="k mono">?</div><div>显示本帮助</div>
      <div class="k mono">Esc</div><div>关闭抽屉 / 面板</div>
    </div>
  </div>
</div>
<div class="cmdk" id="viewer" onclick="if(event.target===this)closeViewer()">
  <div class="cmdk-box" style="width:min(880px,94vw);max-height:84vh">
    <div class="dw-head" style="padding:11px 16px">
      <h2 id="viewer-title" style="font-size:14px">预览</h2>
      <button class="x" onclick="closeViewer()" title="关闭">×</button>
    </div>
    <pre id="viewer-body" class="mono" style="margin:0;border:0;border-radius:0;
      flex:1;max-height:none;overflow:auto;padding:14px 16px"></pre>
  </div>
</div>
<div id="toasts"></div>
<div class="foot">
  只读投影 + 受控写。写动作只落本工程 data/ 目录；签收权永远在人；本页不读取任何凭据原文。
</div>
"""

_JS = r"""
var TK = __TOKEN__;
var ST = __STATE__;
var TAB = "ov";
var PICK = {};
var OV_EXPAND = false;
var SELROW = null;
var GV_FILTER = '';
var MANY_POLL = null;
var SORT = {roster:null, ch:null};
var CMDK = {items:[], sel:0};
var PAGE_META = {
  ov:['概览','异常优先：先看待处理，再看全貌'],
  ag:['名册','类型 / 状态 / 能力 / 分身，一眼可筛可排'],
  ch:['通道','网页版与 API 通道；激活会真的往网页发消息'],
  ops:['管控','九个槽位 + DeepSeek API：启动 / 停止 / 重启 / 验证，画面直接点'],
  ps:['解析','站点选择器（只存差异），探测只读不点击'],
  gv:['治理','项目阶段与评审票只读投影，不建票、不签收'],
  bt:['批量','最多 5 个执行体、3 并发；先预检再发'],
  ar:['产物','最后一次回复落盘，标注未经评审'],
  tr:['痕迹','会话落盘与其它痕迹，按时间倒序']
};

function go(k){ TAB = k;
  document.querySelectorAll('.sec').forEach(function(s){s.classList.remove('on')});
  var el=document.getElementById(k); if(el) el.classList.add('on');
  document.querySelectorAll('.tabs button').forEach(function(b){b.classList.remove('on')});
  var tb=document.getElementById('tb-'+k); if(tb) tb.classList.add('on');
  var meta=PAGE_META[k]||['',''];
  var pt=document.getElementById('page-title'); if(pt) pt.textContent=meta[0];
  var ps=document.getElementById('page-sub'); if(ps) ps.textContent=meta[1];
  document.title = (meta[0]||'') + ' · 元工具-AgentDesk';
  history.replaceState(null,'','?tab='+k);
  if(k==='ps') fillParser();
}
// 从驾驶舱/徽章跳名册：先套好筛选再渲染，免得「跳过去还得自己点下拉」
function goRoster(preset){
  ['f-status','f-kind','f-ev'].forEach(function(id){
    var el=document.getElementById(id); if(el) el.value='';
  });
  var q=document.getElementById('ag-search'); if(q) q.value='';
  var st=document.getElementById('f-status'), ev=document.getElementById('f-ev');
  if(preset==='active' && st) st.value='active';
  else if(preset==='ev-bad' && ev) ev.value='__bad';
  else if(preset==='verified' && ev) ev.value='verified';
  renderRoster();
  go('ag');
}
// 从驾驶舱跳通道：带上筛选值（已绑定 / 需处理）
function goChannel(f){
  var el=document.getElementById('ch-filter'); if(el) el.value=f||'';
  renderChannels();
  go('ch');
}
function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g,function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];}); }
function post(a,p){
  if(!TK) return Promise.resolve({ok:false,why:'只读模式：本页未获写令牌，写动作不会发出'});
  return fetch('/api/action',{method:'POST',
    headers:{'Content-Type':'application/json','X-Console-Token':TK},
    body:JSON.stringify({action:a,params:p||{}})})
  .then(function(r){return r.json()})
  .catch(function(e){return {ok:false,why:'请求失败 '+e}});
}
function state(){ return fetch('/api/state?tab='+TAB).then(function(r){return r.json()}); }

// ── Toast 通知（动作结果不再只埋在某个页签的 <pre> 里）──────────
function toast(msg,kind){
  var box=document.getElementById('toasts'); if(!box) return;
  var d=document.createElement('div'); d.className='toast '+(kind||'');
  d.textContent=String(msg==null?'':msg); box.appendChild(d);
  setTimeout(function(){ d.style.transition='opacity .2s'; d.style.opacity='0';
    setTimeout(function(){ if(d.parentNode) d.parentNode.removeChild(d); },220); },3400);
}

// ── 主题 / 密度（localStorage 持久化，覆盖「跟随系统」）──────────
function applyTheme(t){
  if(t && t!=='auto') document.documentElement.setAttribute('data-theme',t);
  else document.documentElement.removeAttribute('data-theme');
  try{ localStorage.setItem('ad-theme',t||'auto'); }catch(e){}
}
function cycleTheme(){
  var cur=document.documentElement.getAttribute('data-theme')||'auto';
  var order=['auto','light','dark'], nx=order[(order.indexOf(cur)+1)%order.length];
  applyTheme(nx); toast('主题：'+({auto:'跟随系统',light:'浅色',dark:'深色'}[nx]));
}
function applyDensity(d){
  if(d==='compact') document.documentElement.setAttribute('data-density','compact');
  else document.documentElement.removeAttribute('data-density');
  try{ localStorage.setItem('ad-density',d||'normal'); }catch(e){}
}
function cycleDensity(){
  var cur=document.documentElement.getAttribute('data-density')==='compact'?'compact':'normal';
  var nx=cur==='compact'?'normal':'compact';
  applyDensity(nx); toast('密度：'+(nx==='compact'?'紧凑':'舒适'));
}

// ── 命令面板（Ctrl+K）：搜执行体或跳页签 ────────────────────
function cmdkItems(q){
  q=(q||'').trim().toLowerCase();
  var st=ST||{}, out=[];
  var pages=[['ov','概览'],['ag','名册'],['ch','通道'],['ops','管控'],['ps','解析'],
             ['gv','治理'],['bt','批量'],['ar','产物'],['tr','痕迹']];
  pages.forEach(function(p){
    if(!q || p[1].indexOf(q)>=0)
      out.push({t:p[1], s:'页签', group:'页签',
        act:(function(k){return function(){go(k);};})(p[0])});
  });
  (st.agents||[]).forEach(function(a){
    var hay=[a.id,a.name,(a.functions||[]).join(' ')].join(' ').toLowerCase();
    if(q && hay.indexOf(q)<0) return;
    out.push({t:a.name||a.id, s:a.id, group:'执行体',
      act:(function(id){return function(){openWorkbench(id);};})(a.id)});
  });
  return out.slice(0,40);
}
function openCmdk(){
  var m=document.getElementById('cmdk'); if(!m) return;
  m.classList.add('on');
  var q=document.getElementById('cmdk-q'); if(q){ q.value=''; }
  CMDK.sel=0; cmdkRender();
  if(q){ q.focus(); }
}
function closeCmdk(){ var m=document.getElementById('cmdk'); if(m) m.classList.remove('on'); }
function cmdkRender(){
  CMDK.items=cmdkItems((document.getElementById('cmdk-q')||{}).value||'');
  var list=document.getElementById('cmdk-list'); if(!list) return;
  if(!CMDK.items.length){ list.innerHTML='<div class="hint" style="padding:14px">没有匹配项</div>'; return; }
  var html='', last=null;
  CMDK.items.forEach(function(it,i){
    if(it.group!==last){ html+='<div class="cmdk-grp">'+esc(it.group||'')+'</div>'; last=it.group; }
    html+='<div class="cmdk-item '+(i===CMDK.sel?'sel':'')+'" onclick="cmdkGo('+i+')">'+
      '<span>'+esc(it.t)+'</span><span class="sub">'+esc(it.s)+'</span></div>';
  });
  list.innerHTML=html;
}
function cmdkGo(i){ var it=CMDK.items[i]; if(!it) return; closeCmdk(); it.act(); }
function cmdkKey(e){
  if(e.key==='ArrowDown'){ e.preventDefault();
    CMDK.sel=Math.min(CMDK.sel+1, CMDK.items.length-1); cmdkRender(); }
  else if(e.key==='ArrowUp'){ e.preventDefault();
    CMDK.sel=Math.max(CMDK.sel-1, 0); cmdkRender(); }
  else if(e.key==='Enter'){ e.preventDefault(); cmdkGo(CMDK.sel); }
  else if(e.key==='Escape'){ closeCmdk(); }
}

// ── 告警分级：前端从 level + why 推导 P0/P1/P2（不改页面契约）────
function prioOf(a){
  var w=a.why||'';
  if(/证据失败|健康异常/.test(w)) return 'P0';
  if(/需复验|未绑定/.test(w)) return 'P1';
  return 'P2';
}

// ── 表格排序 ───────────────────────────────────────────
function si(key){
  if(!SORT.roster || SORT.roster.key!==key) return '<span class="si">↕</span>';
  return '<span class="si">'+(SORT.roster.dir>0?'↑':'↓')+'</span>';
}
function ci(key){
  if(!SORT.ch || SORT.ch.key!==key) return '<span class="si">↕</span>';
  return '<span class="si">'+(SORT.ch.dir>0?'↑':'↓')+'</span>';
}
function rosterVal(a,key){
  if(key==='ev'){ var o={verified:0,seed:1,none:2,stale:3,rejected:4};
    var s=((a.evidence||{}).state)||'none'; return (o[s]!=null?o[s]:9); }
  if(key==='status'){ var m={active:0,standby:1,paused:2,offline:3};
    var v=m[a.status||'active']; return (v!=null?v:9); }
  if(key==='kind'){ var k={web:0,api:1,hybrid:2,external:3};
    var x=k[a.kind||'web']; return (x!=null?x:9); }
  return String(a[key]||'').toLowerCase();
}
function sortRoster(key){
  if(SORT.roster && SORT.roster.key===key) SORT.roster.dir=-SORT.roster.dir;
  else SORT.roster={key:key,dir:1};
  renderRoster();
}
function sortChannels(key){
  if(SORT.ch && SORT.ch.key===key) SORT.ch.dir=-SORT.ch.dir;
  else SORT.ch={key:key,dir:1};
  renderChannels();
}
// 名册键盘导航：j/k 移动选中行，Enter 打开（口径与当前筛选/排序一致）
function moveSel(d){
  var ids=rosterFiltered().list.map(function(a){ return a.id; });
  if(!ids.length) return;
  var i=ids.indexOf(SELROW);
  var ni = i<0 ? (d>0?0:ids.length-1) : Math.max(0, Math.min(ids.length-1, i+d));
  SELROW = ids[ni];
  renderRoster();
  var el=document.querySelector('tr.sel');
  if(el && el.scrollIntoView) el.scrollIntoView({block:'nearest'});
}
function openHelp(){ var el=document.getElementById('help'); if(el) el.classList.add('on'); }
function closeHelp(){ var el=document.getElementById('help'); if(el) el.classList.remove('on'); }

// ── 概览可视化：证据分布条 + 通道覆盖率 ──────────────────────
// 概览「处理」按钮：按原因直接落到最相关的抽屉页签，少点一次
function tabFor(a){
  var w=a.why||'';
  if(/证据/.test(w)) return 'ev';
  if(/健康|绑定/.test(w)) return 'act';
  return 'ov';
}

function renderViz(st, ec){
  var el=document.getElementById('ov-viz'); if(!el) return;
  var total=(st.counts&&st.counts.agents)||0;
  var denom=Math.max(total,1);
  var segs=[['verified',ec.verified||0,'var(--ok)'],['seed',ec.seed||0,'var(--brand)'],
            ['stale',ec.stale||0,'var(--warn)'],['rejected',ec.rejected||0,'var(--bad)'],
            ['none',ec.none||0,'var(--chip)']];
  var names={verified:'已验证',seed:'种子',stale:'需复验',rejected:'已否掉',none:'无证据'};
  var bar=segs.map(function(s){
    return s[1] ? '<span style="width:'+(s[1]*100/denom)+'%;background:'+s[2]+
      '" title="'+names[s[0]]+' '+s[1]+'"></span>' : '';
  }).join('');
  var legend=segs.map(function(s){
    return '<span><i style="background:'+s[2]+'"></i>'+names[s[0]]+' '+s[1]+'</span>';
  }).join('');
  var bound=((st.counts&&st.counts.bound_web)||0)+((st.counts&&st.counts.bound_api)||0);
  var cov=total?Math.round(bound*100/total):0;
  el.innerHTML=
    '<div class="card"><h2>证据分布</h2><div class="distbar">'+bar+'</div>'+
      '<div class="legend">'+legend+'</div></div>'+
    '<div class="card"><h2>通道覆盖</h2><div class="cov"><i style="width:'+cov+'%"></i></div>'+
      '<div class="hint">已绑定 '+bound+' / '+total+' 个执行体（'+cov+'%）；'+
      '未绑定的网页执行体会进入待处理。</div></div>';
}

// 最近活动：合并 会话落盘 / 产物 / 痕迹，按时间倒序取前 10 条（只读投影，不额外取数）
function renderTimeline(st){
  var el=document.getElementById('ov-tl'); if(!el) return;
  var items=[];
  (st.sessions||[]).forEach(function(x){ items.push({at:x.at, kind:'会话', name:x.name}); });
  (st.artifacts||[]).forEach(function(x){ items.push({at:x.at, kind:'产物', name:x.name}); });
  (st.trace||[]).forEach(function(x){ items.push({at:x.at, kind:'痕迹', name:x.name}); });
  items.sort(function(a,b){ return String(b.at).localeCompare(String(a.at)); });
  items=items.slice(0,10);
  if(!items.length){ el.innerHTML='<div class="hint">还没有落盘记录。</div>'; return; }
  el.innerHTML='<ul class="tl">'+items.map(function(x){
    return '<li><span class="k">'+esc(x.kind)+'</span><span class="mono">'+esc(x.name)+'</span>'+
      '<span class="t">'+esc(x.at)+'</span></li>';
  }).join('')+'</ul>';
}

function renderBadges(st){
  var b=[];
  var bo = st.browser && st.browser.open;
  b.push('<span class="b '+(bo?'on':'off')+'">浏览器 CDP '+(st.browser?st.browser.port:'')+
    (bo?' 在线':(bo===false?' 未连上':' 未探测'))+'</span>');
  b.push('<span class="b '+(st.api&&st.api.configured?'on':'warn')+'">API '+
    (st.api&&st.api.configured?'已配置':'未配置 DEEPSEEK_API_KEY')+'</span>');
  b.push('<span class="b">执行体 '+st.counts.agents+'</span>');
  b.push('<span class="b">网页绑定 '+st.counts.bound_web+'</span>');
  b.push('<span class="b">API 绑定 '+st.counts.bound_api+'</span>');
  // 覆盖率（防止「库自我感觉良好」）：有真发硬证据的只有几个，摆出来
  var ec = st.evidence_counts || {};
  b.push('<span class="b clickable '+(ec.verified?'on':'warn')+'" onclick="goRoster(\'verified\')" title="verified=有归档硬证据；seed=只有单点证据；rejected=最近一次失败；点击查看已验证的执行体">'+
    '真发证据 '+(ec.verified||0)+'/'+st.counts.agents+'</span>');
  if (ec.rejected) b.push('<span class="b warn clickable" onclick="goRoster(\'ev-bad\')" title="点击查看证据异常的执行体">反例 '+ec.rejected+'</span>');
  b.push('<span class="b" title="源码指纹：与 /api/health 对比可发现第二个实例">src '+
    ((st.product&&st.product.source_sha)||'?')+'</span>');
  b.push('<span class="b">v'+st.product.version+'</span>');
  document.getElementById('badges').innerHTML = b.join('');
}

function render(st){
  ST = st; renderBadges(st);
  var selRoles = st.roles.map(function(r){
    return '<option value="'+esc(r.key)+'">'+esc(r.name)+'（'+esc(r.key)+'）</option>';}).join('');
  document.getElementById('ag-role').innerHTML = selRoles;
  var ar=document.getElementById('api-role'); if(ar) ar.innerHTML=selRoles;
  var ags = st.agents.map(function(a){
    return '<option value="'+esc(a.id)+'">'+esc(a.name)+' · '+esc(a.id)+'</option>';}).join('');
  ['set-id','clone-base'].forEach(function(id){
    var el=document.getElementById(id); if(el) el.innerHTML=ags;});
  var psOpts=(st.parsers||[]).map(function(p){
    return '<option value="'+esc(p.site)+'">'+esc(p.name)+'</option>';}).join('');
  var psEl=document.getElementById('ps-site'); if(psEl) psEl.innerHTML=psOpts;

  var opts = st.channels.map(function(c){
    return '<option value="'+esc(c.id)+'">'+esc(c.name)+' · '+esc(c.id)+
      (c.bound?' ['+(c.mode==='api-real'?'API':(c.mode==='dir-real'?'目录':'网页'))+']':' [未绑定]')+'</option>';}).join('');
  ['ch-target','ar-target'].forEach(function(id){
    var el=document.getElementById(id); if(el) el.innerHTML=opts;});

  // ── 概览：异常优先驾驶舱 ──
  renderCockpit(st);

  // 名册（类型 / 状态 / 功能 / 分身 一眼可见）——交给可筛选渲染器
  renderRoster();
  // 项目治理（只读投影）
  renderGovernance(st);
  // 管控（九个槽位 + DeepSeek API 的启停与验证）
  renderOps(st);
  // 侧栏徽标：导航本身就带信息量
  updateNav(st);
}

function gvSetFilter(v){ GV_FILTER=v; renderGovernance(ST); }
function renderGovernance(st){
  var g = st.governance || {};
  var body=document.getElementById('gv-body');
  var rv=document.getElementById('gv-reviews');
  var ev=document.getElementById('gv-events');
  if(!body) return;
  if(!g.available){
    body.innerHTML='<div class="pill warn">数据源不可用</div> <span class="hint">'+esc(g.note||'未配置治理库')+'</span>'+
      '<div class="hint" style="margin-top:8px">'+esc(g.db||'')+'</div>';
    rv.innerHTML='<div class="hint">无数据</div>'; ev.innerHTML='<div class="hint">无数据</div>';
    return;
  }
  // 进度条 + 判断
  var pct = g.total ? Math.round(g.done*100/g.total) : 0;
  var head='<div style="display:flex;gap:14px;align-items:baseline;flex-wrap:wrap">'+
    '<b style="font-size:15px">'+esc(g.label)+'</b>'+
    '<span class="pill '+(g.finished?'ok':'warn')+'">'+(g.finished?'已结项':'进行中')+'</span>'+
    '<span class="hint">'+g.done+' / '+g.total+' 阶段 · '+(g.current?('当前 '+esc(g.current)+' '+esc(g.current_name)):'无 active 阶段')+'</span></div>';
  var bar='<div style="height:9px;border-radius:5px;background:var(--chip);margin:12px 0;overflow:hidden">'+
    '<div style="height:100%;width:'+pct+'%;background:var(--ok)"></div></div>';
  var note='<div class="pill '+(g.pending_sign?'warn':(g.finished?'ok':''))+'">'+esc(g.my_action||'')+'</div>';
  body.innerHTML=head+bar+note;

  // 阶段格（含闸门标记）
  var cells=(g.stages||[]).map(function(s){
    var cls=s.status==='done'?'ok':(s.status==='active'?'warn':'');
    return '<span class="pill '+cls+'" title="'+esc(s.rule||'')+'">'+
      esc(s.id)+(s.gate?' ⚑':'')+'</span>';
  }).join(' ');
  body.innerHTML+='<div style="margin-top:12px;line-height:2">'+cells+'</div>'+
    '<div class="hint" style="margin-top:6px">⚑ = 评审闸门阶段，须过审并由 owner 签收方可推进。</div>';

  // 票：待签收优先 + 可按状态筛选（只读，不在这里建票/签收）
  var allRev=g.reviews||[];
  var rf=GV_FILTER||'';
  var rows=allRev.filter(function(r){
    if(rf==='pending') return r.relevant && r.verdict==='approve' && !r.signer;
    if(rf==='relevant') return !!r.relevant;
    if(rf==='approve') return r.verdict==='approve';
    if(rf==='revise') return r.verdict==='revise';
    return true;
  });
  rows=rows.slice().sort(function(a,b){
    var pa=(a.relevant && a.verdict==='approve' && !a.signer)?0:1;
    var pb=(b.relevant && b.verdict==='approve' && !b.signer)?0:1;
    if(pa!==pb) return pa-pb;
    return (a.relevant?0:1)-(b.relevant?0:1);
  });
  var picker='<div class="pickbar"><select onchange="gvSetFilter(this.value)">'+
    '<option value=""'+(rf===''?' selected':'')+'>全部票（'+allRev.length+'）</option>'+
    '<option value="pending"'+(rf==='pending'?' selected':'')+'>待签收（'+(g.pending_sign||0)+'）</option>'+
    '<option value="relevant"'+(rf==='relevant'?' selected':'')+'>本阶段</option>'+
    '<option value="approve"'+(rf==='approve'?' selected':'')+'>已通过</option>'+
    '<option value="revise"'+(rf==='revise'?' selected':'')+'>需修改</option>'+
    '</select><span class="hint">'+rows.length+' 张</span></div>';
  if(!allRev.length){ rv.innerHTML='<div class="hint">治理库里没有评审票</div>'; }
  else if(!rows.length){ rv.innerHTML=picker+'<div class="hint">该筛选下没有票。</div>'; }
  else{
    var h=picker+'<table><tr><th>票号</th><th>阶段</th><th>类型</th><th>结论</th><th>签收人</th><th>归属</th></tr>';
    rows.forEach(function(r){
      var v=(r.verdict||'').toLowerCase();
      var vc=v==='approve'?'ok':(v==='revise'?'bad':'');
      var need=(r.relevant && v==='approve' && !r.signer);
      h+='<tr'+((r.relevant||need)?' style="background:var(--chip)"':'')+'>'+
        '<td class="mono">'+esc(r.code)+'</td><td class="mono">'+esc(r.stage_id)+'</td>'+
        '<td>'+esc(r.kind)+'</td><td><span class="pill '+vc+'">'+esc(r.verdict)+'</span>'+
        (need?' <span class="pill warn">待签收</span>':(r.relevant?' <span class="hint">本阶段</span>':''))+'</td>'+
        '<td>'+esc(r.signer||'—')+'</td><td class="hint">'+esc(r.deliverer||'')+'</td></tr>';
    });
    rv.innerHTML=h+'</table>';
  }
  // 事件
  var es=g.events||[];
  ev.innerHTML = es.length ? ('<table><tr><th>时间</th><th>操作者</th><th>事件</th><th>对象</th></tr>'+
    es.map(function(x){
      return '<tr><td class="mono hint">'+esc(x.ts)+'</td><td>'+esc(x.actor)+'</td>'+
        '<td class="mono">'+esc(x.kind)+'</td><td class="mono">'+esc(x.entity_id)+'</td></tr>';
    }).join('')+'</table>') : '<div class="hint">暂无事件</div>';
}

function renderCockpit(st){
  var ec = st.evidence_counts || {}, c = st.counts || {};
  var att = st.attention || [];
  var need = att.length;
  // 每个 KPI 都是一个「入口」：带 preset 的直达名册并套好筛选，不必再手点下拉。
  var kpi = [
    {n:c.agents||0, l:'执行体', cls:'', tab:'ag', preset:''},
    {n:(st.counts_active!=null?st.counts_active:(c.agents||0)), l:'在岗', cls:'ok', tab:'ag', preset:'active'},
    {n:need, l:'需要处理', cls:need?'bad':'ok', tab:'ov'},
    {n:(c.bound_web||0)+(c.bound_api||0), l:'已绑定', cls:'', tab:'ch', chf:'bound'},
    {n:(ec.stale||0)+(ec.rejected||0), l:'证据异常', cls:((ec.stale||0)+(ec.rejected||0))?'bad':'ok', tab:'ag', preset:'ev-bad'},
    {n:ec.verified||0, l:'真发硬证据', cls:ec.verified?'ok':'warn', tab:'ag', preset:'verified'}
  ];
  document.getElementById('ov-kpis').innerHTML = kpi.map(function(k){
    var click = k.tab==='ag' ? ("goRoster('"+(k.preset||'')+"')")
              : (k.chf ? ("goChannel('"+k.chf+"')") : ("go('"+k.tab+"')"));
    return '<div class="kpi '+k.cls+'" onclick="'+click+'" title="'+esc(k.l)+'：点击查看明细">'+
      '<div class="n">'+k.n+'</div><div class="l">'+k.l+'</div></div>';
  }).join('');
  renderViz(st, ec);
  document.getElementById('att-cnt').textContent = need ? ('· '+need+' 项') : '';
  if(!att.length){
    document.getElementById('att-list').innerHTML =
      '<div class="empty-ok">✓ 没有待处理项：全部已绑定、证据有效、状态正常。</div>';
  } else {
    // P0/P1/P2 硬分区：P0 置顶，最多 7 条（采纳 WebBuddy 第 3 轮结论，避免刷屏）
    var groups={P0:[],P1:[],P2:[]};
    att.forEach(function(a){ groups[prioOf(a)].push(a); });
    var gmeta={P0:['阻断：需立即处理',7],P1:['关注：建议尽快',0],P2:['提示：知悉即可',0]};
    var html='';
    ['P0','P1','P2'].forEach(function(p){
      var g=groups[p]; if(!g.length) return;
      var meta=gmeta[p], lim=meta[1]||g.length, shown=g.slice(0,lim);
      html+='<div class="att-group"><div class="att-h '+p.toLowerCase()+'h">'+
        '<span class="pbadge '+p+'">'+p+'</span>'+esc(meta[0])+
        ' <span class="hint">'+g.length+' 项'+
        (g.length>shown.length?'（仅列前 '+shown.length+'）':'')+'</span></div>';
      shown.forEach(function(a){
        html+='<div class="att-row">'+
          '<span class="nm" onclick="openWorkbench(\''+esc(a.id)+'\')">'+esc(a.name)+
          ' <span class="hint mono">'+esc(a.id)+'</span></span>'+
          '<span class="wy">'+esc(a.why)+'</span>'+
          '<button class="act ghost" onclick="openWorkbench(\''+esc(a.id)+'\',\''+tabFor(a)+'\')">处理</button></div>';
      });
      html+='</div>';
    });
    document.getElementById('att-list').innerHTML=html;
  }
  // 全局一览：待处理置顶 + 补「证据」列 —— 概览要能一眼看出谁该先看
  var attIds = {};
  (st.attention||[]).forEach(function(x){ attIds[x.id]=x.level; });
  var evMap = {};
  (st.agents||[]).forEach(function(a){ evMap[a.id]=a.evidence||{state:'none',label:'无证据'}; });
  var rowsOv = (st.channels||[]).slice().sort(function(x,y){
    var rx = attIds[x.id]?0:1, ry = attIds[y.id]?0:1;
    if(rx!==ry) return rx-ry;
    return String(x.id).localeCompare(String(y.id));
  });
  var shownOv = OV_EXPAND ? rowsOv : rowsOv.slice(0,10);
  var ov = '<table><tr><th>执行体</th><th>角色</th><th>通道</th><th>绑定</th><th>证据</th><th>最近</th></tr>';
  if(!rowsOv.length){ ov += '<tr><td colspan=6 class="hint">名册为空：先到「名册」页加一个执行体。</td></tr>'; }
  shownOv.forEach(function(c){
    var ch = c.bound ? (c.mode==='api-real'?'API 通道':(c.mode==='dir-real'?'目录契约':'网页版')) : '未绑定';
    var lv = attIds[c.id];
    var rc = lv==='bad'?'row-bad':(lv==='warn'?'row-warn':'');
    var ev = evMap[c.id]||{state:'none',label:'无证据'};
    var evCls = ev.state==='verified'?'ev-ok':((ev.state==='rejected'||ev.state==='stale')?'ev-bad':'hint');
    ov += '<tr class="'+rc+'"><td><b>'+esc(c.name)+'</b><div class="hint mono">'+esc(c.id)+'</div></td>'+
      '<td>'+esc(c.role_name||c.role_key)+'</td><td>'+esc(ch)+'</td>'+
      '<td class="mono">'+esc(c.chat_id||'—')+'</td>'+
      '<td class="'+evCls+'">'+esc(ev.label||'无证据')+'</td>'+
      '<td>'+esc(c.last_seen||'—')+'</td></tr>';
  });
  // 概览别被「全局一览」撑太长：默认前 10 行，其余展开看
  if(rowsOv.length>10){
    ov += '<tr><td colspan=6 style="text-align:center;padding-top:10px">'+
      '<button class="act ghost" onclick="toggleOv()">'+
      (OV_EXPAND?'收起':'显示全部 '+rowsOv.length+' 个')+'</button></td></tr>';
  }
  ov += '</table>';
  document.getElementById('ov-body').innerHTML = ov;
  renderTimeline(st);
}
function toggleOv(){ OV_EXPAND=!OV_EXPAND; renderCockpit(ST); }

// 名册过滤 + 排序的唯一来源：渲染与导出共用，避免两套口径漂移
function rosterFiltered(){
  var st = ST || {};
  var q = (document.getElementById('ag-search')||{}).value||'';
  var fs = (document.getElementById('f-status')||{}).value||'';
  var fk = (document.getElementById('f-kind')||{}).value||'';
  var fe = (document.getElementById('f-ev')||{}).value||'';
  q = q.trim().toLowerCase();
  var roleMap={}; (st.roles||[]).forEach(function(r){ roleMap[r.key]=r; });
  var all = st.agents||[];
  var list = all.filter(function(a){
    if(fs && (a.status||'active')!==fs) return false;
    if(fk && (a.kind||'web')!==fk) return false;
    var evState=(a.evidence||{}).state||'none';
    if(fe==='__bad'){ if(evState!=='stale'&&evState!=='rejected') return false; }
    else if(fe && evState!==fe) return false;
    if(q){
      var hay=[a.id,a.name,roleMap[a.role_key]&&roleMap[a.role_key].name,
        a.model,(a.functions||[]).join(' ')].join(' ').toLowerCase();
      if(hay.indexOf(q)<0) return false;
    }
    return true;
  });
  if(SORT.roster){
    var rk=SORT.roster.key, rd=SORT.roster.dir;
    list=list.slice().sort(function(x,y){
      var vx=rosterVal(x,rk), vy=rosterVal(y,rk);
      if(vx<vy) return -1*rd; if(vx>vy) return 1*rd; return 0;
    });
  }
  return {list:list, all:all, roleMap:roleMap};
}
function csvCell(v){
  var s=String(v==null?'':v);
  return /[",\n\r]/.test(s) ? '"'+s.replace(/"/g,'""')+'"' : s;
}
function stampNow(){
  var d=new Date(), p=function(n){return (n<10?'0':'')+n;};
  return d.getFullYear()+p(d.getMonth()+1)+p(d.getDate())+'-'+p(d.getHours())+p(d.getMinutes())+p(d.getSeconds());
}
function downloadText(text,name,mime){
  try{
    var blob=new Blob(["\ufeff"+text], {type:mime+';charset=utf-8'});
    var a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download=name;
    document.body.appendChild(a); a.click();
    setTimeout(function(){ URL.revokeObjectURL(a.href); if(a.parentNode) a.parentNode.removeChild(a); }, 600);
    toast('已导出 '+name,'ok');
  }catch(e){ toast('导出失败：'+e,'bad'); }
}
// 导出当前「筛选 + 排序」后的名册，口径与页面完全一致（同一 rosterFiltered）
function exportRoster(){
  var f=rosterFiltered(), roleMap=f.roleMap;
  var kindName={web:'网页',api:'API',hybrid:'组合',external:'外部'};
  var stName={active:'在岗',standby:'待命',paused:'暂停',offline:'离线'};
  var rows=[['id','名称','类型','角色','状态','证据态','证据条数','特别功能','分身of']];
  f.list.forEach(function(a){
    var role=roleMap[a.role_key]||{}, ev=a.evidence||{};
    rows.push([a.id,a.name,kindName[a.kind]||a.kind||'',role.name||a.role_key||'',
      stName[a.status]||a.status||'',ev.label||'',ev.total||0,
      (a.functions||[]).join(' '),a.instance_of||'']);
  });
  var csv=rows.map(function(r){ return r.map(csvCell).join(','); }).join('\r\n');
  downloadText(csv, 'agents-'+stampNow()+'.csv', 'text/csv');
}
function renderRoster(){
  var st = ST || {};
  var f = rosterFiltered();
  var list = f.list, all = f.all, roleMap = f.roleMap;
  var stMap={active:'在岗',standby:'待命',paused:'暂停',offline:'离线'};
  var kindMap={web:'网页',api:'API',hybrid:'组合',external:'外部'};
  var cnt=document.getElementById('ag-cnt');
  if(cnt) cnt.textContent = (list.length===all.length? '全部 '+all.length : list.length+' / '+all.length)+' 个';
  var grp=(document.getElementById('f-grp')||{}).value||'';
  var grpLabel=function(a){
    return grp==='status' ? (stMap[a.status||'active']||a.status||'—')
                          : (kindMap[a.kind||'web']||a.kind||'—');
  };
  if(grp){
    list=list.slice().sort(function(x,y){
      return String(grpLabel(x)).localeCompare(String(grpLabel(y)));
    });
  }
  var al = '<table><tr>'+
    '<th class="sortable" onclick="sortRoster(\'id\')">id'+si('id')+'</th>'+
    '<th class="sortable" onclick="sortRoster(\'name\')">名称'+si('name')+'</th>'+
    '<th class="sortable" onclick="sortRoster(\'kind\')">类型 / 角色'+si('kind')+'</th>'+
    '<th class="sortable" onclick="sortRoster(\'status\')">状态'+si('status')+'</th>'+
    '<th class="sortable" onclick="sortRoster(\'ev\')">证据态'+si('ev')+'</th>'+
    '<th class="col-opt">特别功能</th><th>操作</th></tr>';
  var lastGrp=null;
  list.forEach(function(a){
    if(grp){
      var gk=grpLabel(a);
      if(gk!==lastGrp){ al+='<tr class="grp-row"><td colspan="7">'+esc(gk)+'</td></tr>'; lastGrp=gk; }
    }
    var r=roleMap[a.role_key]||{};
    var inst=a.instance_of? '<div class="hint">分身 of '+esc(a.instance_of)+'</div>':'';
    var ev=a.evidence||{state:'none',label:'无证据',total:0};
    var evTip = (ev.last_quote||'') + (ev.last_at? ' · '+ev.last_at : '');
    var evTxt = ev.label + (ev.verified_ever && ev.state!=='verified' ? '（曾验证）' : '') +
      ' · ' + (ev.total||0) + ' 条';
    // 行级色条：证据异常优先于状态异常 —— 与驾驶舱口径一致，扫一眼就知道先看谁
    var rc = (ev.state==='rejected'||ev.state==='stale') ? 'roster-bad'
           : ((a.status==='paused'||a.status==='offline') ? 'roster-warn' : '');
    var mid = 'agm-'+String(a.id).replace(/[^A-Za-z0-9_-]/g,'_');
    al += '<tr class="'+rc+(a.id===SELROW?' sel':'')+'"><td class="mono">'+esc(a.id)+
      '<button class="cpy" onclick="copyText(\''+esc(a.id)+'\',\'id\')" title="复制 id">⧉</button></td><td><span class="nm" style="cursor:pointer" onclick="openWorkbench(\''+esc(a.id)+'\')">'+esc(a.name)+'</span>'+inst+
      '</td><td>'+esc(kindMap[a.kind]||a.kind||'网页')+' · '+esc(r.name||a.role_key||'—')+
      '<div class="hint mono">'+esc(r.title||'')+' · '+esc(r.brain||'')+'</div></td>'+
      '<td>'+esc(stMap[a.status]||a.status||'—')+'</td>'+
      '<td class="'+(ev.state==='verified'?'ev-ok':(ev.state==='rejected'||ev.state==='stale'?'ev-bad':'hint'))+
      '" title="'+esc(evTip)+'">'+esc(evTxt)+'</td>'+
      '<td class="hint col-opt">'+esc((a.functions||[]).join('、')||'—')+'</td>'+
      '<td><button class="act ghost" onclick="openWorkbench(\''+esc(a.id)+'\')">打开</button>'+
      '<div class="more-wrap"><button class="act ghost" onclick="toggleMore(\''+mid+'\')">⋯</button>'+
      '<div class="more-menu" id="'+mid+'">'+
      '<button onclick="quickStatus(\''+esc(a.id)+'\',\'active\')">设为在岗</button>'+
      '<button onclick="quickStatus(\''+esc(a.id)+'\',\'standby\')">设为待命</button>'+
      '<button onclick="quickStatus(\''+esc(a.id)+'\',\'paused\')">设为暂停</button>'+
      '<button onclick="quickStatus(\''+esc(a.id)+'\',\'offline\')">设为离线</button>'+
      '<button onclick="editAgent(\''+esc(a.id)+'\')">编辑设定</button>'+
      '<button onclick="showEvidence(\''+esc(a.id)+'\')">查看证据链</button>'+
      '</div></div></td></tr>';
  });
  al += '</table>';
  document.getElementById('ag-list').innerHTML = list.length?al:'<div class="hint">没有匹配的执行体（试试清空筛选）</div>';

  // 通道（独立渲染器：支持筛选、需处理置顶）
  renderChannels();

  // 批量（独立渲染：搜索 / 全选 / 已选计数）
  renderBatch();

  // 产物 / 痕迹
  document.getElementById('ar-list').innerHTML = listTable(st.artifacts,null,'artifacts');
  // 痕迹（独立渲染：可搜索 + 分组计数）
  renderTrace();
}

// 通道健康态归一：服务端只保证 state 是字符串，「正常」有多种写法，统一在此认。
// 只认 ok/healthy/online/ready/已就绪/正常；其余（空串除外）一律当异常——宁可多看一眼。
function chIsBad(c){
  var s=String(((c.health||{}).state)||'');
  if(!s) return false;
  return !/^(ok|healthy|online|ready)$/i.test(s) && !/已就绪|正常/.test(s);
}
// 是否需要处理：未绑定（external 除外）或健康异常 —— 与驾驶舱同一口径，不制造假警报。
function chNeed(c){
  if(!c.bound && c.kind!=='external') return true;
  return chIsBad(c);
}
function renderChannels(){
  var st = ST || {};
  var all = st.channels || [];
  var f = (document.getElementById('ch-filter')||{}).value || '';
  var rows = all.filter(function(c){
    var bad = chIsBad(c);
    if(f==='todo') return chNeed(c);
    if(f==='unbound') return !c.bound;
    if(f==='bad') return bad;
    if(f==='bound') return !!c.bound;
    return true;
  });
  // 默认：需处理置顶；若用户点了表头，则按该列排序（升/降可切换）
  if(SORT.ch){
    var ck=SORT.ch.key, cd=SORT.ch.dir;
    rows.sort(function(x,y){
      var vx=String(x[ck]||'').toLowerCase(), vy=String(y[ck]||'').toLowerCase();
      if(vx<vy) return -1*cd; if(vx>vy) return 1*cd; return 0;
    });
  } else {
    rows.sort(function(x,y){
      var rx = chNeed(x)?0:1, ry = chNeed(y)?0:1;
      if(rx!==ry) return rx-ry;
      return String(x.id).localeCompare(String(y.id));
    });
  }
  var cnt=document.getElementById('ch-cnt');
  if(cnt) cnt.textContent = (rows.length===all.length ? '全部 '+all.length : rows.length+' / '+all.length)+' 个';
  var cl = '<table><tr>'+
    '<th class="sortable" onclick="sortChannels(\'name\')">执行体'+ci('name')+'</th>'+
    '<th class="sortable" onclick="sortChannels(\'status\')">状态'+ci('status')+'</th>'+
    '<th>操作</th></tr>';
  rows.forEach(function(c){
    var bad = chIsBad(c), need = chNeed(c);
    var rc = (bad && c.kind!=='external') ? 'row-bad' : (need ? 'row-warn' : '');
    var dot = c.bound ? '<span class="dot g"></span>' : '<span class="dot y"></span>';
    var h = c.health && c.health.state ? ' · '+esc(c.health.state) : '';
    var mid = 'more-'+String(c.id).replace(/[^A-Za-z0-9_-]/g,'_');
    cl += '<tr class="'+rc+'"><td><b>'+esc(c.name)+'</b><div class="hint mono">'+esc(c.id)+
      ' · '+esc(c.chat_id||'未绑定')+
      (c.chat_id?'<button class="cpy" onclick="copyText(\''+esc(c.chat_id)+'\',\'chat_id\')" title="复制 chat_id">⧉</button>':'')+
      h+'</div></td>'+
      '<td>'+dot+(c.bound?'已绑定':'未绑定')+'<div class="hint">'+esc(c.mode||'')+'</div></td><td>'+
      '<button class="act" onclick="act(\'web_activate\',{id:\''+esc(c.id)+'\'})">激活</button>'+
      '<div class="more-wrap"><button class="act ghost" onclick="toggleMore(\''+mid+'\')">⋯</button>'+
      '<div class="more-menu" id="'+mid+'">'+
      '<button onclick="act(\'web_health\',{id:\''+esc(c.id)+'\'})">健康检查</button>'+
      '<button onclick="act(\'web_activate\',{id:\''+esc(c.id)+'\',dry:true})">激活预览</button>'+
      '<button onclick="bindManual(\''+esc(c.id)+'\')">手工绑定</button>'+
      '<button onclick="act(\'web_rebuild\',{id:\''+esc(c.id)+'\'})">重建</button>'+
      '<button onclick="act(\'api_activate\',{id:\''+esc(c.id)+'\'})">切到 API</button>'+
      '<button onclick="act(\'api_restore\',{id:\''+esc(c.id)+'\'})">切回网页</button>'+
      '<button class="danger" onclick="confirmUnbind(\''+esc(c.id)+'\')">解除绑定</button>'+
      '</div></div>'+
      '</td></tr>';
  });
  cl += '</table>';
  document.getElementById('ch-list').innerHTML = rows.length ? cl
    : '<div class="hint">'+(all.length?'没有符合筛选的通道（换个筛选试试）':'名册为空')+'</div>';
}

// 批量执行体选择：可搜索、可全选/清空、显示已选（上限与后端一致：5）
function batchPool(){
  var st=ST||{};
  var q=((document.getElementById('bt-q')||{}).value||'').trim().toLowerCase();
  return (st.channels||[]).filter(function(c){return c.bound && c.mode!=='api-real';})
    .filter(function(c){ return !q || (c.id+' '+(c.name||'')).toLowerCase().indexOf(q)>=0; });
}
function pickCount(){ return Object.keys(PICK).filter(function(k){return PICK[k];}).length; }
function refreshPickCnt(){
  var el=document.getElementById('bt-cnt');
  if(el) el.textContent='已选 '+pickCount()+' / 5';
}
function renderBatch(){
  var list=batchPool();
  document.getElementById('bt-pick').innerHTML = list.length ? list.map(function(c){
    var on=PICK[c.id]?' checked':'';
    return '<label><input type="checkbox" onchange="pick(\''+esc(c.id)+'\',this.checked)"'+on+'> '+
      esc(c.name)+' <span class="hint mono">'+esc(c.id)+'</span></label>';
  }).join('') : '<span class="hint">没有匹配的已绑定网页执行体</span>';
  refreshPickCnt();
}
function pickAll(on){
  var list=batchPool(), n=pickCount();
  list.forEach(function(c){
    if(on){ if(n<5 && !PICK[c.id]){ PICK[c.id]=true; n++; } }
    else { PICK[c.id]=false; }
  });
  renderBatch();
  if(on && n>=5) toast('最多选 5 个执行体','bad');
}

function renderTrace(){
  var st=ST||{};
  var q=((document.getElementById('tr-q')||{}).value||'').trim().toLowerCase();
  function filt(rows){
    return (rows||[]).filter(function(x){
      return !q || String(x.name||'').toLowerCase().indexOf(q)>=0;
    });
  }
  var s=filt(st.sessions), t=filt(st.trace);
  document.getElementById('tr-body').innerHTML=
    '<h2 class="subh">会话落盘（data/sessions/）<span class="hint">'+s.length+' 个</span></h2>'+listTable(s,null,'sessions')+
    '<h2 class="subh" style="margin-top:14px">其它痕迹（data/trace/）'+
      '<span class="hint">'+t.length+' 个</span></h2>'+listTable(t,null,'trace');
}

function listTable(rows, empty, dir){
  if(!rows||!rows.length) return '<div class="hint">'+(empty||'暂无')+'</div>';
  var h='<table><tr><th>文件</th><th>大小</th><th>时间</th><th>操作</th></tr>';
  rows.forEach(function(r){
    h+='<tr><td class="mono">'+esc(r.name)+'</td><td>'+r.bytes+' B</td><td>'+esc(r.at||'')+'</td>'+
      '<td>'+(dir?('<button class="act ghost" onclick="openViewer(\''+esc(dir)+'\',\''+
        encName(r.name)+'\')">预览</button>'):'')+'</td></tr>';
  });
  return h+'</table>';
}
// 文件名进 onclick 前要转义单引号，否则带 ' 的名字会截断 JS 字符串
function encName(n){ return encodeURIComponent(String(n||'')).replace(/'/g,'%27'); }
function openViewer(dir, encNm){
  var name=decodeURIComponent(encNm);
  var el=document.getElementById('viewer'); if(!el) return;
  var t=document.getElementById('viewer-title'); if(t) t.textContent=name;
  var b=document.getElementById('viewer-body'); if(b) b.textContent='读取中…';
  el.classList.add('on');
  post('file_read',{path:dir+'/'+name}).then(function(j){
    if(j && j.ok===false){ if(b) b.textContent='读取失败：'+(j.why||''); return; }
    if(b) b.textContent=(j&&j.text)||'';
  }).catch(function(){ if(b) b.textContent='读取失败：服务不可达'; });
}
function closeViewer(){ var el=document.getElementById('viewer'); if(el) el.classList.remove('on'); }

function pick(id,on){ PICK[id]=on; refreshPickCnt(); }
function out(id,obj){ document.getElementById(id).textContent =
  typeof obj==='string'?obj:JSON.stringify(obj,null,2); }

function toggleMore(mid){
  var m=document.getElementById(mid); if(!m) return;
  var willOpen=!m.classList.contains('on');
  document.querySelectorAll('.more-menu').forEach(function(x){x.classList.remove('on');});
  if(willOpen) m.classList.add('on');
}
function confirmUnbind(id){
  if(!confirm('确定解除 '+id+' 的通道绑定？这会清掉 chat_id，需要重新激活或手工绑定。')) return;
  act('web_unbind',{id:id});
}

// ── 单执行体工作台抽屉：围着一个人转，不再跨页签找 ──
function dwTab(k){
  ['ov','ev','set','act'].forEach(function(x){
    var p=document.getElementById('dwp-'+x); if(p) p.classList.toggle('on', x===k);
    var b=document.getElementById('dwt-'+x); if(b) b.classList.toggle('on', x===k);
  });
}
function openWorkbench(id, focusTab){
  var st=ST||{};
  var a=(st.agents||[]).filter(function(x){return x.id===id})[0]||{};
  var ch=(st.channels||[]).filter(function(x){return x.id===id})[0]||{};
  var role=(st.roles||[]).filter(function(x){return x.key===a.role_key})[0]||{};
  var ev=a.evidence||{};
  var kindMap={web:'网页',api:'API',hybrid:'组合（web+api）',external:'外部'};
  var stMap={active:'在岗',standby:'待命',paused:'暂停',offline:'离线'};
  var lgUnit=((st.lifecycle||{}).units||[]).filter(function(u){
    return u.id===id || (u.members||[]).indexOf(id)>=0;})[0]||null;
  document.getElementById('dw-title').innerHTML=esc(a.name||id)+' <span class="hint mono">'+esc(id)+'</span>';

  var h='';
  // 分页头：概览 / 证据 / 设定 / 操作 —— 一次只看一类，别让抽屉变成一条长滚动条
  h+='<div class="dw-tabs">'+
    '<button id="dwt-ov" onclick="dwTab(\'ov\')">概览</button>'+
    '<button id="dwt-ev" onclick="dwTab(\'ev\')">证据</button>'+
    '<button id="dwt-set" onclick="dwTab(\'set\')">设定</button>'+
    '<button id="dwt-act" onclick="dwTab(\'act\')">操作</button></div>';

  // ── 概览 ──
  h+='<div class="dw-pane on" id="dwp-ov">';
  h+='<div class="dw-sec"><h3>基本信息</h3><div class="kv">'+
    '<div class="k">id</div><div class="mono">'+esc(a.id||id)+'</div>'+
    '<div class="k">类型 / 角色</div><div>'+esc(kindMap[a.kind]||a.kind||'网页')+' · '+
      esc(role.name||a.role_key||'—')+(a.instance_of?'（分身 of '+esc(a.instance_of)+'）':'')+'</div>'+
    '<div class="k">状态</div><div><span class="pill '+(a.status==='active'?'ok':'warn')+'">'+
      esc(stMap[a.status]||a.status||'active')+'</span>'+
      (lgUnit?(' <span class="pill '+(lgUnit.state==='running'?'ok':(lgUnit.state==='stopped'?'bad':'warn'))+'">管控：'+
        esc(opsStateName(lgUnit.state))+'</span>'):'')+'</div>'+
    '<div class="k">模型</div><div class="mono">'+esc(a.model||ch.model||'—')+'</div>'+
    '<div class="k">特别功能</div><div>'+esc((a.functions||[]).join('、')||'—')+'</div>'+
    '</div></div>';
  h+='<div class="dw-sec"><h3>通道</h3><div class="kv">'+
    '<div class="k">绑定</div><div>'+(ch.bound?('<span class="dot g"></span>已绑定 · '+esc(ch.mode||'')+' <span class="mono hint">'+esc(ch.chat_id||'')+'</span>'):'<span class="dot y"></span>未绑定')+'</div>'+
    '<div class="k">会话标题</div><div>'+esc(ch.title||'—')+'</div>'+
    '<div class="k">最近活动</div><div>'+esc(ch.last_seen||'—')+'</div>'+
    (ch.last_question?'<div class="k">最近提问</div><div>'+esc(ch.last_question)+'</div>':'')+
    '</div></div>';
  h+='<div class="dw-sec"><div class="dw-acts">'+
    '<button class="act ghost" onclick="chTarget(\''+esc(id)+'\')">去发消息</button>'+
    '<button class="act ghost" onclick="prefillClone(\''+esc(id)+'\');closeWorkbench();go(\'ag\')">生成分身</button>'+
    '</div><div class="hint" style="margin-top:6px">证据链与特殊设定在上方对应页签。</div></div>';
  h+='</div>';

  // ── 证据 ──
  h+='<div class="dw-pane" id="dwp-ev">';
  h+='<div class="dw-sec"><h3>证据态（由证据链派生）</h3>'+
    '<div><span class="pill '+((ev.state==='verified')?'ok':((ev.state==='rejected'||ev.state==='stale')?'bad':'warn'))+'">'+
    esc(ev.label||ev.state||'无证据')+'</span> '+
    '<span class="hint">共 '+(ev.total||0)+' 条'+(ev.verified_ever?' · 曾真发验证过':'')+'</span></div>'+
    (ev.last_quote?'<div class="hint" style="margin-top:6px">最近回复：'+esc(ev.last_quote.slice(0,160))+'</div>':'')+
    '<div id="dw-ev" class="mono" style="margin-top:6px"></div></div>';
  var canRecheck = ch.bound && ch.mode==='web-real';
  h+='<div class="dw-sec"><h3>复核（只读预检）</h3>'+
    (canRecheck
      ? '<div class="dw-acts"><button class="act" onclick="recheckEvidence(\''+esc(id)+'\')">复核一次</button></div>'+
        '<div class="hint" style="margin-top:6px">只读探测：不发消息、不建会话；结果自动写入证据链（preflight）。</div>'
      : '<div class="hint">未绑定网页通道，无法复核；先在「操作」页激活或手工绑定。</div>')+
    '<div id="dw-evout" class="mono" style="margin-top:8px"></div></div>';
  h+='</div>';

  // ── 设定 ──
  h+='<div class="dw-pane" id="dwp-set">';
  h+='<div class="dw-sec"><h3>特殊设定 / 参数 / 限额</h3><div id="dw-set" class="dw-loading">读取中…</div></div>';
  h+='<div class="dw-sec"><div class="dw-acts">'+
    '<button class="act" onclick="dwToSettings(\''+esc(id)+'\')">在名册页完整编辑</button>'+
    '</div><div class="hint" style="margin-top:6px">完整字段（特殊设定、温度、并发、日限额）在名册页的「执行体设定」里改。</div></div>';
  h+='</div>';

  // ── 操作 ──
  h+='<div class="dw-pane" id="dwp-act">';
  h+='<div class="dw-sec"><h3>生命周期（受管单元）</h3>'+
    (lgUnit
      ? ('<div class="dw-acts">'+
         '<button class="act" onclick="act(\'lifecycle_start\',{id:\''+esc(lgUnit.id)+'\'},\'dw-out\')">启动</button>'+
         '<button class="act ghost" onclick="act(\'lifecycle_stop\',{id:\''+esc(lgUnit.id)+'\'},\'dw-out\')">停止</button>'+
         '<button class="act ghost" onclick="act(\'lifecycle_restart\',{id:\''+esc(lgUnit.id)+'\'},\'dw-out\')">重启</button>'+
         '<button class="act ghost" onclick="act(\'lifecycle_verify\',{id:\''+esc(lgUnit.id)+'\'},\'dw-out\')">验证</button>'+
         '<button class="act ghost" onclick="opsCopyPrompt(\''+esc(lgUnit.id)+'\')">复制启动提示词</button>'+
         '<button class="act ghost" onclick="closeWorkbench();go(\'ops\');opsEditRules(\''+esc(lgUnit.id)+'\')">能力规则</button>'+
         '</div><div class="hint" style="margin-top:6px">单元 '+esc(lgUnit.id)+' · 最近验证：'+
         (lgUnit.verify&&lgUnit.verify.ok===true?'通过':(lgUnit.verify&&lgUnit.verify.ok===false?'失败':'未验证'))+
         (lgUnit.verify&&lgUnit.verify.at?(' · '+esc(lgUnit.verify.at)):'')+'</div>')
      : '<div class="hint">该执行体不在受管单元清单内（受管 = 六个马维斯 + 三个 WorkBuddy + DeepSeek API）。</div>')+
    '</div>';
  h+='<div class="dw-sec"><h3>诊断与动作</h3><div class="dw-acts">'+
    '<button class="act ghost" onclick="act(\'web_health\',{id:\''+esc(id)+'\'},\'dw-out\')">健康检查</button>'+
    '<button class="act ghost" onclick="act(\'web_preflight\',{ids:[\''+esc(id)+'\']},\'dw-out\')">只读预检</button>'+
    '<button class="act ghost" onclick="editAgent(\''+esc(id)+'\')">编辑设定</button>'+
    '</div><div id="dw-out" class="mono" style="margin-top:8px"></div></div>';
  h+='</div>';

  document.getElementById('dw-body').innerHTML=h;
  dwTab(focusTab||'ov');
  document.getElementById('dw-mask').classList.add('on');
  document.getElementById('drawer').classList.add('on');
  history.replaceState(null,'','?tab='+TAB+'&agent='+encodeURIComponent(id));

  // 异步补设定与证据明细（不阻塞抽屉打开）
  post('agent_settings',{id:id}).then(function(s){
    var el=document.getElementById('dw-set'); if(!el) return;
    var p=s.params||{}, l=s.limits||{};
    el.className='';
    el.innerHTML='<div class="kv">'+
      '<div class="k">特殊设定</div><div>'+esc((s.special||[]).join('；')||'—')+'</div>'+
      '<div class="k">温度 / max</div><div class="mono">'+
        esc(p.temperature!=null?p.temperature:0.7)+' / '+esc(p.max_tokens||1600)+'</div>'+
      '<div class="k">并发 / 日限</div><div class="mono">'+
        esc(l.concurrency||1)+' / '+esc(l.daily_quota||0)+'</div>'+
      (p.system_prompt_extra?'<div class="k">提示补充</div><div>'+esc(p.system_prompt_extra)+'</div>':'')+
      '</div>';
  });
  post('evidence_list',{id:id,limit:8}).then(function(j){
    var el=document.getElementById('dw-ev'); if(!el) return;
    var items=j.items||[];
    if(!items.length){ el.textContent='（还没有证据：先做只读预检或真发一次）'; return; }
    el.innerHTML=items.map(function(x,i){
      return (i+1)+'. '+esc(x.at)+' ['+esc(x.kind)+(x.ok===false?'/失败':'/通过')+'] '+
        esc(x.locator||'')+(x.quote?'：'+esc(x.quote.slice(0,60)):'');
    }).join('\n');
  });
}
function closeWorkbench(){
  document.getElementById('dw-mask').classList.remove('on');
  document.getElementById('drawer').classList.remove('on');
  history.replaceState(null,'','?tab='+TAB);
}
function dwToSettings(id){
  document.getElementById('set-id').value=id;
  fillSettings(); closeWorkbench(); go('ag');
  document.getElementById('set-id').scrollIntoView({behavior:'smooth'});
}
function chTarget(id){
  document.getElementById('ch-target').value=id;
  closeWorkbench(); go('ch');
  document.getElementById('ch-text').focus();
}

function act(a,p,target){
  // target：结果写哪个 <pre>。默认通道页 ch-out；从工作台抽屉发起时传 dw-out，
  // 否则结果写进看不见的页签，用户点了像没反应。
  var oid = target || 'ch-out';
  out(oid,'执行中… '+a);
  post(a,p).then(function(j){
    if(a==='web_activate' && j && j.note){
      out(oid,'【'+(j.mode||'结果')+'】'+j.note+'\n\n'+JSON.stringify(j,null,2));
    } else { out(oid,j); }
    if(j && j.ok===false){ toast('失败：'+(j.why||j.note||a),'bad'); }
    else { toast('完成：'+a,'ok'); }
    refresh();
  });
}
function refresh(manual){
  return state().then(function(st){ render(st); setUpdated(); })
    .catch(function(){ if(manual) toast('刷新失败：服务不可达','bad'); });
}
function setUpdated(){
  var el=document.getElementById('upd-at');
  if(el) el.textContent='更新 '+new Date().toTimeString().slice(0,8);
}
// 侧栏导航徽标：概览=待处理、名册=执行体数、通道=需处理数
function setNb(id,n,bad){
  var el=document.getElementById(id); if(!el) return;
  el.textContent = n ? n : '';
  el.className = 'nb' + (bad ? ' bad' : '');
}
function updateNav(st){
  var c=st.counts||{}, att=(st.attention||[]).length;
  var needCh=(st.channels||[]).filter(chNeed).length;
  setNb('nb-ov', att, att>0);
  setNb('nb-ag', c.agents||0, false);
  setNb('nb-ch', needCh, needCh>0);
}
function copyText(t,label){
  var s=String(t||''); if(!s) return;
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(s).then(function(){ toast('已复制'+(label?(' '+label):''),'ok'); })
      .catch(function(){ toast('复制失败：浏览器拒绝','bad'); });
  } else { toast('当前环境不支持剪贴板','bad'); }
}

function saveAgent(){
  post('agent_save',{id:document.getElementById('ag-id').value.trim(),
    name:document.getElementById('ag-name').value.trim(),
    role_key:document.getElementById('ag-role').value,
    model:document.getElementById('ag-model').value.trim(),
    note:document.getElementById('ag-note').value.trim()})
  .then(function(j){ document.getElementById('ag-out').textContent =
    j.ok?'已保存':'失败：'+(j.why||''); refresh(); });
}

function bindManual(id){
  var cid = prompt('会话地址或 chat_id（/a/chat/s/ 后面那段）');
  if(!cid) return;
  act('web_bind',{id:id,chat_id:cid});
}

function editAgent(id){
  var sel=document.getElementById('set-id'); sel.value=id; fillSettings();
  document.getElementById('set-id').scrollIntoView({behavior:'smooth'});
}
// 行内快捷改状态：agent_update 是局部更新，只传 status 不会动其他字段
function quickStatus(id,status){
  var names={active:'在岗',standby:'待命',paused:'暂停',offline:'离线'};
  post('agent_update',{id:id,status:status}).then(function(j){
    if(j && j.ok===false){ toast('失败：'+(j.why||id),'bad'); }
    else { toast(id+' → '+(names[status]||status),'ok'); }
    refresh();
  });
}
// 证据复核：只读预检（probe_agent 会自带写一条 preflight 证据），再刷新证据态
function recheckEvidence(id){
  var out0=document.getElementById('dw-evout');
  if(out0) out0.textContent='复核中：只读探测，不发送…';
  post('web_preflight',{ids:[id]}).then(function(j){
    var it=(j.items||[])[0]||{};
    var ok=!!it.ok;
    if(out0) out0.textContent='【'+(ok?'可发':'被挡')+'】'+(it.verdict||'')+(it.why?(' · '+it.why):'');
    toast('复核：'+(ok?'可发':'被挡')+'（已写入证据链）', ok?'ok':'bad');
    return refresh();
  }).then(function(){ closeWorkbench(); openWorkbench(id,'ev'); })
    .catch(function(){ if(out0) out0.textContent='复核失败：服务不可达'; toast('复核失败','bad'); });
}

// 证据链：只读展示，不在这里改状态——状态由证据派生
function showEvidence(id){
  var box=document.getElementById('ev-out');
  box.textContent='读取中…';
  post('evidence_list',{id:id,limit:20}).then(function(j){
    var s=j.summary||{};
    var lines=['【'+id+'】'+ (s.state_label||'无证据') +' · 共'+(s.total||0)+'条'+
               (s.verified_ever?' · 曾真发验证过':'')];
    if(s.last_note) lines.push('最近：'+s.last_kind+' · '+(s.last_ok===false?'失败':'通过')+' · '+s.last_note);
    (j.items||[]).forEach(function(x,i){
      lines.push((i+1)+'. '+x.at+' ['+x.kind+(x.ok===false?'/失败':'/通过')+'] '+
                 (x.locator||'') + (x.quote? '：'+x.quote.slice(0,80):''));
    });
    if(!(j.items||[]).length) lines.push('（还没有证据：先做只读预检或真发一次）');
    box.textContent=lines.join('\n');
  });
}
function fillSettings(){
  var id=document.getElementById('set-id').value;
  if(!id) return;
  var a=(ST.agents||[]).filter(function(x){return x.id===id})[0]||{};
  document.getElementById('set-status').value=a.status||'active';
  document.getElementById('set-functions').value=(a.functions||[]).join('\n');
  post('agent_settings',{id:id}).then(function(s){
    document.getElementById('set-special').value=(s.special||[]).join('\n');
    var p=s.params||{}, l=s.limits||{};
    document.getElementById('set-temp').value=(p.temperature!=null?p.temperature:0.7);
    document.getElementById('set-max').value=(p.max_tokens||1600);
    document.getElementById('set-extra').value=(p.system_prompt_extra||'');
    document.getElementById('set-conc').value=(l.concurrency||1);
    document.getElementById('set-quota').value=(l.daily_quota!=null?l.daily_quota:0);
    out('set-out',{agent:id,exists:!!s.exists,updated_at:s.updated_at||''});
  });
}
function lines(id){
  return document.getElementById(id).value.split('\n').map(function(x){return x.trim();})
    .filter(function(x){return !!x;});
}
function saveSettings(){
  var id=document.getElementById('set-id').value;
  if(!id){ out('set-out','先选执行体'); return; }
  var special=lines('set-special');
  var params={temperature:parseFloat(document.getElementById('set-temp').value),
    max_tokens:parseInt(document.getElementById('set-max').value,10),
    system_prompt_extra:document.getElementById('set-extra').value};
  var limits={concurrency:parseInt(document.getElementById('set-conc').value,10),
    daily_quota:parseInt(document.getElementById('set-quota').value,10)};
  out('set-out','保存中…');
  post('agent_update',{id:id,status:document.getElementById('set-status').value,
    functions:lines('set-functions')})
  .then(function(){
    return post('agent_settings_save',{id:id,special:special,params:params,limits:limits});
  }).then(function(j){ out('set-out',j); refresh(); });
}
function prefillClone(id){
  document.getElementById('clone-base').value=id;
  document.getElementById('clone-id').value=id+'-2';
  document.getElementById('clone-name').value='';
  out('clone-out','已选 '+id+'；填新 id 后点「生成分身」');
}
function cloneAgent(){
  var base=document.getElementById('clone-base').value;
  var nid=document.getElementById('clone-id').value.trim();
  if(!base||!nid){ out('clone-out','先选基础体并填新 id'); return; }
  post('agent_clone',{base:base,id:nid,
    name:document.getElementById('clone-name').value.trim()})
  .then(function(j){ out('clone-out',j); refresh(); });
}
function addApiAgent(){
  post('api_agent_add',{id:document.getElementById('api-id').value.trim(),
    name:document.getElementById('api-name').value.trim(),
    role_key:document.getElementById('api-role').value,
    model:document.getElementById('api-model').value})
  .then(function(j){ out('api-out',j); refresh(); });
}

function fillParser(){
  var sid=document.getElementById('ps-site').value;
  if(!sid) return;
  var p=(ST.parsers||[]).filter(function(x){return x.site===sid})[0]||{};
  var sel=p.selectors||{};
  var h='';
  Object.keys(sel).forEach(function(k){
    h+='<div class="row"><div><label>'+esc(k)+'</label><textarea id="ps-k-'+esc(k)+'">'+
      esc((sel[k]||[]).join('\n'))+'</textarea></div></div>';
  });
  document.getElementById('ps-fields').innerHTML=h;
  document.getElementById('ps-note').value=p.note||'';
  document.getElementById('ps-source').value=p.source||'default';
  document.getElementById('ps-url').value=p.url||'';
  out('ps-out',{site:sid,source:p.source||'default',custom:!!p.custom,verified:!!p.verified});
}
function saveParser(){
  var sid=document.getElementById('ps-site').value;
  var sel={};
  document.querySelectorAll('[id^="ps-k-"]').forEach(function(el){
    sel[el.id.slice(5)]=el.value.split('\n').map(function(x){return x.trim();})
      .filter(function(x){return !!x;});
  });
  post('parser_save',{site:sid,selectors:sel,
    note:document.getElementById('ps-note').value.trim()})
  .then(function(j){ out('ps-out',j); refresh(); });
}
function probeParser(){
  var sid=document.getElementById('ps-site').value;
  out('ps-out','只读探测中：切换前请确认该站点页面已打开并登录…');
  post('parser_probe',{site:sid}).then(function(j){ out('ps-out',j); });
}


function doSend(wait){
  var id=document.getElementById('ch-target').value;
  var t=document.getElementById('ch-text').value;
  if(!id||!t){ out('ch-out','先选执行体并填内容'); return; }
  var ch=(ST.channels.filter(function(c){return c.id===id})[0]||{});
  out('ch-out','发送中…（网页版等回复可能要 1-3 分钟）');
  post(wait?'web_send_wait':'web_send',
    {id:id,text:t,wait:parseFloat(document.getElementById('ch-wait').value)||150})
  .then(function(j){ out('ch-out',j); refresh(); });
}
function doPull(){
  var id=document.getElementById('ch-target').value;
  out('ch-out','拉取中（会滚动采样整段会话）…');
  post('web_pull',{id:id}).then(function(j){ out('ch-out',j); });
}
function doHealth(){
  var id=document.getElementById('ch-target').value;
  post('web_health',{id:id}).then(function(j){ out('ch-out',j); refresh(); });
}
function manySend(){
  var ids=Object.keys(PICK).filter(function(k){return PICK[k]});
  var t=document.getElementById('bt-text').value;
  if(!ids.length||!t){ out('bt-out','先勾选执行体并填问题'); return; }
  post('many_send',{ids:ids,text:t}).then(function(j){
    out('bt-out',j);
    if(j && j.ok){ toast('已开始派发','ok'); manyStatus(); }
    else { toast('开始失败：'+((j&&j.why)||''),'bad'); }
  });
}
function manyStatus(){
  if(MANY_POLL){ clearTimeout(MANY_POLL); MANY_POLL=null; }
  post('many_status',{}).then(function(j){
    renderMany(j);
    if(j && j.running){ MANY_POLL=setTimeout(manyStatus, 2500); }
  });
}
function renderMany(j){
  var box=document.getElementById('bt-result'); if(!box) return;
  j=j||{};
  var total=j.total||0, done=j.done||0;
  var pct=total?Math.round(done*100/total):0;
  var html='<div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px">'+
    '<b>'+(j.running?'进行中':'已结束')+'</b>'+
    '<span class="hint">'+done+' / '+total+' 完成</span>'+
    (j.batch_id?'<span class="hint mono">'+esc(j.batch_id)+'</span>':'')+
    (j.error?'<span class="pill bad">'+esc(j.error)+'</span>':'')+
    '</div><div class="cov"><i style="width:'+pct+'%"></i></div>';
  var items=j.items||[];
  if(items.length){
    html+='<table><tr><th>执行体</th><th>结果</th><th>详情</th></tr>';
    items.forEach(function(it){
      var detail=it.ok
        ? ((it.chars||0)+' 字'+(it.stable?' · 稳定':'')+(((it.attempts||1)>1)?(' · 尝试 '+it.attempts):''))
        : (it.why||'');
      html+='<tr class="'+(it.ok?'':'row-bad')+'"><td class="mono">'+esc(it.agent)+'</td>'+
        '<td>'+(it.ok?'<span class="pill ok">成功</span>':'<span class="pill bad">失败</span>')+'</td>'+
        '<td class="hint">'+esc(detail)+'</td></tr>';
    });
    html+='</table>';
  } else {
    html+='<div class="hint">还没有批次记录。</div>';
  }
  box.innerHTML=html;
}
function preflightAll(){
  var ids=Object.keys(PICK).filter(function(k){return PICK[k]});
  if(!ids.length){ toast('先勾选执行体','bad'); return; }
  var box=document.getElementById('bt-result');
  if(box) box.innerHTML='<div class="hint">只读预检中：不发消息、不建会话…</div>';
  post('web_preflight',{ids:ids}).then(function(j){
    var items=j.items||[];
    var html='<div class="hint" style="margin-bottom:6px">共 '+(j.total||0)+' 个，可发 '+
      (j.ready||0)+' 个（只读探测；结果已写入证据链）</div>';
    if(items.length){
      html+='<table><tr><th>执行体</th><th>结论</th><th>原因</th></tr>';
      items.forEach(function(it){
        html+='<tr class="'+(it.ok?'':'row-bad')+'"><td class="mono">'+esc(it.id)+'</td>'+
          '<td>'+(it.ok?'<span class="pill ok">可发</span>':'<span class="pill bad">被挡</span>')+'</td>'+
          '<td class="hint">'+esc(it.why||it.verdict||'')+'</td></tr>';
      });
      html+='</table>';
    } else {
      html+='<div class="hint">所选执行体都不在「已绑定网页」范围内，未做探测。</div>';
    }
    if(box) box.innerHTML=html;
    refresh();
  }).catch(function(){ if(box) box.innerHTML='<div class="hint">预检失败：服务不可达</div>'; toast('预检失败','bad'); });
}
function artifact(dry){
  var id=document.getElementById('ar-target').value;
  post('artifact_write',{id:id,title:document.getElementById('ar-title').value.trim(),
    text:document.getElementById('ar-text').value,dry:dry})
  .then(function(j){ out('ar-out',j); if(!dry&&j.ok) refresh(); });
}

// ── 管控：受管单元启停 / 验证 / 宿主进程 ──────────────────
function opsStateName(s){
  return {running:'运行中',stopped:'已停止',standby:'待命',mixed:'部分运行',unknown:'未知'}[s]||s||'—';
}
function renderOps(st){
  var lc=(st&&st.lifecycle)||{units:[],hosts:{},api:{},events:[],counts:{}};
  var units=lc.units||[], ubox=document.getElementById('ops-units');
  opsFillRuleUnits();
  var rsel=document.getElementById('ops-rule-unit');
  if(rsel && rsel.value && rsel.value!==OPS_RULE_LOADED){ opsLoadRules(); }
  if(ubox){
    var cnt=lc.counts||{};
    var h='<div class="filters"><span class="pill ok">受管 '+esc(cnt.total!=null?cnt.total:units.length)+'</span>'+
      '<span class="pill '+(cnt.running?'ok':'warn')+'">运行中 '+esc(cnt.running||0)+'</span>'+
      '<span class="pill '+(cnt.stopped?'warn':'')+'">已停止 '+esc(cnt.stopped||0)+'</span>'+
      '<span class="pill '+(cnt.verified?'ok':'')+'">验证通过 '+esc(cnt.verified||0)+' / '+esc(units.length)+'</span></div>';
    h+='<table><tr><th>单元</th><th>职责 / 批次</th><th>主机</th><th>状态</th><th>最近验证</th><th>操作</th></tr>';
    units.forEach(function(u){
      var v=u.verify||{};
      var vtxt = v.ok===true ? '<span class="pill ok">通过</span> <span class="hint">'+esc(v.at||'')+'</span>'
        : (v.ok===false ? '<span class="pill bad">失败</span> <span class="hint">'+esc(v.at||'')+'</span>'
                        : '<span class="hint">未验证</span>');
      var stBadge='<span class="pill '+(u.state==='running'?'ok':(u.state==='stopped'?'bad':'warn'))+'">'+
        esc(opsStateName(u.state))+'</span>';
      var tip=v.summary?(' title="'+esc(v.summary)+'"'):'';
      h+='<tr><td><b>'+esc(u.name)+'</b><div class="hint mono">'+esc(u.id)+'</div></td>'+
        '<td>'+esc(u.duty||'')+(u.batch?'<div class="hint">批次 '+esc(u.batch)+'</div>':'')+'</td>'+
        '<td>'+esc(u.host_name||u.host)+'</td><td>'+stBadge+'</td><td'+tip+'>'+vtxt+'</td>'+
        '<td><button class="act" onclick="opsAct(\''+esc(u.id)+'\',\'lifecycle_start\')">启动</button>'+
        '<button class="act ghost" onclick="opsAct(\''+esc(u.id)+'\',\'lifecycle_stop\')">停止</button>'+
        '<button class="act ghost" onclick="opsAct(\''+esc(u.id)+'\',\'lifecycle_restart\')">重启</button>'+
        '<button class="act ghost" onclick="opsAct(\''+esc(u.id)+'\',\'lifecycle_verify\')">验证</button>'+
        '<button class="act ghost" onclick="opsCopyPrompt(\''+esc(u.id)+'\')" title="复制启动提示词，整段粘贴到对应聊天即可启动">复制提示词</button>'+
        '<button class="act ghost" onclick="opsEditRules(\''+esc(u.id)+'\')">能力规则</button></td></tr>';
    });
    h+='</table>';
    ubox.innerHTML=h;
  }
  var abox=document.getElementById('ops-api'); var api=lc.api||{};
  if(abox){
    var lv=api.last_verify||{};
    abox.innerHTML='<div class="kv">'+
      '<div class="k">Key</div><div>'+(api.configured?'<span class="pill ok">已配置</span>':'<span class="pill bad">未配置</span>')+
        ' <span class="hint">source='+esc(api.source||'—')+'（明文不显示）</span></div>'+
      '<div class="k">模型</div><div class="mono">deepseek-chat / deepseek-reasoner</div>'+
      '<div class="k">最近验证</div><div>'+(lv.ok===true?'<span class="pill ok">通过</span>':(lv.ok===false?'<span class="pill bad">失败</span>':'<span class="hint">未验证</span>'))+
        ' <span class="hint">'+esc(lv.at||'')+'</span></div>'+
      '<div class="k">验证明细</div><div class="hint">'+esc(lv.summary||'—')+'</div>'+
      '</div>';
  }
  var hbox=document.getElementById('ops-hosts'); var hs=lc.hosts||{};
  if(hbox){
    var local=hs.local||{}, apps=local.apps||{};
    var hh='<table><tr><th>客户端</th><th>状态</th><th>操作</th></tr>';
    Object.keys(apps).forEach(function(k){
      var a=apps[k]||{}, r=a.running;
      hh+='<tr><td><b>'+esc(a.label||k)+'</b><div class="hint mono">'+esc((a.procs||[]).join(' / '))+'</div></td>'+
        '<td>'+(r===true?'<span class="pill ok">运行中</span>':(r===false?'<span class="pill bad">未运行</span>':'<span class="hint">未探测</span>'))+'</td>'+
        '<td><button class="act" onclick="hostAct(\''+esc(k)+'\',\'start\')">启动</button>'+
        '<button class="act ghost" onclick="hostAct(\''+esc(k)+'\',\'stop\')">停止</button></td></tr>';
    });
    hh+='</table><div class="hint" style="margin-top:6px">槽位共用同一台机器的客户端进程；停止会中断该机全部对话'+
      '（本机 WorkBuddy 还承载当前会话与 AgentDesk 服务，二次确认后才发 force）。</div>'+
      '<div class="hint" style="margin-top:4px">移动云电脑：'+esc((hs.cloudpc||{}).note||'共享盘（本机 L: ＝ 云电脑 Z:），进程不可直接探测')+'</div>'+
      '<div class="hint">腾讯云：'+esc((hs.tccloud||{}).note||'经 SSH 别名探测')+'</div>';
    hbox.innerHTML=hh;
  }
  var ebox=document.getElementById('ops-events');
  if(ebox){
    var evs=lc.events||[];
    ebox.innerHTML = evs.length ? ('<table><tr><th>时间</th><th>单元</th><th>动作</th><th>结果</th><th>说明</th></tr>'+
      evs.slice().reverse().map(function(e){
        return '<tr><td class="mono">'+esc(e.at||'')+'</td><td class="mono">'+esc(e.unit||'')+'</td><td>'+esc(e.action||'')+'</td>'+
          '<td>'+(e.ok?'<span class="pill ok">OK</span>':'<span class="pill bad">失败</span>')+'</td>'+
          '<td class="hint">'+esc(e.detail||'')+'</td></tr>';
      }).join('')+'</table>') : '<div class="hint">还没有管控事件。</div>';
  }
}
// ── 启动提示词与能力规则（写进提示词，画面可设）─────────────
var OPS_RULE_LOADED=null;
function opsFillRuleUnits(){
  var sel=document.getElementById('ops-rule-unit'); if(!sel) return;
  var units=((ST&&ST.lifecycle&&ST.lifecycle.units)||[]);
  var cur=sel.value;
  sel.innerHTML=units.map(function(u){
    return '<option value="'+esc(u.id)+'">'+esc(u.name)+'（'+esc(u.id)+'）</option>';
  }).join('');
  if(cur && units.some(function(u){return u.id===cur;})) sel.value=cur;
}
function opsLoadRules(){
  opsFillRuleUnits();
  var sel=document.getElementById('ops-rule-unit'); if(!sel) return;
  var id=sel.value;
  var units=((ST&&ST.lifecycle&&ST.lifecycle.units)||[]);
  var u=units.filter(function(x){return x.id===id;})[0]||null;
  var ta=document.getElementById('ops-rule-text'), badge=document.getElementById('ops-rule-badge');
  if(ta) ta.value=u?(u.rules||''):'';
  if(badge){
    badge.textContent=u?(u.rules_custom?'自定义（已保存）':'默认模板'):'—';
    badge.className='pill'+(u&&u.rules_custom?' warn':'');
  }
  var out=document.getElementById('ops-rule-out'); if(out) out.textContent='';
  OPS_RULE_LOADED=id;
}
function opsEditRules(id){
  var sel=document.getElementById('ops-rule-unit');
  if(sel){ opsFillRuleUnits(); sel.value=id; }
  opsLoadRules();
  var card=document.getElementById('ops-rules-card');
  if(card&&card.scrollIntoView) card.scrollIntoView({behavior:'smooth',block:'start'});
  var ta=document.getElementById('ops-rule-text'); if(ta) ta.focus();
}
function opsSaveRules(){
  var sel=document.getElementById('ops-rule-unit'); if(!sel) return;
  var id=sel.value, text=document.getElementById('ops-rule-text').value;
  var out=document.getElementById('ops-rule-out'); if(out) out.textContent='保存中…';
  post('lifecycle_set_rules',{id:id,rules:text}).then(function(j){
    var ok=j&&j.ok===true;
    if(out) out.textContent=JSON.stringify(j,null,2);
    toast(ok?('能力规则已保存（'+(j.custom?'自定义':'默认模板')+'）'):('保存失败：'+((j&&j.why)||'')), ok?'ok':'bad');
    return refresh().then(function(){ OPS_RULE_LOADED=null; opsLoadRules(); });
  });
}
function opsResetRules(){
  var sel=document.getElementById('ops-rule-unit'); if(!sel) return;
  var id=sel.value;
  post('lifecycle_set_rules',{id:id,reset:true}).then(function(j){
    var ok=j&&j.ok===true;
    var out=document.getElementById('ops-rule-out'); if(out) out.textContent=JSON.stringify(j,null,2);
    toast(ok?'已恢复默认能力规则':('恢复失败：'+((j&&j.why)||'')), ok?'ok':'bad');
    return refresh().then(function(){ OPS_RULE_LOADED=null; opsLoadRules(); });
  });
}
function opsCopyPrompt(id){
  var units=((ST&&ST.lifecycle&&ST.lifecycle.units)||[]);
  var u=units.filter(function(x){return x.id===id;})[0]||null;
  if(!u||!u.prompt){ toast('没有 '+id+' 的启动提示词：先刷新','bad'); return; }
  copyText(u.prompt, u.name+' 启动提示词');
}
function opsAct(id, name){
  var msg=document.getElementById('ops-msg');
  if(msg) msg.textContent='执行中… '+name+' '+id;
  post(name,{id:id}).then(function(j){
    var bad = j && j.ok===false;
    var txt = bad ? ('失败：'+(j.why||'')) : ('完成：'+name+' '+id);
    if(msg) msg.textContent = txt + (j&&j.note?(' · '+j.note):'');
    toast(txt, bad?'bad':'ok');
    return refresh();
  });
}
function opsVerifyAll(){
  var msg=document.getElementById('ops-msg');
  if(msg) msg.textContent='验证中（含 DeepSeek API 真实调用，约 10~30 秒）…';
  post('lifecycle_verify',{id:'all'}).then(function(j){
    var t='验证完成：'+(j.passed||0)+' / '+(j.total||0)+' 通过';
    if(msg) msg.textContent=t;
    toast(t, j && j.ok?'ok':'bad');
    return refresh();
  });
}
function apiVerify(){
  var el=document.getElementById('ops-api-out');
  if(el) el.textContent='真实调用 deepseek-chat / deepseek-reasoner 验证中…';
  post('lifecycle_verify',{id:'deepseek-api'}).then(function(j){
    if(el) el.textContent=JSON.stringify(j,null,2);
    toast('DeepSeek API 验证：'+(j && j.ok?'通过':'失败'), j && j.ok?'ok':'bad');
    return refresh();
  });
}
function hostAct(vendor, action){
  var body={vendor:vendor, action:action};
  if(action==='stop'){
    var tip = vendor==='workbuddy'
      ? '停止本机 WorkBuddy 客户端会立即中断当前工作会话与 AgentDesk 服务（本页会断）。确定继续？'
      : '停止本机马维斯客户端会关闭其全部对话窗口。确定继续？';
    if(!confirm(tip)) return;
    body.force=true;
  }
  var el=document.getElementById('ops-host-out');
  if(el) el.textContent='执行中… '+vendor+' '+action;
  post('host_control',body).then(function(j){
    if(el) el.textContent=JSON.stringify(j,null,2);
    toast('宿主 '+vendor+' '+action+'：'+(j && j.ok?'完成':'失败'), j && j.ok?'ok':'bad');
    return refresh();
  });
}

(function(){
  var ERR_ONCE=false;
  window.addEventListener('error',function(ev){
    if(ERR_ONCE) return; ERR_ONCE=true;
    toast('页面错误：'+((ev&&ev.message)||'未知'),'bad');
  });
  try{
    applyTheme(localStorage.getItem('ad-theme')||'auto');
    applyDensity(localStorage.getItem('ad-density')||'normal');
  }catch(e){}
  if(ST && ST.tab) TAB = ST.tab;
  render(ST);
  go(TAB);
  setUpdated();
  document.addEventListener('keydown',function(e){
    if((e.ctrlKey||e.metaKey) && (e.key==='k'||e.key==='K')){ e.preventDefault(); openCmdk(); return; }
    if(e.key==='Escape'){ closeCmdk(); closeHelp(); closeViewer(); closeWorkbench(); return; }
    var ae=document.activeElement;
    var tag=(ae&&ae.tagName||'').toLowerCase();
    var typing=(tag==='input'||tag==='textarea'||tag==='select'||(ae&&ae.isContentEditable));
    if(e.key==='?' && !typing){ e.preventDefault(); openHelp(); return; }
    if(TAB==='ag' && !typing){
      if(e.key==='j'){ e.preventDefault(); moveSel(1); return; }
      if(e.key==='k'){ e.preventDefault(); moveSel(-1); return; }
      if(e.key==='Enter' && SELROW){ e.preventDefault(); openWorkbench(SELROW); return; }
      if(e.key==='/'){ e.preventDefault();
        var s=document.getElementById('ag-search'); if(s) s.focus(); return; }
    }
  });
  // 深链：?agent=<id> 直接打开工作台（可分享/刷新保持）
  var m=/[?&]agent=([^&]+)/.exec(location.search);
  if(m){ try{ openWorkbench(decodeURIComponent(m[1])); }catch(e){} }
  setInterval(function(){ if(TAB==='ov'||TAB==='ch'||TAB==='ops') refresh(); }, 15000);
})();
"""


def render(st: dict, token: str = "") -> str:
    """把状态与令牌注入一次性骨架。令牌为空时页面只读（LAN 未解锁）。"""
    body = st or {}
    # json.dumps 会转义 < > & 等，避免状态里的字符串拼进 script 造成注入
    payload = json.dumps(body, ensure_ascii=False).replace("</", "<\\/")
    js = (_JS.replace("__TOKEN__", json.dumps(token or ""))
             .replace("__STATE__", payload))
    page = (
        "<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>元工具-AgentDesk</title><style>" + _CSS + "</style></head><body>"
        + _BODY + "<script>" + js + "</script></body></html>"
    )
    # 只读状态必须看得见，不能让人点了按钮才从 403 里发现
    if not (token and body.get("writable", True)):
        banner = ('<div id="ro-banner" style="background:#fff8e1;border-bottom:1px solid #e6c86a;'
                  'color:#6b5310;padding:8px 16px;font:13px/1.6 system-ui,sans-serif">'
                  '只读模式 · 本页未获写令牌，或服务端以 --read-only 启动；写动作会被拒绝（403）'
                  '</div>')
        page = page.replace("<body>", "<body>" + banner, 1)
    return page
