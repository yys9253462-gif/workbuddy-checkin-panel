# -*- coding: utf-8 -*-
"""数据持久化层：配置管理、令牌保险库、运行记录数据库与会话存储。"""

import base64
import copy
import datetime
import json
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

# 北京时区常量（固定东八区，避免依赖系统时区数据包）
TZ_SHANGHAI = datetime.timezone(datetime.timedelta(hours=8))

# 国内版已知合法令牌签发域集合
ALLOWED_ISSUERS = {
    "https://www.codebuddy.cn/auth/realms/copilot",
    "https://www.workbuddy.cn/auth/realms/copilot",
    "https://copilot.tencent.com/auth/realms/copilot",
}

# 默认定时计划（北京时间）：覆盖晨签、午检与 23:00-08:00 夜猫子窗口
DEFAULT_SCHEDULES = [
    {
        "id": "sch-morning",
        "name": "早间签到",
        "time": "07:00",
        "mode": "full",
        "enabled": True,
    },
    {
        "id": "sch-noon",
        "name": "午间补漏",
        "time": "12:00",
        "mode": "full",
        "enabled": True,
    },
    {
        "id": "sch-night",
        "name": "夜猫子窗口",
        "time": "23:30",
        "mode": "full",
        "enabled": True,
    },
]

# 默认配置结构
DEFAULT_CONFIG = {
    "auth": {
        "password_salt": "",
        "password_hash": "",
        "session_ttl_hours": 168,
    },
    "scheduler": {
        "enabled": True,
        "schedules": DEFAULT_SCHEDULES,
    },
    "task_options": {
        "tasks": "",
        "skip_tasks": "",
        "mp_gap": 45,
        "action_gap": 1.5,
        "makeup_max_per_run": 0,
        "no_desktop": False,
        "activity_chat_fallback": True,
        "activity_force_chat": False,
        "run_timeout_minutes": 45,
        "keep_runs": 120,
    },
    "notify": {
        "policy": "fail",
        "pushplus_token": "",
        "bark_url": "",
        "wxpusher_app_token": "",
        "wxpusher_uid": "",
        "serverchan_sendkey": "",
        "wecom_webhook": "",
        "dingtalk_webhook": "",
        "dingtalk_secret": "",
    },
}

# 敏感配置字段名集合（接口返回前端时统一脱敏）
NOTIFY_SECRET_FIELDS = {
    "pushplus_token",
    "bark_url",
    "wxpusher_app_token",
    "wxpusher_uid",
    "serverchan_sendkey",
    "wecom_webhook",
    "dingtalk_webhook",
    "dingtalk_secret",
}


def now_shanghai() -> datetime.datetime:
    """获取当前北京时间对象。"""
    return datetime.datetime.now(TZ_SHANGHAI)


def now_str() -> str:
    """获取当前北京时间字符串（精确到秒）。"""
    return now_shanghai().strftime("%Y-%m-%d %H:%M:%S")


def mask_phone(phone: str) -> str:
    """手机号或账号标识脱敏显示。"""
    text = str(phone or "").strip()
    if len(text) >= 7:
        return f"{text[:3]}****{text[-2:]}"
    if len(text) >= 4:
        return f"{text[:2]}**{text[-1:]}"
    return text or "未知账号"


