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
.foot{color:var(--dim);font-size:11px;padding:0 22px 26px;max-width:1180px}
"""

_BODY = """
<header>
  <h1>元工具-AgentDesk</h1>
  <div class="sub">管 agent 的，不管活。网页版通道 + API 通道；项目、卡池、评审都在元工具里。</div>
  <div class="badges" id="badges"></div>
  <div class="tabs">
    <button id="tb-ov" onclick="go('ov')">概览</button>
    <button id="tb-ag" onclick="go('ag')">名册</button>
    <button id="tb-ch" onclick="go('ch')">通道</button>
    <button id="tb-bt" onclick="go('bt')">批量</button>
    <button id="tb-ar" onclick="go('ar')">产物</button>
    <button id="tb-tr" onclick="go('tr')">痕迹</button>
  </div>
</header>
<main>
  <section id="ov" class="sec">
    <div class="card"><h2>概览</h2><div id="ov-body"></div></div>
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
    <div class="card"><h2>名册</h2><div id="ag-list"></div></div>
  </section>

  <section id="ch" class="sec">
    <div class="card"><h2>通道</h2>
      <div class="hint" style="margin-bottom:10px">
        激活会新开一个网页会话并发送开场白（唯一会真的往网页发消息的动作）。
        手工绑定不碰浏览器。API 通道需要 DEEPSEEK_API_KEY。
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

  <section id="bt" class="sec">
    <div class="card"><h2>批量派发</h2>
      <div class="hint" style="margin-bottom:8px">最多 5 个执行体、3 并发；每份回复各自落盘到 data/sessions/。</div>
      <div id="bt-pick" style="margin-bottom:8px"></div>
      <div class="row"><div><label>同一个问题</label><textarea id="bt-text"></textarea></div></div>
      <button class="act" onclick="manySend()">开始</button>
      <button class="act ghost" onclick="manyStatus()">刷新进度</button>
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
    <div class="card"><h2>痕迹</h2><div id="tr-body"></div></div>
  </section>
</main>
<div class="foot">
  只读投影 + 受控写。写动作只落本工程 data/ 目录；签收权永远在人；本页不读取任何凭据原文。
</div>
"""

_JS = r"""
var TK = __TOKEN__;
var ST = __STATE__;
var TAB = "ov";
var PICK = {};

function go(k){ TAB = k;
  document.querySelectorAll('.sec').forEach(function(s){s.classList.remove('on')});
  var el=document.getElementById(k); if(el) el.classList.add('on');
  document.querySelectorAll('.tabs button').forEach(function(b){b.classList.remove('on')});
  var tb=document.getElementById('tb-'+k); if(tb) tb.classList.add('on');
  history.replaceState(null,'','?tab='+k);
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
  b.push('<span class="b">v'+st.product.version+'</span>');
  document.getElementById('badges').innerHTML = b.join('');
}

