"use strict";

const $ = (id) => document.getElementById(id);
const format = (n) => Number(n).toLocaleString("en-US");
const number = (n) => n == null ? "—" : format(n);
const escapeText = (s) => String(s ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const page = ({"/":"home","/quality":"quality","/query":"query"})[location.pathname] || "home";
const titles = {
  home:["入库概况","Gowalla 位置签到 · 全量导入结果"],
  quality:["质量检查","查看清洗规则、原始行号和真实批次中的处理样例。"],
  query:["签到查询","任选全量副本，按用户和日期查看相同的签到明细。"]
};
document.title = titles[page][0] + " · Gowalla";
$("title").textContent = $("crumb").textContent = titles[page][0];
$("subtitle").textContent = titles[page][1];
document.querySelector('[data-nav="' + page + '"]').setAttribute("aria-current","page");
$(page).hidden = false;

let summary;
async function getJSON(url) {
  const r = await fetch(url, {cache:"no-store"});
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || "请求失败");
  return data;
}
function message(s) {
  $("alert").hidden = !s;
  $("alert").textContent = s;
}
function localTime(s) {
  const d = new Date(s);
  if (!Number.isFinite(d.getTime())) return s || "—";
  return new Intl.DateTimeFormat("zh-CN", {year:"numeric",month:"2-digit",day:"2-digit",
    hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false,timeZone:"Asia/Shanghai"}).format(d);
}

function overview(d) {
  $("node-count").textContent = Object.keys(d.nodes).length;
  Atlas.world(d.batch).catch(e => { $("world-info").textContent = e.message; });
  for (const k of ["raw","valid"]) $(k).textContent = number(d[k]);
  $("yield").textContent = d.raw ? (100 * d.valid / d.raw).toFixed(3) + "%" : "—";
  const shardRows = [];
  for (const name of ["A","B"]) {
    const count = d.nodes[name];
    const percent = d.valid ? (100 * count / d.valid) : 0;
    shardRows.push('<div class="shard-row"><div><i class="swatch-' + name.toLowerCase() +
      '"></i><b>节点 ' + name + '</b><small>' + "完整副本" +
      '</small></div><div><strong>' + number(count) + '</strong><small>' + percent.toFixed(2) +
      '%</small></div></div>');
  }
  $("shards").innerHTML = shardRows.join("");
  $("clean-stats").innerHTML = [
    ["无效记录","剔除",d.invalid,"warm"],["完全重复","去重",d.duplicates,"warm"],
    ["零点坐标","原始命中",d.zero_raw,"green"]
  ].map(([title,tag,n,color]) => '<div class="clean-row"><div><b>' + title +
    '</b><span class="tag ' + color + '">' + tag + '</span></div><strong>' + number(n) +
    '</strong></div>').join("");
  $("filename").textContent = String(d.source || "—").split("/").pop();
  $("started").textContent = localTime(d.started_at);
  $("seconds").textContent = d.seconds == null ? "—" : Number(d.seconds).toFixed(1) + " 秒";
  $("version").textContent = d.rule_version || "—";
}

const qualityKinds = {
  invalid:{title:"无效记录",count:"invalid",unit:"行",rule:"五个字段必须完整，用户与地点 ID 为非负整数，时间可解析，经纬度在合法范围内。非法记录按原始行号记录原因并剔除。"},
  duplicates:{title:"完全重复",count:"duplicates",unit:"行",rule:"用户、时间、纬度、经度、地点 ID 五项都相同时保留第一条。下方并列显示首次出现的记录和重复副本。"},
  ambiguous:{title:"地点 ID 歧义",count:"ambiguous",unit:"组",rule:"同一用户在同一秒、同一坐标签到，地点 ID 却不同。两条签到都保留，供后续复核。"},
  zero:{title:"零点坐标",count:"zero_raw",unit:"行",rule:"纬度和经度同时为 0 时，记录仍在合法坐标范围内。单列原始命中数，并按完整五字段执行去重。"}
};

