"use strict";

const $ = (id) => document.getElementById(id);

let csrf = "";
let bots = [];
let currentBotId = null;
let currentBot = null;
let currentView = "projects";
let currentTab = "overview";
let deploySource = "github";
let settingSource = "upload";
let toastTimer = null;
let pollTimer = null;
let statsTimer = null;
const statsHistory = { cpu: [], ram: [], disk: [], load: [] };

const STATUS = {
  running: { label: "در حال اجرا", dot: "bg-emerald-500", cls: "bg-emerald-50 text-emerald-700 border-emerald-200/60" },
  stopped: { label: "متوقف شده", dot: "bg-slate-400", cls: "bg-slate-100 text-slate-600 border-slate-200" },
  crashed: { label: "کرش کرده", dot: "bg-rose-500", cls: "bg-rose-50 text-rose-700 border-rose-200" },
  installing: { label: "در حال استقرار", dot: "bg-amber-500", cls: "bg-amber-50 text-amber-700 border-amber-200" },
};

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function showToast(message, isError = false) {
  const toast = $("toast");
  toast.textContent = message;
  toast.className = "fixed bottom-6 left-6 z-50 text-white text-sm px-4 py-2.5 rounded-lg shadow-lg transition-all max-w-sm "
    + (isError ? "bg-rose-700" : "bg-slate-900");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.add("hidden"), 4500);
}

async function api(path, options = {}) {
  const opts = { headers: {}, ...options };
  if (opts.method && opts.method !== "GET") opts.headers["X-CSRF-Token"] = csrf;
  if (opts.json !== undefined) {
    opts.body = JSON.stringify(opts.json);
    opts.headers["Content-Type"] = "application/json";
    delete opts.json;
  }
  const resp = await fetch(path, opts);
  let data = {};
  try { data = await resp.json(); } catch (e) { /* پاسخ بدون JSON */ }
  if (resp.status === 401 && path !== "/api/login") {
    showLogin();
    throw new Error("نشست شما تمام شده است؛ دوباره وارد شوید.");
  }
  if (!resp.ok) throw new Error(data.detail || "خطایی رخ داد.");
  return data;
}

