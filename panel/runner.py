# -*- coding: utf-8 -*-
"""签到引擎调度执行器：互斥锁防并发、实时日志脱敏、结果精确解析、测试通知与上游同步。"""

import base64
import hashlib
import hmac
import json
import os
import py_compile
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import requests

from .storage import PanelStore, mask_phone, now_str

# 脱敏正则：彻底遮蔽任何可能出现在日志里的令牌原文
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")
BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.]{16,}", re.IGNORECASE)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# 引擎版本号提取正则
ENGINE_VERSION_RE = re.compile(r"全能签到脚本\s+(v[0-9]+\.[0-9]+(?:\.[0-9]+)?)")

# 汇总报告行解析正则（对齐上游 workbuddy_daily.py v3.55 输出格式）
REPORT_ACCOUNT_RE = re.compile(r"👤\s*账号(\d+)\s+(\S+)")
CREDITS_ARROW_RE = re.compile(r"💰\s*积分:\s*([0-9.]+)\s*→\s*([0-9.]+)(.*)")
CREDITS_TOTAL_RE = re.compile(r"剩余积分合计\s*([0-9.]+)")
GROWTH_LINE_RE = re.compile(
    r"等级([^\s|]+)\s*\|\s*签到连签([^\s天|]+)天\s*\|\s*活跃连签([^\s天|]+)天\s*\|\s*能量([^\s|]+)"
)
UNFINISHED_RE = re.compile(r"⏳\s*(?:桌面任务)?未完成:\s*(.+)")
AUTH_FAIL_LINE_RE = re.compile(r"\[账号(\d+)\].*(?:凭据失效|HTTP\s*401|未授权)")
REFRESH_OK_RE = re.compile(r"🔄\s*(\S+)\s*token已(?:自动)?续期")
REFRESH_FAIL_RE = re.compile(r"⚠️\s*(\S+)\s*续期失败:\s*(.+)")


def sanitize_log_line(line: str) -> str:
    """清理终端控制符并遮蔽任何令牌原文，防止敏感信息写入日志或展示到前端。"""
    clean = ANSI_RE.sub("", str(line or ""))
    clean = JWT_RE.sub("<令牌已脱敏>", clean)
    clean = BEARER_RE.sub(r"\1<令牌已脱敏>", clean)
    return clean