function showQuality(kind) {
  if (!Object.hasOwn(qualityKinds, kind)) kind = "ambiguous";
  const cfg = qualityKinds[kind];
  const items = summary.samples[kind] || [];
  $("quality-tabs").innerHTML = Object.entries(qualityKinds).map(([k,v]) =>
    '<button class="quality-tab' + (k === kind ? ' active' : '') + '" data-kind="' + k +
    '" aria-pressed="' + (k === kind) + '"><span>' + v.title + '</span><b>' +
    number(summary[v.count]) + '<small>' + v.unit + '</small></b></button>').join("");
  document.querySelectorAll("[data-kind]").forEach(button => button.onclick = () => {
    history.replaceState({}, "", "/quality?kind=" + button.dataset.kind);
    showQuality(button.dataset.kind);
  });
  $("quality-heading").textContent = cfg.title + "样例";
  $("quality-rule").textContent = cfg.rule;
  const record = r => {
    const raw = Array.isArray(r.raw) ? r.raw.join("\t") : String(r.raw ?? "");
    return '<div class="record"><span class="line">原始行 ' + escapeText(r.line ?? "—") +
      '</span><code>' + escapeText(raw.replace(/\t/g,"  ")) + '</code></div>';
  };
  $("quality-items").innerHTML = items.length ? items.map((item) => {
    let link = "";
    if (kind === "ambiguous" && item.first) {
      const [uid,stamp] = item.first.raw.split("\t");
      const day = new Date(stamp).toISOString().slice(0,10);
      const params = new URLSearchParams({uid,start:day,end:day,case:"1"});
      link = '<a class="case-link" href="/query?' + params + '">在签到地图上核对 ↗</a>';
    }
    const records = item.first && item.second ? [item.first,item.second] : [item];
    return '<div class="sample"><div class="sample-label"><span class="tag ' +
      (kind === "invalid" || kind === "duplicates" ? "warm" : "green") + '">' +
      escapeText(item.action) + '</span><strong>' + escapeText(item.reason) +
      '</strong></div><div class="sample-pair">' + records.map(record).join("") +
      '</div>'+link+'</div>';
  }).join("") : '<p class="empty">本批次没有此类样例。</p>';
}

let queryState = null;
let querySequence = 0;
function searchURL(state) {
  const params = new URLSearchParams({uid:state.uid});
  if (state.node && state.node !== "auto") params.set("node",state.node);
  if (state.start) params.set("start",state.start);
  if (state.end) params.set("end",state.end);
  if (state.page > 1) params.set("page",state.page);
  return params.toString();
}
function showRows(d) {
  $("result-meta").textContent = "用户 " + d.uid + " · 来源节点 " + d.node;
  $("pager").hidden = !d.rows.length && d.page === 1;
  $("page-number").textContent = "第 " + d.page + " 页";
  $("prev").disabled = d.page <= 1;
  $("next").disabled = !d.has_more;
  if (!d.rows.length) {
    $("results").innerHTML = '<p class="empty">没有符合条件的签到记录。</p>';
    return;
  }
  const fields = ["checked_at","latitude","longitude","location_id","line_no"];
  const headers = ["签到时间（UTC）","纬度","经度","地点 ID","原始行号"];
  $("results").innerHTML = '<div class="scroll-table"><table><thead><tr>' +
    headers.map(t => '<th scope="col">' + t + '</th>').join("") + '</tr></thead><tbody>' +
    d.rows.map(row => "<tr>" + fields.map(k => {
      let value = row[k];
      if (k === "checked_at") value = String(value ?? "").replace("T"," ").replace(/(?:\+00(?::00)?|Z)$/,"");
      return "<td>" + escapeText(value) + "</td>";
    }).join("") + "</tr>").join("") + "</tbody></table></div>";
}
async function runQuery(state, persist=true) {
  $("point-panel").hidden = true;
  const seq = ++querySequence;
  const params = searchURL(state);
  queryState = state;
  if (persist) history.replaceState({}, "", "/query?" + params);
  message("");
  $("read-node").value = state.node || "auto";
  $("uid").value = state.uid; $("start").value = state.start; $("end").value = state.end;
  $("pager").hidden = true;
  $("result-meta").textContent = "";
  $("results").innerHTML = '<p class="empty">正在查询…</p>';
  try {
    const data = await getJSON("/api/query?" + params);
    if (seq === querySequence) { showRows(data); Atlas.plot(data); }
  } catch (e) {
    if (seq === querySequence) {
      message(e.message);
      $("results").innerHTML = '<p class="empty">未能完成本次查询。</p>';
    }
  }
}
function queryPage() {
  for (const name of ["A","B"]) {
    const uid = summary.examples[name];
    const button = $("example-" + name.toLowerCase());
    if (uid != null) {
      button.disabled = false;
      button.textContent = "节点 " + name + " · 用户 " + uid;
      button.onclick = () => runQuery({node:name,uid:String(uid),start:"",end:"",page:1});
    }
  }
  $("filters").onsubmit = e => {
    e.preventDefault();
    runQuery({node:$("read-node").value,uid:$("uid").value.trim(),start:$("start").value,end:$("end").value,page:1});
  };
  $("prev").onclick = () => runQuery({...queryState,page:queryState.page-1});
  $("next").onclick = () => runQuery({...queryState,page:queryState.page+1});
  const params = new URLSearchParams(location.search);
  if (params.has("uid")) {
    runQuery({node:params.get("node")||"auto",uid:params.get("uid"),start:params.get("start") || "",end:params.get("end") || "",
      page:Number(params.get("page") || 1)},false);
  } else {
    $("results").innerHTML = '<p class="empty">选择一个示例用户，或输入用户 ID 查看签到。</p>';
  }
}

getJSON("/api/summary").then(d => {
  summary = d;
  if (page === "home") overview(d);
  else if (page === "quality") showQuality(new URLSearchParams(location.search).get("kind") || "ambiguous");
  else queryPage();
}).catch(e => message(e.message));
