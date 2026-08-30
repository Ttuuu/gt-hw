/* LLM Gateway 前端控制台 */
"use strict";

const $ = (id) => document.getElementById(id);
const state = { key: "dev-key", abort: null, imageData: null, imageType: null, saved: {} };
const LS_KEY = "gw-ui-v1";
const DEMO_KEYS = ["dev-key", "app-a", "app-b"];

const SCHEMA_SEARCH = {
  type: "object",
  properties: {
    action: { type: "string", enum: ["search_docs", "finish"] },
    query: { type: ["string", "null"] },
    answer: { type: ["string", "null"] },
  },
  required: ["action", "query", "answer"],
  additionalProperties: false,
};

/* ---------- 基础 ---------- */
async function api(path, opts = {}) {
  const headers = { "X-API-Key": state.key, ...(opts.headers || {}) };
  if (opts.body && !opts.headers?.["Content-Type"]) headers["Content-Type"] = "application/json";
  const r = await fetch(path, { ...opts, headers });
  let data = null;
  try { data = await r.json(); } catch { /* 非 JSON */ }
  if (!r.ok) {
    const e = data?.error || {};
    throw new Error(`${e.code || r.status} ${e.message || r.statusText}`);
  }
  return data;
}

function fmtTime(iso) { return (iso || "").replace("T", " ").slice(0, 19); }
function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
async function sha256Hex(s) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map(b => b.toString(16).padStart(2, "0")).join("");
}

function saveState() {
  state.saved = {
    key: state.key, model: $("chat-model")?.value, thinking: $("chat-thinking")?.value,
    stream: $("chat-stream")?.checked, structured: $("chat-structured")?.checked,
    schema: $("chat-schema")?.value, prompt: $("chat-prompt")?.value, vars: $("chat-vars")?.value,
    max: $("chat-max")?.value, input: $("chat-input")?.value,
    lastPayload: state.lastPayload, lastOutput: state.lastOutput, lastMeta: state.lastMeta,
  };
  localStorage.setItem(LS_KEY, JSON.stringify(state.saved));
}
function restoreState() {
  try { return JSON.parse(localStorage.getItem(LS_KEY) || "{}"); } catch { return {}; }
}

/* ---------- 构建请求 ---------- */
function buildChatPayload(extra = {}) {
  const text = $("chat-input").value;
  let content = text;
  if (state.imageData) {
    content = [
      { type: "image", base64: state.imageData, media_type: state.imageType || "image/png" },
      { type: "text", text },
    ];
  }
  const payload = {
    logical_model: $("chat-model").value,
    messages: [{ role: "user", content }],
    thinking: $("chat-thinking").value,
    max_tokens: parseInt($("chat-max").value) || 1024,
    trace_id: "ui-" + Math.random().toString(16).slice(2, 10),
    ...extra,
  };
  const pv = $("chat-prompt").value;
  if (pv) {
    const [name, version] = pv.split("@");
    let variables = {};
    try { variables = JSON.parse($("chat-vars").value || "{}"); } catch { /* ignore */ }
    payload.prompt_ref = { name, version, variables };
  }
  if ($("chat-structured").checked) {
    try { payload.json_schema = JSON.parse($("chat-schema").value); }
    catch { alert("JSON Schema 不是合法 JSON"); throw new Error("schema"); }
  }
  return payload;
}

function renderMeta(metaEl, d) {
  const parts = [];
  if (d.requested_model) parts.push(`requested: ${d.requested_model}`);
  if (d.resolved_model) parts.push(`resolved: <b>${d.resolved_model}</b>`);
  if (d.provider) parts.push(`provider: ${d.provider}`);
  if (d.validation_status) parts.push(`validation: ${d.validation_status}`);
  if (d.fallback_from) parts.push(`fallback_from: <span class="warn-t">${d.fallback_from}</span>`);
  if (d.degraded) parts.push(`<span class="err-t">⚠ 模态降级（图片已剥离，文本模型回答）</span>`);
  if (d.usage) parts.push(`tokens: ${d.usage.total_tokens} (r${d.usage.reasoning_tokens || 0})`);
  if (d.cost != null) parts.push(`cost: $${(+d.cost).toFixed(6)}`);
  if (d.latency_ms != null) parts.push(`latency: ${(+d.latency_ms).toFixed(0)}ms`);
  if (d.ttft_ms != null) parts.push(`ttft: ${(+d.ttft_ms).toFixed(0)}ms`);
  if (d.trace_id || d.traceId) parts.push(`trace: ${d.trace_id || d.traceId}`);
  metaEl.innerHTML = parts.join(" · ");
}