function download(path) {
  const a = document.createElement("a");
  a.href = path;
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function fmtUptime(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m`;
  return `${seconds}s`;
}

function fmtUptimeFa(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d) return `${d} روز و ${h} ساعت`;
  if (h) return `${h} ساعت و ${m} دقیقه`;
  if (m) return `${m} دقیقه`;
  return `${seconds} ثانیه`;
}

function fmtDate(epochSeconds) {
  if (!epochSeconds) return "—";
  try {
    return new Intl.DateTimeFormat("fa-IR", {
      year: "numeric", month: "long", day: "numeric",
      hour: "2-digit", minute: "2-digit",
    }).format(new Date(epochSeconds * 1000));
  } catch (e) { return "—"; }
}

function fmtSize(bytes) {
  if (bytes === null || bytes === undefined) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function statusOf(bot) { return bot.installing ? "installing" : bot.status; }

function statusBadge(bot) {
  const st = STATUS[statusOf(bot)] || STATUS.stopped;
  return `<span class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium border ${st.cls}"><span class="w-1.5 h-1.5 rounded-full ${st.dot}"></span>${st.label}</span>`;
}

/* ---------- نماها ---------- */

function showLogin() {
  $("login-view").classList.remove("hidden");
  $("login-view").classList.add("flex");
  $("app-view").classList.add("hidden");
  $("app-view").classList.remove("flex");
}

function showApp() {
  $("login-view").classList.add("hidden");
  $("login-view").classList.remove("flex");
  $("app-view").classList.remove("hidden");
  $("app-view").classList.add("flex");
}

function showView(viewName) {
  currentView = viewName;
  $("view-projects").classList.toggle("hidden", viewName !== "projects");
  $("view-detail").classList.toggle("hidden", viewName !== "detail");
  $("view-detail").classList.toggle("flex", viewName === "detail");
  $("view-panel-settings").classList.toggle("hidden", viewName !== "panel-settings");
  if (viewName === "projects") {
    $("breadcrumb-current").textContent = "محیط اجرایی (Production)";
    loadBots(true);
    loadServerStats();
  } else if (viewName === "panel-settings") {
    $("breadcrumb-current").textContent = "تنظیمات پنل";
    loadPanelSettings();
  }
  window.scrollTo({ top: 0 });
}

/* ---------- پروژه‌ها ---------- */

async function loadBots(silent = false) {
  try {
    const data = await api("/api/bots");
    bots = data.bots || [];
    renderBots();
  } catch (err) {
    if (!silent) showToast(err.message, true);
  }
}

function renderBots() {
  const grid = $("bots-grid");
  const query = ($("search-input").value || "").trim().toLowerCase();
  const filtered = bots.filter((bot) =>
    bot.name.toLowerCase().includes(query)
    || (bot.start_cmd || "").toLowerCase().includes(query)
    || (bot.source_url || "").toLowerCase().includes(query));
  const running = bots.filter((b) => statusOf(b) === "running").length;
  $("projects-summary").textContent = bots.length
    ? `${bots.length} سرویس، ${running} سرویس در حال اجرا. برای مدیریت دقیق روی کارت هر ربات کلیک کنید.`
    : "هر ربات در فضای ایزوله خودش اجرا می‌شود. برای مدیریت دقیق روی کارت آن کلیک کنید.";
  $("bots-empty").classList.toggle("hidden", bots.length !== 0);
  grid.innerHTML = filtered.map((bot) => {
    const cpu = bot.resources?.cpu_percent ?? 0;
    const ram = bot.resources?.ram_mb ?? 0;
    const sourceLabel = bot.source_type === "github"
      ? `GitHub • ${bot.branch || "main"}` : "Archive ZIP";
    return `
    <article data-open-bot="${bot.id}" class="bg-white border border-slate-200 hover:border-slate-400 rounded-xl p-5 shadow-sm hover:shadow transition cursor-pointer flex flex-col justify-between group">
      <div>
        <div class="flex items-start justify-between gap-3">
          <div class="w-10 h-10 rounded-lg bg-slate-100 border border-slate-200/80 flex items-center justify-center text-slate-600 group-hover:bg-slate-900 group-hover:text-white transition">
            <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="1.75" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M8 9l3 3-3 3m5 0h3M5 20h14a2 2 0 002-2V6a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z"/></svg>
          </div>
          ${statusBadge(bot)}
        </div>
        <h3 class="text-base font-bold text-slate-900 mt-4">${esc(bot.name)}</h3>
        <p class="text-xs font-mono text-slate-500 mt-1 truncate" dir="ltr">${esc(bot.start_cmd || "")}</p>
        <div class="mt-3">
          <span class="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 bg-slate-50 border border-slate-200/80 px-2 py-0.5 rounded-md font-mono" dir="ltr">${esc(sourceLabel)}</span>
        </div>
      </div>
      <div class="mt-5 pt-4 border-t border-slate-100 flex items-center justify-between text-xs text-slate-500">
        <span class="font-mono" dir="ltr">CPU: ${cpu}% • RAM: ${ram}MB</span>
        <span class="font-medium text-slate-700 group-hover:text-slate-900 inline-flex items-center gap-1">مدیریت
          <svg class="w-3.5 h-3.5 rotate-180" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7"/></svg>
        </span>
      </div>
    </article>`;
  }).join("");
  if (bots.length && !filtered.length) {
    grid.innerHTML = `<div class="md:col-span-2 lg:col-span-3 bg-white border border-dashed border-slate-300 rounded-2xl p-8 text-center text-sm text-slate-500">رباتی با این جستجو پیدا نشد.</div>`;
  }
  grid.querySelectorAll("[data-open-bot]").forEach((card) => {
    card.addEventListener("click", () => openBotDetail(Number(card.dataset.openBot)));
  });
}

/* ---------- جزئیات ربات ---------- */

async function openBotDetail(id) {
  currentBotId = id;
  try {
    const data = await api(`/api/bots/${id}`);
    currentBot = data.bot;
    $("breadcrumb-current").textContent = currentBot.name;
    renderDetailHeader();
    renderOverview();
    renderEnv(currentBot.env || []);
    fillSettings();
    switchTab("overview");
    showView("detail");
    loadLogs();
    loadFiles();
  } catch (err) { showToast(err.message, true); }
}

async function refreshDetail() {
  if (!currentBotId || currentView !== "detail") return;
  try {
    const data = await api(`/api/bots/${currentBotId}`);
    const env = currentBot?.env;
    currentBot = data.bot;
    if (env && currentTab === "env") currentBot.env = env;
    renderDetailHeader();
    renderOverview();
    if (currentTab === "logs" && $("logs-auto").checked) loadLogs(true);
  } catch (err) { /* پولینگ بی‌صدا */ }
}

function renderDetailHeader() {
  const bot = currentBot;
  if (!bot) return;
  $("detail-name").textContent = bot.name;
  $("detail-status-badge").innerHTML = statusBadge(bot);
  const source = bot.source_type === "github" ? `GitHub • ${bot.branch || "main"}` : "ZIP";
  $("detail-meta").textContent = `${bot.start_cmd || ""} • ${source}`;
  const running = statusOf(bot) === "running";
  $("btn-start").classList.toggle("hidden", running);
  $("btn-toggle-status").classList.toggle("hidden", !running);
}

function detailRow(label, value, mono = false) {
  return `<div class="flex items-center justify-between gap-3">
    <dt class="text-slate-500 text-xs">${esc(label)}</dt>
    <dd class="font-medium text-slate-800 ${mono ? "font-mono text-xs" : ""}" ${mono ? 'dir="ltr"' : ""}>${esc(value)}</dd></div>`;
}

function renderOverview() {
  const bot = currentBot;
  if (!bot) return;
  const cpu = bot.resources?.cpu_percent ?? 0;
  const ram = bot.resources?.ram_mb ?? 0;
  $("stat-cpu").textContent = `${cpu}%`;
  $("bar-cpu").style.width = `${Math.min(100, cpu)}%`;
  $("stat-ram").textContent = `${ram} MB`;
  $("bar-ram").style.width = `${Math.min(100, (ram / 1024) * 100)}%`;
  $("stat-uptime").textContent = fmtUptime(bot.uptime_seconds);
  $("stat-uptime-note").textContent = bot.status === "running"
    ? `فعال از ${fmtUptimeFa(bot.uptime_seconds)} پیش` : "سرویس متوقف است";
  $("stat-pid").textContent = bot.pid || "—";

  const events = bot.events || [];
  $("events-list").innerHTML = events.length ? events.map((event) => {
    const dot = event.kind === "error" || event.kind === "crash"
      ? "bg-rose-500" : event.kind === "start" || event.kind === "deploy"
        ? "bg-emerald-500" : "bg-slate-300";
    return `<div class="px-5 py-3.5 flex items-center justify-between gap-3">
      <div class="flex items-center gap-3 min-w-0">
        <span class="w-2 h-2 rounded-full ${dot} shrink-0"></span>
        <span class="text-slate-700 truncate">${esc(event.message)}</span>
      </div>
      <span class="text-xs text-slate-400 shrink-0">${esc(fmtDate(event.created_at))}</span>
    </div>`;
  }).join("") : `<div class="px-5 py-6 text-center text-sm text-slate-400">هنوز رویدادی ثبت نشده است.</div>`;

  $("overview-details").innerHTML = [
    detailRow("وضعیت", (STATUS[statusOf(bot)] || STATUS.stopped).label),
    detailRow("منبع", bot.source_type === "github" ? "GitHub" : "آپلود ZIP"),
    detailRow("شاخه", bot.source_type === "github" ? (bot.branch || "main") : "—", true),
    detailRow("فایل اجرایی", bot.entrypoint || "—", true),
    detailRow("دستور اجرا", bot.start_cmd || "—", true),
    detailRow("ری‌استارت خودکار", bot.auto_restart ? "روشن" : "خاموش"),
    detailRow("تعداد ری‌استارت", String(bot.restart_count ?? 0)),
    detailRow("آخرین کد خروج", bot.last_exit_code ?? "—", true),
    detailRow("تاریخ ساخت", fmtDate(bot.created_at)),
    detailRow("سورس", bot.has_source ? "موجود است" : "آپلود نشده"),
  ].join("");
}

function switchTab(tabName) {
  currentTab = tabName;
  document.querySelectorAll(".tab-content").forEach((el) => el.classList.add("hidden"));
  $(`tab-${tabName}`).classList.remove("hidden");
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.className = "tab-btn pb-3 text-sm font-medium border-b-2 whitespace-nowrap transition "
      + (active ? "border-slate-900 text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800");
  });
  if (tabName === "logs") loadLogs();
  if (tabName === "settings") loadFiles();
}