def parse_run_output(
    log_text: str,
    selected_keys: list,
    mode: str,
    exit_code: int,
    cancelled: bool = False,
) -> dict:
    """解析引擎输出日志，返回精准的运行状态与逐账号资产摘要（杜绝死号假绿）。"""
    lines = str(log_text or "").splitlines()
    per_idx = {}
    auth_failed_indices = set()
    refresh_ok_users = set()
    refresh_fail_users = {}

    # 第一遍：扫描实时执行日志中的鉴权失败与续期结果
    for line in lines:
        m_auth = AUTH_FAIL_LINE_RE.search(line)
        if m_auth:
            auth_failed_indices.add(int(m_auth.group(1)))
        m_rok = REFRESH_OK_RE.search(line)
        if m_rok:
            refresh_ok_users.add(m_rok.group(1).strip())
        m_rfail = REFRESH_FAIL_RE.search(line)
        if m_rfail:
            refresh_fail_users[m_rfail.group(1).strip()] = m_rfail.group(2).strip()[:120]

    # 第二遍：解析「各账号运行报告」结构化区块
    in_report = False
    cur_idx = None
    for line in lines:
        if "各账号运行报告" in line:
            in_report = True
            cur_idx = None
            continue
        if not in_report:
            continue
        if "══ 总计 ══" in line:
            in_report = False
            cur_idx = None
            continue

        m_acc = REPORT_ACCOUNT_RE.search(line)
        if m_acc:
            cur_idx = int(m_acc.group(1))
            per_idx[cur_idx] = {
                "idx": cur_idx,
                "masked": m_acc.group(2).strip(),
                "credits_text": "",
                "credits_num": None,
                "credits_expiry": "",
                "usage_text": "",
                "level": "?",
                "checkin_streak": "?",
                "active_streak": "?",
                "energy": "?",
                "unfinished": [],
                "all_done": False,
                "auth_failed": cur_idx in auth_failed_indices,
            }
            continue
        if cur_idx is None:
            continue
        rec = per_idx[cur_idx]
        if "💰" in line:
            m_arr = CREDITS_ARROW_RE.search(line)
            if m_arr:
                rec["credits_num"] = float(m_arr.group(2))
                rec["credits_text"] = f"{m_arr.group(1)} → {m_arr.group(2)}{m_arr.group(3).strip()}"
            else:
                after_icon = line.split("💰", 1)[1].strip()
                rec["credits_text"] = after_icon
                m_tot = CREDITS_TOTAL_RE.search(after_icon)
                if m_tot:
                    try:
                        rec["credits_num"] = float(m_tot.group(1))
                    except ValueError:
                        pass
        elif "有效期" in line or "到期" in line:
            if not rec["credits_expiry"]:
                rec["credits_expiry"] = line.strip()
        elif "📊" in line and "各账号" not in line:
            rec["usage_text"] = line.split("📊", 1)[1].strip()
        elif "🌱" in line:
            m_g = GROWTH_LINE_RE.search(line)
            if m_g:
                rec["level"] = m_g.group(1)
                rec["checkin_streak"] = m_g.group(2)
                rec["active_streak"] = m_g.group(3)
                rec["energy"] = m_g.group(4)
        elif "⏳" in line:
            m_u = UNFINISHED_RE.search(line)
            if m_u:
                raw_items = [x.strip() for x in m_u.group(1).split("、") if x.strip()]
                rec["unfinished"] = raw_items
                if any("凭据失效" in x or "异常中断" in x for x in raw_items):
                    rec["auth_failed"] = True
        elif "✅" in line and "全部完成" in line:
            rec["all_done"] = True

    # 把按 1..N 编号解析出的结果映射回实际账号键名
    account_results = {}
    ok_count = 0
    fail_count = 0

    for idx, key in enumerate(selected_keys, 1):
        if mode == "refresh":
            if key in refresh_ok_users:
                ok_count += 1
                account_results[key] = {
                    "status": "ok",
                    "message": "刷新令牌续期成功",
                    "summary": {},
                }
            elif key in refresh_fail_users:
                fail_count += 1
                account_results[key] = {
                    "status": "auth_failed",
                    "message": f"续期失败：{refresh_fail_users[key]}",
                    "summary": {},
                }
            else:
                # 进程正常退出且未报错，视为暂无需续期或已完成检查
                if exit_code == 0 and not cancelled:
                    ok_count += 1
                    account_results[key] = {
                        "status": "ok",
                        "message": "令牌检查完成",
                        "summary": {},
                    }
                else:
                    fail_count += 1
                    account_results[key] = {
                        "status": "error",
                        "message": "刷新过程异常中止",
                        "summary": {},
                    }
            continue

        if mode == "sign_retry":
            if idx in auth_failed_indices or key in refresh_fail_users:
                fail_count += 1
                account_results[key] = {
                    "status": "auth_failed",
                    "message": "补签检查失败：凭据失效",
                    "summary": {},
                }
            elif exit_code == 0 and not cancelled:
                ok_count += 1
                account_results[key] = {
                    "status": "ok",
                    "message": "补签队列检查完成",
                    "summary": {},
                }
            else:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "补签执行异常",
                    "summary": {},
                }
            continue

        rec = per_idx.get(idx)
        if not rec:
            if idx in auth_failed_indices or key in refresh_fail_users:
                fail_count += 1
                err_msg = refresh_fail_users.get(key) or "凭据失效（未授权）"
                account_results[key] = {
                    "status": "auth_failed",
                    "message": err_msg,
                    "summary": {},
                }
            elif exit_code == 0 and not cancelled:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "日志未返回该账号报告，请查看执行日志",
                    "summary": {},
                }
            else:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "任务异常中断" if not cancelled else "任务已手动中止",
                    "summary": {},
                }
            continue

        if rec["auth_failed"] or (rec["level"] == "?" and not rec["credits_text"]):
            fail_count += 1
            reason = refresh_fail_users.get(key) or "凭据失效，请重新短信登录"
            account_results[key] = {
                "status": "auth_failed",
                "message": reason,
                "summary": {},
            }
        else:
            ok_count += 1
            unfinished = rec["unfinished"]
            summary_payload = {
                "credits_text": rec["credits_text"],
                "credits_num": rec["credits_num"],
                "credits_expiry": rec["credits_expiry"],
                "usage_text": rec["usage_text"],
                "level": rec["level"],
                "checkin_streak": rec["checkin_streak"],
                "active_streak": rec["active_streak"],
                "energy": rec["energy"],
                "unfinished": unfinished,
                "all_done": rec["all_done"],
            }
            if unfinished:
                msg = f"签到正常，尚有未完成项：{'、'.join(unfinished[:3])}"
            else:
                msg = "任务全部完成"
            account_results[key] = {
                "status": "ok",
                "message": msg,
                "summary": summary_payload,
            }

    total_accounts = len(selected_keys)
    if cancelled:
        overall_status = "cancelled"
    elif exit_code != 0:
        overall_status = "failed"
    elif total_accounts > 0 and fail_count == total_accounts:
        overall_status = "failed"
    elif fail_count > 0 and ok_count > 0:
        overall_status = "partial"
    else:
        overall_status = "success"

    public_accounts = []
    for key in selected_keys:
        info = account_results.get(key, {})
        public_accounts.append(
            {
                "masked_phone": mask_phone(key),
                "status": info.get("status", "unknown"),
                "message": info.get("message", ""),
                "summary": info.get("summary", {}),
            }
        )

    return {
        "overall_status": overall_status,
        "total_accounts": total_accounts,
        "ok_accounts": ok_count,
        "fail_accounts": fail_count,
        "account_results": account_results,
        "summary_public": {
            "mode": mode,
            "status": overall_status,
            "accounts": public_accounts,
        },
    }