/* ---------- Streaming（SSE 解析 + 可取消） ---------- */
async function streamChat(payload, onDelta, onDone) {
  // 全局单流：新流开始前中止上一个流（连点"重放/发送"不会同时收两个流）
  if (state.abort) { try { state.abort.abort(); } catch {} }
  const ctrl = new AbortController();
  state.abort = ctrl;
  const resp = await fetch("/stream", {
    method: "POST",
    headers: { "X-API-Key": state.key, "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: ctrl.signal,
  });
  if (!resp.ok) { let e; try { e = (await resp.json())?.error; } catch {} throw new Error(e?.message || resp.statusText); }
  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "", usage = null, done = false;
  while (true) {
    const { value, done: d } = await reader.read();
    if (d) break;
    buffer += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, idx); buffer = buffer.slice(idx + 2);
      let evType = "", data = "";
      for (const line of raw.split("\n")) {
        if (line.startsWith("event:")) evType = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      if (!data) continue;
      let obj; try { obj = JSON.parse(data); } catch { continue; }
      if (obj.type === "delta") onDelta(obj.data.delta || "");
      else if (obj.type === "reasoning_delta") onDelta("💭 " + (obj.data.delta || ""));
      else if (obj.type === "usage") usage = obj.data.usage;
      else if (obj.type === "failed") { done = true; throw new Error("stream failed: " + obj.data.code); }
      else if (obj.type === "done") { done = true; break; }
    }
    if (done) break;
  }
  state.abort = null;
  onDone({ usage });
}

/* ---------- curl 预览 ---------- */
function curlFor(method, path, payload, flags = "") {
  const body = typeof payload === "string" ? payload : JSON.stringify(payload);
  return `curl -s ${flags} -H "$KEY" -H "Content-Type: application/json" \\\n  -d '${body}' \\\n  http://127.0.0.1:8000${path}`;
}
const CURLS = {
  1: () => curlFor("", "/stream", { logical_model: "demo-slow", messages: [{ role: "user", content: "用三句话介绍你自己" }], stream: true }, "-N"),
  2: () => curlFor("", "/chat", { logical_model: "demo-chat", messages: [{ role: "user", content: "用户请求：帮我搜索报销材料" }], json_schema: SCHEMA_SEARCH }),
  3: () => [
    "# 图像 → 视觉模型（模态路由）",
    curlFor("", "/chat", { logical_model: "demo-chat", messages: [{ role: "user", content: [{ type: "image", url: "https://picsum.photos/200" }, { type: "text", text: "图里有什么？" }] }] }),
    "",
    "# thinking:required → 推理模型",
    curlFor("", "/chat", { logical_model: "demo-chat", messages: [{ role: "user", content: "推理" }], thinking: "required" }),
    "",
    "# pinned 锁定 → 报错不重路由",
    curlFor("", "/chat", { logical_model: "demo-chat", messages: [{ role: "user", content: "hi" }], thinking: "required", pinned: true }),
    "",
    "# 视觉模型不可达 → 模态降级到文本模型（剥离图片，响应 degraded=true）",
    "# 可先 POST /health/check/glm-4v-plus 让视觉通道不健康，再发图像请求观察降级",
  ].join("\n"),
  4: () => [
    "# 1. 创建 Prompt（自动版本）",
    curlFor("", "/prompts", { name: "scene-qa", system_template: "你是问答助手。依据 {{doc}} 回答。", activate: true }, "-X POST"),
    "",
    "# 2. 渲染预览",
    curlFor("", "/prompts/scene-qa/render", { variables: { doc: "用户手册" } }, "-X POST"),
    "",
    "# 3. 用 prompt_ref 调用",
    curlFor("", "/chat", { logical_model: "demo-chat", messages: [], prompt_ref: { name: "scene-qa", version: "1", variables: { doc: "用户手册" } } }),
  ].join("\n"),
  5: () => [
    "# 跑 2 个请求（不同 trace_id）",
    curlFor("", "/chat", { logical_model: "demo-chat", messages: [{ role: "user", content: "你好" }], trace_id: "obs-1" }),
    curlFor("", "/chat", { logical_model: "demo-chat", messages: [{ role: "user", content: "hi" }], trace_id: "obs-2" }),
    "",
    "# Trace 调用链",
    'curl -s -H "$KEY" "http://127.0.0.1:8000/trace?trace_id=obs-1"',
    "",
    "# 用量聚合",
    'curl -s -H "$KEY" "http://127.0.0.1:8000/admin/usage/summary?group_by=client"',
    "",
    "# 健康探测（429 响应带 Retry-After；响应带 X-Request-ID，可用 curl -i 查看）",
    'curl -s -X POST -H "$KEY" http://127.0.0.1:8000/health/check/demo-chat',
  ].join("\n"),
};