/* ---------- لاگ ---------- */

async function loadLogs(silent = false) {
  if (!currentBotId) return;
  try {
    const data = await api(`/api/bots/${currentBotId}/logs?lines=500`);
    const container = $("logs-container");
    const lines = (data.logs || "").split("\n").filter((line) => line.length);
    container.innerHTML = lines.length ? lines.map((line) => {
      let cls = "text-slate-700";
      if (/WARN|WARNING/i.test(line)) cls = "log-warn";
      else if (/ERROR|Traceback|Exception/i.test(line)) cls = "log-error";
      else if (line.includes("[panel]")) cls = "log-panel";
      return `<div class="log-line ${cls}">${esc(line)}</div>`;
    }).join("") : `<div class="text-slate-400">لاگی ثبت نشده است.</div>`;
    container.scrollTop = container.scrollHeight;
  } catch (err) {
    if (!silent) showToast(err.message, true);
  }
}

async function clearLogs() {
  try {
    await api(`/api/bots/${currentBotId}/logs/clear`, { method: "POST" });
    await loadLogs(true);
    showToast("لاگ‌ها پاک شدند");
  } catch (err) { showToast(err.message, true); }
}

/* ---------- متغیرهای محیطی ---------- */

function envRow(item = { key: "", value: "" }) {
  const row = document.createElement("div");
  row.className = "env-row flex flex-col sm:flex-row gap-2";
  row.innerHTML = `
    <input data-env-key type="text" dir="ltr" value="${esc(item.key)}" placeholder="KEY" class="w-full sm:w-1/3 border border-slate-200 rounded-lg px-3 py-2 text-xs font-mono text-slate-800 focus:outline-none focus:ring-2 focus:ring-slate-900/10">
    <input data-env-value type="password" dir="ltr" value="${esc(item.value)}" placeholder="VALUE" class="w-full sm:flex-1 border border-slate-200 rounded-lg px-3 py-2 text-xs font-mono text-slate-600 focus:outline-none focus:ring-2 focus:ring-slate-900/10">
    <button type="button" data-env-toggle class="px-3 py-2 text-xs text-slate-600 hover:bg-slate-100 rounded-lg border border-slate-200 transition">نمایش</button>
    <button type="button" data-env-remove class="px-3 py-2 text-xs text-rose-600 hover:bg-rose-50 rounded-lg border border-transparent hover:border-rose-200 transition">حذف</button>`;
  row.querySelector("[data-env-toggle]").addEventListener("click", (event) => {
    const input = row.querySelector("[data-env-value]");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    event.currentTarget.textContent = show ? "پنهان" : "نمایش";
  });
  row.querySelector("[data-env-remove]").addEventListener("click", () => row.remove());
  return row;
}

