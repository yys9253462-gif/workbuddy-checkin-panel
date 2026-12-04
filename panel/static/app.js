/* WorkBuddy 自动签到管理面板 · 精密交互与视觉增强脚本（零外部依赖） */
(function () {
  "use strict";

  const PAGE_META = {
    overview: ["总览仪表盘", "多账号资产全景、北京时间调度轨道与最新执行流水"],
    accounts: ["账号与凭据", "在线短信验证码接入、单账号续期、启用暂停与批量导入"],
    schedule: ["定时与策略", "可视化 24 小时北京时间节点编排与任务策略调优"],
    logs: ["执行日志", "语法高亮脱敏日志终端、关键字高亮筛选与运行中实时追踪"],
    system: ["推送与系统", "多通道故障通知、上游国内版引擎更新与访问安全"],
  };

  const TAB_ORDER = ["overview", "accounts", "schedule", "logs", "system"];
  const MAX_SCHEDULES = 24;

  const MODE_LABEL = {
    full: "全流程签到",
    query: "仅查询资产",
    refresh: "刷新令牌",
    sign_retry: "补签重试",
  };

  const TRIGGER_LABEL = {
    manual: "手动触发",
    schedule: "定时触发",
  };

  const STATUS_META = {
    success: ["全部成功", "badge-ok"],
    partial: ["部分失败", "badge-warn"],
    failed: ["执行失败", "badge-danger"],
    running: ["运行中", "badge-info"],
    cancelled: ["已中止", "badge-muted"],
  };

  const HEALTH_BADGE = {
    healthy: "badge-ok",
    expiring: "badge-warn",
    expired: "badge-danger",
    paused: "badge-muted",
  };

  const NOTIFY_FIELD_DEFS = [
    ["pushplus_token", "微信推送令牌（PushPlus）", "粘贴微信推送令牌"],
    ["bark_url", "苹果端推送地址（Bark）", "例如：https://api.day.app/你的密钥"],
    ["wxpusher_app_token", "WxPusher 应用令牌", "填写应用令牌"],
    ["wxpusher_uid", "WxPusher 接收者编号", "多个编号可用逗号分隔"],
    ["serverchan_sendkey", "Server 酱发送密钥", "填写发送密钥"],
    ["wecom_webhook", "企业微信机器人回调地址", "填写群机器人完整回调地址"],
    ["dingtalk_webhook", "钉钉机器人回调地址", "填写钉钉机器人回调地址"],
    ["dingtalk_secret", "钉钉机器人加签密钥（可选）", "开启加签时填写"],
  ];

  const state = {
    tab: "overview",
    overview: null,
    config: null,
    runs: [],
    selectedRunId: null,
    selectedRunWasRunning: false,
    liveOffset: 0,
    liveLines: [],
    liveStickBottom: true,
    livePolling: false,
    liveReqSeq: 0,
    overviewReqSeq: 0,
    runsReqSeq: 0,
    startingRun: false,
    logFilter: "all",
    logSearch: "",
    overviewAccountFilter: "all",
    accountFilter: "all",
    accountSearch: "",
    liveTimer: null,
    overviewTimer: null,
    clockTimer: null,
    smsCountdown: 0,
    smsTimer: null,
    lastTimelineMinute: -1,
    activeModalId: null,
    modalBusy: false,
    modalTriggerEl: null,
    confirmCallback: null,
    remarkTargetId: null,
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(str) {
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg, isError) {
    const root = $("toast-root");
    if (!root) return;
    const node = document.createElement("div");
    node.className = "toast " + (isError ? "err" : "ok");
    const dot = document.createElement("span");
    dot.className = "toast-dot";
    const text = document.createElement("span");
    text.textContent = String(msg || "");
    node.appendChild(dot);
    node.appendChild(text);
    root.appendChild(node);
    // 控制同时显示的气泡数量，防止连续操作时遮挡屏幕
    while (root.children.length > 4) {
      root.removeChild(root.firstChild);
    }
    setTimeout(() => {
      if (node.parentNode) node.parentNode.removeChild(node);
    }, 3600);
  }

  async function withBusyButton(btn, busyText, fn) {
    if (!btn) return fn();
    if (btn.disabled) return undefined;
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.classList.add("is-loading");
    if (busyText) btn.textContent = busyText;
    try {
      return await fn();
    } finally {
      btn.classList.remove("is-loading");
      btn.innerHTML = origHtml;
      btn.disabled = false;
    }
  }

  async function copyTextSafe(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    // 兼容非加密自部署地址（纯 HTTP 局域网/公网 IP）的降级复制方案
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-9999px";
    area.style.left = "-9999px";
    document.body.appendChild(area);
    area.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } finally {
      document.body.removeChild(area);
    }
    if (!copied) {
      throw new Error("浏览器限制了剪贴板权限");
    }
  }

  function formatDuration(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    if (s < 60) return s + " 秒";
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return m + " 分 " + rem + " 秒";
  }

  function formatCountdown(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (h > 0) return h + " 小时 " + m + " 分后";
    if (m > 0) return m + " 分钟后";
    return "即将触发";
  }

  function formatNumber(n) {
    const num = Number(n);
    if (!Number.isFinite(num)) return String(n);
    return num.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
  }

  function getBeijingDateParts() {
    const now = new Date();
    const utcMs = now.getTime() + now.getTimezoneOffset() * 60000;
    const bj = new Date(utcMs + 8 * 3600000);
    const hh = bj.getHours();
    const mm = bj.getMinutes();
    const ss = bj.getSeconds();
    const pad = (x) => (x < 10 ? "0" + x : String(x));
    return {
      hh,
      mm,
      ss,
      text: pad(hh) + ":" + pad(mm) + ":" + pad(ss),
      minuteOfDay: hh * 60 + mm,
    };
  }

  // ---------------- 主题切换 ----------------

  function applyTheme(theme) {
    const mode = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", mode);
    try {
      localStorage.setItem("wb_panel_theme", mode);
    } catch (_) {}
    const lbl = $("theme-toggle-text");
    if (lbl) lbl.textContent = mode === "dark" ? "浅色" : "深色";
  }

  function toggleTheme() {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(cur === "dark" ? "light" : "dark");
  }

  function initTheme() {
    let saved = "dark";
    try {
      saved = localStorage.getItem("wb_panel_theme") || "dark";
    } catch (_) {}
    applyTheme(saved);
  }

  // ---------------- 弹窗与键盘焦点管理 ----------------

  function getFocusableIn(container) {
    if (!container) return [];
    const selector = [
      'button:not([disabled]):not(.hidden)',
      'input:not([disabled]):not([type="hidden"]):not(.hidden)',
      'select:not([disabled]):not(.hidden)',
      'textarea:not([disabled]):not(.hidden)',
      'a[href]',
      '[tabindex]:not([tabindex="-1"])',
    ].join(",");
    return Array.from(container.querySelectorAll(selector)).filter((el) => {
      return el.offsetParent !== null && !el.closest(".hidden");
    });
  }

  function openModal(id, focusEl) {
    const modal = $(id);
    if (!modal) return;
    if (state.activeModalId && state.activeModalId !== id) {
      const prev = $(state.activeModalId);
      if (prev) prev.classList.add("hidden");
    }
    if (!state.activeModalId) {
      state.modalTriggerEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    }
    state.activeModalId = id;
    modal.classList.remove("hidden");
    document.body.classList.add("modal-open");

    const target = focusEl || getFocusableIn(modal).find((el) => !el.classList.contains("btn-close")) || modal.querySelector(".btn-close");
    if (target && typeof target.focus === "function") {
      requestAnimationFrame(() => target.focus());
    }
  }

  function closeModal(id, force) {
    if (state.modalBusy && !force) return;
    const targetId = id || state.activeModalId;
    if (!targetId) return;
    const modal = $(targetId);
    if (modal) modal.classList.add("hidden");
    if (targetId === "modal-confirm") {
      state.confirmCallback = null;
    } else if (targetId === "modal-remark") {
      state.remarkTargetId = null;
    }
    if (state.activeModalId === targetId) {
      state.activeModalId = null;
    }
    const anyVisible = document.querySelector(".modal-backdrop:not(.hidden)");
    if (!anyVisible) {
      document.body.classList.remove("modal-open");
      const restore = state.modalTriggerEl;
      state.modalTriggerEl = null;
      if (restore && restore.isConnected && typeof restore.focus === "function") {
        restore.focus();
      }
    }
  }

  function closeAllModals(force) {
    if (state.modalBusy && !force) return;
    document.querySelectorAll(".modal-backdrop").forEach((m) => m.classList.add("hidden"));
    state.activeModalId = null;
    state.confirmCallback = null;
    state.remarkTargetId = null;
    document.body.classList.remove("modal-open");
    const restore = state.modalTriggerEl;
    state.modalTriggerEl = null;
    if (restore && restore.isConnected && typeof restore.focus === "function") {
      restore.focus();
    }
  }

  function trapModalFocus(ev) {
    if (!state.activeModalId) return;
    const modal = $(state.activeModalId);
    if (!modal || modal.classList.contains("hidden")) return;
    const list = getFocusableIn(modal);
    if (!list.length) return;
    const first = list[0];
    const last = list[list.length - 1];
    if (ev.shiftKey) {
      if (document.activeElement === first || !modal.contains(document.activeElement)) {
        ev.preventDefault();
        last.focus();
      }
    } else if (document.activeElement === last || !modal.contains(document.activeElement)) {
      ev.preventDefault();
      first.focus();
    }
  }

  function openConfirmModal(opts) {
    const cfg = opts || {};
    $("modal-confirm-title").textContent = cfg.title || "确认执行操作";
    $("modal-confirm-desc").textContent = cfg.desc || "";
    const extraEl = $("modal-confirm-extra");
    if (cfg.extra) {
      extraEl.textContent = cfg.extra;
      extraEl.classList.remove("hidden");
    } else {
      extraEl.textContent = "";
      extraEl.classList.add("hidden");
    }
    const iconEl = $("modal-confirm-icon");
    const tone = cfg.danger ? "is-danger" : (cfg.tone === "info" ? "is-info" : "is-warn");
    iconEl.className = "confirm-icon " + tone;

    const okBtn = $("btn-confirm-ok");
    okBtn.textContent = cfg.confirmText || "确认执行";
    okBtn.className = "btn " + (cfg.danger ? "btn-danger" : "btn-primary");
    $("btn-confirm-cancel").textContent = cfg.cancelText || "取消";

    state.confirmCallback = typeof cfg.onConfirm === "function" ? cfg.onConfirm : null;
    openModal("modal-confirm", okBtn);
  }

  function updateRemarkCounter() {
    const inp = $("remark-input");
    const cnt = $("remark-char-count");
    if (inp && cnt) {
      cnt.textContent = inp.value.length + " / 40";
    }
  }

  function openRemarkModal(accountId, maskedPhone, currentRemark) {
    state.remarkTargetId = accountId;
    $("remark-account-label").textContent = "目标账号：" + (maskedPhone || "未知账号") + "（留空保存将清除备注）";
    const inp = $("remark-input");
    inp.value = currentRemark || "";
    updateRemarkCounter();
    $("remark-feedback").classList.add("hidden");
    openModal("modal-remark", inp);
    requestAnimationFrame(() => inp.select());
  }

  // ---------------- 接口请求封装 ----------------

  async function api(url, opts) {
    const options = Object.assign({ method: "GET", credentials: "same-origin" }, opts || {});
    const headers = Object.assign({ "X-Requested-With": "fetch" }, options.headers || {});
    if (options.body && typeof options.body === "object") {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    options.headers = headers;

    let resp;
    try {
      resp = await fetch(url, options);
    } catch (_) {
      throw new Error("无法连接到面板服务，请检查网络或确认服务是否正在重启");
    }

    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = { ok: false, message: "服务端返回了无法解析的响应" };
    }
    if (resp.status === 401 && url !== "/api/auth/login") {
      enterLoginView("登录态已过期，请重新输入管理员密码");
      const err = new Error(data.message || "未登录");
      err.status = 401;
      err.data = data;
      throw err;
    }
    if (!resp.ok || data.ok === false) {
      const err = new Error(data.message || ("请求失败（状态码 " + resp.status + "）"));
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function enterLoginView(errMsg) {
    closeAllModals(true);
    stopTimers();
    state.modalBusy = false;
    $("app-view").classList.add("hidden");
    $("login-view").classList.remove("hidden");
    const errBox = $("login-error");
    if (errMsg) {
      errBox.textContent = errMsg;
      errBox.classList.remove("hidden");
    } else {
      errBox.classList.add("hidden");
    }
    const pwdInput = $("login-password");
    pwdInput.value = "";
    pwdInput.type = "password";
    const eyeBtn = $("btn-toggle-pwd");
    if (eyeBtn) {
      eyeBtn.setAttribute("aria-pressed", "false");
      eyeBtn.setAttribute("aria-label", "显示密码");
    }
    pwdInput.focus();
  }

  function enterAppView() {
    $("login-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    startClock();
    startOverviewPolling();
    switchTab(state.tab);
  }

  function stopLiveTimer() {
    if (state.liveTimer) {
      clearInterval(state.liveTimer);
      state.liveTimer = null;
    }
    state.livePolling = false;
  }

  function resetSmsTimer() {
    if (state.smsTimer) {
      clearInterval(state.smsTimer);
      state.smsTimer = null;
    }
    state.smsCountdown = 0;
    const btn = $("btn-send-sms");
    if (btn) {
      btn.disabled = false;
      btn.textContent = "发送验证码";
    }
  }

  function stopTimers() {
    stopLiveTimer();
    if (state.overviewTimer) { clearInterval(state.overviewTimer); state.overviewTimer = null; }
    if (state.clockTimer) { clearInterval(state.clockTimer); state.clockTimer = null; }
    resetSmsTimer();
  }

  function startClock() {
    const tick = () => {
      const p = getBeijingDateParts();
      const el = $("live-beijing-clock");
      if (el) el.textContent = p.text;
      // 跨分钟自动刷新 24 小时时间轴的「此刻」指针位置
      if (p.minuteOfDay !== state.lastTimelineMinute) {
        state.lastTimelineMinute = p.minuteOfDay;
        if (state.tab === "overview" && state.overview && state.overview.scheduler) {
          renderDayTimeline("overview-timeline", state.overview.scheduler.schedules || []);
        } else if (state.tab === "schedule") {
          refreshSchedulePreview();
        }
      }
    };
    tick();
    if (state.clockTimer) clearInterval(state.clockTimer);
    state.clockTimer = setInterval(tick, 1000);
  }

  function startOverviewPolling() {
    if (state.overviewTimer) clearInterval(state.overviewTimer);
    state.overviewTimer = setInterval(() => {
      if (document.hidden) return;
      if ($("app-view").classList.contains("hidden")) return;
      if (state.tab === "overview" || state.tab === "accounts") {
        loadOverview(true).catch(() => {});
      }
    }, 8000);
  }

  function switchTab(tabName, options) {
    const opts = options || {};
    const prevTab = state.tab;
    state.tab = tabName;
    if (prevTab === "logs" && tabName !== "logs") {
      // 离开日志页立即暂停实时日志轮询，避免无谓后台拉取
      stopLiveTimer();
    }

    document.querySelectorAll(".nav-item").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("active", active);
      if (active) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("hidden", panel.id !== "tab-" + tabName);
    });
    const meta = PAGE_META[tabName] || ["自动签到面板", ""];
    $("page-title").textContent = meta[0];
    $("page-subtitle").textContent = meta[1];

    if (opts.skipFetch) return;

    if (tabName === "overview" || tabName === "accounts") {
      loadOverview(false).catch((e) => showToast(e.message, true));
    } else if (tabName === "schedule" || tabName === "system") {
      Promise.all([loadConfig(), loadOverview(true)]).catch((e) => showToast(e.message, true));
    } else if (tabName === "logs") {
      loadRunsList(false).catch((e) => showToast(e.message, true));
    }
  }

  // ---------------- 24 小时调度轨道渲染（防边缘裁切 + 邻近防重叠） ----------------

  function renderDayTimeline(containerId, schedules) {
    const el = $(containerId);
    if (!el) return;
    const nowPct = (getBeijingDateParts().minuteOfDay / 1440) * 100;
    const nowAlignCls = nowPct <= 7 ? " align-left" : (nowPct >= 93 ? " align-right" : "");
    const rawItems = Array.isArray(schedules) ? schedules : [];

    // 过滤有效节点并按时间排序，计算边界对齐和错层防重叠
    const parsed = [];
    rawItems.forEach((s) => {
      const parts = String(s.time || "").split(":");
      if (parts.length !== 2) return;
      const hh = Number(parts[0]);
      const mm = Number(parts[1]);
      if (!Number.isInteger(hh) || !Number.isInteger(mm) || hh < 0 || hh > 23 || mm < 0 || mm > 59) return;
      const mins = hh * 60 + mm;
      const pct = Math.max(1.2, Math.min(98.8, (mins / 1440) * 100));
      parsed.push({ item: s, mins: mins, pct: pct });
    });
    parsed.sort((a, b) => a.mins - b.mins);

    let lastLowPct = -999;
    const pinsHtml = parsed
      .map((entry) => {
        const s = entry.item;
        const pct = entry.pct;
        const alignCls = pct <= 9 ? " align-left" : (pct >= 91 ? " align-right" : "");
        let staggered = false;
        if (pct - lastLowPct < 10.5) {
          staggered = true;
        } else {
          lastLowPct = pct;
        }
        const disCls = s.enabled === false ? " disabled" : "";
        const stagPinCls = staggered ? " is-staggered" : "";
        const stagTagCls = staggered ? " is-staggered" : "";
        const title = escapeHtml((s.name || "定时") + " " + s.time + "（" + (MODE_LABEL[s.mode] || s.mode) + "）");
        return (
          '<div class="tl-pin' + disCls + stagPinCls + '" style="left:' + pct.toFixed(2) + '%" title="' + title + '">' +
          '  <span class="tl-pin-tag' + alignCls + stagTagCls + '">' + escapeHtml(s.time) + "</span>" +
          "</div>"
        );
      })
      .join("");

    // 夜猫子窗口：00:00–08:00（0%..33.33%）与 23:00–24:00（95.83%..100%）
    el.innerHTML =
      '<div class="tl-rail">' +
      '  <div class="tl-night-band" style="left:0;width:33.33%" title="夜猫子窗口 00:00–08:00"></div>' +
      '  <div class="tl-night-band" style="left:95.83%;width:4.17%" title="夜猫子窗口 23:00–24:00"></div>' +
      '  <div class="tl-now-needle" style="left:' + nowPct.toFixed(2) + '%">' +
      '    <span class="tl-now-label' + nowAlignCls + '">此刻</span>' +
      "  </div>" +
      pinsHtml +
      "</div>" +
      '<div class="tl-ticks"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>';
  }

  // ---------------- 总览与账号渲染 ----------------

  async function loadOverview(silent) {
    const seq = ++state.overviewReqSeq;
    const data = await api("/api/overview");
    if (seq !== state.overviewReqSeq) return;
    state.overview = data;
    renderTopActiveBanner(data.active_run);
    renderSidebarInfo(data);
    renderExpiryAlertBanner(data.accounts || []);
    renderOverviewStats(data);
    renderDayTimeline("overview-timeline", (data.scheduler && data.scheduler.schedules) || []);
    renderOverviewAccounts(data.accounts || []);
    renderOverviewRuns(data.recent_runs || []);
    renderAccountsManage(data.accounts || []);
    renderEngineInfo(data.engine || {});
    updateAccountFilterPills(data.accounts || []);
  }

  function renderTopActiveBanner(active) {
    const banner = $("active-run-banner");
    if (active && active.running) {
      banner.classList.remove("hidden");
      $("active-run-text").textContent =
        "任务 #" + active.run_id + "（" + (MODE_LABEL[active.mode] || active.mode) + "）运行中";
      $("btn-banner-log").onclick = () => openRunLog(active.run_id, false);
    } else {
      banner.classList.add("hidden");
      $("btn-banner-log").onclick = null;
    }
  }

  function renderSidebarInfo(data) {
    const engVer = (data.engine && data.engine.script_version) || "未知";
    $("sidebar-version").textContent = "面板 v" + data.version + " · 引擎 " + engVer;
    const navCnt = $("nav-badge-accounts");
    if (navCnt) navCnt.textContent = String((data.stats && data.stats.total_accounts) || 0);

    const sch = data.scheduler || {};
    const dot = $("sidebar-next-badge");
    if (!sch.enabled) {
      $("sidebar-next-run").textContent = "已暂停调度";
      if (dot) dot.className = "dot-status dot-muted";
    } else if (sch.next_run) {
      $("sidebar-next-run").textContent = sch.next_run.time + " · " + formatCountdown(sch.next_run.in_seconds);
      if (dot) dot.className = "dot-status dot-ok";
    } else {
      $("sidebar-next-run").textContent = "未启用任何节点";
      if (dot) dot.className = "dot-status dot-muted";
    }
  }

  function renderExpiryAlertBanner(accounts) {
    const banner = $("expiry-alert-banner");
    if (!banner) return;
    const expiredList = accounts.filter((a) => a.health === "expired");
    const expiringList = accounts.filter((a) => a.health === "expiring");
    if (!expiredList.length && !expiringList.length) {
      banner.classList.add("hidden");
      return;
    }

    const isDanger = expiredList.length > 0;
    banner.className = "expiry-banner" + (isDanger ? " is-danger" : "");
    const titleParts = [];
    if (expiredList.length) titleParts.push(expiredList.length + " 个账号凭据已失效");
    if (expiringList.length) titleParts.push(expiringList.length + " 个账号令牌即将到期");
    $("expiry-banner-title").textContent = "凭据健康预警：" + titleParts.join("，");

    const sampleNames = expiredList.concat(expiringList).slice(0, 4).map((a) => {
      const label = a.remark ? (a.masked_phone + "（" + a.remark + "）") : a.masked_phone;
      if (a.health === "expired") return label + "已失效";
      const rtDays = a.rt_meta && a.rt_meta.days_left != null ? Number(a.rt_meta.days_left) : null;
      const atDays = a.at_meta && a.at_meta.days_left != null ? Number(a.at_meta.days_left) : null;
      if (rtDays != null && rtDays <= 7) return label + "刷新令牌剩 " + Math.max(0, rtDays) + " 天";
      if (atDays != null && atDays <= 5) return label + "访问令牌剩 " + Math.max(0, atDays) + " 天";
      return label + "待续期";
    });
    const more = expiredList.length + expiringList.length > 4 ? " 等" : "";
    const tip = isDanger
      ? "失效账号请通过「短信验证码登录」重新覆盖接入；即将到期账号可一键刷新续期。"
      : "建议点击右侧「刷新全部令牌」提前轮换刷新令牌，避免签到中断。";
    $("expiry-banner-desc").textContent = "涉及账号：" + sampleNames.join("、") + more + "。" + tip;

    const inspectBtn = $("btn-expiry-inspect");
    if (inspectBtn) {
      inspectBtn.dataset.targetFilter = isDanger ? "expired" : "expiring";
    }
  }

  function renderOverviewStats(data) {
    const accounts = Array.isArray(data.accounts) ? data.accounts : [];
    const st = data.stats || {};
    const total = st.total_accounts != null ? st.total_accounts : accounts.length;
    const enabled = st.enabled_accounts != null ? st.enabled_accounts : accounts.filter((a) => a.enabled).length;
    const healthy = st.healthy_accounts != null ? st.healthy_accounts : accounts.filter((a) => a.health === "healthy").length;
    const expired = st.expired_accounts != null ? st.expired_accounts : accounts.filter((a) => a.health === "expired").length;
    const expiring = st.expiring_accounts != null ? st.expiring_accounts : accounts.filter((a) => a.health === "expiring").length;
    const paused = st.paused_accounts != null ? st.paused_accounts : accounts.filter((a) => a.health === "paused").length;

    $("stat-accounts").textContent = total + " / " + enabled;
    $("stat-accounts-sub").textContent = total
      ? "已启用 " + enabled + " 个" + (paused > 0 ? "，已暂停 " + paused + " 个" : "自动执行账号")
      : "请先通过短信验证码接入账号";

    $("stat-health").textContent = healthy + " / " + total;
    const ratio = total > 0 ? Math.round((healthy / total) * 100) : 0;
    const bar = $("stat-health-bar");
    const iconBox = $("stat-health-icon");
    bar.style.width = ratio + "%";
    const barTone = expired > 0 ? " danger" : (expiring > 0 || (ratio < 100 && total > 0) ? " warn" : "");
    bar.className = "mini-progress-fill" + barTone;
    iconBox.className =
      "stat-icon " + (expired > 0 ? "stat-icon-danger" : (expiring > 0 ? "stat-icon-amber" : "stat-icon-emerald"));

    if (expired > 0) {
      $("stat-health-sub").textContent =
        "告警：" + expired + " 个失效" + (expiring > 0 ? "、" + expiring + " 个即将到期" : "") + "，请尽快处理";
    } else if (expiring > 0) {
      $("stat-health-sub").textContent = "提醒：有 " + expiring + " 个账号令牌即将到期，建议立即续期";
    } else if (total > 0) {
      $("stat-health-sub").textContent = "凭据健康率 " + ratio + "%，状态良好";
    } else {
      $("stat-health-sub").textContent = "等待添加账号";
    }

    const sch = data.scheduler || {};
    if (!sch.enabled) {
      $("stat-next-time").textContent = "已暂停";
      $("stat-next-sub").textContent = "可在「定时与策略」中开启";
    } else if (sch.next_run) {
      $("stat-next-time").textContent = sch.next_run.time;
      $("stat-next-sub").textContent = sch.next_run.name + " · " + formatCountdown(sch.next_run.in_seconds);
    } else {
      $("stat-next-time").textContent = "未设定";
      $("stat-next-sub").textContent = "暂无已启用计划";
    }

    const eng = data.engine || {};
    $("stat-engine").textContent = eng.script_version || "未就绪";
    const rssText = data.rss_mb > 0 ? "内存 " + data.rss_mb + " 兆 · " : "";
    const chCount = (data.notify_configured || []).length;
    $("stat-engine-sub").textContent = rssText + (chCount > 0 ? "已接 " + chCount + " 路推送" : "尚未配置告警推送");
  }

  function renderLifespanRow(label, meta, maxDays, warnThreshold) {
    const days = meta && meta.days_left != null ? Number(meta.days_left) : null;
    const expired = Boolean(meta && meta.expired);
    const threshold = warnThreshold || 5;
    let pct = 0;
    let cls = "";
    let text = "未知";
    if (days != null && Number.isFinite(days)) {
      if (expired || days <= 0) {
        pct = 4;
        cls = "danger";
        text = "已过期";
      } else {
        pct = Math.max(6, Math.min(100, Math.round((days / maxDays) * 100)));
        text = "剩 " + days + " 天";
        if (days <= threshold) cls = "warn";
      }
    }
    return (
      '<div class="lifespan-row">' +
      '  <span class="lifespan-k">' + escapeHtml(label) + "</span>" +
      '  <div class="mini-progress-track"><div class="mini-progress-fill ' + cls + '" style="width:' + pct + '%"></div></div>' +
      '  <span class="lifespan-v ' + cls + '">' + escapeHtml(text) + "</span>" +
      "</div>"
    );
  }

  function renderOverviewAccounts(accounts) {
    const grid = $("overview-accounts-grid");
    const sumChip = $("overview-total-credits");
    const totalCredits = accounts.reduce((acc, item) => {
      const n = item.last_summary && item.last_summary.credits_num;
      return Number.isFinite(Number(n)) ? acc + Number(n) : acc;
    }, 0);
    if (totalCredits > 0) {
      sumChip.textContent = "合计剩余积分 " + formatNumber(totalCredits);
      sumChip.classList.remove("hidden");
    } else {
      sumChip.classList.add("hidden");
    }

    if (!accounts.length) {
      grid.innerHTML =
        '<div class="empty-box"><div>还没有托管任何国内版账号，点击右上角「短信登录 / 添加账号」即可通过短信验证码一键接入。</div></div>';
      return;
    }

    const filter = state.overviewAccountFilter || "all";
    const filtered = accounts.filter((acc) => {
      if (filter === "all") return true;
      if (filter === "attention") return acc.health === "expired" || acc.health === "expiring";
      return acc.health === filter;
    });

    if (!filtered.length) {
      grid.innerHTML =
        '<div class="empty-box">' +
        "  <div>当前筛选条件下没有匹配的账号卡片。</div>" +
        '  <button type="button" class="btn btn-xs btn-secondary" data-reset-ov-filter="1">显示全部账号</button>' +
        "</div>";
      return;
    }

    grid.innerHTML = filtered
      .map((acc) => {
        const sm = acc.last_summary || {};
        const badgeCls = HEALTH_BADGE[acc.health] || "badge-muted";
        const avatarTxt = (acc.masked_phone || "??").slice(-2);
        const hasNum = sm.credits_num != null && Number.isFinite(Number(sm.credits_num));
        const creditsHtml = hasNum
          ? '<span class="credit-val">' + escapeHtml(formatNumber(sm.credits_num)) + '</span><span class="credit-unit">积分</span>'
          : '<span class="credit-val muted" style="font-size:16px">' + escapeHtml(sm.credits_text || "等待首次同步") + "</span>";
        const levelVal = sm.level && sm.level !== "?" ? "Lv." + sm.level : "等级待查";
        const cStreak = sm.checkin_streak != null && sm.checkin_streak !== "?" ? "连签 " + sm.checkin_streak + " 天" : "连签 --";
        const aStreak = sm.active_streak != null && sm.active_streak !== "?" ? "活跃 " + sm.active_streak + " 天" : "活跃 --";
        const energy = sm.energy != null && sm.energy !== "?" ? "能量 " + sm.energy : "能量 --";
        const cardStateCls = acc.health === "expired" ? " is-expired" : (acc.health === "expiring" ? " is-expiring" : "");

        return (
          '<article class="account-card' + cardStateCls + '">' +
          '  <div class="account-card-head">' +
          '    <div class="account-identity">' +
          '      <div class="account-avatar ' + escapeHtml(acc.health) + '">' + escapeHtml(avatarTxt) + "</div>" +
          "      <div>" +
          '        <div class="account-phone">' + escapeHtml(acc.masked_phone) + "</div>" +
          '        <div class="account-remark" title="' + escapeHtml(acc.remark || "未设备注") + '">' + escapeHtml(acc.remark || "未设备注") + "</div>" +
          "      </div>" +
          "    </div>" +
          '    <span class="badge ' + badgeCls + '">' + escapeHtml(acc.health_label) + "</span>" +
          "  </div>" +
          '  <div class="account-hero-credit">' +
          "    <div>" + creditsHtml + "</div>" +
          '    <span class="g-chip">' + escapeHtml(levelVal) + "</span>" +
          "  </div>" +
          '  <div class="growth-chips">' +
          '    <span class="g-chip">' + escapeHtml(cStreak) + "</span>" +
          '    <span class="g-chip">' + escapeHtml(aStreak) + "</span>" +
          '    <span class="g-chip">' + escapeHtml(energy) + "</span>" +
          "  </div>" +
          '  <div class="lifespan-block">' +
          renderLifespanRow("访问令牌", acc.at_meta, 28, 5) +
          renderLifespanRow("刷新令牌", acc.rt_meta, 30, 7) +
          "  </div>" +
          '  <div class="account-card-foot">' +
          '    <span class="account-meta-line">' + escapeHtml(acc.last_message || "尚未执行") + "</span>" +
          '    <div class="btn-group">' +
          '      <button type="button" class="btn btn-xs btn-primary" data-acc-run="full" data-acc-id="' + escapeHtml(acc.id) + '">签到</button>' +
          '      <button type="button" class="btn btn-xs btn-secondary" data-acc-run="query" data-acc-id="' + escapeHtml(acc.id) + '">查资产</button>' +
          '      <button type="button" class="btn btn-xs btn-ghost" data-acc-refresh="' + escapeHtml(acc.id) + '">续期</button>' +
          "    </div>" +
          "  </div>" +
          "</article>"
        );
      })
      .join("");
  }

  function renderOverviewRuns(runs) {
    const tbody = $("overview-runs-body");
    if (!runs.length) {
      tbody.innerHTML = '<tr><td colspan="8" class="muted">尚无执行记录，点击上方按钮即可触发首次签到。</td></tr>';
      return;
    }
    tbody.innerHTML = runs
      .slice(0, 8)
      .map((r) => {
        const sm = STATUS_META[r.status] || [r.status, "badge-muted"];
        const safeId = escapeHtml(r.id);
        return (
          "<tr>" +
          "<td>#" + safeId + "</td>" +
          "<td>" + escapeHtml(r.started_at) + "</td>" +
          "<td>" + escapeHtml(TRIGGER_LABEL[r.trigger_type] || r.trigger_type) + "</td>" +
          "<td>" + escapeHtml(MODE_LABEL[r.mode] || r.mode) + "</td>" +
          "<td>" + escapeHtml(r.target_masked) + "</td>" +
          '<td><span class="badge ' + sm[1] + '">' + escapeHtml(sm[0]) + "</span> " +
          '<span class="muted">(' + escapeHtml(r.ok_accounts) + "/" + escapeHtml(r.total_accounts) + ")</span></td>" +
          "<td>" + escapeHtml(formatDuration(r.duration_sec)) + "</td>" +
          '<td><button type="button" class="btn btn-xs btn-ghost" data-open-run="' + safeId + '">查看</button></td>' +
          "</tr>"
        );
      })
      .join("");
  }

  function updateAccountFilterPills(accounts) {
    const counts = {
      all: accounts.length,
      healthy: 0,
      expiring: 0,
      expired: 0,
      paused: 0,
    };
    accounts.forEach((a) => {
      if (Object.prototype.hasOwnProperty.call(counts, a.health)) {
        counts[a.health] += 1;
      }
    });
    Object.keys(counts).forEach((key) => {
      const el = document.querySelector('[data-cnt-for="' + key + '"]');
      if (el) el.textContent = String(counts[key]);
    });
  }

  function setAccountManageFilter(filterKey) {
    state.accountFilter = filterKey || "all";
    document.querySelectorAll("#account-status-filters .filter-pill").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.accFilter === state.accountFilter);
    });
    renderAccountsManage((state.overview && state.overview.accounts) || []);
  }

  function setOverviewAccountFilter(filterKey) {
    state.overviewAccountFilter = filterKey || "all";
    document.querySelectorAll("#overview-account-filters .seg-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.ovFilter === state.overviewAccountFilter);
    });
    renderOverviewAccounts((state.overview && state.overview.accounts) || []);
  }

  function renderAccountsManage(accounts) {
    const wrap = $("accounts-manage-list");
    const summaryEl = $("accounts-filter-summary");
    const clearBtn = $("btn-clear-account-search");
    if (clearBtn) {
      clearBtn.classList.toggle("hidden", !state.accountSearch);
    }

    if (!accounts.length) {
      if (summaryEl) summaryEl.textContent = "";
      wrap.innerHTML = '<div class="empty-box"><div>当前账号保险库为空，请使用「短信验证码登录添加」或「批量粘贴导入」加入账号。</div></div>';
      return;
    }

    const kw = (state.accountSearch || "").trim().toLowerCase();
    const filter = state.accountFilter || "all";
    const filtered = accounts.filter((acc) => {
      if (filter !== "all" && acc.health !== filter) return false;
      if (!kw) return true;
      const haystack = [
        acc.masked_phone,
        acc.remark,
        acc.health_label,
        acc.last_message,
        acc.at_meta && acc.at_meta.iss,
      ]
        .join(" ")
        .toLowerCase();
      return haystack.indexOf(kw) !== -1;
    });

    if (summaryEl) {
      summaryEl.textContent = (kw || filter !== "all")
        ? "显示 " + filtered.length + " / " + accounts.length + " 个账号"
        : "共 " + accounts.length + " 个账号";
    }

    if (!filtered.length) {
      wrap.innerHTML =
        '<div class="empty-box">' +
        "  <div>当前搜索或状态筛选条件下未找到匹配账号。</div>" +
        '  <button type="button" class="btn btn-xs btn-secondary" data-reset-acc-filter="1">清空筛选条件</button>' +
        "</div>";
      return;
    }

    wrap.innerHTML = filtered
      .map((acc) => {
        const badgeCls = HEALTH_BADGE[acc.health] || "badge-muted";
        const atExp = (acc.at_meta && acc.at_meta.exp_str) || "未知";
        const rtExp = (acc.rt_meta && acc.rt_meta.exp_str) || "未知";
        const iss = (acc.at_meta && acc.at_meta.iss) || "未知签发域";
        const avatarTxt = (acc.masked_phone || "??").slice(-2);
        const rowStateCls = acc.health === "expired" ? " is-expired" : (acc.health === "expiring" ? " is-expiring" : "");
        return (
          '<div class="account-manage-row' + rowStateCls + '">' +
          '  <div class="account-identity">' +
          '    <div class="account-avatar ' + escapeHtml(acc.health) + '">' + escapeHtml(avatarTxt) + "</div>" +
          '    <div class="stack-sm" style="gap:4px">' +
          '      <div class="btn-group">' +
          '        <span class="account-phone">' + escapeHtml(acc.masked_phone) + "</span>" +
          '        <span class="badge ' + badgeCls + '">' + escapeHtml(acc.health_label) + "</span>" +
          '        <span class="muted" style="font-size:12px">' + escapeHtml(acc.remark ? "备注：" + acc.remark : "未设备注") + "</span>" +
          "      </div>" +
          '      <div class="account-meta-line">访问到期：' + escapeHtml(atExp) + " ｜ 刷新到期：" + escapeHtml(rtExp) + " ｜ 最近轮换：" + escapeHtml(acc.updated || "未知") + "</div>" +
          '      <div class="account-meta-line">签发域：' + escapeHtml(iss) + " ｜ " + escapeHtml(acc.last_message || "待执行") + "</div>" +
          "    </div>" +
          "  </div>" +
          '  <div class="btn-group">' +
          '    <button type="button" class="btn btn-xs btn-primary" data-acc-run="full" data-acc-id="' + escapeHtml(acc.id) + '">立即签到</button>' +
          '    <button type="button" class="btn btn-xs btn-secondary" data-acc-refresh="' + escapeHtml(acc.id) + '">立即续期</button>' +
          '    <button type="button" class="btn btn-xs btn-ghost" data-acc-remark="' + escapeHtml(acc.id) + '" data-cur-remark="' + escapeHtml(acc.remark || "") + '" data-acc-masked="' + escapeHtml(acc.masked_phone) + '">改备注</button>' +
          '    <button type="button" class="btn btn-xs btn-ghost" data-acc-toggle="' + escapeHtml(acc.id) + '" data-cur-enabled="' + (acc.enabled ? "1" : "0") + '">' +
          (acc.enabled ? "暂停" : "启用") + "</button>" +
          '    <button type="button" class="btn btn-xs btn-danger" data-acc-delete="' + escapeHtml(acc.id) + '" data-acc-masked="' + escapeHtml(acc.masked_phone) + '">删除</button>' +
          "  </div>" +
          "</div>"
        );
      })
      .join("");
  }

  // ---------------- 配置页渲染 ----------------

  async function loadConfig() {
    const res = await api("/api/config");
    state.config = res.config;
    renderSchedulerForm(res.config.scheduler || {});
    renderTaskOptionsForm(res.config.task_options || {});
    renderNotifyForm(res.config.notify || {});
  }

  function collectScheduleDraft() {
    const schedules = [];
    document.querySelectorAll("#schedule-rows .schedule-row").forEach((row) => {
      schedules.push({
        id: row.dataset.sid || "",
        name: row.querySelector(".sch-name").value.trim() || "定时任务",
        time: row.querySelector(".sch-time").value,
        mode: row.querySelector(".sch-mode").value,
        enabled: row.querySelector(".sch-enabled").checked,
      });
    });
    return schedules;
  }

  function updateScheduleCountChip() {
    const count = document.querySelectorAll("#schedule-rows .schedule-row").length;
    const chip = $("schedule-count-chip");
    if (chip) chip.textContent = count + " / " + MAX_SCHEDULES + " 节点";
    const addBtn = $("btn-add-schedule");
    if (addBtn) addBtn.disabled = count >= MAX_SCHEDULES;
  }

  function refreshSchedulePreview() {
    updateScheduleCountChip();
    renderDayTimeline("schedule-timeline-preview", collectScheduleDraft());
  }

  function renderSchedulerForm(sch) {
    $("scheduler-enabled").checked = sch.enabled !== false;
    const container = $("schedule-rows");
    const items = Array.isArray(sch.schedules) ? sch.schedules : [];
    container.innerHTML = "";
    items.forEach((item) => appendScheduleRow(item));
    refreshSchedulePreview();
  }

  function appendScheduleRow(item) {
    const row = document.createElement("div");
    row.className = "schedule-row";
    row.dataset.sid = item.id || "";
    row.innerHTML =
      '<input type="text" class="sch-name" maxlength="32" placeholder="计划名称" value="' + escapeHtml(item.name || "定时签到") + '">' +
      '<input type="time" class="sch-time" value="' + escapeHtml(item.time || "07:00") + '">' +
      '<select class="sch-mode">' +
      '  <option value="full"' + (item.mode === "full" ? " selected" : "") + ">全流程签到</option>" +
      '  <option value="query"' + (item.mode === "query" ? " selected" : "") + ">仅查询资产</option>" +
      '  <option value="refresh"' + (item.mode === "refresh" ? " selected" : "") + ">刷新全部令牌</option>" +
      '  <option value="sign_retry"' + (item.mode === "sign_retry" ? " selected" : "") + ">仅补签重试</option>" +
      "</select>" +
      '<label class="toggle-switch"><input type="checkbox" class="sch-enabled"' + (item.enabled !== false ? " checked" : "") + '><span class="toggle-track"></span><span class="toggle-label">启用</span></label>' +
      '<button type="button" class="btn btn-xs btn-danger sch-del">删除</button>';
    row.querySelector(".sch-del").onclick = () => {
      row.remove();
      refreshSchedulePreview();
    };
    row.querySelector(".sch-time").addEventListener("change", refreshSchedulePreview);
    row.querySelector(".sch-enabled").addEventListener("change", refreshSchedulePreview);
    $("schedule-rows").appendChild(row);
  }

  function renderTaskOptionsForm(opts) {
    $("opt-tasks").value = opts.tasks || "";
    $("opt-skip-tasks").value = opts.skip_tasks || "";
    $("opt-mp-gap").value = opts.mp_gap != null ? opts.mp_gap : 45;
    $("opt-action-gap").value = opts.action_gap != null ? opts.action_gap : 1.5;
    $("opt-makeup-max").value = opts.makeup_max_per_run != null ? opts.makeup_max_per_run : 0;
    $("opt-timeout").value = opts.run_timeout_minutes != null ? opts.run_timeout_minutes : 45;
    $("opt-keep-runs").value = opts.keep_runs != null ? opts.keep_runs : 120;
    $("opt-activity-fallback").checked = opts.activity_chat_fallback !== false;
    $("opt-activity-force").checked = Boolean(opts.activity_force_chat);
    $("opt-no-desktop").checked = Boolean(opts.no_desktop);
  }

  function setNotifyPolicyUI(policy) {
    $("notify-policy").value = policy || "fail";
    document.querySelectorAll("#notify-policy-segment .policy-opt").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.policy === (policy || "fail"));
    });
  }

  function renderNotifyForm(notify) {
    setNotifyPolicyUI(notify.policy || "fail");
    const grid = $("notify-fields-grid");
    const fields = notify.fields || {};
    grid.innerHTML = NOTIFY_FIELD_DEFS.map(([key, label, placeholder]) => {
      const info = fields[key] || { configured: false, preview: "" };
      const statusHtml = info.configured
        ? '<span class="badge badge-ok">已配置：' + escapeHtml(info.preview) + "</span>"
        : '<span class="badge badge-muted">未配置</span>';
      return (
        '<div class="notify-field-box">' +
        '  <div class="notify-field-head"><span>' + escapeHtml(label) + "</span>" + statusHtml + "</div>" +
        '  <input type="password" autocomplete="off" data-notify-input="' + escapeHtml(key) + '" placeholder="' +
        escapeHtml(info.configured ? "留空保持原配置，填入新值将覆盖" : placeholder) + '">' +
        (info.configured
          ? '<label class="toggle-switch"><input type="checkbox" data-notify-clear="' + escapeHtml(key) + '"><span class="toggle-track"></span><span class="toggle-label muted">保存时清空此项</span></label>'
          : "") +
        "</div>"
      );
    }).join("");
  }

  function renderEngineInfo(eng) {
    const box = $("engine-info-box");
    box.innerHTML =
      '<div class="metric-box"><div class="k">本地引擎版本</div><div class="v">' + escapeHtml(eng.script_version || "未知") + "</div></div>" +
      '<div class="metric-box"><div class="k">对应上游标签</div><div class="v">' + escapeHtml(eng.release_tag || "未知") + "</div></div>" +
      '<div class="metric-box"><div class="k">同步提交指纹</div><div class="v">' + escapeHtml(eng.commit_sha || "未知") + "</div></div>" +
      '<div class="metric-box"><div class="k">最近同步时间</div><div class="v">' + escapeHtml(eng.synced_at || "未知") + "</div></div>";
  }

  // ---------------- 语法高亮终端日志渲染（含关键词安全高亮与智能贴底） ----------------

  function classifyLogLine(line) {
    if (/❌|失败|凭据失效|HTTP\s*401|HTTP\s*403|异常|revoked|not active/i.test(line)) return "is-err";
    if (/⚠️|警告|未完成|即将到期|跳过/.test(line)) return "is-warn";
    if (/✅|全部完成|已续期|已自动续期|成功/.test(line)) return "is-ok";
    if (/📊|👤|💰|🌱|══|╭─/.test(line)) return "is-head";
    return "";
  }

  function highlightLogText(text, kwLower) {
    const raw = String(text == null ? "" : text);
    if (!kwLower) return escapeHtml(raw);
    const lower = raw.toLowerCase();
    const len = kwLower.length;
    let out = "";
    let pos = 0;
    while (pos < raw.length) {
      const idx = lower.indexOf(kwLower, pos);
      if (idx === -1) {
        out += escapeHtml(raw.slice(pos));
        break;
      }
      if (idx > pos) {
        out += escapeHtml(raw.slice(pos, idx));
      }
      out += '<mark class="log-hl">' + escapeHtml(raw.slice(idx, idx + len)) + "</mark>";
      pos = idx + len;
    }
    return out;
  }

  function updateLogFollowButton() {
    const followBtn = $("btn-log-follow");
    const con = $("log-viewer-console");
    if (!followBtn || !con) return;
    const needFollow = state.selectedRunWasRunning && !state.liveStickBottom && con.scrollHeight > con.clientHeight + 24;
    followBtn.classList.toggle("hidden", !needFollow);
  }

  function renderLogConsole(autoFollowBottom) {
    const el = $("log-viewer-console");
    const matchMeta = $("log-match-count");
    const clearBtn = $("btn-clear-log-search");
    if (clearBtn) clearBtn.classList.toggle("hidden", !state.logSearch);

    if (!state.liveLines.length) {
      if (matchMeta) matchMeta.textContent = "";
      el.innerHTML = '<div class="log-empty">等待日志输出或请选择左侧记录...</div>';
      updateLogFollowButton();
      return;
    }

    const kw = (state.logSearch || "").trim().toLowerCase();
    const filter = state.logFilter;
    const rows = [];

    for (let i = 0; i < state.liveLines.length; i++) {
      const text = state.liveLines[i];
      const cls = classifyLogLine(text);
      if (filter === "err" && cls !== "is-err" && cls !== "is-warn") continue;
      if (filter === "summary" && cls !== "is-head" && cls !== "is-ok" && cls !== "is-err") continue;
      if (kw && text.toLowerCase().indexOf(kw) === -1) continue;
      rows.push(
        '<div class="log-row ' + cls + '">' +
        '  <span class="log-ln">' + (i + 1) + "</span>" +
        '  <span class="log-txt">' + highlightLogText(text, kw) + "</span>" +
        "</div>"
      );
    }

    if (matchMeta) {
      if (kw || filter !== "all") {
        matchMeta.textContent = "命中 " + rows.length + " / " + state.liveLines.length + " 行";
      } else {
        matchMeta.textContent = "共 " + state.liveLines.length + " 行";
      }
    }

    if (!rows.length) {
      el.innerHTML = '<div class="log-empty">当前筛选条件下没有匹配的日志行。</div>';
      updateLogFollowButton();
      return;
    }

    const prevScrollTop = el.scrollTop;
    el.innerHTML = rows.join("");
    if (autoFollowBottom && state.liveStickBottom) {
      el.scrollTop = el.scrollHeight;
    } else if (!autoFollowBottom) {
      el.scrollTop = Math.min(prevScrollTop, Math.max(0, el.scrollHeight - el.clientHeight));
    }
    updateLogFollowButton();
  }

  async function loadRunsList(skipAutoOpen) {
    const seq = ++state.runsReqSeq;
    const res = await api("/api/runs?limit=50");
    if (seq !== state.runsReqSeq) return;
    state.runs = res.runs || [];
    renderTopActiveBanner(res.active_run);
    const list = $("runs-sidebar-list");
    if (!state.runs.length) {
      state.selectedRunId = null;
      list.innerHTML = '<div class="muted" style="font-size:12.5px">暂无运行记录。</div>';
      return;
    }
    list.innerHTML = state.runs
      .map((r) => {
        const sm = STATUS_META[r.status] || [r.status, "badge-muted"];
        const isAct = Number(state.selectedRunId) === Number(r.id);
        const safeId = escapeHtml(r.id);
        return (
          '<button type="button" class="run-item' + (isAct ? " active" : "") + '" data-select-run="' + safeId + '">' +
          '  <div class="run-item-top"><strong>#' + safeId + " · " + escapeHtml(MODE_LABEL[r.mode] || r.mode) + "</strong>" +
          '  <span class="badge ' + sm[1] + '">' + escapeHtml(sm[0]) + "</span></div>" +
          '  <div class="account-meta-line">' + escapeHtml(r.started_at) + " · " + escapeHtml(TRIGGER_LABEL[r.trigger_type] || r.trigger_type) + "</div>" +
          '  <div class="account-meta-line">' + escapeHtml(r.target_masked) + " · 成功 " + escapeHtml(r.ok_accounts) + "/" + escapeHtml(r.total_accounts) + " · " + escapeHtml(formatDuration(r.duration_sec)) + "</div>" +
          "</button>"
        );
      })
      .join("");

    if (!skipAutoOpen && state.runs.length > 0) {
      const stillExists =
        state.selectedRunId != null &&
        state.runs.some((r) => Number(r.id) === Number(state.selectedRunId));
      const targetId = stillExists ? state.selectedRunId : state.runs[0].id;
      await openRunLog(targetId, true);
    }
  }

  async function openRunLog(runId, stayOnCurrentTab) {
    const numericId = Number(runId);
    if (!Number.isFinite(numericId) || numericId <= 0) return;

    if (!stayOnCurrentTab && state.tab !== "logs") {
      state.selectedRunId = numericId;
      switchTab("logs", { skipFetch: true });
      await loadRunsList(true);
      if (state.tab !== "logs" || state.selectedRunId !== numericId) return;
    }

    state.selectedRunId = numericId;
    state.selectedRunWasRunning = false;
    state.liveOffset = 0;
    state.liveLines = [];
    state.liveStickBottom = true;
    stopLiveTimer();
    const seq = ++state.liveReqSeq;

    document.querySelectorAll(".run-item").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.selectRun) === state.selectedRunId);
    });
    await pollSelectedRun(seq, true);
  }

  async function pollSelectedRun(expectedSeq, isInitialLoad) {
    if (!state.selectedRunId) return;
    if (state.livePolling && !isInitialLoad) return;

    const reqSeq = expectedSeq != null ? expectedSeq : state.liveReqSeq;
    const reqRunId = state.selectedRunId;
    const reqOffset = state.liveOffset;
    state.livePolling = true;
    try {
      const res = await api("/api/runs/" + reqRunId + "/live?offset=" + reqOffset);
      // 丢弃切走任务或滞后返回的响应，杜绝跨任务日志串行污染
      if (reqSeq !== state.liveReqSeq || reqRunId !== state.selectedRunId) return;

      const hadRunning = state.selectedRunWasRunning;
      const isRunning = Boolean(res.running);
      state.selectedRunWasRunning = isRunning;

      if (Array.isArray(res.lines) && res.lines.length) {
        state.liveLines = state.liveLines.concat(res.lines);
      }
      if (typeof res.next_offset === "number" && res.next_offset >= state.liveOffset) {
        state.liveOffset = res.next_offset;
      }

      renderLogConsole(isRunning);
      if (isInitialLoad && !isRunning) {
        const con = $("log-viewer-console");
        if (con) con.scrollTop = 0;
      }

      if (isRunning) {
        $("log-viewer-title").textContent = "任务 #" + reqRunId + " · 实时输出中";
        const m = res.meta || {};
        $("log-viewer-meta").textContent =
          "模式：" + (MODE_LABEL[m.mode] || m.mode || "") + " ｜ 启动于：" + (m.started_at || "");
        $("btn-log-stop").classList.remove("hidden");
        if (!state.liveTimer && state.tab === "logs") {
          state.liveTimer = setInterval(() => {
            if (document.hidden || state.tab !== "logs") return;
            pollSelectedRun(state.liveReqSeq, false).catch(() => {});
          }, 1400);
        }
      } else {
        $("btn-log-stop").classList.add("hidden");
        stopLiveTimer();
        const run = res.run || {};
        const sm = STATUS_META[run.status] || [run.status || "已结束", "badge-muted"];
        $("log-viewer-title").textContent = "任务 #" + reqRunId + " · " + sm[0];
        $("log-viewer-meta").textContent =
          "开始：" + (run.started_at || "-") +
          " ｜ 结束：" + (run.finished_at || "-") +
          " ｜ 耗时：" + formatDuration(run.duration_sec) +
          " ｜ 成功：" + (run.ok_accounts || 0) + "/" + (run.total_accounts || 0);
        updateLogFollowButton();

        // 仅在“运行中 → 刚结束”跃迁时刷新总览与历史列表，看历史记录不重复刷接口
        if (hadRunning) {
          loadOverview(true).catch(() => {});
          loadRunsList(true).catch(() => {});
        }
      }
    } finally {
      if (reqSeq === state.liveReqSeq) {
        state.livePolling = false;
      }
    }
  }

  // ---------------- 动作与事件绑定 ----------------

  async function triggerRun(mode, targetAccount, triggerBtn) {
    if (state.startingRun) return;
    state.startingRun = true;
    try {
      await withBusyButton(triggerBtn, "启动中...", async () => {
        const res = await api("/api/runs/start", {
          method: "POST",
          body: { mode: mode, target_account: targetAccount || "" },
        });
        showToast(res.message || "任务已启动");
        state.selectedRunId = res.run_id;
        switchTab("logs", { skipFetch: true });
        await loadRunsList(true);
        await openRunLog(res.run_id, true);
      });
    } catch (e) {
      showToast(e.message, true);
      if (e.status === 409 && e.data && e.data.active_run_id) {
        // 冲突时刷新顶部运行状态条，方便用户直接跳去查看正在运行的任务
        loadOverview(true).catch(() => {});
      }
    } finally {
      state.startingRun = false;
    }
  }

  async function stopActiveRun(triggerBtn) {
    try {
      await withBusyButton(triggerBtn, "中止中...", async () => {
        const res = await api("/api/runs/stop", { method: "POST", body: {} });
        showToast(res.message || "已发送中止信号");
        loadOverview(true).catch(() => {});
      });
    } catch (e) {
      showToast(e.message, true);
    }
  }

  function startSmsCooldown(sec) {
    const btn = $("btn-send-sms");
    state.smsCountdown = sec;
    if (state.smsTimer) clearInterval(state.smsTimer);
    btn.disabled = true;
    btn.textContent = sec + " 秒后重试";
    state.smsTimer = setInterval(() => {
      state.smsCountdown -= 1;
      if (state.smsCountdown <= 0) {
        resetSmsTimer();
      } else {
        btn.textContent = state.smsCountdown + " 秒后重试";
      }
    }, 1000);
  }

  function validateTaskOptions() {
    const mpGap = Number($("opt-mp-gap").value);
    const actionGap = Number($("opt-action-gap").value);
    const makeupMax = Number($("opt-makeup-max").value);
    const timeoutMin = Number($("opt-timeout").value);
    const keepRuns = Number($("opt-keep-runs").value);

    if (!Number.isInteger(mpGap) || mpGap < 5 || mpGap > 180) {
      return { ok: false, message: "小程序对话间隔必须为 5 至 180 之间的整数秒" };
    }
    if (!Number.isFinite(actionGap) || actionGap < 1.0 || actionGap > 10.0) {
      return { ok: false, message: "写动作间隔必须在 1.0 至 10.0 秒之间" };
    }
    if (!Number.isInteger(makeupMax) || makeupMax < 0 || makeupMax > 31) {
      return { ok: false, message: "单次最多消耗补签卡必须为 0 至 31 之间的整数" };
    }
    if (!Number.isInteger(timeoutMin) || timeoutMin < 5 || timeoutMin > 180) {
      return { ok: false, message: "单次任务超时上限必须为 5 至 180 之间的整数分钟" };
    }
    if (!Number.isInteger(keepRuns) || keepRuns < 10 || keepRuns > 1000) {
      return { ok: false, message: "历史运行日志保留条数必须为 10 至 1000 之间的整数" };
    }
    return {
      ok: true,
      payload: {
        tasks: $("opt-tasks").value.trim(),
        skip_tasks: $("opt-skip-tasks").value.trim(),
        mp_gap: mpGap,
        action_gap: Math.round(actionGap * 10) / 10,
        makeup_max_per_run: makeupMax,
        run_timeout_minutes: timeoutMin,
        keep_runs: keepRuns,
        activity_chat_fallback: $("opt-activity-fallback").checked,
        activity_force_chat: $("opt-activity-force").checked,
        no_desktop: $("opt-no-desktop").checked,
      },
    };
  }

  function bindEvents() {
    $("btn-theme-toggle").onclick = toggleTheme;
    $("btn-login-theme").onclick = toggleTheme;

    $("btn-toggle-pwd").onclick = () => {
      const inp = $("login-password");
      const btn = $("btn-toggle-pwd");
      const showing = inp.type === "password";
      inp.type = showing ? "text" : "password";
      btn.setAttribute("aria-pressed", showing ? "true" : "false");
      btn.setAttribute("aria-label", showing ? "隐藏密码" : "显示密码");
    };

    $("login-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("login-submit");
      const errBox = $("login-error");
      const pwdInput = $("login-password");
      errBox.classList.add("hidden");
      if (!pwdInput.value) {
        errBox.textContent = "请输入管理员密码";
        errBox.classList.remove("hidden");
        pwdInput.focus();
        return;
      }
      await withBusyButton(btn, "验证登录中...", async () => {
        try {
          await api("/api/auth/login", {
            method: "POST",
            body: { password: pwdInput.value },
          });
          showToast("已进入自动签到控制台");
          enterAppView();
        } catch (e) {
          errBox.textContent = e.message;
          errBox.classList.remove("hidden");
          pwdInput.focus();
          pwdInput.select();
        }
      });
    });

    $("btn-logout").onclick = async () => {
      await withBusyButton($("btn-logout"), "退出中...", async () => {
        try { await api("/api/auth/logout", { method: "POST", body: {} }); } catch (_) {}
        enterLoginView("");
      });
    };

    $("btn-logout-all").onclick = () => {
      openConfirmModal({
        title: "注销全部在线会话",
        desc: "确认立即注销所有浏览器与在线终端的登录状态吗？",
        extra: "执行后当前页面也会立即退出，需要重新输入管理员密码方可进入。",
        confirmText: "确认全部注销",
        danger: true,
        onConfirm: async () => {
          await api("/api/auth/logout-all", { method: "POST", body: {} });
          closeAllModals(true);
          enterLoginView("已注销全部在线会话，请重新登录");
        },
      });
    };

    // 统一确认弹窗提交
    $("btn-confirm-ok").onclick = async () => {
      const cb = state.confirmCallback;
      if (!cb) {
        closeModal("modal-confirm");
        return;
      }
      state.modalBusy = true;
      const okBtn = $("btn-confirm-ok");
      const cancelBtn = $("btn-confirm-cancel");
      cancelBtn.disabled = true;
      try {
        await withBusyButton(okBtn, "处理中...", async () => {
          await cb();
        });
        state.modalBusy = false;
        closeModal("modal-confirm", true);
      } catch (e) {
        state.modalBusy = false;
        showToast(e.message, true);
      } finally {
        cancelBtn.disabled = false;
      }
    };

    // 统一修改备注弹窗交互
    $("remark-input").addEventListener("input", updateRemarkCounter);
    $("btn-remark-clear").onclick = () => {
      const inp = $("remark-input");
      inp.value = "";
      updateRemarkCounter();
      inp.focus();
    };
    $("remark-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (!state.remarkTargetId) return;
      const fb = $("remark-feedback");
      fb.classList.add("hidden");
      const newRemark = $("remark-input").value.trim();
      state.modalBusy = true;
      try {
        await withBusyButton($("btn-remark-submit"), "保存中...", async () => {
          await api("/api/accounts/" + encodeURIComponent(state.remarkTargetId), {
            method: "PATCH",
            body: { remark: newRemark },
          });
        });
        state.modalBusy = false;
        closeModal("modal-remark", true);
        showToast(newRemark ? "账号备注已更新" : "账号备注已清除");
        await loadOverview(false);
      } catch (e) {
        state.modalBusy = false;
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
      }
    });

    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.onclick = () => switchTab(btn.dataset.tab);
    });

    $("btn-refresh-view").onclick = () => switchTab(state.tab);
    $("btn-banner-stop").onclick = () => stopActiveRun($("btn-banner-stop"));
    $("btn-log-stop").onclick = () => stopActiveRun($("btn-log-stop"));
    $("btn-goto-schedule").onclick = () => switchTab("schedule");
    $("btn-goto-add-account").onclick = () => {
      switchTab("accounts");
      $("sms-feedback").classList.add("hidden");
      openModal("modal-sms", $("sms-phone"));
    };
    $("btn-goto-logs").onclick = () => switchTab("logs");
    $("btn-reload-runs").onclick = () => loadRunsList(false).catch((e) => showToast(e.message, true));

    // 令牌到期预警横幅快捷按钮
    $("btn-expiry-refresh-all").onclick = () => triggerRun("refresh", "", $("btn-expiry-refresh-all"));
    $("btn-expiry-inspect").onclick = () => {
      const target = $("btn-expiry-inspect").dataset.targetFilter || "expiring";
      state.accountSearch = "";
      const inp = $("account-search-input");
      if (inp) inp.value = "";
      setAccountManageFilter(target);
      switchTab("accounts");
    };

    document.querySelectorAll("[data-quick-run]").forEach((btn) => {
      btn.onclick = () => triggerRun(btn.dataset.quickRun, "", btn);
    });

    // 总览页账号筛选
    document.querySelectorAll("#overview-account-filters .seg-btn").forEach((btn) => {
      btn.onclick = () => setOverviewAccountFilter(btn.dataset.ovFilter || "all");
    });

    // 账号页搜索与状态筛选
    document.querySelectorAll("#account-status-filters .filter-pill").forEach((btn) => {
      btn.onclick = () => setAccountManageFilter(btn.dataset.accFilter || "all");
    });
    $("account-search-input").addEventListener("input", (ev) => {
      state.accountSearch = ev.target.value || "";
      renderAccountsManage((state.overview && state.overview.accounts) || []);
    });
    $("btn-clear-account-search").onclick = () => {
      state.accountSearch = "";
      $("account-search-input").value = "";
      renderAccountsManage((state.overview && state.overview.accounts) || []);
      $("account-search-input").focus();
    };

    $("btn-open-sms-modal").onclick = () => {
      $("sms-feedback").classList.add("hidden");
      openModal("modal-sms", $("sms-phone"));
    };
    $("btn-open-import-modal").onclick = () => {
      $("import-feedback").classList.add("hidden");
      openModal("modal-import", $("import-raw"));
    };

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.onclick = () => closeModal(btn.dataset.closeModal);
    });
    document.querySelectorAll(".modal-backdrop").forEach((bd) => {
      bd.addEventListener("click", (ev) => {
        if (ev.target === bd) closeModal(bd.id);
      });
    });

    // 全局键盘事件：弹窗焦点陷阱 + Escape + 视图快捷键
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Tab" && state.activeModalId) {
        trapModalFocus(ev);
        return;
      }
      if (ev.key === "Escape") {
        // 如果焦点在搜索框且有内容，优先一键清空搜索词
        const activeEl = document.activeElement;
        if (activeEl === $("log-search-input") && state.logSearch) {
          state.logSearch = "";
          activeEl.value = "";
          renderLogConsole(false);
          return;
        }
        if (activeEl === $("account-search-input") && state.accountSearch) {
          state.accountSearch = "";
          activeEl.value = "";
          renderAccountsManage((state.overview && state.overview.accounts) || []);
          return;
        }
        if (state.activeModalId) {
          closeModal(state.activeModalId);
        }
        return;
      }
      if (state.activeModalId) return;
      if ($("app-view").classList.contains("hidden")) return;
      const tag = (ev.target && ev.target.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      if (ev.key >= "1" && ev.key <= "5") {
        switchTab(TAB_ORDER[Number(ev.key) - 1]);
      } else if (ev.key === "r" || ev.key === "R") {
        switchTab(state.tab);
        showToast("已刷新当前视图");
      }
    });

    // 页面切回前台时立即同步数据与时间轴指针
    document.addEventListener("visibilitychange", () => {
      if (document.hidden || $("app-view").classList.contains("hidden")) return;
      if (state.tab === "overview" || state.tab === "accounts") {
        loadOverview(true).catch(() => {});
      } else if (state.tab === "logs" && state.selectedRunId && state.selectedRunWasRunning) {
        pollSelectedRun(state.liveReqSeq, false).catch(() => {});
      }
    });

    // 终端日志滚动追踪、过滤与搜索
    $("log-viewer-console").addEventListener("scroll", () => {
      const con = $("log-viewer-console");
      const gap = con.scrollHeight - con.scrollTop - con.clientHeight;
      state.liveStickBottom = gap <= 56;
      updateLogFollowButton();
    });
    $("btn-log-follow").onclick = () => {
      const con = $("log-viewer-console");
      state.liveStickBottom = true;
      con.scrollTop = con.scrollHeight;
      updateLogFollowButton();
    };

    document.querySelectorAll("#log-filter-pills .seg-btn").forEach((btn) => {
      btn.onclick = () => {
        state.logFilter = btn.dataset.logFilter || "all";
        document.querySelectorAll("#log-filter-pills .seg-btn").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        renderLogConsole(false);
      };
    });
    $("log-search-input").addEventListener("input", (ev) => {
      state.logSearch = ev.target.value || "";
      renderLogConsole(false);
    });
    $("btn-clear-log-search").onclick = () => {
      state.logSearch = "";
      $("log-search-input").value = "";
      renderLogConsole(false);
      $("log-search-input").focus();
    };

    // 通知策略分段切换 + 输入与清空勾选防冲突联动
    document.querySelectorAll("#notify-policy-segment .policy-opt").forEach((btn) => {
      btn.onclick = () => setNotifyPolicyUI(btn.dataset.policy);
    });
    $("notify-fields-grid").addEventListener("input", (ev) => {
      const inp = ev.target.closest("[data-notify-input]");
      if (!inp || !inp.value.trim()) return;
      const box = inp.closest(".notify-field-box");
      const clr = box && box.querySelector("[data-notify-clear]");
      if (clr && clr.checked) clr.checked = false;
    });
    $("notify-fields-grid").addEventListener("change", (ev) => {
      const clr = ev.target.closest("[data-notify-clear]");
      if (!clr || !clr.checked) return;
      const box = clr.closest(".notify-field-box");
      const inp = box && box.querySelector("[data-notify-input]");
      if (inp) inp.value = "";
    });

    // 短信发码与登录
    $("btn-send-sms").onclick = async () => {
      const phone = $("sms-phone").value.trim();
      const fb = $("sms-feedback");
      fb.classList.add("hidden");
      if (!/^1[3-9]\d{9}$/.test(phone)) {
        fb.className = "alert alert-danger";
        fb.textContent = "请输入有效的 11 位中国大陆手机号";
        fb.classList.remove("hidden");
        $("sms-phone").focus();
        return;
      }
      $("btn-send-sms").disabled = true;
      $("btn-send-sms").textContent = "发送中...";
      try {
        const res = await api("/api/accounts/sms/send", { method: "POST", body: { phone: phone } });
        fb.className = "alert alert-ok";
        fb.textContent = res.message || "验证码已发送，请注意查收短信";
        fb.classList.remove("hidden");
        startSmsCooldown(60);
        $("sms-code").focus();
      } catch (e) {
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
        $("btn-send-sms").disabled = false;
        $("btn-send-sms").textContent = "发送验证码";
      }
    };

    $("sms-login-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fb = $("sms-feedback");
      const btn = $("btn-sms-submit");
      const phone = $("sms-phone").value.trim();
      const code = $("sms-code").value.trim();
      fb.classList.add("hidden");
      if (!/^1[3-9]\d{9}$/.test(phone)) {
        fb.className = "alert alert-danger";
        fb.textContent = "请输入有效的 11 位中国大陆手机号";
        fb.classList.remove("hidden");
        $("sms-phone").focus();
        return;
      }
      if (!code) {
        fb.className = "alert alert-danger";
        fb.textContent = "请输入收到的短信验证码";
        fb.classList.remove("hidden");
        $("sms-code").focus();
        return;
      }
      state.modalBusy = true;
      try {
        await withBusyButton(btn, "登录校验中...", async () => {
          const res = await api("/api/accounts/sms/login", {
            method: "POST",
            body: {
              phone: phone,
              sms_code: code,
              remark: $("sms-remark").value.trim(),
              verify_refresh: $("sms-verify-refresh").checked,
            },
          });
          showToast(res.message || "账号已保存");
          $("sms-code").value = "";
        });
        state.modalBusy = false;
        closeModal("modal-sms", true);
        await loadOverview(false);
      } catch (e) {
        state.modalBusy = false;
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
      }
    });

    $("import-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fb = $("import-feedback");
      const rawText = $("import-raw").value;
      fb.classList.add("hidden");
      const validLines = rawText
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter((s) => s && !s.startsWith("#"));
      if (!validLines.length) {
        fb.className = "alert alert-danger";
        fb.textContent = "请至少粘贴一条非注释凭据记录";
        fb.classList.remove("hidden");
        $("import-raw").focus();
        return;
      }
      state.modalBusy = true;
      try {
        await withBusyButton($("btn-import-submit"), "校验导入中...", async () => {
          const res = await api("/api/accounts/import", {
            method: "POST",
            body: {
              raw_text: rawText,
              remark: $("import-remark").value.trim(),
            },
          });
          showToast(res.message || "导入成功");
          $("import-raw").value = "";
          $("import-remark").value = "";
        });
        state.modalBusy = false;
        closeModal("modal-import", true);
        await loadOverview(false);
      } catch (e) {
        state.modalBusy = false;
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
      }
    });

    // 委托处理动态列表操作
    document.body.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button");
      if (!btn || btn.disabled) return;
      if (btn.dataset.resetOvFilter) {
        setOverviewAccountFilter("all");
        return;
      }
      if (btn.dataset.resetAccFilter) {
        state.accountSearch = "";
        const inp = $("account-search-input");
        if (inp) inp.value = "";
        setAccountManageFilter("all");
        return;
      }
      if (btn.dataset.accRun) {
        triggerRun(btn.dataset.accRun, btn.dataset.accId, btn);
        return;
      }
      if (btn.dataset.openRun) {
        openRunLog(Number(btn.dataset.openRun), false).catch((e) => showToast(e.message, true));
        return;
      }
      if (btn.dataset.selectRun) {
        openRunLog(Number(btn.dataset.selectRun), true).catch((e) => showToast(e.message, true));
        return;
      }
      if (btn.dataset.accRefresh) {
        await withBusyButton(btn, "续期中...", async () => {
          try {
            const res = await api("/api/accounts/" + encodeURIComponent(btn.dataset.accRefresh) + "/refresh", { method: "POST", body: {} });
            showToast(res.message || "令牌已续期");
            await loadOverview(false);
          } catch (e) {
            showToast(e.message, true);
          }
        });
        return;
      }
      if (btn.dataset.accToggle) {
        const nextEnabled = btn.dataset.curEnabled !== "1";
        await withBusyButton(btn, nextEnabled ? "启用中..." : "暂停中...", async () => {
          try {
            await api("/api/accounts/" + encodeURIComponent(btn.dataset.accToggle), {
              method: "PATCH",
              body: { enabled: nextEnabled },
            });
            showToast(nextEnabled ? "账号已启用" : "账号已暂停");
            await loadOverview(false);
          } catch (e) {
            showToast(e.message, true);
          }
        });
        return;
      }
      if (btn.dataset.accRemark) {
        openRemarkModal(btn.dataset.accRemark, btn.dataset.accMasked || "", btn.dataset.curRemark || "");
        return;
      }
      if (btn.dataset.accDelete) {
        const accId = btn.dataset.accDelete;
        const masked = btn.dataset.accMasked || "该账号";
        openConfirmModal({
          title: "删除托管账号",
          desc: "确认从本地保险库中永久删除账号 " + masked + " 吗？",
          extra: "删除后将立即移除该账号的全部凭据，如需恢复需重新通过短信验证码登录或重新导入。",
          confirmText: "确认删除",
          danger: true,
          onConfirm: async () => {
            await api("/api/accounts/" + encodeURIComponent(accId), { method: "DELETE" });
            showToast("账号已删除");
            await loadOverview(false);
          },
        });
      }
    });

    // 定时计划保存
    $("btn-add-schedule").onclick = () => {
      const count = document.querySelectorAll("#schedule-rows .schedule-row").length;
      if (count >= MAX_SCHEDULES) {
        showToast("最多支持配置 " + MAX_SCHEDULES + " 个定时节点", true);
        return;
      }
      appendScheduleRow({ name: "自定义节点", time: "09:00", mode: "full", enabled: true });
      refreshSchedulePreview();
    };

    $("btn-save-scheduler").onclick = async () => {
      const draft = collectScheduleDraft();
      if (draft.length > MAX_SCHEDULES) {
        showToast("最多支持配置 " + MAX_SCHEDULES + " 个定时节点", true);
        return;
      }
      const timeRe = /^([01]\d|2[0-3]):([0-5]\d)$/;
      const enabledTimes = new Set();
      for (let i = 0; i < draft.length; i++) {
        if (!timeRe.test(draft[i].time)) {
          showToast("第 " + (i + 1) + " 条计划时间无效，请选择合法的 24 小时制时间", true);
          return;
        }
        if (draft[i].enabled) {
          if (enabledTimes.has(draft[i].time)) {
            showToast("存在重复的启用时间点（" + draft[i].time + "），同一分钟仅支持配置一条启用计划", true);
            return;
          }
          enabledTimes.add(draft[i].time);
        }
      }

      await withBusyButton($("btn-save-scheduler"), "保存中...", async () => {
        try {
          const res = await api("/api/config/scheduler", {
            method: "PUT",
            body: { enabled: $("scheduler-enabled").checked, schedules: draft },
          });
          showToast(res.message || "定时计划已保存");
          if (res.scheduler) renderSchedulerForm(res.scheduler);
          await loadOverview(true);
        } catch (e) {
          showToast(e.message, true);
        }
      });
    };

    // 任务策略保存
    $("task-options-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const check = validateTaskOptions();
      if (!check.ok) {
        showToast(check.message, true);
        return;
      }
      await withBusyButton($("btn-save-task-options"), "保存中...", async () => {
        try {
          const res = await api("/api/config/task-options", {
            method: "PUT",
            body: check.payload,
          });
          showToast(res.message || "任务策略已保存");
        } catch (e) {
          showToast(e.message, true);
        }
      });
    });

    // 通知配置保存与测试
    $("notify-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const payload = { policy: $("notify-policy").value, clear_fields: [] };
      document.querySelectorAll("[data-notify-input]").forEach((el) => {
        const val = el.value.trim();
        if (val) payload[el.dataset.notifyInput] = val;
      });
      document.querySelectorAll("[data-notify-clear]").forEach((el) => {
        if (el.checked) payload.clear_fields.push(el.dataset.notifyClear);
      });
      await withBusyButton($("btn-save-notify"), "保存中...", async () => {
        try {
          const res = await api("/api/config/notify", { method: "PUT", body: payload });
          showToast(res.message || "推送配置已保存");
          renderNotifyForm(res.notify || {});
          loadOverview(true).catch(() => {});
        } catch (e) {
          showToast(e.message, true);
        }
      });
    });

    $("btn-test-notify").onclick = async () => {
      const box = $("notify-test-result");
      box.classList.add("hidden");
      await withBusyButton($("btn-test-notify"), "发送测试中...", async () => {
        try {
          const res = await api("/api/notify/test", { method: "POST", body: {} });
          const lines = (res.results || []).map((x) => (x.ok ? "成功：" : "失败：") + x.channel + "（" + x.message + "）");
          box.className = "alert " + (res.ok ? "alert-ok" : "alert-danger");
          box.textContent = (res.message || "") + (lines.length ? " — " + lines.join("；") : "");
          box.classList.remove("hidden");
        } catch (e) {
          box.className = "alert alert-danger";
          box.textContent = e.message;
          box.classList.remove("hidden");
        }
      });
    };

    // 上游引擎检查与更新
    $("btn-check-engine").onclick = async () => {
      const box = $("engine-update-msg");
      box.classList.add("hidden");
      await withBusyButton($("btn-check-engine"), "检查中...", async () => {
        try {
          const res = await api("/api/engine/check-update", { method: "POST", body: {} });
          const rem = res.remote || {};
          box.className = "alert alert-ok";
          box.textContent = res.has_update
            ? "发现上游新版本：" + (rem.release_tag || rem.commit_sha) + "（" + (rem.commit_message || "") + "）"
            : "本地引擎已是上游最新提交（" + (rem.commit_sha || "") + "）";
          box.classList.remove("hidden");
        } catch (e) {
          box.className = "alert alert-danger";
          box.textContent = e.message;
          box.classList.remove("hidden");
        }
      });
    };

    $("btn-update-engine").onclick = () => {
      openConfirmModal({
        title: "安全更新上游签到引擎",
        desc: "确认从上游公开仓库拉取最新国内版签到脚本并校验替换吗？",
        extra: "更新前会自动执行语法编译与关键入口双重门禁校验，失败将保留原版本并自动回滚。",
        confirmText: "确认拉取更新",
        tone: "info",
        onConfirm: async () => {
          const box = $("engine-update-msg");
          box.classList.add("hidden");
          try {
            const res = await api("/api/engine/update", { method: "POST", body: {} });
            box.className = "alert alert-ok";
            box.textContent = res.message || "更新成功";
            box.classList.remove("hidden");
            if (res.engine) renderEngineInfo(res.engine);
            showToast(res.message || "引擎更新成功");
            loadOverview(true).catch(() => {});
          } catch (e) {
            box.className = "alert alert-danger";
            box.textContent = e.message;
            box.classList.remove("hidden");
            throw e;
          }
        },
      });
    };

    // 修改密码
    $("password-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const op = $("pwd-old").value;
      const np = $("pwd-new").value;
      const cp = $("pwd-confirm").value;
      if (!op) {
        showToast("请输入当前密码", true);
        $("pwd-old").focus();
        return;
      }
      if (np.length < 8) {
        showToast("新密码长度至少需要 8 位", true);
        $("pwd-new").focus();
        return;
      }
      if (np === op) {
        showToast("新密码不能与当前密码相同", true);
        $("pwd-new").focus();
        return;
      }
      if (np !== cp) {
        showToast("两次输入的新密码不一致", true);
        $("pwd-confirm").focus();
        return;
      }
      await withBusyButton($("btn-save-password"), "更新密码中...", async () => {
        try {
          await api("/api/auth/password", {
            method: "POST",
            body: { old_password: op, new_password: np },
          });
          $("pwd-old").value = "";
          $("pwd-new").value = "";
          $("pwd-confirm").value = "";
          enterLoginView("密码修改成功，请使用新密码重新登录");
        } catch (e) {
          showToast(e.message, true);
        }
      });
    });

    // 复制全文日志（含纯 HTTP 降级支持）
    $("btn-copy-log").onclick = async () => {
      const text = state.liveLines.join("\n");
      if (!text) {
        showToast("当前没有可复制的日志", true);
        return;
      }
      try {
        await copyTextSafe(text);
        showToast("已复制完整运行日志（共 " + state.liveLines.length + " 行）");
      } catch (_) {
        showToast("浏览器限制了剪贴板权限，请手动选中复制", true);
      }
    };
  }

  async function boot() {
    initTheme();
    bindEvents();
    try {
      const st = await api("/api/auth/status");
      if (st.authenticated) {
        enterAppView();
      } else {
        enterLoginView("");
      }
    } catch (e) {
      enterLoginView(e.message);
    }
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