function bindCopyButtons() {
  document.querySelectorAll("button.copy").forEach(b => b.onclick = async () => {
    const pre = $(b.dataset.target);
    try { await navigator.clipboard.writeText(pre.textContent); b.textContent = "已复制 ✓"; setTimeout(() => b.textContent = "复制", 1200); }
    catch { b.textContent = "复制失败"; }
  });
}

/* ---------- 初始化 ---------- */
async function init() {
  const saved = restoreState();
  state.saved = saved;
  if (saved.key) state.key = saved.key;

  // 多应用密钥：配置的 + 演示兜底（未配置的标注，调用会 401）
  let configured = [];
  try {
    const k = await api("/admin/api_keys");
    configured = k.api_keys;
    $("conn").textContent = "已连接"; $("conn").className = "conn ok";
  } catch (e) {
    $("conn").textContent = "连接失败: " + e.message; $("conn").className = "conn bad";
  }
  const missing = DEMO_KEYS.filter(k => !configured.includes(k));
  if (missing.length) {
    $("banner").style.display = "";
    $("banner").textContent = `⚠ 当前服务端只配置了 ${configured.length} 个 key（${configured.join("、")}）。多应用演示需要 ${DEMO_KEYS.join("、")}——请在 .env 设置 LLM_GATEWAY_API_KEYS=${JSON.stringify(DEMO_KEYS)} 后重启（未配置的 key 调用会 401）。`;
    $("banner").className = "banner warn";
  }
  const all = [...new Set([...configured, ...DEMO_KEYS])];
  $("api-key-select").innerHTML = all.map(k => `<option>${esc(k)}${configured.includes(k) ? "" : "（未配置）"}</option>`).join("");
  if (configured.includes(state.key)) $("api-key-select").value = state.key;
  else { state.key = configured[0] || DEMO_KEYS[0]; $("api-key-select").value = state.key; }

  const m = await api("/models");
  const models = m.models;
  $("chat-model").innerHTML = models.map(x => `<option>${esc(x.logical_model)}</option>`).join("");
  $("scene-stream-model").innerHTML = models.filter(x => x.capabilities.includes("streaming")).map(x => `<option>${esc(x.logical_model)}</option>`).join("");
  if (saved.model) $("chat-model").value = saved.model;

  const p = await api("/prompts");
  $("chat-prompt").innerHTML = '<option value="">（不使用模板）</option>' +
    p.prompts.filter(x => x.is_active).map(x => `<option>${esc(x.name)}@${esc(x.version)}</option>`).join("");

  $("chat-schema").value = saved.schema || JSON.stringify(SCHEMA_SEARCH, null, 2);
  $("chat-thinking").value = saved.thinking || "auto";
  $("chat-stream").checked = saved.stream !== false;
  $("chat-structured").checked = !!saved.structured;
  $("schema-box").style.display = $("chat-structured").checked ? "" : "none";
  if (saved.prompt) $("chat-prompt").value = saved.prompt;
  if (saved.vars != null) $("chat-vars").value = saved.vars;
  if (saved.max) $("chat-max").value = saved.max;
  if (saved.input != null) $("chat-input").value = saved.input;
  // 刷新重放：恢复上次请求与响应
  if (saved.lastPayload && saved.lastOutput != null) {
    $("chat-output").textContent = saved.lastOutput;
    $("chat-meta").innerHTML = saved.lastMeta || "";
    $("btn-replay").style.display = "";
  }

  bindEvents();
  ["chat-model", "chat-thinking", "chat-stream", "chat-structured", "chat-schema", "chat-prompt",
   "chat-vars", "chat-max", "chat-input", "api-key-select"].forEach(id => $(id).addEventListener("change", saveState));
  $("chat-input").addEventListener("input", saveState);
  loadPromptList();
  loadUsage(); loadLogs();
}