function renderEnv(vars) {
  const list = $("env-list");
  list.innerHTML = "";
  (vars.length ? vars : [{ key: "", value: "" }])
    .forEach((item) => list.appendChild(envRow(item)));
}

async function saveEnv() {
  const vars = [...document.querySelectorAll(".env-row")].map((row) => ({
    key: row.querySelector("[data-env-key]").value.trim(),
    value: row.querySelector("[data-env-value]").value,
  })).filter((item) => item.key);
  try {
    const data = await api(`/api/bots/${currentBotId}/env`, {
      method: "PUT", json: { vars },
    });
    if (currentBot) currentBot.env = vars;
    showToast(data.detail || "متغیرهای محیطی ذخیره شدند");
  } catch (err) { showToast(err.message, true); }
}

/* ---------- تنظیمات ربات و سورس ---------- */

function setSettingSource(type) {
  settingSource = type;
  const active = "py-2 text-xs font-medium rounded-lg bg-white text-slate-900 shadow-sm transition";
  const idle = "py-2 text-xs font-medium rounded-lg text-slate-500 hover:text-slate-900 transition";
  $("setting-src-github").className = type === "github" ? active : idle;
  $("setting-src-upload").className = type === "upload" ? active : idle;
  $("setting-github-fields").classList.toggle("hidden", type !== "github");
  $("setting-source-badge").textContent = type === "github" ? "GitHub" : "ZIP Upload";
}

function fillSettings() {
  const bot = currentBot;
  if (!bot) return;
  $("setting-name").value = bot.name || "";
  $("setting-entrypoint").value = bot.entrypoint || "main.py";
  $("setting-build-cmd").value = bot.build_cmd || "";
  $("setting-cmd").value = bot.start_cmd || "";
  $("setting-source-url").value = bot.source_url || "";
  $("setting-branch").value = bot.branch || "main";
  $("setting-autorestart").checked = Boolean(bot.auto_restart);
  setSettingSource(bot.source_type === "github" ? "github" : "upload");
}

