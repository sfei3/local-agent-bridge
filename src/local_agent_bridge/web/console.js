"use strict";

const $ = (id) => document.getElementById(id);
const shownTime = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit"
});
const seconds = (n) => Number.isFinite(n) ? n.toFixed(1) + " s" : "—";
let historyRows = [];
let loadedResult = "";
let sending = false;
let running = false;
let refreshSequence = 0;
let catalogKey;
let historyKey;

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  };
  options.headers = {...options.headers, "X-Bridge-Token": document.querySelector('meta[name="bridge-token"]').content};
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败。");
  return data;
}

function errorMessage(message) {
  $("error").hidden = !message;
  $("error").textContent = message;
}

function renderHistory() {
  const filter = $("filter").value;
  const rows = historyRows.filter(r => filter === "all" || Boolean(r.ok) === (filter === "ok"));
  const fragment = document.createDocumentFragment();
  for (const row of rows) {
    const tr = document.createElement("tr");
    for (const value of [shownTime.format(new Date(row.finished * 1000)), row.app, row.model || "CLI 默认"]) {
      tr.insertCell().textContent = value;
    }
    const cell = tr.insertCell();
    const pill = document.createElement("span");
    pill.className = "pill " + (row.ok ? "good" : "bad");
    pill.textContent = row.ok ? "成功" : "失败";
    cell.append(pill);
    if (row.failure) {
      const code = document.createElement("span");
      code.className = "failure";
      code.textContent = row.failure;
      cell.append(code);
    }
    tr.insertCell().textContent = seconds(row.duration);
    tr.insertCell().textContent = [row.input_tokens, row.output_tokens].map(n => n ?? "—").join(" / ");
    fragment.append(tr);
  }
  $("rows").replaceChildren(fragment);
  $("empty-history").hidden = rows.length > 0;
  $("empty-history").textContent = historyRows.length ? "没有符合该状态的调用。" : "等待第一条调用记录。";
}

function statistics(rows) {
  const finished = rows.length;
  const successful = rows.filter(r => r.ok).length;
  const timed = rows.filter(r => Number.isFinite(r.duration));
  $("count").textContent = finished;
  $("rate").textContent = finished ? Math.round(successful / finished * 100) + "%" : "—";
  $("success-count").textContent = successful + " 次成功";
  $("duration").textContent = timed.length ? seconds(timed.reduce((sum, r) => sum + r.duration, 0) / timed.length) : "—";
}

function setButton() {
  $("submit").disabled = running || sending;
  $("submit").textContent = running ? "运行中…" : sending ? "正在提交…" : "运行调用 →";
}

async function refresh() {
  const seq = ++refreshSequence;
  const data = await api("/api/state");
  if (seq !== refreshSequence) return;
  const key = JSON.stringify(data.models);
  if (key !== catalogKey) {
    const selection = $("model").value;
    $("model").replaceChildren(new Option("CLI 默认模型", ""));
    for (const model of data.models) $("model").add(new Option(model, model));
    $("model").add(new Option("自定义模型 ID…", "@custom"));
    $("model").value = selection;
    catalogKey = key;
  }
  const latest = data.runs[0]?.id ?? 0;
  if (latest !== historyKey) {
    historyRows = data.runs;
    historyKey = latest;
    statistics(historyRows);
    renderHistory();
  }
  $("port").textContent = "127.0.0.1:"+data.port;
  const picker = $("saved-results");
  const old = picker.value;
  picker.replaceChildren(new Option("选择已完成的调用", ""),...data.retained.map(r=>new Option(shownTime.format(new Date(r.started*1000)),r.id)));
  picker.value = old;
  const run = data.current;
  running = run.status === "running";
  $("cancel-run").hidden = !running;
  $("cancel-run").disabled = Boolean(run.cancelling);
  $("cancel-run").dataset.run = run.id || "";
  setButton();
  $("empty-output").hidden = Boolean(run.id);
  $("result").hidden = !run.id;
  const status = $("run-status");
  status.textContent = {running: "运行中", succeeded: "已成功", failed: "已失败", cancelled: "已取消"}[run.status] || "待运行";
  status.className = "tag " + ({running: "working", succeeded: "good", failed: "bad"}[run.status] || "");
  if (!run.id) return;
  const elapsed = running ? Math.max(0, Date.now() / 1000 - run.started) : run.duration;
  $("result-meta").textContent = [run.model || "CLI 默认模型", seconds(elapsed), run.failure].filter(Boolean).join(" · ");
  $("time-budget").hidden=!running;
  $("time-budget").value=elapsed;
  if (running) {
    $("output").textContent = "正在运行 · 上限 5 分钟";
  } else if (loadedResult !== run.id) {
    const result = await api("/api/result/" + run.id);
    if (seq !== refreshSequence) return;
    loadedResult = run.id;
    $("output").textContent = result.text || "本次调用没有返回文本。";
  }
}

async function diagnose() {
  $("diagnose").disabled = true;
  $("health").textContent = "正在检查…";
  try {
    const report = await api("/api/diagnose", {});
    $("health").textContent = report.ok ? "● 已连接" : "● 连接异常";
    $("diagnostic").textContent = report.ok
      ? [report.version, report.authentication_method, report.billing_kind,"本机会话令牌已启用"].filter(Boolean).join(" · ")
      : [report.failure_code, report.message].filter(Boolean).join(" · ");
    $("diagnostic").hidden = false;
  } catch (err) {
    $("health").textContent = "检查失败";
    errorMessage(err.message);
  } finally {
    $("diagnose").disabled = false;
  }
}

$("diagnose").addEventListener("click", diagnose);
$("cancel-run").onclick = async () => {
  try {
    await api("/api/cancel", {id: $("cancel-run").dataset.run});
    await refresh();
  } catch (err) { errorMessage(err.message); }
};
$("filter").addEventListener("change", renderHistory);
$("model").addEventListener("change", () => {
  const custom = $("model").value === "@custom";
  $("custom-field").hidden = !custom;
  $("custom").disabled = !custom;
  $("custom").required = custom;
  if (custom) $("custom").focus();
});
$("run-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (running || sending) return;
  sending = true;
  setButton();
  errorMessage("");
  try {
    await api("/api/run", {
      prompt: $("prompt").value.trim(), research: $("research").checked,
      model: $("model").value === "@custom" ? $("custom").value.trim() : $("model").value
    });
    await refresh();
  } catch (err) {
    errorMessage(err.message);
  } finally {
    sending = false;
    setButton();
  }
});

async function poll() {
  try {
    await refresh();
    if ($("error").dataset.offline) {
      errorMessage("");
      delete $("error").dataset.offline;
    }
  } catch (err) {
    $("error").dataset.offline = "true";
    errorMessage("无法刷新控制台。请确认本地服务仍在运行。" + err.message);
  } finally {
    setTimeout(poll, running ? 1000 : 3000);
  }
}
poll();
diagnose();

$("saved-results").onchange=async e=>{try { const id=e.target.value; const result=id?await api("/api/result/"+id):null;if(e.target.value===id)$("saved-output").textContent=result?.text||""; } catch(err){errorMessage(err.message);} };