/* ---------- 事件 ---------- */
function bindEvents() {
  document.querySelectorAll(".tab").forEach(b => b.onclick = () => {
    document.querySelectorAll(".tab").forEach(x => x.classList.toggle("active", x === b));
    document.querySelectorAll(".panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + b.dataset.tab));
    if (b.dataset.tab === "usage") loadUsage();
    if (b.dataset.tab === "logs") loadLogs();
    if (b.dataset.tab === "prompts") loadPromptList();
  });
  $("api-key-select").onchange = e => { state.key = e.target.value; saveState(); };
  $("chat-structured").onchange = e => { $("schema-box").style.display = e.target.checked ? "" : "none"; saveState(); };
  $("chat-image").onchange = e => {
    const f = e.target.files[0]; if (!f) return;
    const reader = new FileReader();
    reader.onload = () => { state.imageData = reader.result.split(",")[1]; state.imageType = f.type; $("image-preview").innerHTML = `<img class="thumb" src="${reader.result}">`; };
    reader.readAsDataURL(f);
  };
  $("btn-render").onclick = renderPreview;
  $("btn-chat").onclick = () => runChatWith(buildChatPayload());
  $("btn-replay").onclick = () => {
    if (state.saved.lastPayload) runChatWith(JSON.parse(JSON.stringify(state.saved.lastPayload)));
  };
  $("btn-cancel").onclick = () => { state.abort?.abort(); };

  // Prompt 模板页
  $("pt-create").onclick = ptCreate;
  $("pt-render").onclick = ptRender;
  $("pt-chat").onclick = ptChat;

  // 场景
  $("scene-stream").onclick = sceneStream;
  $("scene-stream-cancel").onclick = () => state.abort?.abort();
  $("scene-structured").onclick = sceneStructured;
  $("scene-route-image").onclick = () => sceneRoute("image");
  $("scene-route-thinking").onclick = () => sceneRoute("thinking");
  $("scene-route-pinned").onclick = () => sceneRoute("pinned");
  $("scene-prompt-create").onclick = scenePromptCreate;
  $("scene-prompt-chat").onclick = scenePromptChat;
  $("scene-obs-run").onclick = sceneObserve;
  $("scene-obs-health").onclick = sceneHealth;
  $("btn-usage-refresh").onclick = loadUsage;
  $("btn-logs-refresh").onclick = loadLogs;
  bindCopyButtons();
  // 场景 curl 预览填充
  for (let i = 1; i <= 5; i++) $("curl-" + i).textContent = CURLS[i]();
}

/* ---------- 渲染预览（聊天页） ---------- */
async function renderPreview() {
  const pv = $("chat-prompt").value; if (!pv) return alert("请先选择模板");
  const [name, version] = pv.split("@");
  let variables = {}; try { variables = JSON.parse($("chat-vars").value || "{}"); } catch { return alert("变量 JSON 不合法"); }
  try {
    const r = await api(`/prompts/${encodeURIComponent(name)}/render`, { method: "POST", body: JSON.stringify({ variables, version }) });
    $("render-preview").textContent = `[v${r.version} · hash ${r.hash}]\n${r.content}`;
  } catch (e) { $("render-preview").textContent = "渲染失败: " + e.message; }
}

/* ---------- 聊天 ---------- */
async function runChatWith(payload) {
  const out = $("chat-output"), meta = $("chat-meta");
  out.textContent = ""; meta.textContent = "";
  $("btn-chat").disabled = true; $("btn-cancel").style.display = $("chat-stream").checked ? "" : "none";
  try {
    if ($("chat-stream").checked) {
      await streamChat(payload, d => out.textContent += d, ({ usage }) => {
        meta.textContent += (usage ? ` · tokens ${usage.total_tokens}` : "") + ` · trace ${payload.trace_id}`;
      });
    } else {
      const r = await api("/chat", { method: "POST", body: JSON.stringify(payload) });
      out.textContent = r.content || JSON.stringify(r, null, 2);
      renderMeta(meta, { ...r, trace_id: payload.trace_id });
    }
    state.lastPayload = payload; state.lastOutput = out.textContent; state.lastMeta = meta.innerHTML;
    $("btn-replay").style.display = "";
    saveState();
  } catch (e) {
    out.textContent = "❌ " + e.message;
  } finally {
    $("btn-chat").disabled = false; $("btn-cancel").style.display = "none";
  }
}

/* ---------- Prompt 模板页 ---------- */
let ptSelected = null;
async function loadPromptList() {
  try {
    const p = await api("/prompts");
    $("prompt-list").innerHTML = p.prompts.map(x =>
      `<div class="pt-item ${x.is_active ? "active" : ""}" data-name="${esc(x.name)}" data-v="${esc(x.version)}">
         <span class="badge">${esc(x.name)}@v${esc(x.version)}</span>
         ${x.is_active ? '<span class="badge act">active</span>' : ""}
         <span class="hint">${esc(x.status)}</span>
       </div>`).join("") || "<span class='hint'>暂无模板，可在右侧创建</span>";
    document.querySelectorAll(".pt-item").forEach(el => el.onclick = () => ptSelect(el.dataset.name, el.dataset.v));
  } catch (e) { $("prompt-list").textContent = "❌ " + e.message; }
}
async function ptSelect(name, version) {
  try {
    const b = await api(`/prompts/${encodeURIComponent(name)}?version=${version}`);
    ptSelected = { name, version: b.version };
    $("pt-detail-title").textContent = `模板详情 / 预览：${b.name}@v${b.version}`;
    $("pt-detail").textContent = JSON.stringify({
      name: b.name, version: b.version, status: b.status, changelog: b.changelog,
      system_template: b.system_template, input_schema: b.input_schema,
      output_schema: b.output_schema, generation: b.generation, context_budget: b.context_budget,
    }, null, 2);
    // 变量表单：按 input_schema.properties 自动生成
    const props = (b.input_schema || {}).properties || {};
    $("pt-vars-form").innerHTML = Object.entries(props).map(([k, v]) =>
      `<div class="pt-var"><label>${esc(k)}${(b.input_schema.required || []).includes(k) ? " *" : ""}
        <input class="pt-var-input" data-var="${esc(k)}" data-type="${v.type || "string"}" placeholder="${esc(v.description || "")}"></label></div>`
    ).join("") || "<span class='hint'>无输入变量</span>";
    $("pt-curl").textContent = [
      `# 用 prompt_ref 调用该模板`,
      curlFor("", "/chat", { logical_model: "demo-chat", messages: [], prompt_ref: { name: b.name, version: b.version, variables: {} } }),
    ].join("\n");
  } catch (e) { $("pt-detail").textContent = "❌ " + e.message; }
}
function ptCollectVars() {
  const vars = {};
  document.querySelectorAll(".pt-var-input").forEach(inp => {
    const v = inp.value;
    if (v === "") return;
    const t = inp.dataset.type;
    if (t === "number" || t === "integer") vars[inp.dataset.var] = Number(v);
    else if (t === "boolean") vars[inp.dataset.var] = v === "true";
    else vars[inp.dataset.var] = v;
  });
  return vars;
}
async function ptCreate() {
  let input_schema = null;
  try { input_schema = $("pt-schema").value.trim() ? JSON.parse($("pt-schema").value) : null; }
  catch { return alert("变量 Schema JSON 不合法"); }
  try {
    const r = await api("/prompts", { method: "POST", body: JSON.stringify({
      name: $("pt-name").value.trim(), system_template: $("pt-template").value,
      input_schema, activate: true,
    })});
    $("pt-preview").textContent = `✅ 已创建 ${r.name}@v${r.version}（持久化 SQLite）`;
    ptSelected = { name: r.name, version: r.version };
    await ptSelect(r.name, r.version);
    loadPromptList();
  } catch (e) { $("pt-preview").textContent = "❌ " + e.message; }
}
async function ptRender() {
  if (!ptSelected) return alert("请先在左侧选择模板");
  try {
    const r = await api(`/prompts/${encodeURIComponent(ptSelected.name)}/render`, { method: "POST", body: JSON.stringify({ variables: ptCollectVars(), version: ptSelected.version }) });
    $("pt-preview").textContent = `[v${r.version} · hash ${r.hash}]\n${r.content}`;
  } catch (e) { $("pt-preview").textContent = "❌ " + e.message; }
}
async function ptChat() {
  if (!ptSelected) return alert("请先选择/创建模板");
  const payload = {
    logical_model: $("chat-model").value, messages: [],
    prompt_ref: { name: ptSelected.name, version: ptSelected.version, variables: ptCollectVars() },
    trace_id: "pt-" + Date.now(),
  };
  $("pt-result").textContent = "调用中…";
  try {
    const r = await api("/chat", { method: "POST", body: JSON.stringify(payload) });
    $("pt-result").textContent = `✅ resolved=${r.resolved_model} · validation=${r.validation_status} · cost=$${(+r.cost).toFixed(6)}\n${r.content}`;
  } catch (e) { $("pt-result").textContent = "❌ " + e.message; }
}

/* ---------- 场景 ① Streaming 与取消 ---------- */
async function sceneStream() {
  const out = $("scene-stream-out"); out.textContent = "（流式输出中，可点取消）\n";
  $("scene-stream").disabled = true; $("scene-stream-cancel").style.display = "";
  const model = $("scene-stream-model").value;
  const payload = { logical_model: model, messages: [{ role: "user", content: "用三句话介绍你自己" }], stream: true, trace_id: "scene-stream-" + Date.now() };
  try {
    await streamChat(payload, d => out.textContent += d, () => { out.textContent += "\n\n✅ 流结束（done）"; });
  } catch (e) {
    if (e.name === "AbortError") out.textContent += "\n\n⏹ 已取消（客户端停止读取，服务端已输出内容保留）";
    else out.textContent += "\n❌ " + e.message;
  } finally { $("scene-stream").disabled = false; $("scene-stream-cancel").style.display = "none"; }
}

/* ---------- 场景 ② Structured Output ---------- */
async function sceneStructured() {
  const out = $("scene-structured-out"); out.textContent = "运行中…";
  const payload = {
    logical_model: "demo-chat",
    messages: [{ role: "user", content: "用户请求：帮我搜索报销材料" }],
    json_schema: SCHEMA_SEARCH,
    trace_id: "scene-so-" + Date.now(),
  };
  try {
    const r = await api("/chat", { method: "POST", body: JSON.stringify(payload) });
    out.textContent = JSON.stringify({
      requested_model: r.requested_model, resolved_model: r.resolved_model,
      validation_status: r.validation_status, content: r.content, usage: r.usage,
    }, null, 2) + "\n\n⚠ demo-chat 是假模型返回文本 → 会得到 schema_validation_failed；真实模型合法输出为 ok / ok_after_repair";
  } catch (e) {
    out.textContent = "❌ " + e.message + "\n（demo-chat 假模型返回非 JSON → 有界修复后 schema_validation_failed，属于预期失败路径）";
  }
}

/* ---------- 场景 ③ 模型路由与 Fallback ---------- */
async function sceneRoute(kind) {
  const out = $("scene-route-out");
  let payload = { logical_model: "demo-chat", messages: [{ role: "user", content: "你好" }], trace_id: "scene-route-" + Date.now() };
  const notes = {
    image: "图像请求 → 路由到视觉模型（glm-4v-plus）；若视觉模型不可达 → 模态降级到文本模型（剥离图片，响应 degraded=true）",
    thinking: "thinking:required → 应路由到推理模型（deepseek-reasoner）",
    pinned: "pinned 锁定 demo-chat → 直接报错不重路由",
  };
  if (kind === "image") payload.messages[0].content = [{ type: "image", url: "https://picsum.photos/200" }, { type: "text", text: "图里有什么？" }];
  if (kind === "thinking") payload.thinking = "required";
  if (kind === "pinned") { payload.thinking = "required"; payload.pinned = true; }
  out.textContent = "运行中…";
  try {
    const r = await api("/chat", { method: "POST", body: JSON.stringify(payload) });
    out.textContent = JSON.stringify({
      requested_model: r.requested_model, resolved_model: r.resolved_model, provider: r.provider,
      fallback_from: r.fallback_from, validation_status: r.validation_status, cost: r.cost,
    }, null, 2) + `\n\n说明：${notes[kind]}`;
  } catch (e) { out.textContent = `❌ ${e.message}\n\n说明：${notes[kind]}`; }
}

/* ---------- 场景 ④ Prompt Bundle ---------- */
let scenePromptName = null;
async function scenePromptCreate() {
  const out = $("scene-prompt-out");
  const name = $("scene-prompt-name").value.trim();
  try {
    const r = await api("/prompts", { method: "POST", body: JSON.stringify({
      name, system_template: $("scene-prompt-tpl").value, activate: true,
      input_schema: { type: "object", properties: { doc: { type: "string" } }, required: ["doc"] },
    })});
    scenePromptName = name;
    let variables = {}; try { variables = JSON.parse($("scene-prompt-vars").value); } catch {}
    const rr = await api(`/prompts/${encodeURIComponent(name)}/render`, { method: "POST", body: JSON.stringify({ variables }) });
    out.textContent = `✅ 已创建 ${name}@v${r.version}（持久化 SQLite）\n渲染预览（hash ${rr.hash}）：\n${rr.content}`;
  } catch (e) { out.textContent = "❌ " + e.message; }
}
async function scenePromptChat() {
  const out = $("scene-prompt-out");
  if (!scenePromptName) return out.textContent = "请先创建模板";
  let variables = {}; try { variables = JSON.parse($("scene-prompt-vars").value); } catch {}
  const payload = { logical_model: "demo-chat", messages: [], prompt_ref: { name: scenePromptName, version: "1", variables }, trace_id: "scene-prompt-" + Date.now() };
  try {
    const r = await api("/chat", { method: "POST", body: JSON.stringify(payload) });
    out.textContent = `✅ resolved=${r.resolved_model} · validation=${r.validation_status}\n${r.content}`;
  } catch (e) { out.textContent = "❌ " + e.message; }
}

/* ---------- 场景 ⑤ 资源治理与观测 ---------- */
async function sceneObserve() {
  const out = $("scene-obs-out"); out.textContent = "运行一组请求…\n";
  const jobs = [
    { logical_model: "demo-chat", messages: [{ role: "user", content: "你好" }], trace_id: "obs-1-" + Date.now() },
    { logical_model: "demo-chat", messages: [{ role: "user", content: "hi" }], trace_id: "obs-2-" + Date.now() },
    { logical_model: "demo-chat", messages: [{ role: "user", content: "你好" }], trace_id: "obs-3-" + Date.now() },
  ];
  for (const j of jobs) { try { await api("/chat", { method: "POST", body: JSON.stringify(j) }); } catch {} }
  out.textContent += "✅ 已跑 3 个请求（不同 trace_id）\n";
  for (const j of jobs.slice(0, 2)) {
    try {
      const t = await api(`/trace?trace_id=${j.trace_id}`);
      const c = t.calls[0];
      out.textContent += `\n[trace ${j.trace_id}] caller=${c.client_fingerprint} model=${c.resolved_model} provider=${c.provider} latency=${(+c.latency_ms).toFixed(0)}ms cost=$${(+c.cost).toFixed(6)} status=${c.status}${c.fallback_from ? " fallback=" + c.fallback_from : ""}\n`;
    } catch (e) { out.textContent += "trace 查询失败: " + e.message + "\n"; }
  }
  const sum = await api("/admin/usage/summary?group_by=client");
  out.textContent += `\n📊 按调用方聚合：${JSON.stringify(sum.data, null, 2)}`;
  out.textContent += "\n\n提示：429 限流响应带 Retry-After 头；所有响应带 X-Request-ID（curl -i 可见）";
}

async function sceneHealth() {
  const out = $("scene-obs-out");
  try { const r = await api("/health/check/demo-chat", { method: "POST" }); out.textContent = JSON.stringify(r, null, 2); }
  catch (e) { out.textContent = "❌ " + e.message; }
}

/* ---------- 用量计费 ---------- */
async function loadUsage() {
  try {
    const [c, ch] = await Promise.all([
      api("/admin/usage/summary?group_by=client"),
      api("/admin/usage/summary?group_by=channel"),
    ]);
    const keys = await api("/admin/api_keys");
    const fp2key = {};
    for (const k of keys.api_keys) fp2key[(await sha256Hex(k)).slice(0, 12)] = k;
    const maxCost = Math.max(1, ...c.data.map(x => x.cost));
    $("usage-client").innerHTML = `<table><tr><th>调用方(x-api-key)</th><th>请求数</th><th>成本</th><th>Tokens</th><th>失败</th><th>占比</th></tr>` +
      c.data.map(x => `<tr><td class="badge key">${esc(fp2key[x.client] || x.client)}</td><td class="num">${x.calls}</td><td class="num">$${(+x.cost).toFixed(6)}</td><td class="num">${x.tokens}</td><td class="num">${x.failed}</td><td><div class="bar"><i style="width:${(x.cost / maxCost * 100).toFixed(1)}%"></i></div></td></tr>`).join("") + "</table>";
    $("usage-channel").innerHTML = `<table><tr><th>渠道</th><th>模型</th><th>请求数</th><th>成本</th><th>Tokens</th><th>均延迟</th><th>失败</th></tr>` +
      ch.data.map(x => `<tr><td>${esc(x.provider)}</td><td>${esc(x.model)}</td><td class="num">${x.calls}</td><td class="num">$${(+x.cost).toFixed(6)}</td><td class="num">${x.tokens}</td><td class="num">${(+x.avg_latency_ms).toFixed(0)}ms</td><td class="num">${x.failed}</td></tr>`).join("") + "</table>";
  } catch (e) { $("usage-client").textContent = "❌ " + e.message; }
}

/* ---------- 网关日志 ---------- */
async function loadLogs() {
  try {
    const r = await api("/admin/logs?limit=100");
    $("logs-table").innerHTML = `<table><tr><th>时间</th><th>调用方</th><th>请求模型</th><th>实际模型</th><th>渠道</th><th>降级/重试</th><th>延迟</th><th>成本</th><th>状态</th><th>错误</th></tr>` +
      r.logs.map(x => `<tr>
        <td>${esc(fmtTime(x.created_at))}</td>
        <td class="badge key">${esc(x.client_fingerprint || "anonymous")}</td>
        <td>${esc(x.requested_model)}</td>
        <td>${esc(x.resolved_model)}</td>
        <td>${esc(x.provider)}</td>
        <td>${x.fallback_from ? `<span class="warn-t">fallback ${esc(x.fallback_from)}</span>` : (x.retries ? `retry×${x.retries}` : "—")}${x.degraded ? ` <span class="err-t">模态降级</span>` : ""}</td>
        <td class="num">${(+x.latency_ms).toFixed(0)}ms</td>
        <td class="num">$${(+x.cost).toFixed(6)}</td>
        <td class="${x.status === "ok" ? "ok-t" : "err-t"}">${esc(x.status)}</td>
        <td>${esc(x.error_code || "")}</td>
      </tr>`).join("") + "</table>";
  } catch (e) { $("logs-table").textContent = "❌ " + e.message; }
}

init();