def send_direct_test_notification(notify_cfg: dict) -> dict:
    """向全部已配置的推送渠道发送一条中文测试消息，返回各渠道投递结果。"""
    title = "WorkBuddy 签到面板 · 测试通知"
    body = (
        f"这是一条来自 WorkBuddy 自动签到管理面板的测试推送。\n"
        f"发送时间（北京时间）：{now_str()}\n"
        f"如果你看到这条消息，说明当前告警渠道已配置连通。"
    )
    results = []
    sess = requests.Session()
    sess.trust_env = False

    # 1. PushPlus 微信推送
    pp_tok = str(notify_cfg.get("pushplus_token") or "").strip()
    if pp_tok:
        try:
            r = sess.post(
                "https://www.pushplus.plus/send",
                json={"token": pp_tok, "title": title, "content": body.replace("\n", "<br>"), "template": "html"},
                timeout=15,
            )
            d = r.json()
            ok = d.get("code") == 200
            results.append({"channel": "微信推送（PushPlus）", "ok": ok, "message": str(d.get("msg") or r.status_code)[:80]})
        except Exception as exc:
            results.append({"channel": "微信推送（PushPlus）", "ok": False, "message": str(exc)[:80]})

    # 2. Bark 苹果端推送
    bark_url = str(notify_cfg.get("bark_url") or "").strip().rstrip("/")
    if bark_url:
        try:
            r = sess.post(bark_url, json={"title": title, "body": body}, timeout=15)
            d = r.json()
            ok = d.get("code") == 200
            results.append({"channel": "苹果端推送（Bark）", "ok": ok, "message": str(d.get("message") or r.status_code)[:80]})
        except Exception as exc:
            results.append({"channel": "苹果端推送（Bark）", "ok": False, "message": str(exc)[:80]})

    # 3. WxPusher
    wx_tok = str(notify_cfg.get("wxpusher_app_token") or "").strip()
    wx_uid = str(notify_cfg.get("wxpusher_uid") or "").strip()
    if wx_tok and wx_uid:
        try:
            uids = [x.strip() for x in re.split(r"[,;\s]+", wx_uid) if x.strip()]
            r = sess.post(
                "https://wxpusher.zjiecode.com/api/send/message",
                json={"appToken": wx_tok, "content": body, "summary": title, "contentType": 1, "uids": uids},
                timeout=15,
            )
            d = r.json()
            ok = d.get("code") == 1000
            results.append({"channel": "微信推送（WxPusher）", "ok": ok, "message": str(d.get("msg") or r.status_code)[:80]})
        except Exception as exc:
            results.append({"channel": "微信推送（WxPusher）", "ok": False, "message": str(exc)[:80]})

    # 4. Server 酱
    sc_key = str(notify_cfg.get("serverchan_sendkey") or "").strip()
    if sc_key:
        try:
            url = f"https://sctapi.ftqq.com/{sc_key}.send"
            r = sess.post(url, data={"title": title, "desp": body}, timeout=15)
            d = r.json()
            ok = d.get("code") == 0
            results.append({"channel": "Server 酱", "ok": ok, "message": str(d.get("message") or r.status_code)[:80]})
        except Exception as exc:
            results.append({"channel": "Server 酱", "ok": False, "message": str(exc)[:80]})

    # 5. 企业微信机器人
    wecom = str(notify_cfg.get("wecom_webhook") or "").strip()
    if wecom:
        try:
            r = sess.post(wecom, json={"msgtype": "text", "text": {"content": f"{title}\n\n{body}"}}, timeout=15)
            d = r.json()
            ok = d.get("errcode") == 0
            results.append({"channel": "企业微信机器人", "ok": ok, "message": str(d.get("errmsg") or r.status_code)[:80]})
        except Exception as exc:
            results.append({"channel": "企业微信机器人", "ok": False, "message": str(exc)[:80]})

    # 6. 钉钉机器人
    dt_url = str(notify_cfg.get("dingtalk_webhook") or "").strip()
    if dt_url:
        try:
            secret = str(notify_cfg.get("dingtalk_secret") or "").strip()
            target_url = dt_url
            if secret:
                ts = str(int(time.time() * 1000))
                sign_raw = f"{ts}\n{secret}".encode("utf-8")
                sign = urllib.parse.quote_plus(
                    base64.b64encode(hmac.new(secret.encode("utf-8"), sign_raw, hashlib.sha256).digest())
                )
                sep = "&" if "?" in target_url else "?"
                target_url = f"{target_url}{sep}timestamp={ts}&sign={sign}"
            r = sess.post(target_url, json={"msgtype": "text", "text": {"content": f"{title}\n\n{body}"}}, timeout=15)
            d = r.json()
            ok = d.get("errcode") == 0
            results.append({"channel": "钉钉机器人", "ok": ok, "message": str(d.get("errmsg") or r.status_code)[:80]})
        except Exception as exc:
            results.append({"channel": "钉钉机器人", "ok": False, "message": str(exc)[:80]})

    if not results:
        return {"ok": False, "message": "尚未配置任何推送渠道，请先保存至少一个通道的密钥", "results": []}
    ok_all = all(x["ok"] for x in results)
    ok_any = any(x["ok"] for x in results)
    msg = "所有已配置渠道测试发送成功" if ok_all else ("部分渠道发送成功，请查看明细" if ok_any else "测试推送全部失败，请核对密钥")
    return {"ok": ok_any, "message": msg, "results": results}


