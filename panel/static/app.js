/* WorkBuddy 自动签到管理面板 · 精密交互与视觉增强脚本（零外部依赖） */
(function () {
  "use strict";

  const PAGE_META = {
    overview: ["总览仪表盘", "多账号资产全景、北京时间调度轨道与最新执行流水"],
    accounts: ["账号与凭据", "在线短信验证码接入、单账号续期、多格式导入导出与批量管理"],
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

  const WEEKDAY_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

  // 纯矢量线性与双色调几何图标库（严禁使用表情符号充当界面图标）
  const UI_ICONS = {
    eyeOpen: '<svg class="ico ico-eye-open" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>',
    eyeOff: '<svg class="ico ico-eye-off" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.88 9.88a3 3 0 1 0 4.24 4.24"/><path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c6.5 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68"/><path d="M6.61 6.61A13.53 13.53 0 0 0 2 12s3.5 7 10 7a9.74 9.74 0 0 0 5.39-1.61"/><line x1="2" y1="2" x2="22" y2="22"/></svg>',
    sendMini: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>',
    checkCircle: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>',
    xCircle: '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
    checkMini: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>',
    xMini: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
    tag: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20.59 13.41 13.42 20.58a2 2 0 0 1-2.83 0L2 12V2h10l8.59 8.59a2 2 0 0 1 0 2.82Z"/><line x1="7" y1="7" x2="7.01" y2="7"/></svg>',
    sparkle: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>',
    key: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/></svg>',
    shield: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/><path d="m9 12 2 2 4-4"/></svg>',
    clock: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    hourglass: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 22h14"/><path d="M5 2h14"/><path d="M17 22v-4.172a2 2 0 0 0-.586-1.414L12 12l-4.414 4.414A2 2 0 0 0 7 17.828V22"/><path d="M7 2v4.172a2 2 0 0 0 .586 1.414L12 12l4.414-4.414A2 2 0 0 0 17 6.172V2"/></svg>',
    pulse: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
    globe: '<svg class="ico-mini" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10Z"/></svg>',
    chevronDown: '<svg class="notify-sub-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>',
    chTelegram: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21.5 3.5 2.7 10.8c-.8.3-.8 1.4.1 1.7l4.7 1.5 1.8 5.4c.3.8 1.3 1 1.9.4l2.7-2.6 4.8 3.5c.7.5 1.7.1 1.9-.8L22.8 4.8c.2-.9-.5-1.6-1.3-1.3Z"/><path d="m7.5 14 10.5-7.2"/></svg>',
    chWecom: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 9a2 2 0 0 1-2 2H6l-4 4V4c0-1.1.9-2 2-2h8a2 2 0 0 1 2 2v5Z"/><path d="M18 9h2a2 2 0 0 1 2 2v11l-4-4h-6a2 2 0 0 1-2-2v-1"/></svg>',
    chDingtalk: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
    chPushplus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="4" width="20" height="16" rx="2.5"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>',
    chWxpusher: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="3" width="16" height="18" rx="2.5"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>',
    chBark: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>',
    chServerchan: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="7" rx="2"/><rect x="2" y="14" width="20" height="7" rx="2"/><line x1="6" y1="6.5" x2="6.01" y2="6.5"/><line x1="6" y1="17.5" x2="6.01" y2="17.5"/></svg>',
  };

  // 分组式 7 大推送渠道结构化定义（与后端 storage.py / runner.py 契约严格锁定）
  const NOTIFY_CHANNEL_DEFS = [
    {
      key: "telegram",
      title: "Telegram 机器人（电报通知）",
      recommendTag: "面板原生直推",
      desc: "签到异常告警与每日积分连签战报直推私聊、群组超级话题或频道",
      icon: "chTelegram",
      tone: "tone-sky",
      featured: true,
      requiredKeys: ["telegram_bot_token", "telegram_chat_id"],
      allKeys: ["telegram_bot_token", "telegram_chat_id", "telegram_api_base", "telegram_proxy"],
      mainFields: [
        {
          key: "telegram_bot_token",
          label: "机器人令牌（Bot Token）",
          reqText: "必填",
          secret: true,
          toggleable: true,
          placeholder: "粘贴 @BotFather 签发的机器人令牌，如 123456:AAH...",
        },
        {
          key: "telegram_chat_id",
          label: "接收会话编号（Chat ID）",
          reqText: "必填",
          secret: false,
          toggleable: true,
          placeholder: "私聊数字 ID、-100 群组 ID 或 @频道，多个用逗号分隔",
        },
      ],
      subFields: [
        {
          key: "telegram_api_base",
          label: "自定义接口反代地址",
          reqText: "可选",
          secret: false,
          toggleable: false,
          placeholder: "如 https://tg-api.你的域名.com（免代理直连）",
        },
        {
          key: "telegram_proxy",
          label: "HTTP / SOCKS5 代理地址",
          reqText: "可选",
          secret: true,
          toggleable: true,
          placeholder: "如 http://127.0.0.1:7890 或 socks5h://127.0.0.1:1080",
        },
      ],
    },
    {
      key: "wecom",
      title: "企业微信群机器人",
      desc: "通过企微内部群 Webhook 实时推送签到状态与故障告警",
      icon: "chWecom",
      tone: "tone-sky",
      requiredKeys: ["wecom_webhook"],
      fields: [
        {
          key: "wecom_webhook",
          label: "企业微信机器人回调地址",
          reqText: "必填",
          secret: true,
          toggleable: true,
          placeholder: "填写企微群机器人完整 Webhook 回调地址",
        },
      ],
    },
    {
      key: "dingtalk",
      title: "钉钉群机器人",
      desc: "钉钉群自定义机器人回调通知，支持可选 SEC 加签安全校验",
      icon: "chDingtalk",
      tone: "tone-sky",
      requiredKeys: ["dingtalk_webhook"],
      fields: [
        {
          key: "dingtalk_webhook",
          label: "钉钉机器人回调地址",
          reqText: "必填",
          secret: true,
          toggleable: true,
          placeholder: "填写钉钉机器人 Webhook 回调地址",
        },
        {
          key: "dingtalk_secret",
          label: "钉钉机器人加签密钥",
          reqText: "可选",
          secret: true,
          toggleable: true,
          placeholder: "开启加签安全设置时填写（SEC...）",
        },
      ],
    },
    {
      key: "pushplus",
      title: "微信 PushPlus",
      desc: "免建群一对一或一对多微信公众号消息直达推送",
      icon: "chPushplus",
      tone: "tone-emerald",
      requiredKeys: ["pushplus_token"],
      fields: [
        {
          key: "pushplus_token",
          label: "PushPlus 推送令牌",
          reqText: "必填",
          secret: true,
          toggleable: true,
          placeholder: "粘贴 PushPlus 个人或群组推送令牌",
        },
      ],
    },
    {
      key: "wxpusher",
      title: "微信 WxPusher",
      desc: "应用级微信服务号实时消息投递，支持逗号分隔多接收者",
      icon: "chWxpusher",
      tone: "tone-emerald",
      requiredKeys: ["wxpusher_app_token", "wxpusher_uid"],
      fields: [
        {
          key: "wxpusher_app_token",
          label: "应用令牌（AppToken）",
          reqText: "必填",
          secret: true,
          toggleable: true,
          placeholder: "填写 AT_ 开头的应用令牌",
        },
        {
          key: "wxpusher_uid",
          label: "接收者编号（UID）",
          reqText: "必填",
          secret: false,
          toggleable: true,
          placeholder: "UID_...，多个编号可用逗号分隔",
        },
      ],
    },
    {
      key: "bark",
      title: "苹果端 Bark",
      desc: "iOS / macOS 设备系统级原生即时通知推送",
      icon: "chBark",
      tone: "tone-amber",
      requiredKeys: ["bark_url"],
      fields: [
        {
          key: "bark_url",
          label: "Bark 推送地址",
          reqText: "必填",
          secret: true,
          toggleable: true,
          placeholder: "例如：https://api.day.app/你的密钥",
        },
      ],
    },
    {
      key: "serverchan",
      title: "Server 酱",
      desc: "Turbo 版微信服务号与多通道轻量告警转发服务",
      icon: "chServerchan",
      tone: "tone-emerald",
      requiredKeys: ["serverchan_sendkey"],
      fields: [
        {
          key: "serverchan_sendkey",
          label: "SendKey 发送密钥",
          reqText: "必填",
          secret: true,
          toggleable: true,
          placeholder: "填写 SCT 开头的发送密钥",
        },
      ],
    },
  ];

  // 与后端默认三档对齐的推荐调度方案（北京时间）
  const RECOMMENDED_SCHEDULES = [
    { id: "sch-morning", name: "早间签到", time: "07:00", mode: "full", enabled: true },
    { id: "sch-noon", name: "午间补漏", time: "12:00", mode: "full", enabled: true },
    { id: "sch-night", name: "夜猫子窗口", time: "23:30", mode: "full", enabled: true },
  ];

  // 上游国内版引擎真实支持的常用子任务别名速查清单
  const TASK_ALIAS_DEFS = [
    ["checkin", "每日签到与连签奖励"],
    ["travel", "成长伙伴旅行领奖与出发"],
    ["chat_5", "AI 对话 5 次活跃任务"],
    ["lottery", "成长中心幸运抽奖"],
    ["redeem", "连续登录积分兑换"],
    ["gift", "活动礼包补偿领取"],
    ["makeup", "断签日历自动补签"],
    ["badges", "成长徽章检查与领取"],
    ["blindbox", "旅行盲盒开启"],
    ["buddy_info", "伙伴信息同步检查"],
    ["desktop", "桌面端成长指纹任务"],
  ];

  const HEALTH_PRIORITY = {
    expired: 0,
    expiring: 1,
    healthy: 2,
    paused: 3,
  };

  // 全格式凭证导出配置（与后端 CREDENTIAL_EXPORT_FORMATS 严格一致）
  const EXPORT_FORMAT_DEFS = [
    {
      id: "lines",
      name: "标准冒号行",
      ext: ".txt",
      desc: "手机号:AT:RT，上游脚本与面板通用",
      defaultRemark: false,
      allowRemark: true,
    },
    {
      id: "env",
      name: "环境变量单行",
      ext: ".env",
      desc: "单行 @ 拼接，适配上游环境变量",
      defaultRemark: false,
      allowRemark: false,
    },
    {
      id: "json",
      name: "完整备份 JSON",
      ext: ".json",
      desc: "跨机无损迁移首选，含备注与启停状态",
      defaultRemark: true,
      allowRemark: true,
    },
    {
      id: "vault",
      name: "上游引擎字典",
      ext: ".json",
      desc: "兼容 wb_refresh_tokens.json 字典结构",
      defaultRemark: true,
      allowRemark: true,
    },
    {
      id: "csv",
      name: "Excel 表格 CSV",
      ext: ".csv",
      desc: "带 UTF-8 签名，Excel 打开中文不乱码",
      defaultRemark: true,
      allowRemark: true,
    },
    {
      id: "tsv",
      name: "制表符 TSV",
      ext: ".tsv",
      desc: "Tab 分列，适合直接粘贴到在线表格",
      defaultRemark: true,
      allowRemark: true,
    },
    {
      id: "dash4",
      name: "四横杠分隔",
      ext: ".txt",
      desc: "手机号----AT----RT----备注 通用格式",
      defaultRemark: true,
      allowRemark: true,
    },
    {
      id: "pipe",
      name: "竖线分隔",
      ext: ".txt",
      desc: "手机号|AT|RT|备注 简洁脚本格式",
      defaultRemark: true,
      allowRemark: true,
    },
    {
      id: "yaml",
      name: "结构化 YAML",
      ext: ".yaml",
      desc: "易读易审阅的清单配置，保留备注状态",
      defaultRemark: true,
      allowRemark: true,
    },
  ];

  const MAX_IMPORT_FILE_BYTES = Math.floor(1.8 * 1024 * 1024);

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
    logSearchDebounce: null,
    overviewAccountFilter: "all",
    accountFilter: "all",
    accountSearch: "",
    accountSort: "priority",
    selectedAccountIds: new Set(),
    batchBusy: false,
    importFilename: "",
    exportScope: "all",
    exportFormat: "lines",
    trendItems: [],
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
    notifyBusy: false,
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

  function normalizeCnPhone(rawPhone) {
    const raw = String(rawPhone || "").trim().replace(/[\s\-()]+/g, "");
    if (!raw) return "";
    const prefixes = ["+86", "0086", "86"];
    for (let i = 0; i < prefixes.length; i++) {
      const p = prefixes[i];
      if (raw.startsWith(p)) {
        const rest = raw.slice(p.length);
        if (/^1\d{10}$/.test(rest)) return rest;
      }
    }
    return raw;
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
    const dateText = pad(bj.getMonth() + 1) + "月" + pad(bj.getDate()) + "日 · " + WEEKDAY_CN[bj.getDay()];
    return {
      hh,
      mm,
      ss,
      text: pad(hh) + ":" + pad(mm) + ":" + pad(ss),
      dateText,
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

  function setModalBusy(busy) {
    state.modalBusy = Boolean(busy);
    if (!state.activeModalId) return;
    const modal = $(state.activeModalId);
    if (!modal) return;
    modal.querySelectorAll(".btn-close, [data-close-modal]").forEach((btn) => {
      btn.disabled = state.modalBusy;
    });
  }

  function openModal(id, focusEl) {
    if (state.modalBusy) return;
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
    modal.querySelectorAll(".btn-close, [data-close-modal]").forEach((btn) => {
      btn.disabled = false;
    });

    const target =
      focusEl ||
      getFocusableIn(modal).find((el) => !el.classList.contains("btn-close")) ||
      modal.querySelector(".btn-close") ||
      modal.querySelector(".modal-card");
    if (target && typeof target.focus === "function") {
      requestAnimationFrame(() => target.focus());
    }
  }

  function closeModal(id, force) {
    if (state.modalBusy && !force) return;
    const targetId = id || state.activeModalId;
    if (!targetId) return;
    const modal = $(targetId);
    if (modal) {
      modal.classList.add("hidden");
      modal.querySelectorAll(".btn-close, [data-close-modal]").forEach((btn) => {
        btn.disabled = false;
      });
    }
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
    document.querySelectorAll(".modal-backdrop").forEach((m) => {
      m.classList.add("hidden");
      m.querySelectorAll(".btn-close, [data-close-modal]").forEach((btn) => {
        btn.disabled = false;
      });
    });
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
    if (!list.length) {
      // 提交中全部控件禁用时，将焦点牢牢锁在弹窗卡片容器内防止逃逸到背景页
      ev.preventDefault();
      const card = modal.querySelector(".modal-card");
      if (card && typeof card.focus === "function") card.focus();
      return;
    }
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
    if (state.modalBusy) return;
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
    if (state.modalBusy) return;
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

  async function apiDownload(url, body, fallbackFilename) {
    let resp;
    try {
      resp = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "X-Requested-With": "fetch",
          "Content-Type": "application/json",
        },
        body: JSON.stringify(body || {}),
      });
    } catch (_) {
      throw new Error("无法连接到面板服务，请检查网络或确认服务是否正在重启");
    }
    if (resp.status === 401) {
      enterLoginView("登录态已过期，请重新输入管理员密码");
      const err = new Error("未登录");
      err.status = 401;
      throw err;
    }
    if (!resp.ok) {
      let msg = "导出失败（状态码 " + resp.status + "）";
      try {
        const errData = await resp.json();
        if (errData && errData.message) msg = errData.message;
      } catch (_) {
        // 忽略非 JSON 错误体
      }
      const err = new Error(msg);
      err.status = resp.status;
      throw err;
    }
    const cd = resp.headers.get("Content-Disposition") || "";
    const match = cd.match(/filename="?([^";\r\n]+)"?/i);
    const filename = (match && match[1]) ? match[1] : (fallbackFilename || "workbuddy-accounts.txt");
    const blob = await resp.blob();
    const objUrl = URL.createObjectURL(blob);
    try {
      const a = document.createElement("a");
      a.href = objUrl;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
    } finally {
      setTimeout(() => URL.revokeObjectURL(objUrl), 1500);
    }
    return filename;
  }

  function enterLoginView(errMsg) {
    closeAllModals(true);
    stopTimers();
    state.modalBusy = false;
    state.batchBusy = false;
    state.selectedAccountIds.clear();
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
    if (state.logSearchDebounce) { clearTimeout(state.logSearchDebounce); state.logSearchDebounce = null; }
    resetSmsTimer();
  }

  function startClock() {
    const tick = () => {
      const p = getBeijingDateParts();
      const el = $("live-beijing-clock");
      if (el) el.textContent = p.text;
      const dateEl = $("live-beijing-date");
      if (dateEl && dateEl.textContent !== p.dateText) dateEl.textContent = p.dateText;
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

  function shouldPauseBackgroundOverviewPoll() {
    if (document.hidden) return true;
    if ($("app-view").classList.contains("hidden")) return true;
    // 打开任意弹窗时暂停后台刷新，防止干扰操作
    if (state.activeModalId) return true;
    // 在账号页勾选批量操作、执行批量请求或搜索输入时跳过静默刷新，避免重建列表打断交互
    if (state.tab === "accounts") {
      if (state.selectedAccountIds.size > 0 || state.batchBusy) return true;
      const activeEl = document.activeElement;
      if (activeEl === $("account-search-input") || activeEl === $("account-sort-select")) return true;
    }
    return false;
  }

  function startOverviewPolling() {
    if (state.overviewTimer) clearInterval(state.overviewTimer);
    state.overviewTimer = setInterval(() => {
      if (shouldPauseBackgroundOverviewPoll()) return;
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

    // 过滤有效节点并按时间排序，采用三轨道贪心避让算法防密集叠压与边缘裁切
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

    const laneRight = [-999, -999, -999];
    let maxLaneUsed = 0;
    const tagHalfWidth = 6.2;
    const minGap = 1.4;

    const pinsHtml = parsed
      .map((entry) => {
        const s = entry.item;
        const pct = entry.pct;
        const alignCls = pct <= 9 ? " align-left" : (pct >= 91 ? " align-right" : "");
        const leftEdge = alignCls === " align-left" ? pct : (alignCls === " align-right" ? pct - tagHalfWidth * 2 : pct - tagHalfWidth);
        const rightEdge = alignCls === " align-left" ? pct + tagHalfWidth * 2 : (alignCls === " align-right" ? pct : pct + tagHalfWidth);

        let chosenLane = -1;
        for (let lane = 0; lane < laneRight.length; lane++) {
          if (leftEdge >= laneRight[lane] + minGap) {
            chosenLane = lane;
            break;
          }
        }
        if (chosenLane === -1) {
          // 极端密集时挑选最远（冲突最小）的轨道
          chosenLane = 0;
          for (let lane = 1; lane < laneRight.length; lane++) {
            if (laneRight[lane] < laneRight[chosenLane]) chosenLane = lane;
          }
        }
        laneRight[chosenLane] = Math.max(laneRight[chosenLane], rightEdge);
        if (chosenLane > maxLaneUsed) maxLaneUsed = chosenLane;

        const disCls = s.enabled === false ? " disabled" : "";
        const lanePinCls = chosenLane === 1 ? " lane-1 is-staggered" : (chosenLane >= 2 ? " lane-2" : "");
        const laneTagCls = chosenLane === 1 ? " lane-1 is-staggered" : (chosenLane >= 2 ? " lane-2" : "");
        const title = escapeHtml((s.name || "定时") + " " + s.time + "（" + (MODE_LABEL[s.mode] || s.mode) + "）");
        return (
          '<div class="tl-pin' + disCls + lanePinCls + '" style="left:' + pct.toFixed(2) + '%" title="' + title + '">' +
          '  <span class="tl-pin-tag' + alignCls + laneTagCls + '">' + escapeHtml(s.time) + "</span>" +
          "</div>"
        );
      })
      .join("");

    el.classList.remove("tl-lanes-1", "tl-lanes-2", "tl-lanes-3");
    el.classList.add("tl-lanes-" + (maxLaneUsed + 1));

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

  // ---------------- 近 7 天签到执行趋势微柱图 ----------------

  function getBeijingDateKey(offsetDays) {
    const now = new Date();
    const utcMs = now.getTime() + now.getTimezoneOffset() * 60000;
    const bj = new Date(utcMs + 8 * 3600000 + (offsetDays || 0) * 86400000);
    const pad = (x) => (x < 10 ? "0" + x : String(x));
    const y = bj.getFullYear();
    const m = pad(bj.getMonth() + 1);
    const d = pad(bj.getDate());
    return { date: y + "-" + m + "-" + d, label: m + "-" + d };
  }

  function normalizeDailyTrend(rawTrend, recentRuns) {
    if (Array.isArray(rawTrend) && rawTrend.length > 0) {
      return rawTrend.slice(-7).map((item) => {
        const dStr = String(item.date || item.day || "");
        const success = Math.max(0, Number(item.success != null ? item.success : item.ok) || 0);
        const partial = Math.max(0, Number(item.partial) || 0);
        const failed = Math.max(0, Number(item.failed != null ? item.failed : item.fail) || 0);
        const cancelled = Math.max(0, Number(item.cancelled) || 0);
        const total = Math.max(success + partial + failed + cancelled, Number(item.total) || 0);
        return {
          date: dStr,
          label: String(item.label || (dStr.length >= 10 ? dStr.slice(5, 10) : dStr)),
          success,
          partial,
          failed,
          cancelled,
          total,
        };
      });
    }
    // 兼容未提供 daily_trend 的后端版本：按近 7 天北京时间日期从 recent_runs 兜底聚合
    const buckets = [];
    const byDate = {};
    for (let offset = -6; offset <= 0; offset++) {
      const info = getBeijingDateKey(offset);
      const row = { date: info.date, label: info.label, success: 0, partial: 0, failed: 0, cancelled: 0, total: 0 };
      buckets.push(row);
      byDate[info.date] = row;
    }
    (Array.isArray(recentRuns) ? recentRuns : []).forEach((r) => {
      const dayKey = String(r.started_at || "").slice(0, 10);
      const b = byDate[dayKey];
      if (!b) return;
      if (r.status === "success") b.success += 1;
      else if (r.status === "partial") b.partial += 1;
      else if (r.status === "failed") b.failed += 1;
      else if (r.status === "cancelled") b.cancelled += 1;
      else return;
      b.total += 1;
    });
    return buckets;
  }

  function formatTrendDayDetail(item) {
    if (!item) return "按北京时间统计每日执行结果，悬停或点击柱条查看当日明细";
    if (!item.total) return item.date + "：当日暂无已完成执行记录";
    const parts = ["成功 " + item.success];
    if (item.partial > 0) parts.push("部分 " + item.partial);
    if (item.failed > 0) parts.push("失败 " + item.failed);
    if (item.cancelled > 0) parts.push("中止 " + item.cancelled);
    return item.date + "（共 " + item.total + " 次）：" + parts.join(" · ");
  }

  function renderOverviewTrend(data) {
    const chart = $("overview-trend-chart");
    const chip = $("trend-summary-chip");
    const detailEl = $("trend-hover-detail");
    if (!chart) return;

    const items = normalizeDailyTrend(data && data.daily_trend, data && data.recent_runs);
    state.trendItems = items;
    const todayKey = getBeijingDateKey(0).date;
    const maxTotal = items.reduce((m, x) => Math.max(m, x.total), 0);
    const sumTotal = items.reduce((s, x) => s + x.total, 0);
    const sumOk = items.reduce((s, x) => s + x.success, 0);
    const okRate = sumTotal > 0 ? Math.round((sumOk / sumTotal) * 100) : 0;

    if (chip) {
      chip.textContent = sumTotal > 0 ? ("7 日 " + sumTotal + " 次 · 成功率 " + okRate + "%") : "7 日暂无记录";
    }
    if (detailEl) {
      detailEl.textContent = sumTotal > 0
        ? "按北京时间统计每日执行结果，悬停或点击柱条查看当日明细"
        : "近 7 天暂无已完成签到记录，触发运行后将在此呈现每日趋势";
    }

    chart.innerHTML = items
      .map((item, idx) => {
        const isToday = item.date === todayKey;
        const barH = maxTotal > 0 && item.total > 0 ? Math.max(18, Math.round((item.total / maxTotal) * 100)) : 0;
        let segsHtml = '<div class="trend-empty-bar"></div>';
        if (item.total > 0) {
          const makeSeg = (cnt, cls) => {
            if (!cnt) return "";
            const h = Math.max(6, Math.round((cnt / item.total) * barH));
            return '<span class="trend-seg ' + cls + '" style="height:' + h + '%"></span>';
          };
          segsHtml =
            makeSeg(item.success, "trend-seg-ok") +
            makeSeg(item.partial, "trend-seg-warn") +
            makeSeg(item.failed, "trend-seg-danger") +
            makeSeg(item.cancelled, "trend-seg-muted");
        }
        const tip = escapeHtml(formatTrendDayDetail(item));
        return (
          '<button type="button" class="trend-col' +
          (item.total > 0 ? " has-data" : "") +
          (isToday ? " is-today" : "") +
          '" data-trend-idx="' + idx + '" title="' + tip + '" aria-label="' + tip + '">' +
          '  <span class="trend-count">' + (item.total > 0 ? escapeHtml(item.total) : "·") + "</span>" +
          '  <div class="trend-bar-track">' + segsHtml + "</div>" +
          '  <span class="trend-date">' + escapeHtml(isToday ? "今日" : item.label) + "</span>" +
          "</button>"
        );
      })
      .join("");
  }

  // ---------------- 总览与账号渲染 ----------------

  function formatDiskUsage(kb) {
    const n = Number(kb);
    if (!Number.isFinite(n) || n <= 0) return "";
    if (n >= 1024) return "存储 " + (n / 1024).toFixed(1) + " 兆";
    return "存储 " + Math.round(n) + " 千字节";
  }

  async function loadOverview(silent) {
    const seq = ++state.overviewReqSeq;
    const data = await api("/api/overview");
    if (seq !== state.overviewReqSeq) return;
    state.overview = data;
    // 清理批量勾选中已不存在的账号标识
    const validIds = new Set((data.accounts || []).map((a) => String(a.id)));
    state.selectedAccountIds.forEach((id) => {
      if (!validIds.has(id)) state.selectedAccountIds.delete(id);
    });
    renderTopActiveBanner(data.active_run);
    renderSidebarInfo(data);
    renderExpiryAlertBanner(data.accounts || []);
    renderOverviewStats(data);
    renderDayTimeline("overview-timeline", (data.scheduler && data.scheduler.schedules) || []);
    renderOverviewTrend(data);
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
    const totalAcc = (data.stats && data.stats.total_accounts != null)
      ? data.stats.total_accounts
      : ((Array.isArray(data.accounts) && data.accounts.length) || 0);
    if (navCnt) navCnt.textContent = String(totalAcc);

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
    const subParts = [];
    if (data.rss_mb > 0) subParts.push("内存 " + data.rss_mb + " 兆");
    const diskText = formatDiskUsage(data.disk_usage_kb);
    if (diskText) subParts.push(diskText);
    const chCount = (data.notify_configured || []).length;
    subParts.push(chCount > 0 ? "已接 " + chCount + " 路推送" : "未配推送");
    $("stat-engine-sub").textContent = subParts.join(" · ");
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

  function getCreditExpiryDetail(sm) {
    if (!sm || typeof sm !== "object") return { has_data: false };
    if (sm.credits_expiry_detail && typeof sm.credits_expiry_detail === "object") {
      return sm.credits_expiry_detail;
    }
    const raw = String(sm.credits_expiry || "").replace(/^[⏰⏳⚠️\s]+/, "").trim();
    if (!raw) return { has_data: false };
    return {
      has_data: true,
      raw: raw,
      urgency: "normal",
      fallback_text: raw,
      soon_points: 0,
      nearest_points: 0,
      buckets: [],
    };
  }

  function buildCreditExpiryTooltip(ed) {
    if (!ed || !ed.has_data) return "暂无积分到期明细，点击「查资产」或执行签到后自动同步";
    if (ed.fallback_text) return "积分有效期：" + ed.fallback_text;
    const lines = ["积分分批到期时间表："];
    const buckets = Array.isArray(ed.buckets) ? ed.buckets : [];
    buckets.forEach((b) => {
      const bNote = b.batches > 1 ? (" · 合 " + b.batches + " 批") : "";
      lines.push("• " + (b.full_date || b.date) + " " + b.tag + " " + formatNumber(b.points) + " 积分（" + b.when + bNote + "）");
    });
    if (ed.soon_points > 0) {
      const batchNote = ed.soon_batches > 0 ? ("（共 " + ed.soon_batches + " 批）") : "";
      lines.push("• " + (ed.soon_days || 7) + " 天内即将到期合计：" + formatNumber(ed.soon_points) + " 积分" + batchNote);
    }
    return lines.join("\n");
  }

  function renderCardCreditExpiryPanel(acc) {
    const sm = (acc && acc.last_summary) || {};
    const ed = getCreditExpiryDetail(sm);
    const tip = escapeHtml(buildCreditExpiryTooltip(ed));
    if (!ed.has_data) {
      return (
        '<div class="credit-expiry-panel is-empty" title="' + tip + '">' +
        '  <span class="cep-empty">' + UI_ICONS.hourglass + '<span>点击「查资产」同步即将到期积分与时间</span></span>' +
        "</div>"
      );
    }
    if (ed.fallback_text || !ed.nearest_points) {
      const txt = ed.fallback_text || ed.raw || "暂无近期到期批次";
      return (
        '<div class="credit-expiry-panel is-normal" title="' + tip + '">' +
        '  <div class="cep-main"><span class="cep-lead">' + UI_ICONS.hourglass + "<span>" + escapeHtml(txt) + "</span></span></div>" +
        "</div>"
      );
    }

    const toneCls = ed.urgency === "today" ? "is-today" : (ed.urgency === "soon" ? "is-soon" : "is-normal");
    const leadVerb = ed.nearest_tag === "月包清零" ? "月包清零" : "最近到期";
    const fullDate = ed.nearest_full_date || ed.nearest_date || "";
    const whenTxt = ed.nearest_when ? (" · " + ed.nearest_when) : "";
    const subPills = [];

    if (ed.soon_points > 0 && Number(ed.soon_points) > Number(ed.nearest_points)) {
      const bStr = ed.soon_batches > 1 ? (" · " + ed.soon_batches + "批") : "";
      subPills.push(
        '<span class="cep-pill is-soon">' +
        escapeHtml((ed.soon_days || 7) + "天内共到期 " + formatNumber(ed.soon_points) + " 分" + bStr) +
        "</span>"
      );
    }
    if (ed.next_later_date && ed.next_later_points > 0 && ed.next_later_full_date !== ed.nearest_full_date) {
      subPills.push(
        '<span class="cep-pill">' +
        escapeHtml("下批 " + ed.next_later_date + " 到期 " + formatNumber(ed.next_later_points) + " 分") +
        "</span>"
      );
    }
    if (ed.monthly_date && ed.monthly_points > 0 && !(ed.nearest_tag === "月包清零" && ed.monthly_full_date === ed.nearest_full_date)) {
      subPills.push(
        '<span class="cep-pill is-monthly">' +
        escapeHtml(ed.monthly_date + " 月包清零 " + formatNumber(ed.monthly_points) + " 分") +
        "</span>"
      );
    }

    return (
      '<div class="credit-expiry-panel ' + toneCls + '" title="' + tip + '">' +
      '  <div class="cep-main">' +
      '    <span class="cep-lead">' + UI_ICONS.hourglass + "<span>" + escapeHtml(leadVerb) + " <strong>" + escapeHtml(formatNumber(ed.nearest_points)) + "</strong> 分</span></span>" +
      '    <span class="cep-date-badge">' + escapeHtml(fullDate + whenTxt) + "</span>" +
      "  </div>" +
      (subPills.length ? ('  <div class="cep-sub">' + subPills.join("") + "</div>") : "") +
      "</div>"
    );
  }

  function renderOverviewAccounts(accounts) {
    const grid = $("overview-accounts-grid");
    const sumChip = $("overview-total-credits");
    const expSumChip = $("overview-expiring-credits");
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

    if (expSumChip) {
      let soonTotal = 0;
      let hasToday = false;
      let earliestDate = "";
      let earliestAnyDate = "";
      let earliestAnyPts = 0;
      accounts.forEach((item) => {
        const ed = getCreditExpiryDetail(item && item.last_summary);
        if (!ed.has_data) return;
        if (Number(ed.soon_points) > 0) {
          soonTotal += Number(ed.soon_points);
        }
        if (ed.urgency === "today") hasToday = true;
        const nd = String(ed.nearest_full_date || "");
        if (nd && (ed.nearest_days_left == null || ed.nearest_days_left >= 0)) {
          if (Number(ed.soon_points) > 0 && (!earliestDate || nd < earliestDate)) {
            earliestDate = nd;
          }
          if (!earliestAnyDate || nd < earliestAnyDate) {
            earliestAnyDate = nd;
            earliestAnyPts = Number(ed.nearest_points) || 0;
          } else if (nd === earliestAnyDate) {
            earliestAnyPts += Number(ed.nearest_points) || 0;
          }
        }
      });
      if (soonTotal > 0) {
        expSumChip.className = "credit-exp-sum-chip" + (hasToday ? " is-today" : "");
        const dateSuffix = earliestDate ? (" · 最早 " + earliestDate) : "";
        expSumChip.innerHTML = UI_ICONS.hourglass + "<span>7 天内到期 " + escapeHtml(formatNumber(soonTotal)) + " 积分" + escapeHtml(dateSuffix) + "</span>";
      } else if (earliestAnyDate && earliestAnyPts > 0) {
        expSumChip.className = "credit-exp-sum-chip is-normal";
        expSumChip.innerHTML = UI_ICONS.hourglass + "<span>最近到期 " + escapeHtml(earliestAnyDate) + " · " + escapeHtml(formatNumber(earliestAnyPts)) + " 积分</span>";
      } else {
        expSumChip.classList.add("hidden");
      }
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
          '      <div class="account-identity-body">' +
          '        <div class="account-phone">' + escapeHtml(acc.masked_phone) + "</div>" +
          '        <div class="account-remark" title="' + escapeHtml(acc.remark || "未设备注") + '">' +
          UI_ICONS.tag +
          '          <span>' + escapeHtml(acc.remark || "未设备注") + "</span>" +
          "        </div>" +
          "      </div>" +
          "    </div>" +
          '    <span class="badge ' + badgeCls + '"><span class="badge-dot"></span>' + escapeHtml(acc.health_label) + "</span>" +
          "  </div>" +
          '  <div class="account-hero-credit">' +
          '    <div class="account-hero-credit-top">' +
          "      <div>" + creditsHtml + "</div>" +
          '      <span class="g-chip">' + UI_ICONS.sparkle + "<span>" + escapeHtml(levelVal) + "</span></span>" +
          "    </div>" +
          renderCardCreditExpiryPanel(acc) +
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

  function getAccountMinDaysLeft(acc) {
    const vals = [];
    [acc && acc.at_meta, acc && acc.rt_meta].forEach((m) => {
      if (!m) return;
      if (m.expired) {
        vals.push(-999);
      } else if (m.days_left != null && Number.isFinite(Number(m.days_left))) {
        vals.push(Number(m.days_left));
      }
    });
    return vals.length ? Math.min.apply(null, vals) : 9999;
  }

  function sortAccounts(list, mode) {
    const arr = list.slice();
    if (mode === "credit_expiry_asc") {
      arr.sort((a, b) => {
        const ea = getCreditExpiryDetail(a && a.last_summary);
        const eb = getCreditExpiryDetail(b && b.last_summary);
        const da = ea.has_data && ea.nearest_days_left != null ? Number(ea.nearest_days_left) : 99999;
        const db = eb.has_data && eb.nearest_days_left != null ? Number(eb.nearest_days_left) : 99999;
        if (da !== db) return da - db;
        const sa = Number(ea.soon_points || ea.nearest_points || 0);
        const sb = Number(eb.soon_points || eb.nearest_points || 0);
        if (sb !== sa) return sb - sa;
        return String(a.masked_phone || "").localeCompare(String(b.masked_phone || ""));
      });
      return arr;
    }
    if (mode === "credits_desc") {
      arr.sort((a, b) => {
        const ca = a.last_summary && a.last_summary.credits_num != null && Number.isFinite(Number(a.last_summary.credits_num))
          ? Number(a.last_summary.credits_num) : -1;
        const cb = b.last_summary && b.last_summary.credits_num != null && Number.isFinite(Number(b.last_summary.credits_num))
          ? Number(b.last_summary.credits_num) : -1;
        if (cb !== ca) return cb - ca;
        return String(a.masked_phone || "").localeCompare(String(b.masked_phone || ""));
      });
      return arr;
    }
    if (mode === "expiry_asc") {
      arr.sort((a, b) => {
        const da = getAccountMinDaysLeft(a);
        const db = getAccountMinDaysLeft(b);
        if (da !== db) return da - db;
        return String(a.masked_phone || "").localeCompare(String(b.masked_phone || ""));
      });
      return arr;
    }
    // 默认智能排序：凭据失效与即将到期置顶，其次按到期升序
    arr.sort((a, b) => {
      const pa = Object.prototype.hasOwnProperty.call(HEALTH_PRIORITY, a.health) ? HEALTH_PRIORITY[a.health] : 9;
      const pb = Object.prototype.hasOwnProperty.call(HEALTH_PRIORITY, b.health) ? HEALTH_PRIORITY[b.health] : 9;
      if (pa !== pb) return pa - pb;
      const da = getAccountMinDaysLeft(a);
      const db = getAccountMinDaysLeft(b);
      if (da !== db) return da - db;
      return String(a.masked_phone || "").localeCompare(String(b.masked_phone || ""));
    });
    return arr;
  }

  function buildMaskedAccountSummary(acc) {
    const sm = acc.last_summary || {};
    const credits = sm.credits_num != null && Number.isFinite(Number(sm.credits_num))
      ? formatNumber(sm.credits_num) + " 积分"
      : (sm.credits_text || "暂无数据");
    const atExp = (acc.at_meta && acc.at_meta.exp_str) || "未知";
    const rtExp = (acc.rt_meta && acc.rt_meta.exp_str) || "未知";
    const ed = getCreditExpiryDetail(sm);
    let creditExpLine = "待同步（运行一次查资产或签到后显示）";
    if (ed.has_data) {
      if (ed.nearest_points > 0) {
        const parts = [
          (ed.nearest_full_date || ed.nearest_date) + " " + (ed.nearest_tag || "到期") + " " + formatNumber(ed.nearest_points) + " 分" + (ed.nearest_when ? "（" + ed.nearest_when + "）" : ""),
        ];
        if (ed.soon_points > ed.nearest_points) {
          parts.push((ed.soon_days || 7) + "天内共到期 " + formatNumber(ed.soon_points) + " 分");
        }
        if (ed.monthly_points > 0 && !(ed.nearest_tag === "月包清零" && ed.monthly_full_date === ed.nearest_full_date)) {
          parts.push(ed.monthly_date + " 月包清零 " + formatNumber(ed.monthly_points) + " 分");
        }
        creditExpLine = parts.join("｜");
      } else {
        creditExpLine = ed.fallback_text || ed.raw || "暂无近期到期批次";
      }
    }
    const lines = [
      "WorkBuddy 账号脱敏摘要",
      "账号：" + (acc.masked_phone || "未知") + (acc.remark ? "（" + acc.remark + "）" : ""),
      "状态：" + (acc.health_label || "未知") + "（" + (acc.enabled ? "已启用" : "已暂停") + "）",
      "资产：" + credits +
        "｜等级 " + (sm.level && sm.level !== "?" ? "Lv." + sm.level : "待查") +
        "｜连签 " + (sm.checkin_streak != null && sm.checkin_streak !== "?" ? sm.checkin_streak + " 天" : "--") +
        "｜活跃 " + (sm.active_streak != null && sm.active_streak !== "?" ? sm.active_streak + " 天" : "--"),
      "积分到期：" + creditExpLine,
      "访问到期：" + atExp + "｜刷新到期：" + rtExp,
      "最近记录：" + (acc.last_message || "待执行") + (acc.last_run_at ? "（" + acc.last_run_at + "）" : ""),
    ];
    return lines.join("\n");
  }

  function updateBatchBar(visibleIds) {
    const bar = $("accounts-batch-bar");
    const checkAll = $("acc-select-all");
    const cntEl = $("acc-selected-count");
    const enableBtn = $("btn-batch-enable");
    const pauseBtn = $("btn-batch-pause");
    const exportBtn = $("btn-batch-export");
    const clearBtn = $("btn-batch-clear");
    if (!bar) return;

    const totalVisible = visibleIds.length;
    if (!totalVisible) {
      bar.classList.add("hidden");
      return;
    }
    bar.classList.remove("hidden");

    const selectedInVisible = visibleIds.filter((id) => state.selectedAccountIds.has(id)).length;
    const totalSelected = state.selectedAccountIds.size;
    if (checkAll) {
      checkAll.checked = totalVisible > 0 && selectedInVisible === totalVisible;
      checkAll.indeterminate = selectedInVisible > 0 && selectedInVisible < totalVisible;
      checkAll.disabled = state.batchBusy;
    }
    if (cntEl) cntEl.textContent = "已选 " + totalSelected + " 个账号";
    if (enableBtn) enableBtn.disabled = totalSelected === 0 || state.batchBusy;
    if (pauseBtn) pauseBtn.disabled = totalSelected === 0 || state.batchBusy;
    if (exportBtn) exportBtn.disabled = totalSelected === 0 || state.batchBusy;
    if (clearBtn) clearBtn.classList.toggle("hidden", totalSelected === 0);
  }

  // ---------------- 全格式导入与导出辅助逻辑 ----------------

  function resetImportPreview() {
    const box = $("import-preview-box");
    const list = $("import-preview-list");
    const errBox = $("import-preview-errors");
    if (box) box.classList.add("hidden");
    if (list) list.innerHTML = "";
    if (errBox) {
      errBox.innerHTML = "";
      errBox.classList.add("hidden");
    }
  }

  function updateImportFileIndicator() {
    const metaEl = $("import-file-meta");
    const clearBtn = $("btn-import-clear-file");
    const rawVal = ($("import-raw") && $("import-raw").value) || "";
    if (state.importFilename) {
      if (metaEl) metaEl.textContent = "已载入文件：" + state.importFilename + "（" + rawVal.length + " 字符）";
      if (clearBtn) clearBtn.classList.remove("hidden");
    } else {
      if (metaEl) metaEl.textContent = "支持 .txt / .json / .csv / .tsv / .env / .yaml / .ini / .jsonl（上限 1.8 MB）";
      if (clearBtn) clearBtn.classList.toggle("hidden", !rawVal.trim());
    }
  }

  function renderImportPreview(data) {
    const box = $("import-preview-box");
    const fmtEl = $("import-preview-format");
    const statsEl = $("import-preview-stats");
    const listEl = $("import-preview-list");
    const errEl = $("import-preview-errors");
    if (!box || !listEl) return;

    const preview = Array.isArray(data.preview) ? data.preview : [];
    const errs = Array.isArray(data.errors) ? data.errors : [];
    if (fmtEl) fmtEl.textContent = "已识别：" + (data.detected_format || "自动识别");
    if (statsEl) {
      const parts = ["有效 " + (data.valid_count || preview.length) + " 条"];
      if (data.create_count) parts.push("新增 " + data.create_count);
      if (data.update_count) parts.push("更新 " + data.update_count);
      if (data.skip_count) parts.push("跳过 " + data.skip_count);
      if (data.duplicate_count) parts.push("批内合并 " + data.duplicate_count);
      if (errs.length) parts.push("拦截 " + errs.length);
      statsEl.textContent = parts.join(" · ");
    }

    const actionBadge = {
      create: ["新增", "badge-ok"],
      update: ["覆盖更新", "badge-info"],
      skip: ["跳过已有", "badge-muted"],
    };
    listEl.innerHTML = preview.map((item) => {
      const meta = actionBadge[item.action] || ["导入", "badge-info"];
      const tokDesc = (item.has_at && item.has_rt)
        ? "AT + RT"
        : (item.has_rt ? "仅 RT" : "仅 AT");
      const expStr = item.rt_exp ? ("RT 至 " + item.rt_exp.slice(0, 10)) : (item.at_exp ? ("AT 至 " + item.at_exp.slice(0, 10)) : "");
      const remarkHtml = item.remark ? '<span class="muted">· ' + escapeHtml(item.remark) + "</span>" : "";
      const stateHtml = item.enabled === false ? '<span class="badge badge-muted">导入为暂停</span>' : "";
      return (
        '<div class="import-preview-item">'
        + '<div class="import-preview-left">'
        + '<span class="import-preview-phone">' + escapeHtml(item.masked_phone) + "</span>"
        + '<span class="badge ' + meta[1] + '">' + meta[0] + "</span>"
        + stateHtml
        + remarkHtml
        + "</div>"
        + '<div class="import-preview-right">' + escapeHtml(tokDesc + (expStr ? " · " + expStr : "")) + "</div>"
        + "</div>"
      );
    }).join("");

    if (errEl) {
      if (errs.length) {
        errEl.innerHTML = errs.slice(0, 8).map((e) => "<div>× " + escapeHtml(e) + "</div>").join("")
          + (errs.length > 8 ? "<div>... 另有 " + (errs.length - 8) + " 条异常未展开</div>" : "");
        errEl.classList.remove("hidden");
      } else {
        errEl.innerHTML = "";
        errEl.classList.add("hidden");
      }
    }
    box.classList.remove("hidden");
  }

  async function runImportPreview(btn) {
    const fb = $("import-feedback");
    const rawText = ($("import-raw") && $("import-raw").value) || "";
    if (fb) fb.classList.add("hidden");
    resetImportPreview();
    if (!rawText.trim()) {
      if (fb) {
        fb.className = "alert alert-danger";
        fb.textContent = "请先粘贴凭据内容或选择本地文件";
        fb.classList.remove("hidden");
      }
      if ($("import-raw")) $("import-raw").focus();
      return;
    }
    try {
      await withBusyButton(btn || $("btn-import-preview"), "识别预检中...", async () => {
        const res = await api("/api/accounts/import", {
          method: "POST",
          body: {
            raw_text: rawText,
            filename: state.importFilename || "",
            remark: ($("import-remark") && $("import-remark").value.trim()) || "",
            conflict_mode: ($("import-conflict-mode") && $("import-conflict-mode").value) || "merge",
            dry_run: true,
          },
        });
        renderImportPreview(res);
      });
    } catch (e) {
      if (fb) {
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
      }
      if (e && e.data && Array.isArray(e.data.errors) && e.data.errors.length) {
        renderImportPreview({
          detected_format: e.data.detected_format || "未识别有效项",
          valid_count: 0,
          preview: [],
          errors: e.data.errors,
        });
      }
    }
  }

  function loadImportFile(file) {
    const fb = $("import-feedback");
    if (!file) return;
    if (fb) fb.classList.add("hidden");
    if (file.size > MAX_IMPORT_FILE_BYTES) {
      if (fb) {
        fb.className = "alert alert-danger";
        fb.textContent = "文件超过 1.8 MB 上限，请拆分后分批导入";
        fb.classList.remove("hidden");
      }
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const content = typeof reader.result === "string" ? reader.result : "";
      if ($("import-raw")) $("import-raw").value = content;
      state.importFilename = file.name || "";
      updateImportFileIndicator();
      runImportPreview($("btn-import-preview"));
    };
    reader.onerror = () => {
      if (fb) {
        fb.className = "alert alert-danger";
        fb.textContent = "读取本地文件失败，请确认文件为纯文本编码";
        fb.classList.remove("hidden");
      }
    };
    reader.readAsText(file, "utf-8");
  }

  function getExportScopeCounts() {
    const accounts = (state.overview && state.overview.accounts) || [];
    const selectedValid = accounts.filter((a) => state.selectedAccountIds.has(String(a.id))).length;
    return {
      all: accounts.length,
      selected: selectedValid,
      enabled: accounts.filter((a) => a.enabled).length,
      healthy: accounts.filter((a) => a.health === "healthy").length,
    };
  }

  function buildExportSample(fmt, rtOnly, includeRemark) {
    const p = "138****11";
    const at = rtOnly ? "" : "eyJ...访问令牌...";
    const rt = "eyJ...刷新令牌...";
    const rm = includeRemark ? "主力满级号" : "";
    if (fmt === "lines") {
      if (rtOnly) return p + ":" + rt;
      return rm ? (p + ":" + at + ":" + rt + ":" + rm) : (p + ":" + at + ":" + rt);
    }
    if (fmt === "env") {
      const one = rtOnly ? (p + ":" + rt) : (p + ":" + at + ":" + rt);
      return 'WORKBUDDY_REFRESH_TOKEN="' + one + "@188****22:...\"";
    }
    if (fmt === "json") {
      return JSON.stringify(
        {
          format: "workbuddy-checkin-panel",
          accounts: [{ phone: p, access_token: at, refresh_token: rt, remark: rm, enabled: true }],
        },
        null,
        2
      );
    }
    if (fmt === "vault") {
      const obj = {};
      obj[p] = { access_token: at, refresh_token: rt, remark: rm, enabled: true };
      return JSON.stringify(obj, null, 2);
    }
    if (fmt === "csv") {
      return "phone,access_token,refresh_token,remark,enabled,health,at_exp,rt_exp\n"
        + [p, at, rt, rm, "true", "正常", "2026-12-30 12:00", "2027-01-05 12:00"].join(",");
    }
    if (fmt === "tsv") {
      return "phone\taccess_token\trefresh_token\tremark\tenabled\n"
        + [p, at, rt, rm, "true"].join("\t");
    }
    if (fmt === "dash4") {
      const cols = [p, at, rt];
      if (rm) cols.push(rm);
      return cols.join("----");
    }
    if (fmt === "pipe") {
      const cols = [p, at, rt];
      if (rm) cols.push(rm);
      return cols.join("|");
    }
    if (fmt === "yaml") {
      return "accounts:\n  - phone: \"" + p + "\"\n    access_token: \"" + at + "\"\n    refresh_token: \"" + rt + "\"\n    remark: \"" + rm + "\"\n    enabled: true";
    }
    return "";
  }

  function renderExportFormatGrid() {
    const grid = $("export-format-grid");
    if (!grid) return;
    grid.innerHTML = EXPORT_FORMAT_DEFS.map((f) => {
      const active = f.id === state.exportFormat;
      return (
        '<button type="button" class="export-fmt-card' + (active ? " is-active" : "") + '" data-export-fmt="' + f.id + '" role="radio" aria-checked="' + (active ? "true" : "false") + '">'
        + '<div class="export-fmt-top">'
        + '<span class="export-fmt-name">' + escapeHtml(f.name) + "</span>"
        + '<span class="export-fmt-ext">' + escapeHtml(f.ext) + "</span>"
        + "</div>"
        + '<div class="export-fmt-desc">' + escapeHtml(f.desc) + "</div>"
        + "</button>"
      );
    }).join("");
  }

  function syncExportFormatOptions(resetRemarkDefault) {
    const def = EXPORT_FORMAT_DEFS.find((x) => x.id === state.exportFormat) || EXPORT_FORMAT_DEFS[0];
    const remarkCb = $("export-include-remark");
    const remarkWrap = $("export-remark-option-wrap");
    const remarkLbl = $("export-remark-option-label");
    const rtOnlyCb = $("export-rt-only");
    const sampleEl = $("export-sample-code");

    if (remarkCb && remarkWrap) {
      if (!def.allowRemark) {
        remarkCb.checked = false;
        remarkCb.disabled = true;
        remarkWrap.classList.add("is-disabled");
        if (remarkLbl) remarkLbl.textContent = "当前格式为上游纯净环境变量，自动省略备注以防解析冲突";
      } else {
        remarkCb.disabled = false;
        remarkWrap.classList.remove("is-disabled");
        if (resetRemarkDefault) {
          remarkCb.checked = Boolean(def.defaultRemark);
        }
        if (remarkLbl) {
          remarkLbl.textContent = def.id === "lines"
            ? "在行尾附带第 4 段备注（仅本面板导入可识别；给上游脚本用建议不勾）"
            : "保留账号备注信息";
        }
      }
    }
    if (sampleEl) {
      sampleEl.textContent = buildExportSample(
        def.id,
        Boolean(rtOnlyCb && rtOnlyCb.checked),
        Boolean(remarkCb && remarkCb.checked && def.allowRemark)
      );
    }
  }

  function updateExportScopeView() {
    const counts = getExportScopeCounts();
    const selBtn = $("btn-export-scope-selected");
    if (state.exportScope === "selected" && counts.selected === 0) {
      state.exportScope = "all";
    }
    document.querySelectorAll("#export-scope-group [data-export-scope]").forEach((btn) => {
      const sc = btn.dataset.exportScope;
      const cntEl = btn.querySelector("[data-exp-cnt]");
      if (cntEl) cntEl.textContent = String(counts[sc] || 0);
      const isActive = sc === state.exportScope;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-checked", isActive ? "true" : "false");
    });
    if (selBtn) selBtn.disabled = counts.selected === 0;

    const currentCnt = counts[state.exportScope] || 0;
    const hint = $("export-scope-hint");
    if (hint) {
      hint.textContent = currentCnt > 0
        ? ("预计导出 " + currentCnt + " 个账号")
        : "当前筛选范围暂无可导出账号";
    }
    const copyBtn = $("btn-export-copy");
    const dlBtn = $("btn-export-download");
    if (copyBtn) copyBtn.disabled = currentCnt === 0;
    if (dlBtn) dlBtn.disabled = currentCnt === 0;
  }

  function openExportModal(preferredScope) {
    const accounts = (state.overview && state.overview.accounts) || [];
    if (!accounts.length) {
      showToast("当前账号保险库为空，暂无可导出的凭据", true);
      return;
    }
    const counts = getExportScopeCounts();
    if (preferredScope === "selected" && counts.selected > 0) {
      state.exportScope = "selected";
    } else if (!preferredScope) {
      state.exportScope = counts.selected > 0 ? "selected" : "all";
    } else {
      state.exportScope = preferredScope;
    }
    if ($("export-feedback")) $("export-feedback").classList.add("hidden");
    if ($("export-rt-only")) $("export-rt-only").checked = false;
    renderExportFormatGrid();
    updateExportScopeView();
    syncExportFormatOptions(true);
    openModal("modal-export", $("btn-export-download"));
  }

  async function runExportAction(mode, btn) {
    const fb = $("export-feedback");
    if (fb) fb.classList.add("hidden");
    const def = EXPORT_FORMAT_DEFS.find((x) => x.id === state.exportFormat) || EXPORT_FORMAT_DEFS[0];
    const rtOnly = Boolean($("export-rt-only") && $("export-rt-only").checked);
    const includeRemark = Boolean($("export-include-remark") && $("export-include-remark").checked && def.allowRemark);
    const payload = {
      format: def.id,
      scope: state.exportScope,
      account_ids: state.exportScope === "selected" ? Array.from(state.selectedAccountIds) : [],
      rt_only: rtOnly,
      include_remark: includeRemark,
      download: mode === "download",
    };

    const otherBtn = mode === "download" ? $("btn-export-copy") : $("btn-export-download");
    setModalBusy(true);
    if (otherBtn) otherBtn.disabled = true;
    try {
      await withBusyButton(btn, mode === "download" ? "生成文件中..." : "正在复制...", async () => {
        if (mode === "download") {
          const fname = await apiDownload("/api/accounts/export", payload, "workbuddy-accounts" + def.ext);
          showToast("已开始下载凭据文件：" + fname);
        } else {
          const res = await api("/api/accounts/export", { method: "POST", body: payload });
          await copyTextSafe(res.content || "");
          showToast("已复制 " + res.count + " 个账号凭据（" + def.name + "），请妥善保管");
        }
      });
      setModalBusy(false);
      updateExportScopeView();
    } catch (e) {
      setModalBusy(false);
      updateExportScopeView();
      if (fb) {
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
      }
    }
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
      updateBatchBar([]);
      wrap.innerHTML = '<div class="empty-box"><div>当前账号保险库为空，请使用「短信验证码登录添加」或「导入凭据」加入账号。</div></div>';
      return;
    }

    const kw = (state.accountSearch || "").trim().toLowerCase();
    const filter = state.accountFilter || "all";
    const filtered = sortAccounts(
      accounts.filter((acc) => {
        if (filter !== "all" && acc.health !== filter) return false;
        if (!kw) return true;
        const haystack = [
          acc.masked_phone,
          acc.remark,
          acc.health_label,
          acc.last_message,
          acc.at_meta && acc.at_meta.iss,
          acc.last_summary && acc.last_summary.credits_expiry,
          acc.last_summary && acc.last_summary.credits_expiry_detail && acc.last_summary.credits_expiry_detail.nearest_full_date,
        ]
          .join(" ")
          .toLowerCase();
        return haystack.indexOf(kw) !== -1;
      }),
      state.accountSort
    );

    if (summaryEl) {
      summaryEl.textContent = (kw || filter !== "all")
        ? "显示 " + filtered.length + " / " + accounts.length + " 个账号"
        : "共 " + accounts.length + " 个账号";
    }

    if (!filtered.length) {
      updateBatchBar([]);
      wrap.innerHTML =
        '<div class="empty-box">' +
        "  <div>当前搜索或状态筛选条件下未找到匹配账号。</div>" +
        '  <button type="button" class="btn btn-xs btn-secondary" data-reset-acc-filter="1">清空筛选条件</button>' +
        "</div>";
      return;
    }

    updateBatchBar(filtered.map((a) => String(a.id)));

    const renderExpiryChip = (label, iconSvg, meta, warnThreshold) => {
      const expStr = (meta && meta.exp_str) || "未知";
      const days = meta && meta.days_left != null ? Number(meta.days_left) : null;
      const expired = Boolean(meta && meta.expired);
      let toneCls = "";
      let valText = expStr;
      if (days != null && Number.isFinite(days)) {
        if (expired || days <= 0) {
          toneCls = " is-danger";
          valText = expStr !== "未知" ? (expStr.slice(0, 10) + " · 已过期") : "已过期";
        } else {
          const shortDate = expStr.length >= 10 ? expStr.slice(0, 10) : expStr;
          valText = shortDate + "（剩 " + days + " 天）";
          if (days <= warnThreshold) toneCls = " is-warn";
        }
      }
      return (
        '<span class="meta-chip' + toneCls + '" title="' + escapeHtml(label + "：" + expStr) + '">' +
        iconSvg +
        '<span class="mc-k">' + escapeHtml(label) + "</span>" +
        '<span class="mc-v">' + escapeHtml(valText) + "</span>" +
        "</span>"
      );
    };

    const renderCreditExpiryManageChip = (sm) => {
      const ed = getCreditExpiryDetail(sm);
      const tip = escapeHtml(buildCreditExpiryTooltip(ed));
      if (!ed.has_data) {
        return (
          '<span class="meta-chip" title="' + tip + '">' +
          UI_ICONS.hourglass +
          '<span class="mc-k">积分到期</span>' +
          '<span class="mc-v muted">待同步</span>' +
          "</span>"
        );
      }
      if (ed.fallback_text || !ed.nearest_points) {
        return (
          '<span class="meta-chip" title="' + tip + '">' +
          UI_ICONS.hourglass +
          '<span class="mc-k">积分到期</span>' +
          '<span class="mc-v">' + escapeHtml(ed.fallback_text || ed.raw || "暂无") + "</span>" +
          "</span>"
        );
      }
      const toneCls = ed.urgency === "today" ? " is-danger" : (ed.urgency === "soon" ? " is-warn" : "");
      const verb = ed.nearest_tag === "月包清零" ? "清零" : "到期";
      const dateStr = ed.nearest_full_date || ed.nearest_date;
      let valStr = dateStr + " " + verb + " " + formatNumber(ed.nearest_points) + " 分";
      if (ed.soon_points > 0 && Number(ed.soon_points) > Number(ed.nearest_points)) {
        valStr += "（" + (ed.soon_days || 7) + "天内 " + formatNumber(ed.soon_points) + " 分）";
      } else if (ed.nearest_when) {
        valStr += "（" + ed.nearest_when + "）";
      }
      return (
        '<span class="meta-chip' + toneCls + '" title="' + tip + '">' +
        UI_ICONS.hourglass +
        '<span class="mc-k">积分到期</span>' +
        '<span class="mc-v">' + escapeHtml(valStr) + "</span>" +
        "</span>"
      );
    };

    wrap.innerHTML = filtered
      .map((acc) => {
        const idStr = String(acc.id);
        const isSelected = state.selectedAccountIds.has(idStr);
        const checked = isSelected ? " checked" : "";
        const badgeCls = HEALTH_BADGE[acc.health] || "badge-muted";
        const iss = (acc.at_meta && acc.at_meta.iss) || "未知签发域";
        const avatarTxt = (acc.masked_phone || "??").slice(-2);
        const sm = acc.last_summary || {};
        const hasCredits = sm.credits_num != null && Number.isFinite(Number(sm.credits_num));
        const levelSuffix = sm.level && sm.level !== "?" ? (" · Lv." + sm.level) : "";
        const creditPillHtml = hasCredits
          ? '<span class="credit-inline-pill">' + UI_ICONS.sparkle + "<span>" + escapeHtml(formatNumber(sm.credits_num) + " 积分" + levelSuffix) + "</span></span>"
          : "";
        const remarkChipHtml = acc.remark
          ? '<span class="remark-chip" title="' + escapeHtml("备注：" + acc.remark) + '">' + UI_ICONS.tag + "<span>" + escapeHtml(acc.remark) + "</span></span>"
          : '<span class="remark-chip is-empty">' + UI_ICONS.tag + "<span>未设备注</span></span>";

        const streakParts = [];
        if (sm.checkin_streak != null && sm.checkin_streak !== "?") streakParts.push("连签 " + sm.checkin_streak + " 天");
        if (acc.last_message) streakParts.push(acc.last_message);
        const summaryVal = streakParts.length ? streakParts.join(" · ") : "待首次执行";
        const updatedRaw = String(acc.updated || "未知");
        const updatedShort = updatedRaw.length >= 16 ? updatedRaw.slice(5, 16) : updatedRaw;

        const rowStateCls =
          (acc.health === "expired" ? " is-expired" : (acc.health === "expiring" ? " is-expiring" : "")) +
          (isSelected ? " is-selected" : "");

        return (
          '<div class="account-manage-row' + rowStateCls + '">' +
          '  <div class="account-identity">' +
          '    <input type="checkbox" class="acc-select-check" data-acc-select="' + escapeHtml(idStr) + '" aria-label="勾选账号 ' + escapeHtml(acc.masked_phone) + '"' + checked + ">" +
          '    <div class="account-avatar ' + escapeHtml(acc.health) + '">' + escapeHtml(avatarTxt) + "</div>" +
          '    <div class="account-identity-body">' +
          '      <div class="account-title-row">' +
          '        <span class="account-phone">' + escapeHtml(acc.masked_phone) + "</span>" +
          '        <span class="badge ' + badgeCls + '"><span class="badge-dot"></span>' + escapeHtml(acc.health_label) + "</span>" +
          remarkChipHtml +
          creditPillHtml +
          "      </div>" +
          '      <div class="account-meta-strip">' +
          renderCreditExpiryManageChip(sm) +
          renderExpiryChip("访问到期", UI_ICONS.key, acc.at_meta, 5) +
          renderExpiryChip("刷新到期", UI_ICONS.shield, acc.rt_meta, 7) +
          '        <span class="meta-chip" title="' + escapeHtml("最近轮换时间：" + updatedRaw) + '">' +
          UI_ICONS.clock +
          '          <span class="mc-k">最近轮换</span>' +
          '          <span class="mc-v">' + escapeHtml(updatedShort) + "</span>" +
          "        </span>" +
          '        <span class="meta-chip" title="' + escapeHtml("签发域：" + iss + " ｜ 状态：" + summaryVal) + '">' +
          UI_ICONS.pulse +
          '          <span class="mc-k">状态摘要</span>' +
          '          <span class="mc-v">' + escapeHtml(summaryVal) + "</span>" +
          "        </span>" +
          "      </div>" +
          "    </div>" +
          "  </div>" +
          '  <div class="account-actions-group">' +
          '    <button type="button" class="btn btn-xs btn-primary" data-acc-run="full" data-acc-id="' + escapeHtml(idStr) + '">立即签到</button>' +
          '    <button type="button" class="btn btn-xs btn-secondary" data-acc-refresh="' + escapeHtml(idStr) + '">立即续期</button>' +
          '    <span class="action-divider" aria-hidden="true"></span>' +
          '    <button type="button" class="btn btn-xs btn-ghost" data-acc-copy="' + escapeHtml(idStr) + '">复制摘要</button>' +
          '    <button type="button" class="btn btn-xs btn-ghost" data-acc-remark="' + escapeHtml(idStr) + '" data-cur-remark="' + escapeHtml(acc.remark || "") + '" data-acc-masked="' + escapeHtml(acc.masked_phone) + '">改备注</button>' +
          '    <button type="button" class="btn btn-xs btn-ghost" data-acc-toggle="' + escapeHtml(idStr) + '" data-cur-enabled="' + (acc.enabled ? "1" : "0") + '">' +
          (acc.enabled ? "暂停" : "启用") + "</button>" +
          '    <button type="button" class="btn btn-xs btn-danger" data-acc-delete="' + escapeHtml(idStr) + '" data-acc-masked="' + escapeHtml(acc.masked_phone) + '">删除</button>' +
          "  </div>" +
          "</div>"
        );
      })
      .join("");
  }

  function renderTaskAliasCheatSheet() {
    const grid = $("task-alias-grid");
    if (!grid) return;
    grid.innerHTML = TASK_ALIAS_DEFS.map(([code, desc]) => {
      return (
        '<div class="task-alias-item">' +
        '  <div class="task-alias-info">' +
        '    <span class="task-alias-code">' + escapeHtml(code) + "</span>" +
        '    <span class="task-alias-desc">' + escapeHtml(desc) + "</span>" +
        "  </div>" +
        '  <div class="task-alias-btns">' +
        '    <button type="button" class="alias-mini-btn" data-alias-target="opt-tasks" data-alias-code="' + escapeHtml(code) + '" title="追加到白名单">+白</button>' +
        '    <button type="button" class="alias-mini-btn" data-alias-target="opt-skip-tasks" data-alias-code="' + escapeHtml(code) + '" title="追加到黑名单">+黑</button>' +
        "  </div>" +
        "</div>"
      );
    }).join("");
  }

  function appendTaskAliasToInput(inputId, code) {
    const inp = $(inputId);
    if (!inp) return;
    const parts = inp.value
      .split(/[,\uff0c\u3001\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const exists = parts.some((p) => p.toLowerCase() === code.toLowerCase());
    if (exists) {
      showToast("列表中已包含「" + code + "」");
      return;
    }
    parts.push(code);
    inp.value = parts.join(",");
    showToast("已加入" + (inputId === "opt-tasks" ? "白名单" : "黑名单") + "：" + code);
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

  function evaluateNotifyChannelStatus(chDef, fieldsMap) {
    const allKeys = chDef.allKeys || (chDef.fields || []).map((f) => f.key);
    const reqKeys = chDef.requiredKeys || [];
    const reqDone = reqKeys.filter((k) => fieldsMap[k] && fieldsMap[k].configured).length;
    const anyDone = allKeys.some((k) => fieldsMap[k] && fieldsMap[k].configured);
    if (reqKeys.length > 0 && reqDone === reqKeys.length) {
      return { state: "configured", label: "已配置", badgeCls: "badge-ok", cardCls: " is-configured" };
    }
    if (anyDone) {
      return { state: "partial", label: "待补全", badgeCls: "badge-warn", cardCls: " is-partial" };
    }
    return {
      state: "empty",
      label: chDef.featured ? "待配置" : "未配置",
      badgeCls: "badge-muted",
      cardCls: "",
    };
  }

  function renderSingleNotifyField(fDef, fieldsMap) {
    const info = fieldsMap[fDef.key] || { configured: false, preview: "" };
    const inputType = fDef.secret ? "password" : "text";
    const initPressed = inputType === "text" ? "true" : "false";
    const initAriaLabel = inputType === "text" ? "隐藏内容" : "显示密钥";
    const placeholderText = info.configured
      ? "留空保持原配置，填入新值将覆盖"
      : (fDef.placeholder || "请输入配置内容");
    const previewHtml = info.configured
      ? '<span class="notify-preview-tag" title="' + escapeHtml("当前已存脱敏摘要：" + info.preview) + '">已存：' + escapeHtml(info.preview) + "</span>"
      : "";
    const reqTagHtml = fDef.reqText
      ? '<span class="notify-req-tag">· ' + escapeHtml(fDef.reqText) + "</span>"
      : "";

    let inputBlock = "";
    if (fDef.toggleable !== false) {
      inputBlock =
        '<div class="pwd-input-wrap">' +
        '  <input type="' + inputType + '" autocomplete="off" spellcheck="false" data-notify-input="' + escapeHtml(fDef.key) + '" placeholder="' + escapeHtml(placeholderText) + '">' +
        '  <button type="button" class="pwd-eye-btn" data-toggle-notify-eye="1" title="显示或隐藏输入内容" aria-label="' + initAriaLabel + '" aria-pressed="' + initPressed + '">' +
        UI_ICONS.eyeOpen +
        UI_ICONS.eyeOff +
        "  </button>" +
        "</div>";
    } else {
      inputBlock =
        '<input type="text" autocomplete="off" spellcheck="false" data-notify-input="' + escapeHtml(fDef.key) + '" placeholder="' + escapeHtml(placeholderText) + '">';
    }

    const clearHtml = info.configured
      ? '<div class="notify-clear-row">' +
        '  <label class="toggle-switch toggle-sm">' +
        '    <input type="checkbox" data-notify-clear="' + escapeHtml(fDef.key) + '">' +
        '    <span class="toggle-track"></span>' +
        '    <span class="toggle-label muted">保存时清空此项</span>' +
        "  </label>" +
        "</div>"
      : "";

    return (
      '<div class="notify-field-box">' +
      '  <div class="notify-field-head">' +
      '    <span>' + escapeHtml(fDef.label) + reqTagHtml + "</span>" +
      previewHtml +
      "  </div>" +
      inputBlock +
      clearHtml +
      "</div>"
    );
  }

  function renderNotifyForm(notify) {
    setNotifyPolicyUI(notify.policy || "fail");
    const grid = $("notify-fields-grid");
    const summaryEl = $("notify-enabled-summary");
    const fields = notify.fields || {};

    let configuredChannels = 0;
    let partialChannels = 0;

    const cardsHtml = NOTIFY_CHANNEL_DEFS.map((ch) => {
      const st = evaluateNotifyChannelStatus(ch, fields);
      if (st.state === "configured") configuredChannels += 1;
      else if (st.state === "partial") partialChannels += 1;

      const iconSvg = UI_ICONS[ch.icon] || UI_ICONS.chPushplus;
      const recTagHtml = ch.recommendTag
        ? '<span class="ch-recommend-tag">' + escapeHtml(ch.recommendTag) + "</span>"
        : "";
      const headHtml =
        '<div class="notify-ch-head">' +
        '  <div class="notify-ch-identity">' +
        '    <div class="ch-icon-box ' + escapeHtml(ch.tone || "") + '">' + iconSvg + "</div>" +
        '    <div class="ch-title-wrap">' +
        '      <div class="ch-title-line"><h4>' + escapeHtml(ch.title) + "</h4>" + recTagHtml + "</div>" +
        '      <p class="ch-desc">' + escapeHtml(ch.desc) + "</p>" +
        "    </div>" +
        "  </div>" +
        '  <div class="notify-ch-actions">' +
        '    <span class="badge ' + st.badgeCls + '"><span class="badge-dot"></span>' + escapeHtml(st.label) + "</span>" +
        '    <button type="button" class="btn btn-xs btn-secondary notify-single-test-btn" data-test-channel="' + escapeHtml(ch.key) + '">' +
        UI_ICONS.sendMini +
        '      <span>单独测试</span>' +
        "    </button>" +
        "  </div>" +
        "</div>";

      if (ch.featured && ch.key === "telegram") {
        const subConfiguredCnt = (ch.subFields || []).filter((f) => fields[f.key] && fields[f.key].configured).length;
        const subOpenAttr = subConfiguredCnt > 0 ? " open" : "";
        const subHintText = subConfiguredCnt > 0
          ? ("已启用 " + subConfiguredCnt + " 项网络加速配置")
          : "Cloudflare Worker 免代理直连 / 本地代理";

        return (
          '<article class="notify-channel-card is-featured' + st.cardCls + '" data-channel-card="' + escapeHtml(ch.key) + '">' +
          headHtml +
          '  <div class="notify-fields-2col">' +
          (ch.mainFields || []).map((f) => renderSingleNotifyField(f, fields)).join("") +
          "  </div>" +
          '  <details class="notify-sub-collapse"' + subOpenAttr + ">" +
          "    <summary>" +
          '      <span class="notify-sub-summary-left">' + UI_ICONS.globe + "<span>国内网络加速与代理（可选）</span></span>" +
          '      <span class="notify-sub-summary-right"><span>' + escapeHtml(subHintText) + "</span>" + UI_ICONS.chevronDown + "</span>" +
          "    </summary>" +
          '    <div class="notify-sub-body notify-fields-2col">' +
          (ch.subFields || []).map((f) => renderSingleNotifyField(f, fields)).join("") +
          "    </div>" +
          "  </details>" +
          '  <div class="notify-tg-guide" aria-label="电报机器人三步快速接入指引">' +
          '    <div class="tg-step-item"><span class="tg-step-num">1</span><span>私聊 <code>@BotFather</code> 发送 <code>/newbot</code> 创建机器人并复制令牌</span></div>' +
          '    <div class="tg-step-item"><span class="tg-step-num">2</span><span>先向机器人发条消息激活会话，再找 <code>@userinfobot</code> 获取数字会话 ID（话题填 <code>-100群号:话题ID</code>）</span></div>' +
          '    <div class="tg-step-item"><span class="tg-step-num">3</span><span>点击下方「保存推送配置」，或直接点右上角「单独测试」自动保存并校验送达</span></div>' +
          "  </div>" +
          "</article>"
        );
      }

      const fieldList = ch.fields || [];
      const fieldsWrapCls = fieldList.length >= 2 ? "notify-fields-2col" : "notify-fields-stack";
      return (
        '<article class="notify-channel-card' + st.cardCls + '" data-channel-card="' + escapeHtml(ch.key) + '">' +
        headHtml +
        '  <div class="' + fieldsWrapCls + '">' +
        fieldList.map((f) => renderSingleNotifyField(f, fields)).join("") +
        "  </div>" +
        "</article>"
      );
    }).join("");

    if (grid) grid.innerHTML = cardsHtml;
    if (summaryEl) {
      summaryEl.textContent =
        "已启用 " + configuredChannels + " / " + NOTIFY_CHANNEL_DEFS.length + " 个渠道" +
        (partialChannels > 0 ? ("（" + partialChannels + " 个待补全）") : "");
      summaryEl.classList.toggle("has-active", configuredChannels > 0);
    }
  }

  function collectNotifyFormPayload() {
    const policyVal = ($("notify-policy") && $("notify-policy").value) || "fail";
    const payload = { policy: policyVal, clear_fields: [] };
    let hasFieldInput = false;
    document.querySelectorAll("[data-notify-input]").forEach((el) => {
      const val = el.value.trim();
      if (val) {
        payload[el.dataset.notifyInput] = val;
        hasFieldInput = true;
      }
    });
    document.querySelectorAll("[data-notify-clear]").forEach((el) => {
      if (el.checked) {
        payload.clear_fields.push(el.dataset.notifyClear);
        hasFieldInput = true;
      }
    });
    const savedPolicy = (state.config && state.config.notify && state.config.notify.policy) || "fail";
    const hasPolicyChange = Boolean(state.config && state.config.notify && policyVal !== savedPolicy);
    return {
      payload,
      hasFieldInput,
      hasUnsavedChanges: hasFieldInput || hasPolicyChange,
    };
  }

  function renderNotifyTestResult(resData, autoSaved) {
    const box = $("notify-test-result");
    if (!box) return;
    const ok = Boolean(resData && resData.ok);
    const msg = (resData && resData.message) || (ok ? "测试通知已送达" : "推送测试未通过");
    const results = Array.isArray(resData && resData.results) ? resData.results : [];
    const autoSavedBadge = autoSaved
      ? '<span class="badge badge-ok"><span class="badge-dot"></span>已自动保存新配置</span>'
      : "";

    const listHtml = results.length
      ? '<div class="notify-result-list">' +
        results.map((item) => {
          const itemOk = Boolean(item.ok);
          return (
            '<div class="notify-result-item ' + (itemOk ? "is-item-ok" : "is-item-fail") + '">' +
            '  <div class="notify-res-left">' +
            '    <span class="notify-res-ico">' + (itemOk ? UI_ICONS.checkMini : UI_ICONS.xMini) + "</span>" +
            '    <strong>' + escapeHtml(item.channel || item.key || "通知渠道") + "</strong>" +
            '    <span class="badge ' + (itemOk ? "badge-ok" : "badge-danger") + '">' + (itemOk ? "已送达" : "未通过") + "</span>" +
            "  </div>" +
            '  <span class="notify-res-msg">' + escapeHtml(item.message || (itemOk ? "发送成功" : "投递失败")) + "</span>" +
            "</div>"
          );
        }).join("") +
        "</div>"
      : "";

    box.className = "notify-result-host";
    box.innerHTML =
      '<div class="notify-result-panel ' + (ok ? "is-ok" : "is-fail") + '">' +
      '  <div class="notify-result-head">' +
      '    <span class="notify-result-title">' + (ok ? UI_ICONS.checkCircle : UI_ICONS.xCircle) + "<span>" + escapeHtml(msg) + "</span></span>" +
      autoSavedBadge +
      "  </div>" +
      listHtml +
      "</div>";
    box.classList.remove("hidden");
  }

  async function runNotifyTest(targetChannel, triggerBtn) {
    if (state.notifyBusy) return;
    state.notifyBusy = true;
    const box = $("notify-test-result");
    const draft = collectNotifyFormPayload();
    let autoSaved = false;

    const setBtnBusy = (btn, busy, text) => {
      if (!btn || !btn.isConnected) return;
      if (busy) {
        btn.dataset.origHtml = btn.innerHTML;
        btn.disabled = true;
        btn.classList.add("is-loading");
        btn.textContent = text;
      } else {
        btn.classList.remove("is-loading");
        if (btn.dataset.origHtml) {
          btn.innerHTML = btn.dataset.origHtml;
          delete btn.dataset.origHtml;
        }
        btn.disabled = false;
      }
    };

    let activeBtn = triggerBtn;
    setBtnBusy(activeBtn, true, draft.hasFieldInput ? "保存并测试..." : "测试中...");

    try {
      if (draft.hasFieldInput || draft.hasUnsavedChanges) {
        if (draft.hasFieldInput) {
          showToast("检测到新填写的密钥尚未保存，正在先自动保存再发送测试...");
        }
        if (box) {
          box.className = "notify-result-host";
          box.innerHTML =
            '<div class="notify-result-panel">' +
            '  <div class="notify-result-head"><span class="notify-result-title"><span>正在先自动保存最新推送配置并连接渠道测试...</span></span></div>' +
            "</div>";
          box.classList.remove("hidden");
        }
        const saveRes = await api("/api/config/notify", { method: "PUT", body: draft.payload });
        autoSaved = draft.hasFieldInput;
        if (!state.config) state.config = {};
        state.config.notify = saveRes.notify || {};
        renderNotifyForm(saveRes.notify || {});
        loadOverview(true).catch(() => {});
        // 若原按钮属于被重建的渠道卡片，将加载态无缝衔接到新卡片对应按钮上
        if (targetChannel) {
          activeBtn = document.querySelector('[data-test-channel="' + targetChannel + '"]');
          setBtnBusy(activeBtn, true, "发送测试中...");
        }
      } else if (box) {
        box.classList.add("hidden");
      }

      const body = targetChannel ? { channel: targetChannel } : {};
      const res = await api("/api/notify/test", { method: "POST", body: body });
      renderNotifyTestResult(res, autoSaved);
      showToast(res.message || "测试通知已发送", !res.ok);
    } catch (e) {
      if (e && e.data && Array.isArray(e.data.results)) {
        renderNotifyTestResult(e.data, autoSaved);
      } else {
        renderNotifyTestResult({ ok: false, message: e.message || "推送测试失败", results: [] }, autoSaved);
      }
      showToast(e.message || "推送测试未通过", true);
    } finally {
      setBtnBusy(triggerBtn, false);
      if (activeBtn && activeBtn !== triggerBtn) setBtnBusy(activeBtn, false);
      state.notifyBusy = false;
    }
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
    let hits = 0;
    const maxMarksPerLine = 64;
    while (pos < raw.length) {
      if (hits >= maxMarksPerLine) {
        out += escapeHtml(raw.slice(pos));
        break;
      }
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
      hits += 1;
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
      state.selectedRunWasRunning = false;
      state.liveLines = [];
      state.liveOffset = 0;
      $("btn-log-stop").classList.add("hidden");
      $("btn-delete-run").classList.add("hidden");
      $("log-viewer-title").textContent = "暂无执行记录";
      $("log-viewer-meta").textContent = "在总览页触发一次签到或查询后，即可在此查看实时日志";
      renderLogConsole(false);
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
    $("btn-delete-run").classList.add("hidden");
    stopLiveTimer();
    const seq = ++state.liveReqSeq;

    document.querySelectorAll(".run-item").forEach((el) => {
      el.classList.toggle("active", Number(el.dataset.selectRun) === state.selectedRunId);
    });
    await pollSelectedRun(seq, true);
  }

  function formatRunMetaCompact(run) {
    const startRaw = String((run && run.started_at) || "").trim();
    const endRaw = String((run && run.finished_at) || "").trim();
    let spanText = startRaw || "-";
    if (startRaw && endRaw) {
      if (startRaw.length >= 19 && endRaw.length >= 19 && startRaw.slice(0, 10) === endRaw.slice(0, 10)) {
        // 同日省略年份与重复日期，确保 1280px 桌面终端头完整显示不截断
        spanText = startRaw.slice(5, 19) + "–" + endRaw.slice(11, 19);
      } else if (startRaw.length >= 16 && endRaw.length >= 16) {
        spanText = startRaw.slice(5, 16) + "–" + endRaw.slice(5, 16);
      } else {
        spanText = startRaw + "–" + endRaw;
      }
    } else if (startRaw.length >= 19) {
      spanText = startRaw.slice(5, 19);
    }
    const compact =
      spanText +
      " · 耗时 " + formatDuration(run && run.duration_sec) +
      " · 成功 " + ((run && run.ok_accounts) || 0) + "/" + ((run && run.total_accounts) || 0);
    const full =
      "开始：" + (startRaw || "-") +
      " ｜ 结束：" + (endRaw || "-") +
      " ｜ 耗时：" + formatDuration(run && run.duration_sec) +
      " ｜ 成功：" + ((run && run.ok_accounts) || 0) + "/" + ((run && run.total_accounts) || 0);
    return { compact, full };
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
        const startRaw = String(m.started_at || "");
        const startShort = startRaw.length >= 19 ? startRaw.slice(5, 19) : startRaw;
        const metaEl = $("log-viewer-meta");
        metaEl.textContent = (MODE_LABEL[m.mode] || m.mode || "运行") + " · " + (startShort || "刚刚") + " 启动";
        metaEl.title = "模式：" + (MODE_LABEL[m.mode] || m.mode || "") + " ｜ 启动于：" + (startRaw || "-");
        $("btn-log-stop").classList.remove("hidden");
        $("btn-delete-run").classList.add("hidden");
        if (!state.liveTimer && state.tab === "logs") {
          state.liveTimer = setInterval(() => {
            if (document.hidden || state.tab !== "logs") return;
            pollSelectedRun(state.liveReqSeq, false).catch(() => {});
          }, 1400);
        }
      } else {
        $("btn-log-stop").classList.add("hidden");
        $("btn-delete-run").classList.remove("hidden");
        stopLiveTimer();
        const run = res.run || {};
        const sm = STATUS_META[run.status] || [run.status || "已结束", "badge-muted"];
        $("log-viewer-title").textContent = "任务 #" + reqRunId + " · " + sm[0];
        const metaInfo = formatRunMetaCompact(run);
        const metaEl = $("log-viewer-meta");
        metaEl.textContent = metaInfo.compact;
        metaEl.title = metaInfo.full;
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

    const togglePasswordField = (inp, btn, hideLabel, showLabel) => {
      if (!inp || !btn) return;
      const toPlain = inp.type === "password";
      inp.type = toPlain ? "text" : "password";
      btn.setAttribute("aria-pressed", toPlain ? "true" : "false");
      btn.setAttribute("aria-label", toPlain ? (hideLabel || "隐藏密码") : (showLabel || "显示密码"));
    };

    $("btn-toggle-pwd").onclick = () => {
      togglePasswordField($("login-password"), $("btn-toggle-pwd"), "隐藏密码", "显示密码");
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
      if (state.modalBusy) return;
      const cb = state.confirmCallback;
      if (!cb) {
        closeModal("modal-confirm");
        return;
      }
      setModalBusy(true);
      const okBtn = $("btn-confirm-ok");
      const cancelBtn = $("btn-confirm-cancel");
      cancelBtn.disabled = true;
      try {
        await withBusyButton(okBtn, "处理中...", async () => {
          await cb();
        });
        setModalBusy(false);
        closeModal("modal-confirm", true);
      } catch (e) {
        setModalBusy(false);
        showToast(e.message, true);
      } finally {
        cancelBtn.disabled = false;
      }
    };

    // 统一修改备注弹窗交互
    $("remark-input").addEventListener("input", updateRemarkCounter);
    $("btn-remark-clear").onclick = () => {
      if (state.modalBusy) return;
      const inp = $("remark-input");
      inp.value = "";
      updateRemarkCounter();
      inp.focus();
    };
    $("remark-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      if (state.modalBusy || !state.remarkTargetId) return;
      const fb = $("remark-feedback");
      fb.classList.add("hidden");
      const newRemark = $("remark-input").value.trim();
      setModalBusy(true);
      try {
        await withBusyButton($("btn-remark-submit"), "保存中...", async () => {
          await api("/api/accounts/" + encodeURIComponent(state.remarkTargetId), {
            method: "PATCH",
            body: { remark: newRemark },
          });
        });
        setModalBusy(false);
        closeModal("modal-remark", true);
        showToast(newRemark ? "账号备注已更新" : "账号备注已清除");
        await loadOverview(false);
      } catch (e) {
        setModalBusy(false);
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

    // 近 7 天趋势柱图悬停/点击明细交互
    const trendChart = $("overview-trend-chart");
    if (trendChart) {
      const showDay = (target) => {
        const col = target && target.closest ? target.closest("[data-trend-idx]") : null;
        if (!col) return;
        const idx = Number(col.dataset.trendIdx);
        const item = state.trendItems[idx];
        if (!item) return;
        trendChart.querySelectorAll(".trend-col").forEach((c) => c.classList.toggle("active", c === col));
        const detailEl = $("trend-hover-detail");
        if (detailEl) detailEl.textContent = formatTrendDayDetail(item);
      };
      trendChart.addEventListener("mouseover", (ev) => showDay(ev.target));
      trendChart.addEventListener("focusin", (ev) => showDay(ev.target));
      trendChart.addEventListener("click", (ev) => showDay(ev.target));
    }

    // 账号排序与批量启停交互
    $("account-sort-select").addEventListener("change", (ev) => {
      state.accountSort = ev.target.value || "priority";
      renderAccountsManage((state.overview && state.overview.accounts) || []);
    });
    $("acc-select-all").addEventListener("change", (ev) => {
      const checked = Boolean(ev.target.checked);
      document.querySelectorAll("#accounts-manage-list [data-acc-select]").forEach((cb) => {
        const id = String(cb.dataset.accSelect || "");
        if (!id) return;
        cb.checked = checked;
        if (checked) state.selectedAccountIds.add(id);
        else state.selectedAccountIds.delete(id);
      });
      const visibleIds = Array.from(document.querySelectorAll("#accounts-manage-list [data-acc-select]")).map(
        (cb) => String(cb.dataset.accSelect || "")
      );
      updateBatchBar(visibleIds);
    });
    $("accounts-manage-list").addEventListener("change", (ev) => {
      const cb = ev.target.closest("[data-acc-select]");
      if (!cb) return;
      const id = String(cb.dataset.accSelect || "");
      if (!id) return;
      if (cb.checked) state.selectedAccountIds.add(id);
      else state.selectedAccountIds.delete(id);
      const visibleIds = Array.from(document.querySelectorAll("#accounts-manage-list [data-acc-select]")).map(
        (el) => String(el.dataset.accSelect || "")
      );
      updateBatchBar(visibleIds);
    });
    $("btn-batch-clear").onclick = () => {
      state.selectedAccountIds.clear();
      renderAccountsManage((state.overview && state.overview.accounts) || []);
    };

    const runBatchToggle = async (targetEnabled, btn) => {
      if (state.batchBusy) return;
      const allAccounts = (state.overview && state.overview.accounts) || [];
      const targets = allAccounts.filter(
        (a) => state.selectedAccountIds.has(String(a.id)) && Boolean(a.enabled) !== targetEnabled
      );
      if (!targets.length) {
        showToast(targetEnabled ? "所选账号均已处于启用状态" : "所选账号均已处于暂停状态");
        return;
      }
      const otherBtn = targetEnabled ? $("btn-batch-pause") : $("btn-batch-enable");
      const exportBtn = $("btn-batch-export");
      const clearBtn = $("btn-batch-clear");
      const checkAll = $("acc-select-all");
      let okCnt = 0;
      let failCnt = 0;
      let authExpired = false;
      try {
        await withBusyButton(btn, targetEnabled ? "批量启用中..." : "批量暂停中...", async () => {
          state.batchBusy = true;
          if (otherBtn) otherBtn.disabled = true;
          if (exportBtn) exportBtn.disabled = true;
          if (clearBtn) clearBtn.disabled = true;
          if (checkAll) checkAll.disabled = true;
          document.querySelectorAll("#accounts-manage-list [data-acc-select]").forEach((el) => {
            el.disabled = true;
          });
          for (let i = 0; i < targets.length; i++) {
            try {
              await api("/api/accounts/" + encodeURIComponent(targets[i].id), {
                method: "PATCH",
                body: { enabled: targetEnabled },
              });
              okCnt += 1;
            } catch (e) {
              if (e && e.status === 401) {
                authExpired = true;
                break;
              }
              failCnt += 1;
            }
          }
        });
        if (authExpired) return;
        state.selectedAccountIds.clear();
        if (failCnt > 0) {
          showToast("已完成 " + okCnt + " 个账号，失败 " + failCnt + " 个", true);
        } else {
          showToast((targetEnabled ? "已批量启用 " : "已批量暂停 ") + okCnt + " 个账号");
        }
        await loadOverview(false);
      } finally {
        state.batchBusy = false;
        if (clearBtn) clearBtn.disabled = false;
        if (!authExpired) {
          renderAccountsManage((state.overview && state.overview.accounts) || []);
        }
      }
    };
    $("btn-batch-enable").onclick = () => runBatchToggle(true, $("btn-batch-enable"));
    $("btn-batch-pause").onclick = () => runBatchToggle(false, $("btn-batch-pause"));
    $("btn-batch-export").onclick = () => openExportModal("selected");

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
      resetImportPreview();
      updateImportFileIndicator();
      openModal("modal-import", $("import-raw"));
    };
    $("btn-open-export-modal").onclick = () => openExportModal();

    // 导入弹窗：文件选择、拖拽上传、清空与预检
    const dropzone = $("import-dropzone");
    const fileInput = $("import-file-input");
    if ($("btn-import-choose-file") && fileInput) {
      $("btn-import-choose-file").onclick = (ev) => {
        ev.stopPropagation();
        fileInput.click();
      };
    }
    if ($("btn-import-clear-file")) {
      $("btn-import-clear-file").onclick = (ev) => {
        ev.stopPropagation();
        state.importFilename = "";
        if ($("import-raw")) $("import-raw").value = "";
        if (fileInput) fileInput.value = "";
        if ($("import-feedback")) $("import-feedback").classList.add("hidden");
        resetImportPreview();
        updateImportFileIndicator();
      };
    }
    if (dropzone && fileInput) {
      dropzone.onclick = () => fileInput.click();
      dropzone.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          fileInput.click();
        }
      });
      dropzone.addEventListener("dragover", (ev) => {
        ev.preventDefault();
        dropzone.classList.add("is-dragover");
      });
      dropzone.addEventListener("dragleave", () => {
        dropzone.classList.remove("is-dragover");
      });
      dropzone.addEventListener("drop", (ev) => {
        ev.preventDefault();
        dropzone.classList.remove("is-dragover");
        const f = ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files[0];
        if (f) loadImportFile(f);
      });
      fileInput.addEventListener("change", () => {
        const f = fileInput.files && fileInput.files[0];
        if (f) loadImportFile(f);
      });
    }
    if ($("import-raw")) {
      $("import-raw").addEventListener("input", () => {
        resetImportPreview();
        updateImportFileIndicator();
      });
    }
    if ($("import-conflict-mode")) {
      $("import-conflict-mode").addEventListener("change", () => {
        if ($("import-preview-box") && !$("import-preview-box").classList.contains("hidden")) {
          runImportPreview($("btn-import-preview"));
        }
      });
    }
    if ($("btn-import-preview")) {
      $("btn-import-preview").onclick = () => runImportPreview($("btn-import-preview"));
    }

    // 导出弹窗：范围切换、格式切换、选项联动、复制与下载
    document.querySelectorAll("#export-scope-group [data-export-scope]").forEach((btn) => {
      btn.onclick = () => {
        if (btn.disabled) return;
        state.exportScope = btn.dataset.exportScope || "all";
        updateExportScopeView();
      };
    });
    if ($("export-format-grid")) {
      $("export-format-grid").addEventListener("click", (ev) => {
        const card = ev.target.closest("[data-export-fmt]");
        if (!card) return;
        const fmt = card.dataset.exportFmt;
        if (!fmt || fmt === state.exportFormat) return;
        state.exportFormat = fmt;
        renderExportFormatGrid();
        syncExportFormatOptions(true);
      });
    }
    if ($("export-rt-only")) {
      $("export-rt-only").addEventListener("change", () => syncExportFormatOptions(false));
    }
    if ($("export-include-remark")) {
      $("export-include-remark").addEventListener("change", () => syncExportFormatOptions(false));
    }
    if ($("btn-export-copy")) {
      $("btn-export-copy").onclick = () => runExportAction("copy", $("btn-export-copy"));
    }
    if ($("btn-export-download")) {
      $("btn-export-download").onclick = () => runExportAction("download", $("btn-export-download"));
    }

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

    // 页面切回前台时立即同步数据与时间轴指针（尊重弹窗与账号页操作守卫）
    document.addEventListener("visibilitychange", () => {
      if (document.hidden || $("app-view").classList.contains("hidden")) return;
      if (state.tab === "overview" || state.tab === "accounts") {
        if (!shouldPauseBackgroundOverviewPoll()) {
          loadOverview(true).catch(() => {});
        }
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
      if (state.logSearchDebounce) clearTimeout(state.logSearchDebounce);
      state.logSearchDebounce = setTimeout(() => {
        state.logSearchDebounce = null;
        renderLogConsole(false);
      }, 100);
    });
    $("btn-clear-log-search").onclick = () => {
      if (state.logSearchDebounce) {
        clearTimeout(state.logSearchDebounce);
        state.logSearchDebounce = null;
      }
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

    // 短信发码与登录（先清洗空格、横杠及 +86/0086/86 前缀，与后端 normalize_phone 对齐）
    $("btn-send-sms").onclick = async () => {
      const phone = normalizeCnPhone($("sms-phone").value);
      const fb = $("sms-feedback");
      fb.classList.add("hidden");
      if (!/^1[3-9]\d{9}$/.test(phone)) {
        fb.className = "alert alert-danger";
        fb.textContent = "请输入有效的 11 位中国大陆手机号（可带 +86 前缀）";
        fb.classList.remove("hidden");
        $("sms-phone").focus();
        return;
      }
      $("sms-phone").value = phone;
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
      const phone = normalizeCnPhone($("sms-phone").value);
      const code = $("sms-code").value.trim();
      fb.classList.add("hidden");
      if (!/^1[3-9]\d{9}$/.test(phone)) {
        fb.className = "alert alert-danger";
        fb.textContent = "请输入有效的 11 位中国大陆手机号（可带 +86 前缀）";
        fb.classList.remove("hidden");
        $("sms-phone").focus();
        return;
      }
      $("sms-phone").value = phone;
      if (!code) {
        fb.className = "alert alert-danger";
        fb.textContent = "请输入收到的短信验证码";
        fb.classList.remove("hidden");
        $("sms-code").focus();
        return;
      }
      setModalBusy(true);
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
        setModalBusy(false);
        closeModal("modal-sms", true);
        await loadOverview(false);
      } catch (e) {
        setModalBusy(false);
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
      if (!rawText.trim()) {
        fb.className = "alert alert-danger";
        fb.textContent = "请至少粘贴凭据内容或选择一个本地凭据文件";
        fb.classList.remove("hidden");
        $("import-raw").focus();
        return;
      }
      setModalBusy(true);
      try {
        await withBusyButton($("btn-import-submit"), "校验导入中...", async () => {
          const res = await api("/api/accounts/import", {
            method: "POST",
            body: {
              raw_text: rawText,
              filename: state.importFilename || "",
              remark: $("import-remark").value.trim(),
              conflict_mode: ($("import-conflict-mode") && $("import-conflict-mode").value) || "merge",
              dry_run: false,
            },
          });
          showToast(res.message || "导入成功");
          $("import-raw").value = "";
          $("import-remark").value = "";
          state.importFilename = "";
          if ($("import-file-input")) $("import-file-input").value = "";
          resetImportPreview();
          updateImportFileIndicator();
        });
        setModalBusy(false);
        closeModal("modal-import", true);
        await loadOverview(false);
      } catch (e) {
        setModalBusy(false);
        fb.className = "alert alert-danger";
        fb.textContent = e.message;
        fb.classList.remove("hidden");
        if (e && e.data && Array.isArray(e.data.errors) && e.data.errors.length) {
          renderImportPreview({
            detected_format: e.data.detected_format || "校验失败",
            valid_count: 0,
            preview: [],
            errors: e.data.errors,
          });
        }
      }
    });

    // 委托处理动态列表操作
    document.body.addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button");
      if (!btn || btn.disabled) return;
      if (btn.dataset.togglePwdTarget) {
        const targetInp = $(btn.dataset.togglePwdTarget);
        togglePasswordField(targetInp, btn, "隐藏密码", "显示密码");
        return;
      }
      if (btn.dataset.toggleNotifyEye) {
        const wrap = btn.closest(".pwd-input-wrap");
        const targetInp = wrap && wrap.querySelector("input");
        togglePasswordField(targetInp, btn, "隐藏内容", "显示密钥");
        return;
      }
      if (btn.dataset.testChannel) {
        runNotifyTest(btn.dataset.testChannel, btn);
        return;
      }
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
      if (btn.dataset.aliasTarget && btn.dataset.aliasCode) {
        appendTaskAliasToInput(btn.dataset.aliasTarget, btn.dataset.aliasCode);
        return;
      }
      if (btn.dataset.accCopy) {
        const accList = (state.overview && state.overview.accounts) || [];
        const targetAcc = accList.find((a) => String(a.id) === String(btn.dataset.accCopy));
        if (!targetAcc) {
          showToast("未找到该账号信息", true);
          return;
        }
        try {
          await copyTextSafe(buildMaskedAccountSummary(targetAcc));
          showToast("已复制脱敏账号状态摘要（不含任何令牌原文）");
        } catch (_) {
          showToast("浏览器限制了剪贴板权限，请检查环境", true);
        }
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

    // 定时计划保存与恢复推荐三档
    $("btn-add-schedule").onclick = () => {
      const count = document.querySelectorAll("#schedule-rows .schedule-row").length;
      if (count >= MAX_SCHEDULES) {
        showToast("最多支持配置 " + MAX_SCHEDULES + " 个定时节点", true);
        return;
      }
      appendScheduleRow({ name: "自定义节点", time: "09:00", mode: "full", enabled: true });
      refreshSchedulePreview();
    };

    $("btn-reset-recommended-schedules").onclick = () => {
      const applyRecommended = () => {
        $("scheduler-enabled").checked = true;
        renderSchedulerForm({ enabled: true, schedules: RECOMMENDED_SCHEDULES });
        showToast("已载入推荐三档（07:00 / 12:00 / 23:30），点击「保存定时计划」后生效");
      };
      const curCount = document.querySelectorAll("#schedule-rows .schedule-row").length;
      if (!curCount) {
        applyRecommended();
        return;
      }
      openConfirmModal({
        title: "恢复推荐定时三档",
        desc: "将当前编辑区的定时节点替换为推荐三档（07:00 早间签到、12:00 午间补漏、23:30 夜猫子窗口）吗？",
        extra: "该操作仅更新当前表单草稿，需点击「保存定时计划」才会正式写入服务器配置。",
        confirmText: "载入推荐三档",
        tone: "info",
        onConfirm: async () => {
          applyRecommended();
        },
      });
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
      if (state.notifyBusy) return;
      const draft = collectNotifyFormPayload();
      await withBusyButton($("btn-save-notify"), "保存中...", async () => {
        try {
          const res = await api("/api/config/notify", { method: "PUT", body: draft.payload });
          showToast(res.message || "推送配置已保存");
          if (!state.config) state.config = {};
          state.config.notify = res.notify || {};
          renderNotifyForm(res.notify || {});
          loadOverview(true).catch(() => {});
        } catch (e) {
          showToast(e.message, true);
        }
      });
    });

    $("btn-test-notify").onclick = () => runNotifyTest("", $("btn-test-notify"));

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
          ["pwd-old", "pwd-new", "pwd-confirm"].forEach((pid) => {
            const el = $(pid);
            if (el) {
              el.value = "";
              el.type = "password";
            }
            const eye = document.querySelector('[data-toggle-pwd-target="' + pid + '"]');
            if (eye) {
              eye.setAttribute("aria-pressed", "false");
              eye.setAttribute("aria-label", "显示密码");
            }
          });
          enterLoginView("密码修改成功，请使用新密码重新登录");
        } catch (e) {
          showToast(e.message, true);
        }
      });
    });

    // 导出脱敏日志（纯前端 Blob 下载，零外链且离线可用）
    $("btn-export-log").onclick = () => {
      if (!state.selectedRunId || !state.liveLines.length) {
        showToast("当前没有可导出的日志内容", true);
        return;
      }
      try {
        const header = [
          "# WorkBuddy 自动签到管理面板 · 脱敏运行日志导出",
          "# 任务编号：#" + state.selectedRunId,
          "# 导出时间（北京时间）：" + getBeijingDateKey(0).date + " " + getBeijingDateParts().text,
          "# 总行数：" + state.liveLines.length,
          "------------------------------------------------------------",
          "",
        ].join("\n");
        const content = header + state.liveLines.join("\n") + "\n";
        const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = "workbuddy-run-" + state.selectedRunId + "-" + getBeijingDateKey(0).date.replace(/-/g, "") + ".txt";
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        showToast("已导出脱敏日志（共 " + state.liveLines.length + " 行）");
      } catch (_) {
        showToast("导出日志文件失败，请改用「复制全文」", true);
      }
    };

    // 删除单条已完成执行记录（兼容后端新接口，老版本优雅降级提示）
    $("btn-delete-run").onclick = () => {
      if (!state.selectedRunId) return;
      if (state.selectedRunWasRunning) {
        showToast("运行中的任务不可删除，请先中止或等待结束", true);
        return;
      }
      const delId = state.selectedRunId;
      openConfirmModal({
        title: "删除执行日志记录",
        desc: "确认永久删除任务 #" + delId + " 的运行记录与日志正文吗？",
        extra: "删除后不可恢复；该操作不影响账号保险库与已同步的积分资产。",
        confirmText: "确认删除",
        danger: true,
        onConfirm: async () => {
          try {
            const res = await api("/api/runs/" + encodeURIComponent(delId), { method: "DELETE" });
            showToast(res.message || "已删除任务 #" + delId);
            state.selectedRunId = null;
            state.liveLines = [];
            state.liveOffset = 0;
            await loadRunsList(false);
            loadOverview(true).catch(() => {});
          } catch (e) {
            if (e.status === 405) {
              throw new Error("当前服务端版本暂不支持删除单条运行记录");
            }
            throw e;
          }
        },
      });
    };

    // 清空已完成历史日志
    $("btn-clear-runs").onclick = () => {
      const completedCount = state.runs.filter((r) => r.status !== "running").length;
      if (!completedCount) {
        showToast("当前没有可清空的已完成历史记录");
        return;
      }
      openConfirmModal({
        title: "清空已完成的历史日志",
        desc: "确认清空全部已结束的运行历史与日志正文吗？",
        extra: "正在运行中的任务会被保留；账号数据、定时计划与推送配置均不受影响。",
        confirmText: "确认清空历史",
        danger: true,
        onConfirm: async () => {
          try {
            const res = await api("/api/runs/clear", { method: "POST", body: {} });
            showToast(res.message || "已完成历史日志已清空");
            state.selectedRunId = null;
            state.liveLines = [];
            state.liveOffset = 0;
            await loadRunsList(false);
            loadOverview(true).catch(() => {});
          } catch (e) {
            if (e.status === 404 || e.status === 405) {
              throw new Error("当前服务端版本暂不支持一键清空历史记录");
            }
            throw e;
          }
        },
      });
    };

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
    renderTaskAliasCheatSheet();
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