def mask_secret_preview(value: str) -> str:
    """把通知密钥脱敏为首尾可见的摘要，绝不返回原文。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}****{text[-4:]}"


def decode_jwt_payload(token: str) -> dict:
    """本地解析令牌载荷（不验签，仅提取时间、类型与签发域元数据）。"""
    tok = str(token or "").strip()
    if not tok or tok.count(".") != 2 or not tok.startswith("eyJ"):
        return {}
    try:
        seg = tok.split(".")[1]
        pad = "=" * ((4 - len(seg) % 4) % 4)
        raw = base64.urlsafe_b64decode(seg + pad)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def inspect_token_meta(token: str) -> dict:
    """提取单条令牌的安全元数据摘要（不含任何原文）。"""
    tok = str(token or "").strip()
    if not tok:
        return {
            "present": False,
            "valid_jwt": False,
            "typ": "",
            "iss": "",
            "user": "",
            "iat_str": "",
            "exp_ts": 0,
            "exp_str": "",
            "days_left": None,
            "expired": False,
        }
    is_jwt = tok.startswith("eyJ") and tok.count(".") == 2
    payload = decode_jwt_payload(tok) if is_jwt else {}
    exp_ts = int(payload.get("exp") or 0)
    iat_ts = int(payload.get("iat") or 0)
    now_ts = int(time.time())
    exp_str = ""
    iat_str = ""
    days_left = None
    expired = False
    if iat_ts > 0:
        iat_str = datetime.datetime.fromtimestamp(iat_ts, TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M")
    if exp_ts > 0:
        exp_str = datetime.datetime.fromtimestamp(exp_ts, TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M")
        days_left = round((exp_ts - now_ts) / 86400.0, 1)
        expired = exp_ts <= now_ts
    return {
        "present": True,
        "valid_jwt": is_jwt and bool(payload),
        "typ": str(payload.get("typ") or ""),
        "iss": str(payload.get("iss") or ""),
        "user": str(payload.get("preferred_username") or ""),
        "iat_str": iat_str,
        "exp_ts": exp_ts,
        "exp_str": exp_str,
        "days_left": days_left,
        "expired": expired,
    }


def validate_credential_pair(access_token: str, refresh_token: str) -> list:
    """本地校验访问令牌与刷新令牌结构，返回错误提示列表（为空代表通过）。"""
    errors = []
    at = str(access_token or "").strip()
    rt = str(refresh_token or "").strip()
    if not at and not rt:
        return ["访问令牌与刷新令牌不能同时为空"]
    for label, tok, expected_typ in (
        ("访问令牌", at, "Bearer"),
        ("刷新令牌", rt, "Offline"),
    ):
        if not tok:
            continue
        if "$wbEncrypted" in tok or '"envelope"' in tok:
            errors.append(f"{label}是新版客户端加密信封，无法直接导入，请改用面板内的短信验证码登录")
            continue
        if not tok.startswith("eyJ") or tok.count(".") != 2:
            errors.append(f"{label}格式不正确（应为标准三段式令牌，当前长度 {len(tok)}）")
            continue
        payload = decode_jwt_payload(tok)
        if not payload:
            errors.append(f"{label}内容损坏，无法解析载荷")
            continue
        typ = str(payload.get("typ") or "")
        iss = str(payload.get("iss") or "")
        if typ and typ != expected_typ:
            errors.append(f"{label}类型异常（期望 {expected_typ}，实际为 {typ}），可能把两个令牌填反了")
        if iss and iss not in ALLOWED_ISSUERS:
            errors.append(f"{label}签发域不受国内版支持：{iss[:80]}")
    return errors


def parse_credential_lines(raw_text: str) -> tuple:
    """解析多行导入文本，返回 (合法账号列表, 错误明细列表)。"""
    valid_items = []
    errors = []
    text = str(raw_text or "").replace("@", "\n")
    for idx, line in enumerate(text.splitlines(), 1):
        item = line.strip().strip('"').strip("'").strip()
        if not item or item.startswith("#"):
            continue
        if "$wbEncrypted" in item or '"envelope"' in item:
            errors.append(f"第 {idx} 行是新版客户端加密信封，请使用短信验证码登录获取明文凭据")
            continue
        parts = item.split(":", 2)
        phone, at, rt = "", "", ""
        if len(parts) == 3:
            phone, at, rt = parts[0].strip(), parts[1].strip(), parts[2].strip()
        elif len(parts) == 2:
            left, right = parts[0].strip(), parts[1].strip()
            if left.startswith("eyJ"):
                at, rt = left, right
                phone = str(decode_jwt_payload(at).get("preferred_username") or "").strip()
            else:
                phone, rt = left, right
        else:
            meta = inspect_token_meta(item)
            if meta["typ"] == "Offline":
                rt = item
                phone = meta["user"]
            elif meta["typ"] == "Bearer" or item.startswith("eyJ"):
                at = item
                phone = meta["user"]
            else:
                errors.append(f"第 {idx} 行无法识别格式，请按「手机号:访问令牌:刷新令牌」填写")
                continue
        if not phone:
            phone = str(decode_jwt_payload(at).get("preferred_username") or "").strip()
        if not phone:
            phone = str(decode_jwt_payload(rt).get("preferred_username") or "").strip()
        if not phone:
            errors.append(f"第 {idx} 行缺少手机号且无法从令牌反推，请补充「手机号:」前缀")
            continue
        pair_errors = validate_credential_pair(at, rt)
        if pair_errors:
            errors.append(f"第 {idx} 行（{mask_phone(phone)}）：{'；'.join(pair_errors)}")
            continue
        valid_items.append({"phone": phone, "access_token": at, "refresh_token": rt})
    return valid_items, errors


def _atomic_write_json(path: Path, payload: dict, mode: int = 0o600) -> None:
    """以原子替换方式写入敏感配置文件，避免中断写入半截文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        try:
            os.fchmod(fd, mode)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "wb") as fp:
            fp.write(raw)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp_name, str(path))
        try:
            os.chmod(str(path), mode)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并配置字典，保证新增默认字段向后兼容。"""
    merged = copy.deepcopy(base)
    if not isinstance(override, dict):
        return merged
    for key, val in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(val, dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


class PanelStore:
    """面板统一数据访问对象（线程安全）。"""

    def __init__(self, data_dir: str):
        self.data_dir = Path(data_dir).resolve()
        self.state_dir = self.data_dir / "state"
        self.config_path = self.data_dir / "config.json"
        self.vault_path = self.data_dir / "accounts_vault.json"
        self.db_path = self.data_dir / "panel.db"
        self._lock = threading.RLock()

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(self.data_dir), 0o700)
            os.chmod(str(self.state_dir), 0o700)
        except OSError:
            pass

        self._init_db()
        if not self.config_path.exists():
            _atomic_write_json(self.config_path, copy.deepcopy(DEFAULT_CONFIG), 0o600)
        if not self.vault_path.exists():
            _atomic_write_json(self.vault_path, {}, 0o600)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        trigger_type TEXT NOT NULL,
                        mode TEXT NOT NULL,
                        target_account TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL,
                        started_at TEXT NOT NULL,
                        finished_at TEXT NOT NULL DEFAULT '',
                        duration_sec REAL NOT NULL DEFAULT 0,
                        exit_code INTEGER,
                        total_accounts INTEGER NOT NULL DEFAULT 0,
                        ok_accounts INTEGER NOT NULL DEFAULT 0,
                        fail_accounts INTEGER NOT NULL DEFAULT 0,
                        summary_json TEXT NOT NULL DEFAULT '{}',
                        log_text TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS sessions (
                        token_hash TEXT PRIMARY KEY,
                        created_at INTEGER NOT NULL,
                        expires_at INTEGER NOT NULL,
                        client_ip TEXT NOT NULL DEFAULT '',
                        user_agent TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS login_attempts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        client_ip TEXT NOT NULL,
                        attempted_at INTEGER NOT NULL,
                        success INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(id DESC);
                    CREATE INDEX IF NOT EXISTS idx_attempts_ip_time ON login_attempts(client_ip, attempted_at);
                    """
                )
            try:
                os.chmod(str(self.db_path), 0o600)
            except OSError:
                pass

    # ---------------- 配置读写 ----------------

    def load_config(self) -> dict:
        """读取完整面板配置（自动补齐缺失默认字段）。"""
        with self._lock:
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            except Exception:
                raw = {}
            return _deep_merge(DEFAULT_CONFIG, raw)

    def save_config(self, cfg: dict) -> dict:
        """保存完整面板配置并返回规范化结果。"""
        with self._lock:
            merged = _deep_merge(DEFAULT_CONFIG, cfg)
            _atomic_write_json(self.config_path, merged, 0o600)
            return merged

    def get_public_config(self) -> dict:
        """返回面向前端展示的脱敏配置（隐藏密码哈希与通知密钥原文）。"""
        cfg = self.load_config()
        notify_raw = cfg.get("notify") or {}
        notify_view = {
            "policy": notify_raw.get("policy", "fail"),
            "configured_channels": [],
            "fields": {},
        }
        channel_checks = [
            ("pushplus", bool(notify_raw.get("pushplus_token"))),
            ("bark", bool(notify_raw.get("bark_url"))),
            ("wxpusher", bool(notify_raw.get("wxpusher_app_token") and notify_raw.get("wxpusher_uid"))),
            ("serverchan", bool(notify_raw.get("serverchan_sendkey"))),
            ("wecom", bool(notify_raw.get("wecom_webhook"))),
            ("dingtalk", bool(notify_raw.get("dingtalk_webhook"))),
        ]
        for ch_name, ok in channel_checks:
            if ok:
                notify_view["configured_channels"].append(ch_name)
        for field in NOTIFY_SECRET_FIELDS:
            val = str(notify_raw.get(field) or "")
            notify_view["fields"][field] = {
                "configured": bool(val),
                "preview": mask_secret_preview(val),
            }
        return {
            "scheduler": cfg.get("scheduler") or {},
            "task_options": cfg.get("task_options") or {},
            "notify": notify_view,
        }

    def update_scheduler_config(self, enabled: bool, schedules: list) -> dict:
        """校验并更新定时计划列表。"""
        time_re = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
        valid_modes = {"full", "query", "refresh", "sign_retry"}
        cleaned = []
        seen_ids = set()
        if not isinstance(schedules, list):
            raise ValueError("定时计划列表格式不正确")
        if len(schedules) > 24:
            raise ValueError("最多支持配置 24 条定时计划")
        for idx, item in enumerate(schedules):
            if not isinstance(item, dict):
                raise ValueError(f"第 {idx + 1} 条计划格式错误")
            t_str = str(item.get("time") or "").strip()
            if not time_re.match(t_str):
                raise ValueError(f"第 {idx + 1} 条时间格式无效（应为 24 小时制 HH:MM）：{t_str}")
            mode = str(item.get("mode") or "full").strip()
            if mode not in valid_modes:
                raise ValueError(f"不支持的执行模式：{mode}")
            sid = str(item.get("id") or "").strip() or f"sch-{secrets.token_hex(4)}"
            if sid in seen_ids:
                sid = f"{sid}-{idx}"
            seen_ids.add(sid)
            name = str(item.get("name") or f"定时任务 {t_str}").strip()[:32]
            cleaned.append(
                {
                    "id": sid,
                    "name": name,
                    "time": t_str,
                    "mode": mode,
                    "enabled": bool(item.get("enabled", True)),
                }
            )
        cleaned.sort(key=lambda x: x["time"])
        with self._lock:
            cfg = self.load_config()
            cfg["scheduler"] = {
                "enabled": bool(enabled),
                "schedules": cleaned,
            }
            self.save_config(cfg)
            return cfg["scheduler"]

    def update_task_options(self, data: dict) -> dict:
        """校验并更新签到任务运行参数。"""
        if not isinstance(data, dict):
            raise ValueError("任务参数格式无效")
        mp_gap = int(data.get("mp_gap", 45))
        if mp_gap < 5 or mp_gap > 180:
            raise ValueError("小程序对话间隔须在 5 至 180 秒之间")
        action_gap = float(data.get("action_gap", 1.5))
        if action_gap < 1.0 or action_gap > 10.0:
            raise ValueError("写动作间隔须在 1.0 至 10.0 秒之间")
        makeup_max = int(data.get("makeup_max_per_run", 0))
        if makeup_max < 0 or makeup_max > 31:
            raise ValueError("单次补签上限须在 0 至 31 之间")
        timeout_min = int(data.get("run_timeout_minutes", 45))
        if timeout_min < 5 or timeout_min > 180:
            raise ValueError("单次超时时间须在 5 至 180 分钟之间")
        keep_runs = int(data.get("keep_runs", 120))
        if keep_runs < 10 or keep_runs > 1000:
            raise ValueError("历史日志保留条数须在 10 至 1000 之间")

        tasks = str(data.get("tasks") or "").strip()[:300]
        skip_tasks = str(data.get("skip_tasks") or "").strip()[:300]
        with self._lock:
            cfg = self.load_config()
            cfg["task_options"] = {
                "tasks": tasks,
                "skip_tasks": skip_tasks,
                "mp_gap": mp_gap,
                "action_gap": round(action_gap, 1),
                "makeup_max_per_run": makeup_max,
                "no_desktop": bool(data.get("no_desktop", False)),
                "activity_chat_fallback": bool(data.get("activity_chat_fallback", True)),
                "activity_force_chat": bool(data.get("activity_force_chat", False)),
                "run_timeout_minutes": timeout_min,
                "keep_runs": keep_runs,
            }
            self.save_config(cfg)
            return cfg["task_options"]

    def update_notify_config(self, data: dict) -> dict:
        """更新通知策略与渠道密钥（空字符串保留原值，传 clear_fields 清空指定渠道）。"""
        if not isinstance(data, dict):
            raise ValueError("通知配置格式无效")
        policy = str(data.get("policy") or "fail").strip()
        if policy not in {"fail", "always", "off"}:
            raise ValueError("通知策略只能为 fail / always / off")
        clear_fields = set(data.get("clear_fields") or [])
        with self._lock:
            cfg = self.load_config()
            notify = cfg.get("notify") or {}
            notify["policy"] = policy
            for field in NOTIFY_SECRET_FIELDS:
                if field in clear_fields:
                    notify[field] = ""
                elif field in data:
                    val = str(data.get(field) or "").strip()
                    if val:
                        notify[field] = val
            cfg["notify"] = notify
            self.save_config(cfg)
        return self.get_public_config()["notify"]

    # ---------------- 账号令牌保险库 ----------------

    def load_vault(self) -> dict:
        """读取完整账号令牌保险库（仅后端内部使用）。"""
        with self._lock:
            try:
                raw = json.loads(self.vault_path.read_text(encoding="utf-8"))
                return raw if isinstance(raw, dict) else {}
            except Exception:
                return {}

    def save_vault(self, vault: dict) -> None:
        """原子写回账号令牌保险库。"""
        with self._lock:
            _atomic_write_json(self.vault_path, vault, 0o600)

    def upsert_account(
        self,
        phone: str,
        access_token: str,
        refresh_token: str,
        remark: str = "",
        enabled: bool = True,
        source: str = "sms",
    ) -> dict:
        """新增或更新单个账号凭据（保留历史统计字段）。"""
        key = str(phone or "").strip()
        if not key:
            raise ValueError("账号手机号不能为空")
        errors = validate_credential_pair(access_token, refresh_token)
        if errors:
            raise ValueError("；".join(errors))
        with self._lock:
            vault = self.load_vault()
            old = vault.get(key) if isinstance(vault.get(key), dict) else {}
            now_min = now_shanghai().strftime("%Y-%m-%d %H:%M")
            vault[key] = {
                "phone": key,
                "access_token": str(access_token or "").strip(),
                "refresh_token": str(refresh_token or "").strip(),
                "updated": now_min,
                "enabled": bool(enabled) if old == {} else bool(old.get("enabled", True)),
                "remark": str(remark).strip()[:40] if remark else str(old.get("remark") or ""),
                "source": source,
                "added_at": old.get("added_at") or now_str(),
                "last_status": old.get("last_status") or "pending",
                "last_message": old.get("last_message") or "刚导入，尚未运行",
                "last_run_at": old.get("last_run_at") or "",
                "last_summary": old.get("last_summary") or {},
            }
            self.save_vault(vault)
            return self._serialize_account_public(key, vault[key])

    def set_account_meta(self, phone: str, enabled=None, remark=None) -> dict:
        """修改账号启用状态或备注。"""
        key = str(phone or "").strip()
        with self._lock:
            vault = self.load_vault()
            if key not in vault:
                raise KeyError("账号不存在")
            if enabled is not None:
                vault[key]["enabled"] = bool(enabled)
            if remark is not None:
                vault[key]["remark"] = str(remark).strip()[:40]
            self.save_vault(vault)
            return self._serialize_account_public(key, vault[key])

    def delete_account(self, phone: str) -> bool:
        """从保险库删除指定账号。"""
        key = str(phone or "").strip()
        with self._lock:
            vault = self.load_vault()
            if key not in vault:
                return False
            del vault[key]
            self.save_vault(vault)
            return True

    def _serialize_account_public(self, key: str, ent: dict) -> dict:
        """构造前端可安全展示的账号摘要（绝不含任何令牌原文）。"""
        at_meta = inspect_token_meta(ent.get("access_token", ""))
        rt_meta = inspect_token_meta(ent.get("refresh_token", ""))
        health = "healthy"
        health_label = "正常"
        if not ent.get("enabled", True):
            health = "paused"
            health_label = "已暂停"
        elif ent.get("last_status") == "auth_failed" or (at_meta["expired"] and (not rt_meta["present"] or rt_meta["expired"])):
            health = "expired"
            health_label = "凭据失效"
        elif rt_meta["present"] and rt_meta["days_left"] is not None and rt_meta["days_left"] <= 7:
            health = "expiring"
            health_label = "即将到期"
        elif at_meta["present"] and at_meta["days_left"] is not None and at_meta["days_left"] <= 5:
            health = "expiring"
            health_label = "待续期"

        return {
            "id": key,
            "masked_phone": mask_phone(key),
            "remark": str(ent.get("remark") or ""),
            "enabled": bool(ent.get("enabled", True)),
            "source": str(ent.get("source") or "manual"),
            "updated": str(ent.get("updated") or ""),
            "added_at": str(ent.get("added_at") or ""),
            "health": health,
            "health_label": health_label,
            "last_status": str(ent.get("last_status") or "pending"),
            "last_message": str(ent.get("last_message") or ""),
            "last_run_at": str(ent.get("last_run_at") or ""),
            "last_summary": ent.get("last_summary") or {},
            "at_meta": {
                "present": at_meta["present"],
                "exp_str": at_meta["exp_str"],
                "days_left": at_meta["days_left"],
                "expired": at_meta["expired"],
                "iss": at_meta["iss"],
            },
            "rt_meta": {
                "present": rt_meta["present"],
                "exp_str": rt_meta["exp_str"],
                "days_left": rt_meta["days_left"],
                "expired": rt_meta["expired"],
            },
        }

    def list_accounts_public(self) -> list:
        """返回全部账号的脱敏视图列表。"""
        vault = self.load_vault()
        return [self._serialize_account_public(k, v) for k, v in vault.items() if isinstance(v, dict)]

    def prepare_engine_state(self, target_phone: str = "") -> list:
        """在执行签到前，把本次要运行的账号同步到引擎隔离状态目录。"""
        with self._lock:
            vault = self.load_vault()
            selected_keys = []
            engine_store = {}
            for key, ent in vault.items():
                if not isinstance(ent, dict):
                    continue
                if target_phone:
                    if key != target_phone:
                        continue
                else:
                    if not ent.get("enabled", True):
                        continue
                selected_keys.append(key)
                row = {
                    "refresh_token": str(ent.get("refresh_token") or ""),
                    "access_token": str(ent.get("access_token") or ""),
                }
                if ent.get("updated"):
                    row["updated"] = str(ent["updated"])
                engine_store[key] = row

            refresh_file = self.state_dir / "wb_refresh_tokens.json"
            token_txt = self.state_dir / "WORKBUDDY_ACCESS_TOKEN.txt"
            _atomic_write_json(refresh_file, engine_store, 0o600)
            try:
                if token_txt.exists():
                    token_txt.unlink()
            except OSError:
                pass
            return selected_keys

    def sync_back_from_engine_state(self, selected_keys: list, account_results: dict) -> None:
        """执行结束后，把引擎轮换产生的新令牌与本次运行摘要安全回写进保险库。"""
        with self._lock:
            vault = self.load_vault()
            refresh_file = self.state_dir / "wb_refresh_tokens.json"
            engine_store = {}
            if refresh_file.exists():
                try:
                    raw = json.loads(refresh_file.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        engine_store = raw
                except Exception:
                    engine_store = {}

            changed = False
            run_time = now_str()
            for key in selected_keys:
                if key not in vault or not isinstance(vault[key], dict):
                    continue
                eng = engine_store.get(key)
                if isinstance(eng, dict):
                    new_rt = str(eng.get("refresh_token") or "").strip()
                    new_at = str(eng.get("access_token") or "").strip()
                    if new_rt and new_rt != vault[key].get("refresh_token"):
                        vault[key]["refresh_token"] = new_rt
                        changed = True
                    if new_at and new_at != vault[key].get("access_token"):
                        vault[key]["access_token"] = new_at
                        changed = True
                    if eng.get("updated") and eng.get("updated") != vault[key].get("updated"):
                        vault[key]["updated"] = str(eng["updated"])
                        changed = True

                res = account_results.get(key)
                if isinstance(res, dict):
                    vault[key]["last_run_at"] = run_time
                    vault[key]["last_status"] = res.get("status", "ok")
                    vault[key]["last_message"] = res.get("message", "")
                    if res.get("summary"):
                        merged_summary = dict(vault[key].get("last_summary") or {})
                        merged_summary.update(res["summary"])
                        vault[key]["last_summary"] = merged_summary
                    changed = True

            if changed:
                self.save_vault(vault)

    # ---------------- 运行历史记录 ----------------

    def create_run(self, trigger_type: str, mode: str, target_account: str, total_accounts: int) -> int:
        """创建一条新的运行记录并返回记录编号。"""
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO runs(trigger_type, mode, target_account, status, started_at, total_accounts)
                    VALUES (?, ?, ?, 'running', ?, ?)
                    """,
                    (trigger_type, mode, target_account, now_str(), int(total_accounts)),
                )
                return int(cur.lastrowid)

    def finish_run(
        self,
        run_id: int,
        status: str,
        duration_sec: float,
        exit_code: int,
        ok_accounts: int,
        fail_accounts: int,
        summary_dict: dict,
        log_text: str,
    ) -> None:
        """写入运行终态、统计结果与脱敏日志，并按配置清理过旧记录。"""
        keep_runs = int(self.load_config().get("task_options", {}).get("keep_runs", 120))
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE runs
                    SET status=?, finished_at=?, duration_sec=?, exit_code=?,
                        ok_accounts=?, fail_accounts=?, summary_json=?, log_text=?
                    WHERE id=?
                    """,
                    (
                        status,
                        now_str(),
                        round(float(duration_sec), 2),
                        int(exit_code) if exit_code is not None else None,
                        int(ok_accounts),
                        int(fail_accounts),
                        json.dumps(summary_dict or {}, ensure_ascii=False),
                        log_text,
                        int(run_id),
                    ),
                )
                conn.execute(
                    """
                    DELETE FROM runs
                    WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT ?)
                    """,
                    (max(10, keep_runs),),
                )

    def mark_stale_runs_interrupted(self) -> int:
        """服务重启时把异常遗留的运行中记录标记为已中断。"""
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    UPDATE runs
                    SET status='cancelled', finished_at=?, log_text=log_text || ?
                    WHERE status='running'
                    """,
                    (now_str(), "\n[面板提示] 服务重启，上一次未结束的任务已自动标记为中断。\n"),
                )
                return int(cur.rowcount)

    def list_runs(self, limit: int = 30) -> list:
        """查询最近运行记录列表（不含大段日志正文）。"""
        limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, trigger_type, mode, target_account, status,
                       started_at, finished_at, duration_sec, exit_code,
                       total_accounts, ok_accounts, fail_accounts, summary_json
                FROM runs
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["target_masked"] = mask_phone(item["target_account"]) if item["target_account"] else "全部启用账号"
            try:
                item["summary"] = json.loads(item.pop("summary_json") or "{}")
            except Exception:
                item["summary"] = {}
            out.append(item)
        return out

    def get_run_detail(self, run_id: int):
        """查询单条运行记录详情（包含完整脱敏日志）。"""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (int(run_id),)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["target_masked"] = mask_phone(item["target_account"]) if item["target_account"] else "全部启用账号"
        try:
            item["summary"] = json.loads(item.pop("summary_json") or "{}")
        except Exception:
            item["summary"] = {}
        return item

    # ---------------- 会话与防爆破存储 ----------------

    def create_session(self, token_hash: str, ttl_seconds: int, client_ip: str, user_agent: str) -> None:
        now_ts = int(time.time())
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now_ts,))
                conn.execute(
                    """
                    INSERT OR REPLACE INTO sessions(token_hash, created_at, expires_at, client_ip, user_agent)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (token_hash, now_ts, now_ts + int(ttl_seconds), client_ip[:64], user_agent[:180]),
                )

    def verify_session(self, token_hash: str) -> bool:
        now_ts = int(time.time())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT expires_at FROM sessions WHERE token_hash=?",
                (token_hash,),
            ).fetchone()
        return bool(row and int(row["expires_at"]) > now_ts)

    def delete_session(self, token_hash: str) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))

    def clear_all_sessions(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM sessions")

    def record_login_attempt(self, client_ip: str, success: bool) -> None:
        now_ts = int(time.time())
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM login_attempts WHERE attempted_at < ?", (now_ts - 86400,))
                conn.execute(
                    "INSERT INTO login_attempts(client_ip, attempted_at, success) VALUES (?, ?, ?)",
                    (client_ip[:64], now_ts, 1 if success else 0),
                )

    def count_recent_failures(self, client_ip: str, window_seconds: int = 300) -> int:
        cutoff = int(time.time()) - int(window_seconds)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM login_attempts
                WHERE client_ip=? AND attempted_at>=? AND success=0
                """,
                (client_ip[:64], cutoff),
            ).fetchone()
        return int(row["cnt"] if row else 0)