function render(st){
  ST = st; renderBadges(st);
  var selRoles = st.roles.map(function(r){
    return '<option value="'+esc(r.key)+'">'+esc(r.name)+'（'+esc(r.key)+'）</option>';}).join('');
  document.getElementById('ag-role').innerHTML = selRoles;

  var opts = st.channels.map(function(c){
    return '<option value="'+esc(c.id)+'">'+esc(c.name)+' · '+esc(c.id)+
      (c.bound?' ['+(c.mode==='api-real'?'API':'网页')+']':' [未绑定]')+'</option>';}).join('');
  ['ch-target','ar-target'].forEach(function(id){
    var el=document.getElementById(id); if(el) el.innerHTML=opts;});

  // 概览
  var ov = '<table><tr><th>执行体</th><th>角色</th><th>通道</th><th>绑定</th><th>最近</th></tr>';
  if(!st.channels.length){ ov += '<tr><td colspan=5 class="hint">名册为空：先到「名册」页加一个执行体。</td></tr>'; }
  st.channels.forEach(function(c){
    var ch = c.bound ? (c.mode==='api-real'?'API 通道':'网页版') : '未绑定';
    ov += '<tr><td><b>'+esc(c.name)+'</b><div class="hint mono">'+esc(c.id)+'</div></td>'+
      '<td>'+esc(c.role_name||c.role_key)+'</td><td>'+esc(ch)+'</td>'+
      '<td class="mono">'+esc(c.chat_id||'—')+'</td>'+
      '<td>'+esc(c.last_seen||'—')+'</td></tr>';
  });
  ov += '</table>';
  document.getElementById('ov-body').innerHTML = ov;

  // 名册
  var al = '<table><tr><th>id</th><th>名称</th><th>角色</th><th>模型</th><th>约束</th></tr>';
  st.agents.forEach(function(a){
    al += '<tr><td class="mono">'+esc(a.id)+'</td><td>'+esc(a.name)+'</td>'+
      '<td>'+esc(a.role_key||'—')+'</td><td class="mono">'+esc(a.model)+'</td>'+
      '<td class="hint">'+esc(a.note||'—')+'</td></tr>';
  });
  al += '</table>';
  document.getElementById('ag-list').innerHTML = st.agents.length?al:'<div class="hint">暂无</div>';

  // 通道
  var cl = '<table><tr><th>执行体</th><th>状态</th><th>操作</th></tr>';
  st.channels.forEach(function(c){
    var dot = c.bound ? '<span class="dot g"></span>' : '<span class="dot y"></span>';
    var h = c.health && c.health.state ? ' · '+esc(c.health.state) : '';
    cl += '<tr><td><b>'+esc(c.name)+'</b><div class="hint mono">'+esc(c.id)+
      ' · '+esc(c.chat_id||'未绑定')+h+'</div></td>'+
      '<td>'+(c.bound?'已绑定':'未绑定')+'<div class="hint">'+esc(c.mode||'')+'</div></td><td>'+
      '<button class="act" onclick="act(\'web_activate\',{id:\''+esc(c.id)+'\',dry:true})">激活预览</button>'+
      '<button class="act" onclick="act(\'web_activate\',{id:\''+esc(c.id)+'\'})">激活</button>'+
      '<button class="act ghost" onclick="bindManual(\''+esc(c.id)+'\')">手工绑定</button>'+
      '<button class="act ghost" onclick="act(\'web_health\',{id:\''+esc(c.id)+'\'})">健康</button>'+
      '<button class="act ghost" onclick="act(\'web_rebuild\',{id:\''+esc(c.id)+'\'})">重建</button>'+
      '<button class="act ghost" onclick="act(\'api_activate\',{id:\''+esc(c.id)+'\'})">切 API</button>'+
      '<button class="act ghost" onclick="act(\'api_restore\',{id:\''+esc(c.id)+'\'})">切回网页</button>'+
      '<button class="act ghost" onclick="act(\'web_unbind\',{id:\''+esc(c.id)+'\'})">解除绑定</button>'+
      '</td></tr>';
  });
  cl += '</table>';
  document.getElementById('ch-list').innerHTML = st.channels.length?cl:'<div class="hint">名册为空</div>';

  // 批量
  var pk = st.channels.filter(function(c){return c.bound&&c.mode!=='api-real';}).map(function(c){
    var on = PICK[c.id]?' checked':'';
    return '<label style="display:inline-block;margin-right:14px;color:inherit;font-size:13px">'+
      '<input type="checkbox" style="width:auto" onchange="pick(\''+esc(c.id)+'\',this.checked)"'+on+'> '+
      esc(c.name)+'</label>';}).join('');
  document.getElementById('bt-pick').innerHTML = pk || '<span class="hint">没有已绑定的网页版执行体</span>';

  // 产物 / 痕迹
  document.getElementById('ar-list').innerHTML = listTable(st.artifacts);
  var tr = '<h2 style="font-size:13px;margin-top:0">会话落盘（data/sessions/）</h2>'+listTable(st.sessions,null,true)+
    '<h2 style="font-size:13px;margin-top:16px">其它痕迹（data/trace/）</h2>'+listTable(st.trace);
  document.getElementById('tr-body').innerHTML = tr;
}

function listTable(rows, empty, withAt){
  if(!rows||!rows.length) return '<div class="hint">'+(empty||'暂无')+'</div>';
  var h='<table><tr><th>文件</th><th>大小</th><th>时间</th></tr>';
  rows.forEach(function(r){
    h+='<tr><td class="mono">'+esc(r.name)+'</td><td>'+r.bytes+' B</td><td>'+esc(r.at||'')+'</td></tr>';
  });
  return h+'</table>';
}

function pick(id,on){ PICK[id]=on; }
function out(id,obj){ document.getElementById(id).textContent =
  typeof obj==='string'?obj:JSON.stringify(obj,null,2); }

function act(a,p){
  out('ch-out','执行中… '+a);
  post(a,p).then(function(j){ out('ch-out',j); refresh(); });
}
function refresh(){ state().then(render); }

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
  post('many_send',{ids:ids,text:t}).then(function(j){ out('bt-out',j); });
}
function manyStatus(){
  post('many_status',{}).then(function(j){ out('bt-out',j); });
}
function artifact(dry){
  var id=document.getElementById('ar-target').value;
  post('artifact_write',{id:id,title:document.getElementById('ar-title').value.trim(),
    text:document.getElementById('ar-text').value,dry:dry})
  .then(function(j){ out('ar-out',j); if(!dry&&j.ok) refresh(); });
}

(function(){
  if(ST && ST.tab) TAB = ST.tab;
  go(TAB);
  render(ST);
  setInterval(function(){ if(TAB==='ov'||TAB==='ch') refresh(); }, 15000);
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