async function saveSettings() {
  try {
    const data = await api(`/api/bots/${currentBotId}/settings`, {
      method: "PUT",
      json: {
        name: $("setting-name").value.trim(),
        entrypoint: $("setting-entrypoint").value.trim(),
        build_cmd: $("setting-build-cmd").value.trim(),
        start_cmd: $("setting-cmd").value.trim(),
        source_type: settingSource,
        source_url: $("setting-source-url").value.trim(),
        branch: $("setting-branch").value.trim() || "main",
        auto_restart: $("setting-autorestart").checked,
      },
    });
    currentBot = { ...currentBot, ...data.bot };
    $("breadcrumb-current").textContent = currentBot.name;
    renderDetailHeader();
    renderOverview();
    fillSettings();
    showToast("تنظیمات ساخت و اجرا ذخیره شد");
    return true;
  } catch (err) {
    showToast(err.message, true);
    return false;
  }
}

async function loadFiles() {
  if (!currentBotId) return;
  try {
    const data = await api(`/api/bots/${currentBotId}/files`);
    const files = (data.files || []).filter((f) => !f.dir);
    $("files-list").innerHTML = files.length ? files.map((file) => `
      <li class="px-3 py-2 flex items-center justify-between gap-3">
        <span class="truncate">${esc(file.path)}</span>
        <span class="text-slate-400 shrink-0">${esc(fmtSize(file.size))}</span>
      </li>`).join("")
      : `<li class="px-3 py-3 text-slate-400">فایلی وجود ندارد.</li>`;
  } catch (err) { /* بی‌صدا */ }
}

async function uploadSource(botId, file) {
  const form = new FormData();
  form.append("file", file);
  return api(`/api/bots/${botId}/upload`, { method: "POST", body: form });
}

async function botAction(action, successMessage) {
  try {
    const data = await api(`/api/bots/${currentBotId}/${action}`, { method: "POST" });
    showToast(data.detail || successMessage);
    await refreshDetail();
    loadBots(true);
  } catch (err) { showToast(err.message, true); }
}

/* ---------- تنظیمات پنل ---------- */

async function loadPanelSettings() {
  try {
    const [settings, updateLog] = await Promise.all([
      api("/api/settings"), api("/api/update/log"),
    ]);
    $("adm-username").value = settings.username || "";
    $("update-version").textContent = settings.version || "";
    $("update-url").value = settings.update_url || "";
    $("update-log").textContent = updateLog.log || "لاگ آپدیتی ثبت نشده است.";
    $("settings-summary").textContent =
      `نسخه ${settings.version}، ${settings.bots_total} ربات، آپتایم پنل ${fmtUptimeFa(settings.panel_uptime_seconds)}`;
    $("about-details").innerHTML = [
      detailRow("نسخه پنل", settings.version, true),
      detailRow("نام کاربری ادمین", settings.username),
      detailRow("دامنه", settings.domain || "تنظیم نشده", true),
      detailRow("پورت", String(settings.port || "—"), true),
      detailRow("تعداد ربات‌ها", String(settings.bots_total)),
      detailRow("آپتایم پنل", fmtUptimeFa(settings.panel_uptime_seconds)),
    ].join("");
  } catch (err) { showToast(err.message, true); }
}

/* ---------- مودال ربات جدید ---------- */

function setDeploySource(type) {
  deploySource = type;
  const active = "py-2 text-xs font-medium rounded-lg bg-white text-slate-900 shadow-sm transition";
  const idle = "py-2 text-xs font-medium rounded-lg text-slate-500 hover:text-slate-900 transition";
  $("src-btn-github").className = type === "github" ? active : idle;
  $("src-btn-upload").className = type === "upload" ? active : idle;
  $("source-fields-github").classList.toggle("hidden", type !== "github");
  $("source-fields-upload").classList.toggle("hidden", type !== "upload");
}

function openNewBotModal() {
  $("modal-new-bot").classList.remove("hidden");
  $("modal-new-bot").classList.add("flex");
  setDeploySource(deploySource);
  $("new-bot-name").focus();
}

function closeNewBotModal() {
  $("modal-new-bot").classList.add("hidden");
  $("modal-new-bot").classList.remove("flex");
}

