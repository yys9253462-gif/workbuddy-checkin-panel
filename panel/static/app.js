/* WorkBuddy 自动签到管理面板 · 精密交互与视觉增强脚本（零外部依赖） */
(function () {
  "use strict";

  const PAGE_META = {
    overview: ["总览仪表盘", "多账号资产全景、北京时间调度轨道与最新执行流水"],
    accounts: ["账号与凭据", "在线短信验证码接入、单账号续期、启用暂停与批量导入"],
    schedule: ["定时与策略", "可视化 24 小时北京时间节点编排与任务策略调优"],
    logs: ["执行日志", "语法高亮脱敏日志终端、按级别筛选与运行中实时追踪"],
    system: ["推送与系统", "多通道故障通知、上游国内版引擎更新与访问安全"],
  };

  const TAB_ORDER = ["overview", "accounts", "schedule", "logs", "system"];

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
    liveOffset: 0,
    liveLines: [],
    logFilter: "all",
    logSearch: "",
    liveTimer: null,
    overviewTimer: null,
    clockTimer: null,
    smsCountdown: 0,
    smsTimer: null,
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
    const node = document.createElement("div");
    node.className = "toast " + (isError ? "err" : "ok");
    node.innerHTML = '<span class="toast-dot"></span><span>' + escapeHtml(msg) + "</span>";
    root.appendChild(node);
    setTimeout(() => node.remove(), 3600);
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

  // ---------------- 接口请求封装 ----------------

  async function api(url, opts) {
    const options = Object.assign({ method: "GET", credentials: "same-origin" }, opts || {});
    const headers = Object.assign({ "X-Requested-With": "fetch" }, options.headers || {});
    if (options.body && typeof options.body === "object") {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(options.body);
    }
    options.headers = headers;
    const resp = await fetch(url, options);
    let data = {};
    try {
      data = await resp.json();
    } catch (_) {
      data = { ok: false, message: "服务端返回了无法解析的响应" };
    }
    if (resp.status === 401 && url !== "/api/auth/login") {
      enterLoginView("登录态已过期，请重新输入管理员密码");
      throw new Error(data.message || "未登录");
    }
    if (!resp.ok || data.ok === false) {
      throw new Error(data.message || ("请求失败（状态码 " + resp.status + "）"));
    }
    return data;
  }

  function enterLoginView(errMsg) {
    stopTimers();
    $("app-view").classList.add("hidden");
    $("login-view").classList.remove("hidden");
    const errBox = $("login-error");
    if (errMsg) {
      errBox.textContent = errMsg;
      errBox.classList.remove("hidden");
    } else {
      errBox.classList.add("hidden");
    }
    $("login-password").value = "";
    $("login-password").focus();
  }

  function enterAppView() {
    $("login-view").classList.add("hidden");
    $("app-view").classList.remove("hidden");
    startClock();
    startOverviewPolling();
    switchTab(state.tab);
  }

  function stopTimers() {
    if (state.liveTimer) { clearInterval(state.liveTimer); state.liveTimer = null; }
    if (state.overviewTimer) { clearInterval(state.overviewTimer); state.overviewTimer = null; }
    if (state.clockTimer) { clearInterval(state.clockTimer); state.clockTimer = null; }
  }

  function startClock() {
    const tick = () => {
      const p = getBeijingDateParts();
      const el = $("live-beijing-clock");
      if (el) el.textContent = p.text;
    };
    tick();
    if (state.clockTimer) clearInterval(state.clockTimer);
    state.clockTimer = setInterval(tick, 1000);
  }

  function startOverviewPolling() {
    if (state.overviewTimer) clearInterval(state.overviewTimer);
    state.overviewTimer = setInterval(() => {
      if (state.tab === "overview" || state.tab === "accounts") {
        loadOverview(true).catch(() => {});
      }
    }, 8000);
  }

  function switchTab(tabName) {
    state.tab = tabName;
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("hidden", panel.id !== "tab-" + tabName);
    });
    const meta = PAGE_META[tabName] || ["自动签到面板", ""];
    $("page-title").textContent = meta[0];
    $("page-subtitle").textContent = meta[1];

    if (tabName === "overview" || tabName === "accounts") {
      loadOverview(false).catch((e) => showToast(e.message, true));
    } else if (tabName === "schedule" || tabName === "system") {
      Promise.all([loadConfig(), loadOverview(true)]).catch((e) => showToast(e.message, true));
    } else if (tabName === "logs") {
      loadRunsList().catch((e) => showToast(e.message, true));
    }
  }

  // ---------------- 24 小时调度轨道渲染 ----------------

  function renderDayTimeline(containerId, schedules) {
    const el = $(containerId);
    if (!el) return;
    const nowPct = (getBeijingDateParts().minuteOfDay / 1440) * 100;
    const items = Array.isArray(schedules) ? schedules : [];

    const pinsHtml = items
      .map((s) => {
        const parts = String(s.time || "").split(":");
        if (parts.length !== 2) return "";
        const mins = Number(parts[0]) * 60 + Number(parts[1]);
        if (!Number.isFinite(mins)) return "";
        const pct = Math.max(2, Math.min(98, (mins / 1440) * 100));
        const disCls = s.enabled === false ? " disabled" : "";
        const title = escapeHtml((s.name || "定时") + " " + s.time + "（" + (MODE_LABEL[s.mode] || s.mode) + "）");
        return (
          '<div class="tl-pin' + disCls + '" style="left:' + pct.toFixed(2) + '%" title="' + title + '">' +
          '  <span class="tl-pin-tag">' + escapeHtml(s.time) + "</span>" +
          "</div>"
        );
      })
      .join("");

    // 夜猫子窗口：00:00–08:00（0%..33.33%）与 23:00–24:00（95.83%..100%）
    el.innerHTML =
      '<div class="tl-rail">' +
      '  <div class="tl-night-band" style="left:0;width:33.33%" title="夜猫子窗口 00:00–08:00"></div>' +
      '  <div class="tl-night-band" style="left:95.83%;width:4.17%" title="夜猫子窗口 23:00–24:00"></div>' +
      '  <div class="tl-now-needle" style="left:' + nowPct.toFixed(2) + '%"></div>' +
      pinsHtml +
      "</div>" +
      '<div class="tl-ticks"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>';
  }

  // ---------------- 总览与账号渲染 ----------------

  async function loadOverview(silent) {
    const data = await api("/api/overview");
    state.overview = data;
    renderTopActiveBanner(data.active_run);
    renderSidebarInfo(data);
    renderOverviewStats(data);
    renderDayTimeline("overview-timeline", (data.scheduler && data.scheduler.schedules) || []);
    renderOverviewAccounts(data.accounts || []);
    renderOverviewRuns(data.recent_runs || []);
    renderAccountsManage(data.accounts || []);
    renderEngineInfo(data.engine || {});
    if (!silent && data.active_run && data.active_run.running) {
      $("btn-banner-log").onclick = () => openRunLog(data.active_run.run_id);
    }
  }

  function renderTopActiveBanner(active) {
    const banner = $("active-run-banner");
    if (active && active.running) {
      banner.classList.remove("hidden");
      $("active-run-text").textContent =
        "任务 #" + active.run_id + "（" + (MODE_LABEL[active.mode] || active.mode) + "）运行中";
      $("btn-banner-log").onclick = () => openRunLog(active.run_id);
    } else {
      banner.classList.add("hidden");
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

  function renderOverviewStats(data) {
    const st = data.stats || {};
    const total = st.total_accounts || 0;
    const enabled = st.enabled_accounts || 0;
    const healthy = st.healthy_accounts || 0;
    const expired = st.expired_accounts || 0;

    $("stat-accounts").textContent = total + " / " + enabled;
    $("stat-accounts-sub").textContent = total ? "已启用 " + enabled + " 个自动执行账号" : "请先通过短信验证码接入账号";

    $("stat-health").textContent = healthy + " / " + total;
    const ratio = total > 0 ? Math.round((healthy / total) * 100) : 0;
    const bar = $("stat-health-bar");
    const iconBox = $("stat-health-icon");
    bar.style.width = ratio + "%";
    bar.className = "mini-progress-fill" + (expired > 0 ? " danger" : (ratio < 100 && total > 0 ? " warn" : ""));
    iconBox.className = "stat-icon " + (expired > 0 ? "stat-icon-danger" : "stat-icon-emerald");
    $("stat-health-sub").textContent =
      expired > 0
        ? "告警：有 " + expired + " 个账号凭据失效，请立即续签"
        : (total > 0 ? "凭据健康率 " + ratio + "%，状态良好" : "等待添加账号");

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

  function renderLifespanRow(label, meta, maxDays) {
    const days = meta && meta.days_left != null ? Number(meta.days_left) : null;
    const expired = Boolean(meta && meta.expired);
    let pct = 0;
    let cls = "";
    let text = "未知";
    if (days != null) {
      if (expired || days <= 0) {
        pct = 4;
        cls = "danger";
        text = "已过期";
      } else {
        pct = Math.max(6, Math.min(100, Math.round((days / maxDays) * 100)));
        text = "剩 " + days + " 天";
        if (days <= 5) cls = "warn";
      }
    }
    return (
      '<div class="lifespan-row">' +
      '  <span class="lifespan-k">' + label + "</span>" +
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
        '<div class="empty-box">还没有托管任何国内版账号，点击右上角「短信登录 / 添加账号」即可通过短信验证码一键接入。</div>';
      return;
    }

    grid.innerHTML = accounts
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

        return (
          '<article class="account-card' + (acc.health === "expired" ? " is-expired" : "") + '">' +
          '  <div class="account-card-head">' +
          '    <div class="account-identity">' +
          '      <div class="account-avatar ' + escapeHtml(acc.health) + '">' + escapeHtml(avatarTxt) + "</div>" +
          "      <div>" +
          '        <div class="account-phone">' + escapeHtml(acc.masked_phone) + "</div>" +
          '        <div class="account-remark">' + escapeHtml(acc.remark || "未设备注") + "</div>" +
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
          renderLifespanRow("访问令牌", acc.at_meta, 28) +
          renderLifespanRow("刷新令牌", acc.rt_meta, 30) +
          "  </div>" +
          '  <div class="account-card-foot">' +
          '    <span class="account-meta-line">' + escapeHtml(acc.last_message || "尚未执行") + "</span>" +
          '    <div class="btn-group">' +
          '      <button class="btn btn-xs btn-primary" data-acc-run="full" data-acc-id="' + escapeHtml(acc.id) + '">签到</button>' +
          '      <button class="btn btn-xs btn-secondary" data-acc-run="query" data-acc-id="' + escapeHtml(acc.id) + '">查资产</button>' +
          '      <button class="btn btn-xs btn-ghost" data-acc-refresh="' + escapeHtml(acc.id) + '">续期</button>' +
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
        return (
          "<tr>" +
          "<td>#" + r.id + "</td>" +
          "<td>" + escapeHtml(r.started_at) + "</td>" +
          "<td>" + escapeHtml(TRIGGER_LABEL[r.trigger_type] || r.trigger_type) + "</td>" +
          "<td>" + escapeHtml(MODE_LABEL[r.mode] || r.mode) + "</td>" +
          "<td>" + escapeHtml(r.target_masked) + "</td>" +
          '<td><span class="badge ' + sm[1] + '">' + escapeHtml(sm[0]) + "</span> " +
          '<span class="muted">(' + r.ok_accounts + "/" + r.total_accounts + ")</span></td>" +
          "<td>" + escapeHtml(formatDuration(r.duration_sec)) + "</td>" +
          '<td><button class="btn btn-xs btn-ghost" data-open-run="' + r.id + '">查看</button></td>' +
          "</tr>"
        );
      })
      .join("");
  }

  function renderAccountsManage(accounts) {
    const wrap = $("accounts-manage-list");
    if (!accounts.length) {
      wrap.innerHTML = '<div class="empty-box">当前账号保险库为空，请使用「短信验证码登录添加」或「批量粘贴导入」加入账号。</div>';
      return;
    }
    wrap.innerHTML = accounts
      .map((acc) => {
        const badgeCls = HEALTH_BADGE[acc.health] || "badge-muted";
        const atExp = (acc.at_meta && acc.at_meta.exp_str) || "未知";
        const rtExp = (acc.rt_meta && acc.rt_meta.exp_str) || "未知";
        const iss = (acc.at_meta && acc.at_meta.iss) || "未知签发域";
        const avatarTxt = (acc.masked_phone || "??").slice(-2);
        return (
          '<div class="account-manage-row">' +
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
          '    <button class="btn btn-xs btn-primary" data-acc-run="full" data-acc-id="' + escapeHtml(acc.id) + '">立即签到</button>' +
          '    <button class="btn btn-xs btn-secondary" data-acc-refresh="' + escapeHtml(acc.id) + '">立即续期</button>' +
          '    <button class="btn btn-xs btn-ghost" data-acc-remark="' + escapeHtml(acc.id) + '" data-cur-remark="' + escapeHtml(acc.remark || "") + '">改备注</button>' +
          '    <button class="btn btn-xs btn-ghost" data-acc-toggle="' + escapeHtml(acc.id) + '" data-cur-enabled="' + (acc.enabled ? "1" : "0") + '">' +
          (acc.enabled ? "暂停" : "启用") + "</button>" +
          '    <button class="btn btn-xs btn-danger" data-acc-delete="' + escapeHtml(acc.id) + '" data-acc-masked="' + escapeHtml(acc.masked_phone) + '">删除</button>' +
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

  function refreshSchedulePreview() {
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

  // ---------------- 语法高亮终端日志渲染 ----------------

  function classifyLogLine(line) {
    if (/❌|失败|凭据失效|HTTP\s*401|HTTP\s*403|异常|revoked|not active/i.test(line)) return "is-err";
    if (/⚠️|警告|未完成|即将到期|跳过/.test(line)) return "is-warn";
    if (/✅|全部完成|已续期|已自动续期|成功/.test(line)) return "is-ok";
    if (/📊|👤|💰|🌱|══|╭─/.test(line)) return "is-head";
    return "";
  }

  function renderLogConsole(stickBottom) {
    const el = $("log-viewer-console");
    if (!state.liveLines.length) {
      el.innerHTML = '<div class="log-empty">等待日志输出或请选择左侧记录...</div>';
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
        '  <span class="log-txt">' + escapeHtml(text) + "</span>" +
        "</div>"
      );
    }

    if (!rows.length) {
      el.innerHTML = '<div class="log-empty">当前筛选条件下没有匹配的日志行。</div>';
      return;
    }
    el.innerHTML = rows.join("");
    if (stickBottom) {
      el.scrollTop = el.scrollHeight;
    }
  }

  async function loadRunsList() {
    const res = await api("/api/runs?limit=50");
    state.runs = res.runs || [];
    renderTopActiveBanner(res.active_run);
    const list = $("runs-sidebar-list");
    if (!state.runs.length) {
      list.innerHTML = '<div class="muted" style="font-size:12.5px">暂无运行记录。</div>';
      return;
    }
    list.innerHTML = state.runs
      .map((r) => {
        const sm = STATUS_META[r.status] || [r.status, "badge-muted"];
        const isAct = Number(state.selectedRunId) === Number(r.id);
        return (
          '<button type="button" class="run-item' + (isAct ? " active" : "") + '" data-select-run="' + r.id + '">' +
          '  <div class="run-item-top"><strong>#' + r.id + " · " + escapeHtml(MODE_LABEL[r.mode] || r.mode) + "</strong>" +
          '  <span class="badge ' + sm[1] + '">' + escapeHtml(sm[0]) + "</span></div>" +
          '  <div class="account-meta-line">' + escapeHtml(r.started_at) + " · " + escapeHtml(TRIGGER_LABEL[r.trigger_type] || r.trigger_type) + "</div>" +
          '  <div class="account-meta-line">' + escapeHtml(r.target_masked) + " · 成功 " + r.ok_accounts + "/" + r.total_accounts + " · " + escapeHtml(formatDuration(r.duration_sec)) + "</div>" +
          "</button>"
        );
      })
      .join("");

    if (!state.selectedRunId && state.runs.length > 0) {
      await openRunLog(state.runs[0].id, true);
    }
  }

  async function openRunLog(runId, stayOnCurrentTab) {
    if (!stayOnCurrentTab && state.tab !== "logs") {
      state.selectedRunId = runId;
      switchTab("logs");
      return;
    }
    state.selectedRunId = Number(runId);
    state.liveOffset = 0;
    state.liveLines = [];
    if (state.liveTimer) { clearInterval(state.liveTimer); state.liveTimer = null; }
    document.querySelectorAll(".run-item").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.selectRun) === state.selectedRunId);
    });
    await pollSelectedRun();
  }

  async function pollSelectedRun() {
    if (!state.selectedRunId) return;
    const res = await api("/api/runs/" + state.selectedRunId + "/live?offset=" + state.liveOffset);
    if (Array.isArray(res.lines) && res.lines.length) {
      state.liveLines = state.liveLines.concat(res.lines);
      state.liveOffset = res.next_offset;
    }
    renderLogConsole(Boolean(res.running));
    if (!res.running) {
      const con = $("log-viewer-console");
      if (con) con.scrollTop = 0;
    }

    if (res.running) {
      $("log-viewer-title").textContent = "任务 #" + state.selectedRunId + " · 实时输出中";
      const m = res.meta || {};
      $("log-viewer-meta").textContent =
        "模式：" + (MODE_LABEL[m.mode] || m.mode || "") + " ｜ 启动于：" + (m.started_at || "");
      $("btn-log-stop").classList.remove("hidden");
      if (!state.liveTimer) {
        state.liveTimer = setInterval(() => {
          pollSelectedRun().catch(() => {});
        }, 1400);
      }
    } else {
      $("btn-log-stop").classList.add("hidden");
      if (state.liveTimer) { clearInterval(state.liveTimer); state.liveTimer = null; }
      const run = res.run || {};
      const sm = STATUS_META[run.status] || [run.status || "已结束", "badge-muted"];
      $("log-viewer-title").textContent = "任务 #" + state.selectedRunId + " · " + sm[0];
      $("log-viewer-meta").textContent =
        "开始：" + (run.started_at || "-") +
        " ｜ 结束：" + (run.finished_at || "-") +
        " ｜ 耗时：" + formatDuration(run.duration_sec) +
        " ｜ 成功：" + (run.ok_accounts || 0) + "/" + (run.total_accounts || 0);
      loadOverview(true).catch(() => {});
      loadRunsList().catch(() => {});
    }
  }

  // ---------------- 动作与事件绑定 ----------------

  async function triggerRun(mode, targetAccount) {
    try {
      const res = await api("/api/runs/start", {
        method: "POST",
        body: { mode: mode, target_account: targetAccount || "" },
      });
      showToast(res.message || "任务已启动");
      state.selectedRunId = res.run_id;
      switchTab("logs");
      await loadRunsList();
      await openRunLog(res.run_id, true);
    } catch (e) {
      showToast(e.message, true);
    }
  }

  async function stopActiveRun() {
    try {
      const res = await api("/api/runs/stop", { method: "POST", body: {} });
      showToast(res.message || "已发送中止信号");
      loadOverview(true).catch(() => {});
    } catch (e) {
      showToast(e.message, true);
    }
  }

  function openModal(id) { $(id).classList.remove("hidden"); }
  function closeModal(id) { $(id).classList.add("hidden"); }
  function closeAllModals() {
    document.querySelectorAll(".modal-backdrop").forEach((m) => m.classList.add("hidden"));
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
        clearInterval(state.smsTimer);
        state.smsTimer = null;
        btn.disabled = false;
        btn.textContent = "发送验证码";
      } else {
        btn.textContent = state.smsCountdown + " 秒后重试";
      }
    }, 1000);
  }

  function bindEvents() {
    $("btn-theme-toggle").onclick = toggleTheme;
    $("btn-login-theme").onclick = toggleTheme;

    $("btn-toggle-pwd").onclick = () => {
      const inp = $("login-password");
      inp.type = inp.type === "password" ? "text" : "password";
    };

    $("login-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const btn = $("login-submit");
      const errBox = $("login-error");
      errBox.classList.add("hidden");
      btn.disabled = true;
      try {
        await api("/api/auth/login", {
          method: "POST",
          body: { password: $("login-password").value },
        });
        showToast("已进入自动签到控制台");
        enterAppView();
      } catch (e) {
        errBox.textContent = e.message;
        errBox.classList.remove("hidden");
      } finally {
        btn.disabled = false;
      }
    });

    $("btn-logout").onclick = async () => {
      try { await api("/api/auth/logout", { method: "POST", body: {} }); } catch (_) {}
      enterLoginView("");
    };

    $("btn-logout-all").onclick = async () => {
      if (!window.confirm("确认立即注销所有在线终端的登录状态？")) return;
      try {
        await api("/api/auth/logout-all", { method: "POST", body: {} });
        enterLoginView("已注销全部在线会话，请重新登录");
      } catch (e) {
        showToast(e.message, true);
      }
    };

    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.onclick = () => switchTab(btn.dataset.tab);
    });

    $("btn-refresh-view").onclick = () => switchTab(state.tab);
    $("btn-banner-stop").onclick = stopActiveRun;
    $("btn-log-stop").onclick = stopActiveRun;
    $("btn-goto-schedule").onclick = () => switchTab("schedule");
    $("btn-goto-add-account").onclick = () => {
      switchTab("accounts");
      openModal("modal-sms");
    };
    $("btn-goto-logs").onclick = () => switchTab("logs");
    $("btn-reload-runs").onclick = () => loadRunsList().catch((e) => showToast(e.message, true));

    document.querySelectorAll("[data-quick-run]").forEach((btn) => {
      btn.onclick = () => triggerRun(btn.dataset.quickRun, "");
    });

    $("btn-open-sms-modal").onclick = () => {
      $("sms-feedback").classList.add("hidden");
      openModal("modal-sms");
    };
    $("btn-open-import-modal").onclick = () => {
      $("import-feedback").classList.add("hidden");
      openModal("modal-import");
    };

    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.onclick = () => closeModal(btn.dataset.closeModal);
    });
    document.querySelectorAll(".modal-backdrop").forEach((bd) => {
      bd.addEventListener("click", (ev) => {
        if (ev.target === bd) bd.classList.add("hidden");
      });
    });

    // 键盘快捷键（输入框内不触发）
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        closeAllModals();
        return;
      }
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

    // 终端日志过滤与搜索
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

    // 通知策略分段切换
    document.querySelectorAll("#notify-policy-segment .policy-opt").forEach((btn) => {
      btn.onclick = () => setNotifyPolicyUI(btn.dataset.policy);
    });

    // 短信发码与登录
    $("btn-send-sms").onclick = async () => {
      const phone = $("sms-phone").value.trim();
      const fb = $("sms-feedback");
      fb.classList.add("hidden");
      if (!phone) {
        fb.className = "alert alert-danger";
        fb.textContent = "请先填写国内版手机号";
        fb.classList.remove("hidden");
        return;
      }
      $("btn-send-sms").disabled = true;
      try {
        const res = await api("/api/accounts/sms/send", { method: "POST", body: { phone: phone } });
        fb.className = "alert alert-ok";
        fb.textContent = res.message || "验证码已发送";
        fb.classList.remove("hidden");
        startSmsCooldown(60);
      } catch (e) {
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
        $("btn-send-sms").disabled = false;
      }
    };

    $("sms-login-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fb = $("sms-feedback");
      const btn = $("btn-sms-submit");
      fb.classList.add("hidden");
      btn.disabled = true;
      try {
        const res = await api("/api/accounts/sms/login", {
          method: "POST",
          body: {
            phone: $("sms-phone").value.trim(),
            sms_code: $("sms-code").value.trim(),
            remark: $("sms-remark").value.trim(),
            verify_refresh: $("sms-verify-refresh").checked,
          },
        });
        showToast(res.message || "账号已保存");
        $("sms-code").value = "";
        closeModal("modal-sms");
        await loadOverview(false);
      } catch (e) {
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
      } finally {
        btn.disabled = false;
      }
    });

    $("import-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const fb = $("import-feedback");
      fb.classList.add("hidden");
      try {
        const res = await api("/api/accounts/import", {
          method: "POST",
          body: {
            raw_text: $("import-raw").value,
            remark: $("import-remark").value.trim(),
          },
        });
        showToast(res.message || "导入成功");
        $("import-raw").value = "";
        $("import-remark").value = "";
        closeModal("modal-import");
        await loadOverview(false);
      } catch (e) {
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
      }
    });

    // 委托处理动态列表操作
    document.body.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button");
      if (!btn) return;
      if (btn.dataset.accRun) { triggerRun(btn.dataset.accRun, btn.dataset.accId); return; }
      if (btn.dataset.openRun) { openRunLog(Number(btn.dataset.openRun), false); return; }
      if (btn.dataset.selectRun) { openRunLog(Number(btn.dataset.selectRun), true); return; }
      if (btn.dataset.accRefresh) {
        btn.disabled = true;
        try {
          const res = await api("/api/accounts/" + encodeURIComponent(btn.dataset.accRefresh) + "/refresh", { method: "POST", body: {} });
          showToast(res.message || "令牌已续期");
          await loadOverview(false);
        } catch (e) {
          showToast(e.message, true);
        } finally {
          btn.disabled = false;
        }
        return;
      }
      if (btn.dataset.accToggle) {
        const nextEnabled = btn.dataset.curEnabled !== "1";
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
        return;
      }
      if (btn.dataset.accRemark) {
        const input = window.prompt("请输入新的账号备注（留空可清除）：", btn.dataset.curRemark || "");
        if (input === null) return;
        try {
          await api("/api/accounts/" + encodeURIComponent(btn.dataset.accRemark), {
            method: "PATCH",
            body: { remark: input.trim() },
          });
          showToast("备注已更新");
          await loadOverview(false);
        } catch (e) {
          showToast(e.message, true);
        }
        return;
      }
      if (btn.dataset.accDelete) {
        const masked = btn.dataset.accMasked || "该账号";
        if (!window.confirm("确认删除账号 " + masked + " 吗？删除后需重新登录方可恢复。")) return;
        try {
          await api("/api/accounts/" + encodeURIComponent(btn.dataset.accDelete), { method: "DELETE" });
          showToast("账号已删除");
          await loadOverview(false);
        } catch (e) {
          showToast(e.message, true);
        }
      }
    });

    // 定时计划保存
    $("btn-add-schedule").onclick = () => {
      appendScheduleRow({ name: "自定义节点", time: "09:00", mode: "full", enabled: true });
      refreshSchedulePreview();
    };

    $("btn-save-scheduler").onclick = async () => {
      try {
        const res = await api("/api/config/scheduler", {
          method: "PUT",
          body: { enabled: $("scheduler-enabled").checked, schedules: collectScheduleDraft() },
        });
        showToast(res.message || "定时计划已保存");
        await loadOverview(true);
      } catch (e) {
        showToast(e.message, true);
      }
    };

    // 任务策略保存
    $("task-options-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try {
        const res = await api("/api/config/task-options", {
          method: "PUT",
          body: {
            tasks: $("opt-tasks").value.trim(),
            skip_tasks: $("opt-skip-tasks").value.trim(),
            mp_gap: Number($("opt-mp-gap").value),
            action_gap: Number($("opt-action-gap").value),
            makeup_max_per_run: Number($("opt-makeup-max").value),
            run_timeout_minutes: Number($("opt-timeout").value),
            keep_runs: Number($("opt-keep-runs").value),
            activity_chat_fallback: $("opt-activity-fallback").checked,
            activity_force_chat: $("opt-activity-force").checked,
            no_desktop: $("opt-no-desktop").checked,
          },
        });
        showToast(res.message || "任务策略已保存");
      } catch (e) {
        showToast(e.message, true);
      }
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
      try {
        const res = await api("/api/config/notify", { method: "PUT", body: payload });
        showToast(res.message || "推送配置已保存");
        renderNotifyForm(res.notify || {});
      } catch (e) {
        showToast(e.message, true);
      }
    });

    $("btn-test-notify").onclick = async () => {
      const box = $("notify-test-result");
      box.classList.add("hidden");
      $("btn-test-notify").disabled = true;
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
      } finally {
        $("btn-test-notify").disabled = false;
      }
    };

    // 上游引擎检查与更新
    $("btn-check-engine").onclick = async () => {
      const box = $("engine-update-msg");
      box.classList.add("hidden");
      $("btn-check-engine").disabled = true;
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
      } finally {
        $("btn-check-engine").disabled = false;
      }
    };

    $("btn-update-engine").onclick = async () => {
      if (!window.confirm("确认从上游公开仓库拉取最新国内版签到脚本并校验替换？")) return;
      const box = $("engine-update-msg");
      box.classList.add("hidden");
      $("btn-update-engine").disabled = true;
      try {
        const res = await api("/api/engine/update", { method: "POST", body: {} });
        box.className = "alert alert-ok";
        box.textContent = res.message || "更新成功";
        box.classList.remove("hidden");
        if (res.engine) renderEngineInfo(res.engine);
      } catch (e) {
        box.className = "alert alert-danger";
        box.textContent = e.message;
        box.classList.remove("hidden");
      } finally {
        $("btn-update-engine").disabled = false;
      }
    };

    // 修改密码
    $("password-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const np = $("pwd-new").value;
      const cp = $("pwd-confirm").value;
      if (np !== cp) {
        showToast("两次输入的新密码不一致", true);
        return;
      }
      try {
        await api("/api/auth/password", {
          method: "POST",
          body: { old_password: $("pwd-old").value, new_password: np },
        });
        $("pwd-old").value = "";
        $("pwd-new").value = "";
        $("pwd-confirm").value = "";
        enterLoginView("密码修改成功，请使用新密码重新登录");
      } catch (e) {
        showToast(e.message, true);
      }
    });

    // 复制全文日志
    $("btn-copy-log").onclick = async () => {
      const text = state.liveLines.join("\n");
      if (!text) {
        showToast("当前没有可复制的日志", true);
        return;
      }
      try {
        await navigator.clipboard.writeText(text);
        showToast("已复制完整运行日志");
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