class RunManager:
    """签到任务单实例运行管理器（支持实时日志追踪、优雅中止与上游引擎更新）。"""

    def __init__(self, store: PanelStore, engine_dir: str):
        self.store = store
        self.engine_dir = Path(engine_dir).resolve()
        self._state_lock = threading.RLock()
        self._current_proc = None
        self._current_run_id = None
        self._current_meta = None
        self._cancel_requested = False
        self._live_lines = []

    def get_engine_info(self) -> dict:
        """读取本地签到引擎版本与上游元信息。"""
        script_path = self.engine_dir / "workbuddy_daily.py"
        meta_path = self.engine_dir / "upstream_meta.json"
        version = "未知"
        exists = script_path.exists()
        if exists:
            try:
                head = script_path.read_text(encoding="utf-8", errors="ignore")[:2048]
                m = ENGINE_VERSION_RE.search(head)
                if m:
                    version = m.group(1)
            except Exception:
                pass
        meta = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        return {
            "exists": exists,
            "script_version": version,
            "upstream_repo": meta.get("upstream_repo") or "L0NE-6/WorkBuddy-Daily",
            "release_tag": meta.get("release_tag") or "",
            "commit_sha": (meta.get("commit_sha") or "")[:8],
            "synced_at": meta.get("synced_at") or "",
        }

    def check_upstream_update(self) -> dict:
        """查询上游仓库最新提交与发行版标签，对比本地版本。"""
        local = self.get_engine_info()
        repo = local["upstream_repo"]
        try:
            r_commit = requests.get(
                f"https://api.github.com/repos/{repo}/commits/main",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "workbuddy-checkin-panel"},
                timeout=15,
            )
            r_commit.raise_for_status()
            commit_data = r_commit.json()
            latest_sha = str(commit_data.get("sha") or "")
            latest_msg = str((commit_data.get("commit") or {}).get("message") or "").splitlines()[0]
            latest_date = str(((commit_data.get("commit") or {}).get("author") or {}).get("date") or "")

            latest_tag = ""
            r_rel = requests.get(
                f"https://api.github.com/repos/{repo}/releases/latest",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "workbuddy-checkin-panel"},
                timeout=15,
            )
            if r_rel.status_code == 200:
                latest_tag = str(r_rel.json().get("tag_name") or "")

            has_update = bool(latest_sha and not latest_sha.startswith(local["commit_sha"] or "NONE"))
            return {
                "ok": True,
                "has_update": has_update,
                "local": local,
                "remote": {
                    "release_tag": latest_tag,
                    "commit_sha": latest_sha[:8],
                    "commit_message": latest_msg,
                    "commit_date": latest_date,
                },
            }
        except Exception as exc:
            return {"ok": False, "message": f"检查上游更新失败：{str(exc)[:120]}", "local": local}

    def update_upstream_engine(self) -> dict:
        """安全拉取上游最新国内版签到脚本，经语法与特征双重校验后原子替换（失败自动回滚）。"""
        with self._state_lock:
            if self._current_run_id is not None:
                return {"ok": False, "message": "当前有签到任务正在执行，请等待结束后再更新引擎"}

        local = self.get_engine_info()
        repo = local["upstream_repo"]
        target_file = self.engine_dir / "workbuddy_daily.py"
        meta_file = self.engine_dir / "upstream_meta.json"
        backup_file = self.engine_dir / "workbuddy_daily.py.bak"

        try:
            r_meta = requests.get(
                f"https://api.github.com/repos/{repo}/commits/main",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "workbuddy-checkin-panel"},
                timeout=15,
            )
            r_meta.raise_for_status()
            commit_sha = str(r_meta.json().get("sha") or "")

            r_rel = requests.get(
                f"https://api.github.com/repos/{repo}/releases/latest",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "workbuddy-checkin-panel"},
                timeout=15,
            )
            release_tag = str(r_rel.json().get("tag_name") or "") if r_rel.status_code == 200 else ""

            r_code = requests.get(
                f"https://api.github.com/repos/{repo}/contents/workbuddy_daily.py?ref=main",
                headers={"Accept": "application/vnd.github.raw", "User-Agent": "workbuddy-checkin-panel"},
                timeout=30,
            )
            r_code.raise_for_status()
            code_text = r_code.text.replace("\r\n", "\n").replace("\r", "\n")

            if len(code_text) < 20000 or "def auto_refresh" not in code_text or "def main(" not in code_text:
                return {"ok": False, "message": "拉取到的脚本内容异常或缺少关键入口，已拒绝替换"}

            fd, tmp_path = tempfile.mkstemp(prefix=".engine-upd-", suffix=".py", dir=str(self.engine_dir))
            try:
                with os.fdopen(fd, "wb") as fp:
                    fp.write(code_text.encode("utf-8"))
                # 语法编译门禁校验
                py_compile.compile(tmp_path, doraise=True)
                if target_file.exists():
                    backup_file.write_bytes(target_file.read_bytes())
                os.replace(tmp_path, str(target_file))
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise

            new_meta = {
                "upstream_repo": repo,
                "release_tag": release_tag,
                "commit_sha": commit_sha,
                "synced_at": now_str(),
            }
            meta_file.write_bytes((json.dumps(new_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            updated_info = self.get_engine_info()
            return {"ok": True, "message": f"引擎已更新至 {updated_info['script_version']}（{updated_info['commit_sha']}）", "engine": updated_info}
        except Exception as exc:
            if backup_file.exists() and not target_file.exists():
                target_file.write_bytes(backup_file.read_bytes())
            return {"ok": False, "message": f"更新上游引擎失败，已保留原版本：{str(exc)[:140]}"}

    def get_active_state(self) -> dict:
        """返回当前是否有任务运行及基本元信息。"""
        with self._state_lock:
            if self._current_run_id is None:
                return {"running": False, "run_id": None}
            return {
                "running": True,
                "run_id": self._current_run_id,
                "line_count": len(self._live_lines),
                **(self._current_meta or {}),
            }

    def get_live_slice(self, run_id: int, offset: int = 0) -> dict:
        """获取指定任务的增量日志片段；若已结束则从数据库返回完整记录。"""
        offset = max(0, int(offset))
        with self._state_lock:
            if self._current_run_id == int(run_id):
                chunk = self._live_lines[offset:]
                return {
                    "running": True,
                    "run_id": int(run_id),
                    "next_offset": offset + len(chunk),
                    "lines": chunk,
                    "meta": self._current_meta or {},
                }
        detail = self.store.get_run_detail(int(run_id))
        if not detail:
            return {"running": False, "not_found": True}
        all_lines = (detail.get("log_text") or "").splitlines()
        return {
            "running": False,
            "run_id": int(run_id),
            "next_offset": len(all_lines),
            "lines": all_lines[offset:],
            "run": detail,
        }

    def start_run(self, trigger_type: str = "manual", mode: str = "full", target_account: str = "") -> tuple:
        """异步启动一轮签到任务，返回 (是否成功启动, 结果字典, HTTP 状态码)。"""
        valid_modes = {"full", "query", "refresh", "sign_retry"}
        if mode not in valid_modes:
            return False, {"message": f"不支持的运行模式：{mode}"}, 400

        script_path = self.engine_dir / "workbuddy_daily.py"
        if not script_path.exists():
            return False, {"message": "找不到国内版签到引擎文件 engine/workbuddy_daily.py"}, 500

        with self._state_lock:
            if self._current_run_id is not None:
                return False, {
                    "message": f"当前已有任务（编号 #{self._current_run_id}）正在运行，请等待结束或先中止",
                    "active_run_id": self._current_run_id,
                }, 409

            selected_keys = self.store.prepare_engine_state(target_phone=target_account)
            if not selected_keys:
                tip = "指定账号不存在" if target_account else "暂无已启用的账号，请先在账号管理中短信登录添加账号"
                return False, {"message": tip}, 400

            run_id = self.store.create_run(
                trigger_type=trigger_type,
                mode=mode,
                target_account=target_account,
                total_accounts=len(selected_keys),
            )
            self._current_run_id = run_id
            self._cancel_requested = False
            self._live_lines = [
                f"[{now_str()}] 启动任务 #{run_id} | 触发来源：{trigger_type} | 模式：{mode} | 目标账号数：{len(selected_keys)}"
            ]
            self._current_meta = {
                "trigger_type": trigger_type,
                "mode": mode,
                "target_masked": mask_phone(target_account) if target_account else "全部启用账号",
                "started_at": now_str(),
                "total_accounts": len(selected_keys),
            }

        worker = threading.Thread(
            target=self._execute_worker,
            args=(run_id, mode, selected_keys),
            daemon=True,
            name=f"wb-run-{run_id}",
        )
        worker.start()
        return True, {"run_id": run_id, "message": f"任务 #{run_id} 已启动"}, 202

    def stop_current_run(self) -> tuple:
        """优雅中止当前运行中的任务。"""
        with self._state_lock:
            if self._current_run_id is None:
                return False, {"message": "当前没有运行中的任务"}, 404
            self._cancel_requested = True
            proc = self._current_proc
            run_id = self._current_run_id
            self._live_lines.append(f"[{now_str()}] [面板提示] 收到人工中止指令，正在停止子进程...")

        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        return True, {"run_id": run_id, "message": f"已向任务 #{run_id} 发送中止信号"}, 200

    def _build_subprocess_cmd_and_env(self, mode: str) -> tuple:
        cfg = self.store.load_config()
        opts = cfg.get("task_options") or {}
        notify = cfg.get("notify") or {}

        cmd = [sys.executable, "-u", str(self.engine_dir / "workbuddy_daily.py")]
        if mode == "query":
            cmd.append("--query")
        elif mode == "refresh":
            cmd.append("--refresh")
        elif mode == "sign_retry":
            cmd.append("--sign-retry-only")
        else:
            if opts.get("no_desktop"):
                cmd.append("--no-desktop")
            gap_val = float(opts.get("action_gap", 1.5))
            if gap_val >= 1.0:
                cmd.extend(["--gap", str(gap_val)])

        env = os.environ.copy()
        # 彻底清除外部可能遗留的旧环境变量令牌，保证令牌保险库为唯一真相源
        for bad_key in ("WORKBUDDY_REFRESH_TOKEN", "WORKBUDDY_ACCESS_TOKEN"):
            env.pop(bad_key, None)

        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["TZ"] = "Asia/Shanghai"
        env["WORKBUDDY_STATE_DIR"] = str(self.store.state_dir)

        if opts.get("tasks"):
            env["WORKBUDDY_TASKS"] = str(opts["tasks"])
        else:
            env.pop("WORKBUDDY_TASKS", None)

        if opts.get("skip_tasks"):
            env["WORKBUDDY_SKIP_TASKS"] = str(opts["skip_tasks"])
        else:
            env.pop("WORKBUDDY_SKIP_TASKS", None)

        env["WORKBUDDY_MP_GAP"] = str(int(opts.get("mp_gap", 45)))
        env["WORKBUDDY_MAKEUP_MAX_PER_RUN"] = str(int(opts.get("makeup_max_per_run", 0)))
        env["WORKBUDDY_ACTIVITY_CHAT_FALLBACK"] = "1" if opts.get("activity_chat_fallback", True) else "0"
        env["WORKBUDDY_ACTIVITY_FORCE_CHAT"] = "1" if opts.get("activity_force_chat", False) else "0"

        # 通知策略与密钥透传（仅全流程与补签按策略推送，只读查询和手动刷新默认静默）
        if mode in ("query", "refresh"):
            env["WORKBUDDY_NOTIFY"] = "off"
        else:
            env["WORKBUDDY_NOTIFY"] = str(notify.get("policy") or "fail")

        env_map = {
            "PUSHPLUS_TOKEN": notify.get("pushplus_token", ""),
            "BARK_URL": notify.get("bark_url", ""),
            "WXPUSHER_APP_TOKEN": notify.get("wxpusher_app_token", ""),
            "WXPUSHER_UID": notify.get("wxpusher_uid", ""),
            "SERVERCHAN_SENDKEY": notify.get("serverchan_sendkey", ""),
            "WECOM_WEBHOOK": notify.get("wecom_webhook", ""),
            "DINGTALK_WEBHOOK": notify.get("dingtalk_webhook", ""),
            "DINGTALK_SECRET": notify.get("dingtalk_secret", ""),
        }
        for env_key, val in env_map.items():
            clean_val = str(val or "").strip()
            if clean_val:
                env[env_key] = clean_val
            else:
                env.pop(env_key, None)

        timeout_sec = max(300, int(opts.get("run_timeout_minutes", 45)) * 60)
        return cmd, env, timeout_sec

    def _execute_worker(self, run_id: int, mode: str, selected_keys: list) -> None:
        t0 = time.monotonic()
        exit_code = -1
        timed_out = False
        try:
            cmd, env, timeout_sec = self._build_subprocess_cmd_and_env(mode)
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.store.state_dir),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
            )
            with self._state_lock:
                self._current_proc = proc

            def _watch_timeout():
                nonlocal timed_out
                if proc.poll() is None:
                    timed_out = True
                    with self._state_lock:
                        self._live_lines.append(
                            f"[{now_str()}] [面板提示] 任务执行超过超时上限（{timeout_sec // 60} 分钟），正在强制终止..."
                        )
                    try:
                        proc.terminate()
                        time.sleep(3)
                        if proc.poll() is None:
                            proc.kill()
                    except Exception:
                        pass

            timer = threading.Timer(timeout_sec, _watch_timeout)
            timer.daemon = True
            timer.start()

            try:
                assert proc.stdout is not None
                for raw_bytes in iter(proc.stdout.readline, b""):
                    text_line = raw_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
                    safe_line = sanitize_log_line(text_line)
                    with self._state_lock:
                        self._live_lines.append(safe_line)
                        if len(self._live_lines) > 8000:
                            self._live_lines = self._live_lines[-6000:]
            finally:
                timer.cancel()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                exit_code = int(proc.returncode if proc.returncode is not None else -1)

        except Exception as exc:
            with self._state_lock:
                self._live_lines.append(f"[{now_str()}] [面板异常] 启动签到引擎失败：{exc}")
            exit_code = -1

        duration = time.monotonic() - t0
        with self._state_lock:
            cancelled = bool(self._cancel_requested or timed_out)
            full_log = "\n".join(self._live_lines)

        parsed = parse_run_output(
            log_text=full_log,
            selected_keys=selected_keys,
            mode=mode,
            exit_code=exit_code,
            cancelled=cancelled,
        )
        # 无论成功还是失败，只要引擎中途轮换了任何账号的令牌，都立刻原子回写保险库
        try:
            self.store.sync_back_from_engine_state(selected_keys, parsed["account_results"])
        except Exception as exc:
            full_log += f"\n[{now_str()}] [面板告警] 回写令牌保险库异常：{exc}"

        self.store.finish_run(
            run_id=run_id,
            status=parsed["overall_status"],
            duration_sec=duration,
            exit_code=exit_code,
            ok_accounts=parsed["ok_accounts"],
            fail_accounts=parsed["fail_accounts"],
            summary_dict=parsed["summary_public"],
            log_text=full_log,
        )

        with self._state_lock:
            self._current_proc = None
            self._current_run_id = None
            self._current_meta = None
            self._cancel_requested = False