async function createNewBot() {
  const name = $("new-bot-name").value.trim();
  if (!name) { showToast("لطفاً نام سرویس را وارد کنید", true); return; }
  const file = $("new-bot-file").files[0];
  if (deploySource === "github" && !$("new-bot-repo").value.trim()) {
    showToast("آدرس مخزن گیت‌هاب را وارد کنید", true); return;
  }
  if (deploySource === "upload" && !file) {
    showToast("فایل ZIP پروژه را انتخاب کنید", true); return;
  }
  const button = $("modal-create");
  button.disabled = true;
  button.textContent = "در حال استقرار...";
  try {
    const data = await api("/api/bots", {
      method: "POST",
      json: {
        name,
        source_type: deploySource,
        source_url: deploySource === "github" ? $("new-bot-repo").value.trim() : "",
        branch: $("new-bot-branch").value.trim() || "main",
        build_cmd: $("new-bot-build-cmd").value.trim(),
        start_cmd: $("new-bot-cmd").value.trim(),
      },
    });
    const botId = data.bot.id;
    if (deploySource === "upload") {
      await uploadSource(botId, file);
      await api(`/api/bots/${botId}/start`, { method: "POST" });
    }
    $("new-bot-name").value = "";
    $("new-bot-repo").value = "";
    $("new-bot-file").value = "";
    $("upload-file-label").textContent = "برای انتخاب فایل ZIP کلیک کنید";
    closeNewBotModal();
    showToast(deploySource === "github"
      ? "استقرار از گیت‌هاب شروع شد" : "سرویس ایجاد و اجرا شد");
    await loadBots(true);
    openBotDetail(botId);
  } catch (err) {
    showToast(err.message, true);
    loadBots(true);
  } finally {
    button.disabled = false;
    button.textContent = "شروع نصب و استقرار";
  }
}

/* ---------- سلامت سرور و پولینگ ---------- */

async function checkHealth() {
  try {
    const resp = await fetch("/api/health");
    if (!resp.ok) throw new Error("unhealthy");
    $("server-dot").className = "w-2 h-2 rounded-full bg-emerald-500";
    $("server-text").textContent = "سرور متصل است";
  } catch (err) {
    $("server-dot").className = "w-2 h-2 rounded-full bg-rose-500";
    $("server-text").textContent = "سرور در دسترس نیست";
  }
}

function fmtBytes(bytes) {
  if (bytes === null || bytes === undefined) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) { value /= 1024; i += 1; }
  return `${value >= 100 ? value.toFixed(0) : value.toFixed(1)} ${units[i]}`;
}

function fmtRate(bytesPerSec) {
  if (bytesPerSec === null || bytesPerSec === undefined) return "—";
  return `${fmtBytes(bytesPerSec)}/s`;
}

function drawChart(canvasId, series, maxValue, color) {
  const canvas = $(canvasId);
  if (!canvas) return;
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight || 56;
  if (!width) return;
  if (canvas.width !== width * dpr) { canvas.width = width * dpr; canvas.height = height * dpr; }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  // خطوط راهنمای ملایم
  ctx.strokeStyle = "#F1F5F9";
  ctx.lineWidth = 1;
  [0.25, 0.5, 0.75].forEach((f) => {
    ctx.beginPath(); ctx.moveTo(0, height * f); ctx.lineTo(width, height * f); ctx.stroke();
  });
  const points = series.filter((v) => v !== null && v !== undefined);
  if (points.length < 2) return;
  const max = Math.max(maxValue || 0, ...points, 1);
  const stepX = width / (60 - 1);
  const offsetX = width - stepX * (series.length - 1);
  const xy = series.map((v, i) => [
    offsetX + i * stepX,
    height - 3 - ((v ?? 0) / max) * (height - 8),
  ]);
  // سطح زیر نمودار
  ctx.beginPath();
  xy.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
  ctx.lineTo(xy[xy.length - 1][0], height);
  ctx.lineTo(xy[0][0], height);
  ctx.closePath();
  ctx.fillStyle = color + "1A";
  ctx.fill();
  // خط نمودار
  ctx.beginPath();
  xy.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.8;
  ctx.lineJoin = "round";
  ctx.stroke();
  const [lastX, lastY] = xy[xy.length - 1];
  ctx.beginPath();
  ctx.arc(lastX, lastY, 2.6, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
}

function pushHistory(key, value) {
  statsHistory[key].push(value);
  if (statsHistory[key].length > 60) statsHistory[key].shift();
}

async function loadServerStats() {
  try {
    const s = await api("/api/server/stats");
    pushHistory("cpu", s.cpu_percent);
    pushHistory("ram", s.ram_percent);
    pushHistory("disk", s.disk_percent);
    pushHistory("load", s.load ? s.load[0] : null);
    $("srv-cpu").textContent = s.cpu_percent === null ? "—" : `${s.cpu_percent}%`;
    $("srv-cpu-cores").textContent = s.cpu_cores ? `${s.cpu_cores} هسته` : "";
    $("srv-ram").textContent = s.ram_percent === null ? "—" : `${s.ram_percent}%`;
    $("srv-ram-detail").textContent = `${fmtBytes(s.ram_used)} از ${fmtBytes(s.ram_total)}`;
    $("srv-disk").textContent = s.disk_percent === null ? "—" : `${s.disk_percent}%`;
    $("srv-disk-detail").textContent = `${fmtBytes(s.disk_used)} از ${fmtBytes(s.disk_total)}`;
    $("srv-load").textContent = s.load && s.load[0] !== null ? s.load[0] : "—";
    $("srv-uptime").textContent = fmtUptimeFa(
      s.uptime_seconds === null ? null : Math.floor(s.uptime_seconds));
    $("srv-net").textContent = `↓ ${fmtRate(s.net_rx_rate)}  ↑ ${fmtRate(s.net_tx_rate)}`;
    $("srv-updated").textContent =
      `${s.bots_running} از ${s.bots_total} ربات در حال اجرا · به‌روزرسانی زنده`;
    drawChart("chart-cpu", statsHistory.cpu, 100, "#0F172A");
    drawChart("chart-ram", statsHistory.ram, 100, "#475569");
    drawChart("chart-disk", statsHistory.disk, 100, "#94A3B8");
    drawChart("chart-load", statsHistory.load, s.cpu_cores || 1, "#64748B");
  } catch (err) {
    $("srv-updated").textContent = "آمار سرور در دسترس نیست";
  }
}

function startPolling() {
  clearInterval(pollTimer);
  pollTimer = setInterval(() => {
    checkHealth();
    if (currentView === "projects") loadBots(true);
    if (currentView === "detail") refreshDetail();
  }, 5000);
  clearInterval(statsTimer);
  statsTimer = setInterval(() => {
    if (currentView === "projects") loadServerStats();
  }, 3000);
}

/* ---------- رویدادها ---------- */

function bindEvents() {
  $("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("login-error").classList.add("hidden");
    try {
      const data = await api("/api/login", {
        method: "POST",
        json: {
          username: $("login-username").value.trim(),
          password: $("login-password").value,
        },
      });
      csrf = data.csrf;
      $("admin-name").textContent = data.username;
      showApp();
      showView("projects");
      checkHealth();
      startPolling();
    } catch (err) {
      $("login-error").textContent = err.message;
      $("login-error").classList.remove("hidden");
    }
  });

  $("logout-btn").addEventListener("click", async () => {
    try { await api("/api/logout", { method: "POST" }); } catch (err) { /* خروج محلی */ }
    csrf = "";
    currentBotId = null;
    showLogin();
  });

  $("brand-btn").addEventListener("click", () => showView("projects"));
  $("panel-settings-btn").addEventListener("click", () => showView("panel-settings"));
  $("settings-back-btn").addEventListener("click", () => showView("projects"));
  $("back-btn").addEventListener("click", () => showView("projects"));
  $("search-input").addEventListener("input", renderBots);
  $("new-bot-btn").addEventListener("click", openNewBotModal);
  $("empty-new-bot-btn").addEventListener("click", openNewBotModal);
  $("modal-close").addEventListener("click", closeNewBotModal);
  $("modal-cancel").addEventListener("click", closeNewBotModal);
  $("modal-create").addEventListener("click", createNewBot);
  $("src-btn-github").addEventListener("click", () => setDeploySource("github"));
  $("src-btn-upload").addEventListener("click", () => setDeploySource("upload"));
  $("new-bot-file").addEventListener("change", (event) => {
    const file = event.target.files[0];
    $("upload-file-label").textContent = file
      ? `فایل انتخاب شده: ${file.name}` : "برای انتخاب فایل ZIP کلیک کنید";
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("btn-start").addEventListener("click", () => botAction("start", "سرویس اجرا شد"));
  $("btn-toggle-status").addEventListener("click", () => botAction("stop", "سرویس متوقف شد"));
  $("btn-restart").addEventListener("click", () => botAction("restart", "سرویس راه‌اندازی مجدد شد"));
  $("logs-clear").addEventListener("click", clearLogs);
  $("logs-download").addEventListener("click", () => download(`/api/bots/${currentBotId}/logs/download`));
  $("env-add").addEventListener("click", () => $("env-list").appendChild(envRow()));
  $("env-save").addEventListener("click", saveEnv);

  $("setting-src-github").addEventListener("click", () => setSettingSource("github"));
  $("setting-src-upload").addEventListener("click", () => setSettingSource("upload"));
  $("settings-save").addEventListener("click", saveSettings);
  $("redeploy-btn").addEventListener("click", async () => {
    if (await saveSettings()) botAction("redeploy", "استقرار مجدد شروع شد");
  });
  $("deps-install").addEventListener("click", async () => {
    if (await saveSettings()) botAction("install-deps", "اجرای Build شروع شد");
  });
  $("source-upload").addEventListener("click", async () => {
    const file = $("source-file").files[0];
    if (!file) { showToast("فایل ZIP را انتخاب کنید", true); return; }
    try {
      const data = await uploadSource(currentBotId, file);
      showToast(data.detail || "سورس آپلود شد");
      await openBotDetail(currentBotId);
      switchTab("settings");
    } catch (err) { showToast(err.message, true); }
  });
  $("source-download").addEventListener("click", () => download(`/api/bots/${currentBotId}/download-source`));
  $("bot-backup").addEventListener("click", () => download(`/api/bots/${currentBotId}/backup`));
  $("bot-delete").addEventListener("click", async () => {
    if (!confirm(`ربات «${currentBot?.name || ""}» برای همیشه حذف شود؟`)) return;
    try {
      await api(`/api/bots/${currentBotId}`, { method: "DELETE" });
      currentBotId = null;
      currentBot = null;
      showToast("ربات حذف شد");
      showView("projects");
    } catch (err) { showToast(err.message, true); }
  });

  $("adm-save").addEventListener("click", async () => {
    try {
      const data = await api("/api/settings/password", {
        method: "POST",
        json: {
          username: $("adm-username").value.trim(),
          current_password: $("adm-current").value,
          new_password: $("adm-new").value,
        },
      });
      csrf = data.csrf;
      $("admin-name").textContent = data.username;
      $("adm-current").value = "";
      $("adm-new").value = "";
      showToast(data.detail || "اطلاعات ورود به‌روز شد");
    } catch (err) { showToast(err.message, true); }
  });
  $("backup-download").addEventListener("click", () => download("/api/backup"));
  $("restore-btn").addEventListener("click", async () => {
    const file = $("restore-file").files[0];
    if (!file) { showToast("فایل بکاپ را انتخاب کنید", true); return; }
    if (!confirm("بازیابی بکاپ داده فعلی را جایگزین و همه ربات‌ها را متوقف می‌کند. ادامه می‌دهید؟")) return;
    const form = new FormData();
    form.append("file", file);
    try {
      const data = await api("/api/restore", { method: "POST", body: form });
      showToast(data.detail || "بکاپ بازیابی شد");
      loadPanelSettings();
      loadBots(true);
    } catch (err) { showToast(err.message, true); }
  });
  $("update-url-save").addEventListener("click", async () => {
    try {
      await api("/api/settings", {
        method: "PUT", json: { update_url: $("update-url").value.trim() },
      });
      showToast("آدرس منبع آپدیت ذخیره شد");
    } catch (err) { showToast(err.message, true); }
  });
  $("update-run").addEventListener("click", async () => {
    if (!confirm("پنل آپدیت و ری‌استارت شود؟")) return;
    try {
      await api("/api/settings", {
        method: "PUT", json: { update_url: $("update-url").value.trim() },
      });
      const data = await api("/api/update", { method: "POST" });
      showToast(data.detail || "آپدیت انجام شد");
      setTimeout(loadPanelSettings, 3000);
    } catch (err) { showToast(err.message, true); }
  });
}

async function init() {
  bindEvents();
  setDeploySource("github");
  checkHealth();
  try {
    const me = await api("/api/me");
    csrf = me.csrf;
    $("admin-name").textContent = me.username;
    showApp();
    showView("projects");
  } catch (err) {
    showLogin();
  }
  startPolling();
}

document.addEventListener("DOMContentLoaded", init);
