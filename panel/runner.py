# -*- coding: utf-8 -*-
"""签到引擎调度执行器：互斥锁防并发、实时日志脱敏、结果精确解析、测试通知与上游同步。"""

import base64
import hashlib
import hmac
import json
import os
import py_compile
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import requests

from .storage import PanelStore, _atomic_write_json, _replace_with_retry, mask_phone, now_str

# 脱敏正则：彻底遮蔽任何可能出现在日志里的令牌与通知密钥原文
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")
BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.]{16,}", re.IGNORECASE)
REFRESH_HDR_RE = re.compile(r"(X-Refresh-Token\s*[:=]\s*)[^\s,'\";]+", re.IGNORECASE)
JSON_TOKEN_RE = re.compile(
    r'("(?:accessToken|refreshToken|access_token|refresh_token)"\s*:\s*")[^"]+(")',
    re.IGNORECASE,
)
URL_SECRET_PARAM_RE = re.compile(r"((?:access_token|key|sign|token)=)[^&\s'\"<>]+", re.IGNORECASE)
SERVERCHAN_KEY_RE = re.compile(r"\b(?:SCT[A-Za-z0-9]{12,}|sctp\d+t[A-Za-z0-9]{8,})\b")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# 上游仓库名与提交指纹安全格式校验
REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")

# 引擎版本号提取正则
ENGINE_VERSION_RE = re.compile(r"全能签到脚本\s+(v[0-9]+\.[0-9]+(?:\.[0-9]+)?)")

# 实时执行日志逐账号前缀正则（兼容并发查询交错输出）
LIVE_ACCOUNT_PREFIX_RE = re.compile(r"^\[[^\]]+\]\[账号(\d+)\]\s*(.*)$")
LIVE_GROWTH_RE = re.compile(
    r"等级([^\s|]+)\s+签到连签([^\s天|]+)天\s+活跃连签([^\s天|]+)天\s+能量([^\s|]+)"
)
LIVE_FINISH_RE = re.compile(
    r"🏁\s*.+?:\s*桌面成长任务完成(\d+)/(\d+).*?等级([^\s]+)\s+剩余:\s*(.+)$"
)

# 汇总报告行解析正则（兼容上游 workbuddy_daily.py 汇总摘要输出格式）
REPORT_ACCOUNT_RE = re.compile(r"👤\s*账号(\d+)\s+(\S+)")
CREDITS_ARROW_RE = re.compile(r"💰\s*积分:\s*([0-9.]+)\s*→\s*([0-9.]+)(.*)")
CREDITS_TOTAL_RE = re.compile(r"剩余积分合计\s*([0-9.]+)")
GROWTH_LINE_RE = re.compile(
    r"等级([^\s|]+)\s*\|\s*签到连签([^\s天|]+)天\s*\|\s*活跃连签([^\s天|]+)天\s*\|\s*能量([^\s|]+)"
)
UNFINISHED_RE = re.compile(r"⏳\s*(?:桌面任务)?未完成:\s*(.+)")
AUTH_FAIL_LINE_RE = re.compile(
    r"\[账号(\d+)\].*(?:凭据失效|HTTP\s*401|未授权|AT\s*为空|401\s*后自动续期失败|401\s*后需要续期，但该账号没有\s*RT|401\s*后无法安全读取账号状态|401\s*后自动续期异常)"
)
REFRESH_OK_RE = re.compile(r"🔄\s*(\S+)\s*token已(?:自动)?续期")
REFRESH_FAIL_RE = re.compile(r"⚠️\s*(\S+)\s*续期失败:\s*(.+)")
REFRESH_NO_RT_RE = re.compile(r"ℹ️\s*(\S+)\s*只有\s*AT\s*没有\s*RT")
REFRESH_SUMMARY_OK_RE = re.compile(r"✅\s*共续期\s*\d+\s*个账号:\s*(.+)")

# 单行日志与内存缓冲区上限
MAX_SINGLE_LINE_CHARS = 4000
MAX_LIVE_LINES = 8000
TRIM_LIVE_KEEP = 6000


def _engine_mask_phone(phone: str) -> str:
    """复现上游引擎的手机号脱敏规则（11 位数字保留前 2 后 2，中间 7 星）。"""
    text = str(phone or "").strip()
    if len(text) == 11 and text.isdigit():
        return text[:2] + "*******" + text[-2:]
    return text


def _is_valid_http_url(url: str) -> bool:
    """检查推送地址是否为合法的 http 或 https 链接。"""
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _safe_json_dict(resp: requests.Response) -> dict:
    """安全解析响应体为字典，非 JSON 时返回空字典。"""
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _describe_github_http_error(resp: requests.Response) -> str:
    """将 GitHub 接口异常响应翻译为清晰的简体中文说明（精确识别 403 限流）。"""
    status = int(getattr(resp, "status_code", 0) or 0)
    data = _safe_json_dict(resp)
    msg = str(data.get("message") or "")
    low = msg.lower()
    remaining = str(resp.headers.get("X-RateLimit-Remaining") or "").strip()
    if status == 403 and (remaining == "0" or "rate limit" in low):
        reset_raw = str(resp.headers.get("X-RateLimit-Reset") or "").strip()
        wait_tip = ""
        if reset_raw.isdigit():
            wait_min = max(1, int((int(reset_raw) - time.time() + 59) // 60))
            wait_tip = f"，约 {wait_min} 分钟后恢复"
        return f"上游仓库访问频率受限（HTTP 403 限流{wait_tip}），请稍后再试"
    if status == 404:
        return "上游仓库或目标文件不存在（HTTP 404）"
    if status >= 500:
        return f"上游托管服务暂时异常（HTTP {status}），请稍后重试"
    return f"上游接口返回异常（HTTP {status}：{msg[:80] or '未知错误'}）"


def _describe_github_net_error(exc: Exception) -> str:
    """将网络层异常翻译为简体中文提示。"""
    if isinstance(exc, requests.Timeout):
        return "连接上游仓库超时，请检查服务器网络后重试"
    if isinstance(exc, requests.ConnectionError):
        return "无法连接上游仓库，请检查服务器外网连通性"
    return str(exc)[:120]


def _terminate_process_tree(proc: subprocess.Popen, force: bool = False) -> None:
    """跨平台终止子进程（类 Unix 系统按进程组清理，杜绝孤儿进程）。"""
    if proc is None or proc.poll() is not None:
        return
    if os.name != "nt":
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.killpg(proc.pid, sig)
            return
        except ProcessLookupError:
            return
        except OSError:
            pass
    try:
        if force:
            proc.kill()
        else:
            proc.terminate()
    except OSError:
        pass


def sanitize_log_line(line: str, extra_secrets=None) -> str:
    """清理终端控制符并遮蔽任何令牌与通知密钥原文，防止敏感信息写入日志或展示到前端。"""
    clean = ANSI_RE.sub("", str(line or ""))
    clean = JWT_RE.sub("<令牌已脱敏>", clean)
    clean = BEARER_RE.sub(r"\1<令牌已脱敏>", clean)
    clean = REFRESH_HDR_RE.sub(r"\1<令牌已脱敏>", clean)
    clean = JSON_TOKEN_RE.sub(r"\1<令牌已脱敏>\2", clean)
    clean = URL_SECRET_PARAM_RE.sub(r"\1<密钥已脱敏>", clean)
    clean = SERVERCHAN_KEY_RE.sub("<密钥已脱敏>", clean)
    if extra_secrets:
        for secret in extra_secrets:
            if secret and len(secret) >= 8 and secret in clean:
                clean = clean.replace(secret, "<密钥已脱敏>")
    if len(clean) > MAX_SINGLE_LINE_CHARS:
        clean = clean[:MAX_SINGLE_LINE_CHARS] + "...[单行超长已截断]"
    return clean


def _empty_account_record(idx: int) -> dict:
    """构造单账号解析中间记录结构。"""
    return {
        "idx": idx,
        "masked": "",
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
        "auth_failed": False,
        "has_live_data": False,
        "finished_live": False,
        "special_status": "",
        "special_message": "",
    }


def _consume_matching_event(candidates: tuple, events: list):
    """按候选标识（明文/引擎脱敏/面板脱敏）顺序消费最早一条匹配事件，避免同掩码账号串号。"""
    for i, item in enumerate(events):
        if item[0] in candidates:
            return events.pop(i)
    return None


def parse_run_output(
    log_text: str,
    selected_keys: list,
    mode: str,
    exit_code: int,
    cancelled: bool = False,
) -> dict:
    """解析引擎输出日志，同时支持真实实时输出与汇总报告区块，返回精准状态与逐账号资产摘要。"""
    lines = str(log_text or "").splitlines()
    per_idx = {}
    auth_failed_indices = set()
    recovered_indices = set()
    sign_retry_states = {}
    refresh_ok_events = []
    refresh_fail_events = []
    refresh_no_rt_events = []
    refresh_summary_users = set()
    no_refresh_happened = False

    def _get_rec(idx: int) -> dict:
        if idx not in per_idx:
            per_idx[idx] = _empty_account_record(idx)
        return per_idx[idx]

    # 第一遍：扫描实时逐账号日志、续期事件与补签事件（兼容并发查询交错输出）
    last_credits_idx = None
    for line in lines:
        if "⚠️ 无账号续期" in line:
            no_refresh_happened = True

        m_rok = REFRESH_OK_RE.search(line)
        if m_rok:
            refresh_ok_events.append((m_rok.group(1).strip(), ""))

        m_rfail = REFRESH_FAIL_RE.search(line)
        if m_rfail:
            refresh_fail_events.append((m_rfail.group(1).strip(), m_rfail.group(2).strip()[:120]))

        m_nort = REFRESH_NO_RT_RE.search(line)
        if m_nort:
            refresh_no_rt_events.append((m_nort.group(1).strip(), "仅配置了访问令牌，缺少刷新令牌无法续期"))

        m_rsum = REFRESH_SUMMARY_OK_RE.search(line)
        if m_rsum:
            for item in m_rsum.group(1).split(","):
                clean_u = item.strip()
                if clean_u:
                    refresh_summary_users.add(clean_u)

        m_auth = AUTH_FAIL_LINE_RE.search(line)
        if m_auth:
            auth_idx = int(m_auth.group(1))
            auth_failed_indices.add(auth_idx)
            _get_rec(auth_idx)["auth_failed"] = True

        m_live = LIVE_ACCOUNT_PREFIX_RE.match(line)
        if m_live:
            idx = int(m_live.group(1))
            body = m_live.group(2).strip()
            rec = _get_rec(idx)

            # 检测 401 后自动续期恢复重试（按时序清除此前的临时失效状态）
            if "401 后已续期一次" in body or "已载入其他执行者续期的令牌" in body:
                recovered_indices.add(idx)
                rec["auth_failed"] = False

            if "🚫" in body and ("渠道指纹拦截" in body or "11-128" in body):
                rec["special_status"] = "error"
                rec["special_message"] = "触发渠道指纹拦截（11-128），本轮已停止"
                last_credits_idx = None
                continue

            if "🚫" in body and ("账号受限" in body or "11140" in body):
                rec["special_status"] = "error"
                rec["special_message"] = "账号受限（11140），请在官方客户端确认账号状态"
                last_credits_idx = None
                continue

            if "🏢" in body and "企业版账号" in body:
                rec["special_status"] = "error"
                rec["special_message"] = "企业版账号无个人成长体系，已自动跳过"
                last_credits_idx = None
                continue

            if "❌" in body and ("查询异常" in body or "本账号异常" in body):
                rec["special_status"] = "error"
                rec["special_message"] = body.replace("❌", "").strip()[:120]
                last_credits_idx = None
                continue

            # 补签重试模式专用事件
            if mode == "sign_retry":
                if "补签异常" in body:
                    sign_retry_states[idx] = ("error", body.replace("❌", "").strip()[:120])
                elif "补签队列已耗尽" in body:
                    sign_retry_states[idx] = ("error", "今日补签队列已耗尽")
                elif "补签完成" in body:
                    sign_retry_states[idx] = ("ok", "补签成功")
                elif "仍待下一轮补签" in body:
                    sign_retry_states[idx] = ("ok", "仍待下一轮补签")

            # 实时积分行：💰 积分: 剩余积分合计4494.63（...）
            if "💰" in body:
                after_icon = body.split("💰", 1)[1].strip()
                if after_icon.startswith("积分:"):
                    after_icon = after_icon[len("积分:"):].strip()
                m_arr = CREDITS_ARROW_RE.search(body)
                if m_arr:
                    rec["credits_num"] = float(m_arr.group(2))
                    rec["credits_text"] = f"{m_arr.group(1)} → {m_arr.group(2)}{m_arr.group(3).strip()}"
                    rec["has_live_data"] = True
                else:
                    rec["credits_text"] = after_icon
                    m_tot = CREDITS_TOTAL_RE.search(after_icon)
                    if m_tot:
                        try:
                            rec["credits_num"] = float(m_tot.group(1))
                        except ValueError:
                            pass
                    if after_icon and "查询失败" not in after_icon:
                        rec["has_live_data"] = True
                last_credits_idx = idx
                continue

            # 实时用量行：📊 用量: 共74类资源，本月已使用4494次
            if "📊" in body and "用量:" in body:
                rec["usage_text"] = body.split("用量:", 1)[1].strip()
                rec["has_live_data"] = True
                last_credits_idx = None
                continue

            # 实时成长行：🌱 成长: 等级4 签到连签58天 活跃连签26天 能量5 累签100天
            if "🌱" in body:
                m_lg = LIVE_GROWTH_RE.search(body)
                if m_lg:
                    rec["level"] = m_lg.group(1)
                    rec["checkin_streak"] = m_lg.group(2)
                    rec["active_streak"] = m_lg.group(3)
                    rec["energy"] = m_lg.group(4)
                    rec["has_live_data"] = True
                last_credits_idx = None
                continue

            # 实时全流程终态行：🏁 13*******01: 桌面成长任务完成20/23 ... 等级4 剩余: ...
            m_fin = LIVE_FINISH_RE.search(body)
            if m_fin:
                rec["level"] = m_fin.group(3)
                rest_raw = m_fin.group(4).strip()
                if rest_raw in ("无", ""):
                    rec["unfinished"] = []
                    rec["all_done"] = True
                else:
                    rec["unfinished"] = [x.strip() for x in re.split(r"[,、，]+", rest_raw) if x.strip()]
                    rec["all_done"] = False
                rec["finished_live"] = True
                rec["has_live_data"] = True
                last_credits_idx = None
                continue

            last_credits_idx = None
            continue

        # 紧跟在实时积分行之后的无前缀缩进有效期行
        if last_credits_idx is not None and line.startswith("   ") and ("有效期" in line or "到期" in line):
            rec = _get_rec(last_credits_idx)
            if not rec["credits_expiry"]:
                rec["credits_expiry"] = line.strip()
        elif line.strip():
            last_credits_idx = None

    # 第二遍：解析「各账号运行报告」结构化区块（若存在则覆盖/补充更完整字段）
    in_report = False
    cur_idx = None
    report_indices = set()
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
            report_indices.add(cur_idx)
            rec = _get_rec(cur_idx)
            rec["masked"] = m_acc.group(2).strip()
            if cur_idx in auth_failed_indices and cur_idx not in recovered_indices:
                rec["auth_failed"] = True
            continue
        if cur_idx is None:
            continue
        rec = _get_rec(cur_idx)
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
                if any("凭据失效" in x or "凭据缺失" in x for x in raw_items):
                    rec["auth_failed"] = True
                elif any("异常中断" in x for x in raw_items):
                    rec["special_status"] = "error"
                    rec["special_message"] = "任务执行异常中断，请查看执行日志"
                elif any("账号受限" in x for x in raw_items):
                    rec["special_status"] = "error"
                    rec["special_message"] = "账号受限（11140），请在官方客户端确认账号状态"
                elif any("渠道拦截" in x for x in raw_items):
                    rec["special_status"] = "error"
                    rec["special_message"] = "触发渠道指纹拦截（11-128），本轮已停止"
                elif any("企业版账号" in x for x in raw_items):
                    rec["special_status"] = "error"
                    rec["special_message"] = "企业版账号无个人成长体系，已自动跳过"
        elif "✅" in line and "全部完成" in line:
            rec["all_done"] = True
            rec["unfinished"] = []

    # 把按 1..N 编号解析出的结果映射回实际账号键名
    account_results = {}
    ok_count = 0
    fail_count = 0
    ok_events_pool = list(refresh_ok_events)
    fail_events_pool = list(refresh_fail_events)
    no_rt_events_pool = list(refresh_no_rt_events)

    for idx, key in enumerate(selected_keys, 1):
        candidates = (key, _engine_mask_phone(key), mask_phone(key))
        matched_ok = _consume_matching_event(candidates, ok_events_pool)
        matched_fail = _consume_matching_event(candidates, fail_events_pool)
        matched_no_rt = _consume_matching_event(candidates, no_rt_events_pool)
        in_summary_ok = any(c in refresh_summary_users for c in candidates)

        if mode == "refresh":
            if matched_ok or in_summary_ok:
                ok_count += 1
                account_results[key] = {
                    "status": "ok",
                    "message": "刷新令牌续期成功",
                    "summary": {},
                }
            elif matched_fail:
                fail_count += 1
                account_results[key] = {
                    "status": "auth_failed",
                    "message": f"续期失败：{matched_fail[1]}",
                    "summary": {},
                }
            elif matched_no_rt:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": matched_no_rt[1],
                    "summary": {},
                }
            elif cancelled:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "任务已手动中止",
                    "summary": {},
                }
            elif exit_code != 0 or no_refresh_happened:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "未完成令牌续期，请检查账号刷新令牌与执行日志",
                    "summary": {},
                }
            else:
                ok_count += 1
                account_results[key] = {
                    "status": "ok",
                    "message": "令牌检查完成",
                    "summary": {},
                }
            continue

        if mode == "sign_retry":
            if idx in auth_failed_indices or matched_fail:
                fail_count += 1
                reason = matched_fail[1] if matched_fail else "补签检查失败：凭据失效或访问令牌缺失"
                account_results[key] = {
                    "status": "auth_failed",
                    "message": reason,
                    "summary": {},
                }
            elif idx in sign_retry_states:
                st, msg = sign_retry_states[idx]
                if st == "ok":
                    ok_count += 1
                else:
                    fail_count += 1
                account_results[key] = {"status": st, "message": msg, "summary": {}}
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
                    "message": "任务已手动中止" if cancelled else "补签执行异常",
                    "summary": {},
                }
            continue

        rec = per_idx.get(idx)
        has_report_entry = idx in report_indices
        has_live_entry = bool(rec and (rec["has_live_data"] or rec["special_status"] or rec["auth_failed"]))

        # 如果账号在 401 后又通过自动续期拿到真实数据，且未被汇总报告标为失效，则不算鉴权失败
        effectively_auth_failed = bool(
            (rec and rec["auth_failed"])
            or (
                idx in auth_failed_indices
                and (idx not in recovered_indices or not (rec and rec["has_live_data"]))
            )
            or (matched_fail and not (rec and rec["has_live_data"]))
        )

        if not rec or (not has_report_entry and not has_live_entry):
            if effectively_auth_failed:
                fail_count += 1
                err_msg = (matched_fail[1] if matched_fail else "") or "凭据失效（未授权）"
                account_results[key] = {
                    "status": "auth_failed",
                    "message": err_msg,
                    "summary": {},
                }
            elif cancelled:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "任务已手动中止",
                    "summary": {},
                }
            elif exit_code == 0:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "日志未返回该账号结果，请查看执行日志",
                    "summary": {},
                }
            else:
                fail_count += 1
                account_results[key] = {
                    "status": "error",
                    "message": "任务异常中断",
                    "summary": {},
                }
            continue

        if rec["special_status"]:
            fail_count += 1
            account_results[key] = {
                "status": rec["special_status"],
                "message": rec["special_message"] or "账号执行异常",
                "summary": {},
            }
            continue

        no_effective_metrics = (
            rec["level"] == "?"
            and (not rec["credits_text"] or rec["credits_text"] == "暂无数据")
            and rec["credits_num"] is None
        )
        if effectively_auth_failed or no_effective_metrics:
            fail_count += 1
            reason = (matched_fail[1] if matched_fail else "") or "凭据失效，请重新短信登录"
            account_results[key] = {
                "status": "auth_failed",
                "message": reason,
                "summary": {},
            }
            continue

        if cancelled and not rec["finished_live"] and not has_report_entry and mode == "full":
            fail_count += 1
            account_results[key] = {
                "status": "error",
                "message": "任务在完成前被中止",
                "summary": {},
            }
            continue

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
        if mode == "query":
            msg = "资产与成长状态查询完成"
        elif unfinished:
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


def _resolve_serverchan_url(sendkey: str) -> str:
    """兼容 Server 酱普通通道与 sctp 方糖专属通道地址。"""
    key = str(sendkey or "").strip()
    if key.startswith("sctp"):
        m = re.match(r"^sctp(\d+)t", key)
        if m:
            return f"https://{m.group(1)}.push.ft07.com/send/{key}.send"
    return f"https://sctapi.ftqq.com/{key}.send"


def _resolve_wecom_url(raw_wecom: str) -> str:
    """兼容企业微信完整回调地址或仅填机器人密钥两种形态。"""
    raw = str(raw_wecom or "").strip()
    if raw.lower().startswith(("http://", "https://")):
        return raw
    return "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=" + urllib.parse.quote(raw, safe="")


def send_direct_test_notification(notify_cfg: dict) -> dict:
    """向全部已配置的推送渠道发送一条中文测试消息，返回各渠道投递结果。"""
    title = "WorkBuddy 签到面板 · 测试通知"
    body = (
        f"这是一条来自 WorkBuddy 自动签到管理面板的测试推送。\n"
        f"发送时间（北京时间）：{now_str()}\n"
        f"如果你看到这条消息，说明当前告警渠道已配置连通。"
    )
    results = []

    with requests.Session() as sess:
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
                d = _safe_json_dict(r)
                ok = d.get("code") == 200
                results.append(
                    {"channel": "微信推送（PushPlus）", "ok": ok, "message": str(d.get("msg") or f"状态码 {r.status_code}")[:80]}
                )
            except Exception as exc:
                results.append({"channel": "微信推送（PushPlus）", "ok": False, "message": str(exc)[:80]})

        # 2. Bark 苹果端推送
        bark_url = str(notify_cfg.get("bark_url") or "").strip().rstrip("/")
        if bark_url:
            if not _is_valid_http_url(bark_url):
                results.append({"channel": "苹果端推送（Bark）", "ok": False, "message": "推送地址格式无效，须以 http:// 或 https:// 开头"})
            else:
                try:
                    r = sess.post(bark_url, json={"title": title, "body": body}, timeout=15)
                    d = _safe_json_dict(r)
                    ok = d.get("code") == 200
                    results.append(
                        {"channel": "苹果端推送（Bark）", "ok": ok, "message": str(d.get("message") or f"状态码 {r.status_code}")[:80]}
                    )
                except Exception as exc:
                    results.append({"channel": "苹果端推送（Bark）", "ok": False, "message": str(exc)[:80]})

        # 3. WxPusher（严格检查单接收人投递状态，避免仅受理成功导致的假绿）
        wx_tok = str(notify_cfg.get("wxpusher_app_token") or "").strip()
        wx_uid = str(notify_cfg.get("wxpusher_uid") or "").strip()
        if wx_tok and wx_uid:
            try:
                uids = [x.strip() for x in re.split(r"[,;，\s]+", wx_uid) if x.strip()]
                r = sess.post(
                    "https://wxpusher.zjiecode.com/api/send/message",
                    json={"appToken": wx_tok, "content": body, "summary": title, "contentType": 1, "uids": uids},
                    timeout=15,
                )
                d = _safe_json_dict(r)
                if d.get("code") == 1000:
                    items = d.get("data") if isinstance(d.get("data"), list) else []
                    if items:
                        delivered = [x for x in items if isinstance(x, dict) and x.get("code") == 1000]
                        if delivered:
                            results.append(
                                {"channel": "微信推送（WxPusher）", "ok": True, "message": f"已送达 {len(delivered)}/{len(uids)} 个接收人"}
                            )
                        else:
                            why = "；".join(
                                sorted({str(x.get("status") or x.get("code"))[:60] for x in items if isinstance(x, dict)})
                            )
                            results.append(
                                {"channel": "微信推送（WxPusher）", "ok": False, "message": (why or "接收人未送达")[:80]}
                            )
                    else:
                        results.append(
                            {"channel": "微信推送（WxPusher）", "ok": True, "message": str(d.get("msg") or "发送成功")[:80]}
                        )
                else:
                    results.append(
                        {"channel": "微信推送（WxPusher）", "ok": False, "message": str(d.get("msg") or f"状态码 {r.status_code}")[:80]}
                    )
            except Exception as exc:
                results.append({"channel": "微信推送（WxPusher）", "ok": False, "message": str(exc)[:80]})

        # 4. Server 酱（兼容 sctp 方糖专属通道）
        sc_key = str(notify_cfg.get("serverchan_sendkey") or "").strip()
        if sc_key:
            try:
                url = _resolve_serverchan_url(sc_key)
                r = sess.post(url, data={"title": title, "desp": body}, timeout=15)
                d = _safe_json_dict(r)
                ok = d.get("code") == 0
                results.append(
                    {"channel": "Server 酱", "ok": ok, "message": str(d.get("message") or f"状态码 {r.status_code}")[:80]}
                )
            except Exception as exc:
                results.append({"channel": "Server 酱", "ok": False, "message": str(exc)[:80]})

        # 5. 企业微信机器人（兼容完整地址或仅填密钥）
        wecom = str(notify_cfg.get("wecom_webhook") or "").strip()
        if wecom:
            wecom_url = _resolve_wecom_url(wecom)
            if not _is_valid_http_url(wecom_url):
                results.append({"channel": "企业微信机器人", "ok": False, "message": "回调地址格式无效"})
            else:
                try:
                    r = sess.post(wecom_url, json={"msgtype": "text", "text": {"content": f"{title}\n\n{body}"}}, timeout=15)
                    d = _safe_json_dict(r)
                    ok = d.get("errcode") == 0
                    results.append(
                        {"channel": "企业微信机器人", "ok": ok, "message": str(d.get("errmsg") or f"状态码 {r.status_code}")[:80]}
                    )
                except Exception as exc:
                    results.append({"channel": "企业微信机器人", "ok": False, "message": str(exc)[:80]})

        # 6. 钉钉机器人
        dt_url = str(notify_cfg.get("dingtalk_webhook") or "").strip()
        if dt_url:
            if not _is_valid_http_url(dt_url):
                results.append({"channel": "钉钉机器人", "ok": False, "message": "回调地址格式无效，须以 http:// 或 https:// 开头"})
            else:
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
                    r = sess.post(
                        target_url,
                        json={"msgtype": "text", "text": {"content": f"{title}\n\n{body}"}},
                        timeout=15,
                    )
                    d = _safe_json_dict(r)
                    ok = d.get("errcode") == 0
                    results.append(
                        {"channel": "钉钉机器人", "ok": ok, "message": str(d.get("errmsg") or f"状态码 {r.status_code}")[:80]}
                    )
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
        self._current_worker = None
        self._cancel_requested = False
        self._cancel_kill_timer = None
        self._updating_engine = False
        self._live_lines = []
        self._live_base_offset = 0

    def _cancel_force_kill_timer_locked(self) -> None:
        """在持锁状态下取消已挂起的兜底强杀定时器。"""
        if self._cancel_kill_timer is not None:
            try:
                self._cancel_kill_timer.cancel()
            except Exception:
                pass
            self._cancel_kill_timer = None

    def _schedule_force_kill_locked(self, proc: subprocess.Popen, delay: float = 3.0) -> None:
        """在持锁状态下为指定子进程挂载兜底强杀定时器，防止软终止无响应。"""
        self._cancel_force_kill_timer_locked()

        def _force_kill_if_alive():
            if proc.poll() is None:
                _terminate_process_tree(proc, force=True)

        killer = threading.Timer(delay, _force_kill_if_alive)
        killer.daemon = True
        self._cancel_kill_timer = killer
        killer.start()

    def get_active_run_id(self):
        """返回当前活跃运行任务编号（无运行中任务则返回 None）。"""
        with self._state_lock:
            return self._current_run_id

    def is_run_active(self, run_id: int) -> bool:
        """判断指定任务编号是否正在运行中。"""
        with self._state_lock:
            return self._current_run_id == int(run_id)

    def get_export_log(self, run_id: int):
        """生成指定运行记录的可下载纯文本脱敏日志，返回 (文件名, 日志文本) 或 None。"""
        rid = int(run_id)
        mode_cn = {"full": "全流程签到", "query": "仅查询资产", "refresh": "刷新令牌", "sign_retry": "补签重试"}
        trigger_cn = {"manual": "手动触发", "schedule": "定时触发"}
        status_cn = {
            "running": "运行中",
            "success": "全部成功",
            "partial": "部分失败",
            "failed": "执行失败",
            "cancelled": "已中止",
        }
        notify_cfg = self.store.load_config().get("notify") or {}
        extra_secrets = [
            str(v).strip()
            for k, v in notify_cfg.items()
            if k != "policy" and len(str(v or "").strip()) >= 8
        ]
        with self._state_lock:
            if self._current_run_id == rid:
                meta = dict(self._current_meta or {})
                lines_copy = list(self._live_lines)
                header = [
                    "============================================================",
                    f"WorkBuddy 自动签到面板 · 运行日志导出（任务 #{rid}）",
                    f"状态：运行中 | 模式：{mode_cn.get(meta.get('mode', ''), meta.get('mode', ''))} | 来源：{trigger_cn.get(meta.get('trigger_type', ''), meta.get('trigger_type', ''))}",
                    f"目标：{meta.get('target_masked', '全部启用账号')} | 开始时间：{meta.get('started_at', '')}",
                    f"导出时间（北京时间）：{now_str()}",
                    "============================================================",
                    "",
                ]
                body = "\n".join(sanitize_log_line(line, extra_secrets=extra_secrets) for line in lines_copy)
                return f"workbuddy-run-{rid}.log", "\n".join(header) + body + "\n"

        detail = self.store.get_run_detail(rid)
        if not detail:
            return None
        header = [
            "============================================================",
            f"WorkBuddy 自动签到面板 · 运行日志导出（任务 #{rid}）",
            f"状态：{status_cn.get(detail.get('status', ''), detail.get('status', ''))} | 模式：{mode_cn.get(detail.get('mode', ''), detail.get('mode', ''))} | 来源：{trigger_cn.get(detail.get('trigger_type', ''), detail.get('trigger_type', ''))}",
            f"目标：{detail.get('target_masked', '全部启用账号')} | 账号结果：{detail.get('ok_accounts', 0)}/{detail.get('total_accounts', 0)} 成功",
            f"开始时间：{detail.get('started_at', '')} | 结束时间：{detail.get('finished_at', '')} | 耗时：{detail.get('duration_sec', 0)} 秒",
            f"导出时间（北京时间）：{now_str()}",
            "============================================================",
            "",
        ]
        safe_lines = [
            sanitize_log_line(line, extra_secrets=extra_secrets)
            for line in str(detail.get("log_text") or "").splitlines()
        ]
        return f"workbuddy-run-{rid}.log", "\n".join(header) + "\n".join(safe_lines) + "\n"

    def _append_live_line_locked(self, line: str) -> None:
        """在持锁状态下追加一行实时日志，并在截断时推进基准偏移量避免前端丢行。"""
        self._live_lines.append(line)
        if len(self._live_lines) > MAX_LIVE_LINES:
            dropped = len(self._live_lines) - TRIM_LIVE_KEEP
            self._live_lines = self._live_lines[dropped:]
            self._live_base_offset += dropped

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
                raw_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(raw_meta, dict):
                    meta = raw_meta
            except Exception:
                meta = {}
        repo = str(meta.get("upstream_repo") or "L0NE-6/WorkBuddy-Daily").strip()
        if not REPO_SLUG_RE.match(repo):
            repo = "L0NE-6/WorkBuddy-Daily"
        return {
            "exists": exists,
            "script_version": version,
            "upstream_repo": repo,
            "release_tag": str(meta.get("release_tag") or ""),
            "commit_sha": str(meta.get("commit_sha") or "")[:8],
            "synced_at": str(meta.get("synced_at") or ""),
        }

    def check_upstream_update(self) -> dict:
        """查询上游仓库最新提交与发行版标签，对比本地版本。"""
        local = self.get_engine_info()
        repo = local["upstream_repo"]
        gh_headers = {"Accept": "application/vnd.github+json", "User-Agent": "workbuddy-checkin-panel"}
        try:
            with requests.Session() as sess:
                r_commit = sess.get(
                    f"https://api.github.com/repos/{repo}/commits/main",
                    headers=gh_headers,
                    timeout=15,
                )
                if r_commit.status_code != 200:
                    return {"ok": False, "message": _describe_github_http_error(r_commit), "local": local}
                commit_data = _safe_json_dict(r_commit)
                latest_sha = str(commit_data.get("sha") or "").strip()
                if not COMMIT_SHA_RE.match(latest_sha):
                    return {"ok": False, "message": "上游返回了无效的提交摘要，已拒绝解析", "local": local}
                commit_obj = commit_data.get("commit") if isinstance(commit_data.get("commit"), dict) else {}
                raw_msg = str(commit_obj.get("message") or "")
                latest_msg = (raw_msg.splitlines() or [""])[0]
                author_obj = commit_obj.get("author") if isinstance(commit_obj.get("author"), dict) else {}
                latest_date = str(author_obj.get("date") or "")

                latest_tag = ""
                r_rel = sess.get(
                    f"https://api.github.com/repos/{repo}/releases/latest",
                    headers=gh_headers,
                    timeout=15,
                )
                if r_rel.status_code == 200:
                    latest_tag = str(_safe_json_dict(r_rel).get("tag_name") or "")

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
            return {"ok": False, "message": f"检查上游更新失败：{_describe_github_net_error(exc)}", "local": local}

    def update_upstream_engine(self) -> dict:
        """安全拉取上游最新国内版签到脚本，经语法与特征双重校验后原子替换（全程互斥且失败完整回滚）。"""
        with self._state_lock:
            if self._current_run_id is not None:
                return {"ok": False, "message": "当前有签到任务正在执行，请等待结束后再更新引擎"}
            if self._updating_engine:
                return {"ok": False, "message": "已有引擎更新正在进行中，请稍候"}
            self._updating_engine = True

        local = self.get_engine_info()
        repo = local["upstream_repo"]
        target_file = self.engine_dir / "workbuddy_daily.py"
        meta_file = self.engine_dir / "upstream_meta.json"
        backup_file = self.engine_dir / "workbuddy_daily.py.bak"
        gh_headers = {"Accept": "application/vnd.github+json", "User-Agent": "workbuddy-checkin-panel"}
        replaced_target = False
        had_original = target_file.exists()

        try:
            self.engine_dir.mkdir(parents=True, exist_ok=True)
            with requests.Session() as sess:
                r_meta = sess.get(
                    f"https://api.github.com/repos/{repo}/commits/main",
                    headers=gh_headers,
                    timeout=15,
                )
                if r_meta.status_code != 200:
                    return {"ok": False, "message": _describe_github_http_error(r_meta)}
                commit_sha = str(_safe_json_dict(r_meta).get("sha") or "").strip()
                if not COMMIT_SHA_RE.match(commit_sha):
                    return {"ok": False, "message": "上游提交指纹异常，已拒绝更新"}

                r_rel = sess.get(
                    f"https://api.github.com/repos/{repo}/releases/latest",
                    headers=gh_headers,
                    timeout=15,
                )
                release_tag = str(_safe_json_dict(r_rel).get("tag_name") or "") if r_rel.status_code == 200 else ""

                r_code = sess.get(
                    f"https://api.github.com/repos/{repo}/contents/workbuddy_daily.py?ref={commit_sha}",
                    headers={"Accept": "application/vnd.github.raw", "User-Agent": "workbuddy-checkin-panel"},
                    timeout=30,
                )
                if r_code.status_code != 200:
                    return {"ok": False, "message": _describe_github_http_error(r_code)}
                ctype = str(r_code.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype:
                    return {"ok": False, "message": "上游返回了网页错误内容而非脚本源码，已拒绝替换"}
                code_text = r_code.text.replace("\r\n", "\n").replace("\r", "\n")

            if len(code_text) < 20000 or "def auto_refresh" not in code_text or "def main(" not in code_text:
                return {"ok": False, "message": "拉取到的脚本内容异常或缺少关键入口，已拒绝替换"}

            fd, tmp_path = tempfile.mkstemp(prefix=".engine-upd-", suffix=".py", dir=str(self.engine_dir))
            pyc_fd, tmp_pyc = tempfile.mkstemp(prefix=".engine-pyc-", suffix=".pyc", dir=str(self.engine_dir))
            os.close(pyc_fd)
            try:
                with os.fdopen(fd, "wb") as fp:
                    fp.write(code_text.encode("utf-8"))
                    fp.flush()
                    os.fsync(fp.fileno())
                # 语法编译门禁校验（字节码输出至临时文件，避免污染 engine/__pycache__）
                py_compile.compile(tmp_path, cfile=tmp_pyc, doraise=True)
                with self._state_lock:
                    if self._current_run_id is not None:
                        raise RuntimeError("检测到有新任务正在执行，已中止引擎替换")
                    if had_original and target_file.exists():
                        backup_file.write_bytes(target_file.read_bytes())
                    _replace_with_retry(tmp_path, str(target_file))
                    replaced_target = True
                    try:
                        os.chmod(str(target_file), 0o644)
                    except OSError:
                        pass
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            finally:
                try:
                    if os.path.exists(tmp_pyc):
                        os.unlink(tmp_pyc)
                except OSError:
                    pass

            new_meta = {
                "upstream_repo": repo,
                "release_tag": release_tag,
                "commit_sha": commit_sha,
                "synced_at": now_str(),
            }
            _atomic_write_json(meta_file, new_meta, mode=0o644)
            updated_info = self.get_engine_info()
            return {
                "ok": True,
                "message": f"引擎已更新至 {updated_info['script_version']}（{updated_info['commit_sha']}）",
                "engine": updated_info,
            }
        except Exception as exc:
            if replaced_target and had_original and backup_file.exists():
                try:
                    target_file.write_bytes(backup_file.read_bytes())
                except OSError:
                    pass
            elif replaced_target and not had_original and target_file.exists():
                try:
                    target_file.unlink()
                except OSError:
                    pass
            return {"ok": False, "message": f"更新上游引擎失败，已保留原版本：{_describe_github_net_error(exc)}"}
        finally:
            with self._state_lock:
                self._updating_engine = False

    def get_active_state(self) -> dict:
        """返回当前是否有任务运行及基本元信息。"""
        with self._state_lock:
            if self._current_run_id is None:
                return {"running": False, "run_id": None}
            return {
                "running": True,
                "run_id": self._current_run_id,
                "line_count": self._live_base_offset + len(self._live_lines),
                **(self._current_meta or {}),
            }

    def get_live_slice(self, run_id: int, offset: int = 0) -> dict:
        """获取指定任务的增量日志片段；若已结束则从数据库返回完整记录。"""
        offset = max(0, int(offset))
        with self._state_lock:
            if self._current_run_id == int(run_id):
                rel = max(0, offset - self._live_base_offset)
                chunk = self._live_lines[rel:]
                next_off = self._live_base_offset + len(self._live_lines)
                return {
                    "running": True,
                    "run_id": int(run_id),
                    "next_offset": next_off,
                    "lines": chunk,
                    "meta": dict(self._current_meta or {}),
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
            if self._updating_engine:
                return False, {"message": "正在更新上游签到引擎，请稍后再启动任务"}, 409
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
            self._live_base_offset = 0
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
            self._current_worker = worker
            try:
                worker.start()
            except Exception as exc:
                self._current_proc = None
                self._current_run_id = None
                self._current_meta = None
                self._current_worker = None
                self._cancel_requested = False
                self.store.finish_run(
                    run_id=run_id,
                    status="failed",
                    duration_sec=0.0,
                    exit_code=-1,
                    ok_accounts=0,
                    fail_accounts=len(selected_keys),
                    summary_dict={"mode": mode, "status": "failed", "accounts": []},
                    log_text=f"[{now_str()}] [面板异常] 启动后台执行线程失败：{exc}",
                )
                return False, {"message": "启动任务执行线程失败"}, 500
        return True, {"run_id": run_id, "message": f"任务 #{run_id} 已启动"}, 202

    def stop_current_run(self) -> tuple:
        """优雅中止当前运行中的任务，若超时未退则自动强杀防卡死（重复调用幂等）。"""
        with self._state_lock:
            if self._current_run_id is None:
                return False, {"message": "当前没有运行中的任务"}, 404
            already_stopping = bool(self._cancel_requested)
            self._cancel_requested = True
            proc = self._current_proc
            run_id = self._current_run_id
            if not already_stopping:
                self._append_live_line_locked(f"[{now_str()}] [面板提示] 收到人工中止指令，正在停止子进程...")
            if proc is not None and proc.poll() is None and self._cancel_kill_timer is None:
                self._schedule_force_kill_locked(proc, delay=3.0)

        if proc is not None and proc.poll() is None:
            _terminate_process_tree(proc, force=False)
        msg = f"已向任务 #{run_id} 发送中止信号，正在等待进程退出" if already_stopping else f"已向任务 #{run_id} 发送中止信号"
        return True, {"run_id": run_id, "message": msg}, 200

    def shutdown(self, timeout: float = 5.0) -> None:
        """服务关闭时终止活跃引擎子进程并等待收尾，杜绝孤儿进程。"""
        with self._state_lock:
            proc = self._current_proc
            worker = self._current_worker
            if self._current_run_id is not None:
                self._cancel_requested = True
        if proc is not None and proc.poll() is None:
            _terminate_process_tree(proc, force=False)
            deadline = time.monotonic() + max(0.5, float(timeout))
            while proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            if proc.poll() is None:
                _terminate_process_tree(proc, force=True)
        if worker is not None and worker.is_alive():
            worker.join(timeout=max(1.0, float(timeout)))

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
            if opts.get("activity_force_chat"):
                cmd.append("--activity-force-chat")
            gap_val = float(opts.get("action_gap", 1.5))
            if gap_val >= 1.0:
                cmd.extend(["--gap", str(gap_val)])

        env = os.environ.copy()
        # 彻底清除外部可能遗留的旧环境变量令牌、任务别名与外置状态路径，保证面板状态目录为唯一真相源
        for bad_key in (
            "WORKBUDDY_REFRESH_TOKEN",
            "WORKBUDDY_ACCESS_TOKEN",
            "WORKBUDDY_ONLY_TASKS",
            "WORKBUDDY_ACTIVITY_STATE",
            "WORKBUDDY_BENEFIT_STATE",
            "WORKBUDDY_SIGN_RETRY",
        ):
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
        makeup_max = int(opts.get("makeup_max_per_run", 0))
        if makeup_max > 0:
            env["WORKBUDDY_MAKEUP_MAX_PER_RUN"] = str(makeup_max)
        else:
            env.pop("WORKBUDDY_MAKEUP_MAX_PER_RUN", None)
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
        extra_secrets = []
        for env_key, val in env_map.items():
            clean_val = str(val or "").strip()
            if clean_val:
                env[env_key] = clean_val
                if len(clean_val) >= 8:
                    extra_secrets.append(clean_val)
            else:
                env.pop(env_key, None)

        timeout_sec = max(300, int(opts.get("run_timeout_minutes", 45)) * 60)
        return cmd, env, timeout_sec, extra_secrets

    def _execute_worker(self, run_id: int, mode: str, selected_keys: list) -> None:
        t0 = time.monotonic()
        exit_code = -1
        timed_out = False
        extra_secrets = []
        try:
            try:
                cmd, env, timeout_sec, extra_secrets = self._build_subprocess_cmd_and_env(mode)
                with self._state_lock:
                    if self._cancel_requested:
                        self._append_live_line_locked(f"[{now_str()}] [面板提示] 任务在子进程启动前已中止")
                        cmd = None

                if cmd is not None:
                    popen_kwargs = {
                        "cwd": str(self.store.state_dir),
                        "env": env,
                        "stdout": subprocess.PIPE,
                        "stderr": subprocess.STDOUT,
                        "bufsize": 0,
                    }
                    if os.name != "nt":
                        popen_kwargs["start_new_session"] = True
                    proc = subprocess.Popen(cmd, **popen_kwargs)
                    cancel_now = False
                    with self._state_lock:
                        self._current_proc = proc
                        cancel_now = bool(self._cancel_requested)
                        if cancel_now:
                            self._schedule_force_kill_locked(proc, delay=3.0)
                    if cancel_now:
                        _terminate_process_tree(proc, force=False)

                    def _watch_timeout():
                        nonlocal timed_out
                        if proc.poll() is None:
                            timed_out = True
                            with self._state_lock:
                                self._append_live_line_locked(
                                    f"[{now_str()}] [面板提示] 任务执行超过超时上限（{timeout_sec // 60} 分钟），正在强制终止..."
                                )
                            _terminate_process_tree(proc, force=False)
                            time.sleep(3)
                            if proc.poll() is None:
                                _terminate_process_tree(proc, force=True)

                    timer = threading.Timer(timeout_sec, _watch_timeout)
                    timer.daemon = True
                    timer.start()

                    try:
                        assert proc.stdout is not None
                        for raw_bytes in iter(proc.stdout.readline, b""):
                            text_line = raw_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
                            safe_line = sanitize_log_line(text_line, extra_secrets=extra_secrets)
                            with self._state_lock:
                                self._append_live_line_locked(safe_line)
                    finally:
                        timer.cancel()
                        if proc.stdout is not None:
                            try:
                                proc.stdout.close()
                            except OSError:
                                pass
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            _terminate_process_tree(proc, force=True)
                            try:
                                proc.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                pass
                        exit_code = int(proc.returncode if proc.returncode is not None else -1)
            except Exception as exc:
                safe_err = sanitize_log_line(f"启动签到引擎失败：{exc}", extra_secrets=extra_secrets)
                with self._state_lock:
                    self._append_live_line_locked(f"[{now_str()}] [面板异常] {safe_err}")
                exit_code = -1

            duration = time.monotonic() - t0
            with self._state_lock:
                cancelled = bool(self._cancel_requested or timed_out)
                full_log = "\n".join(self._live_lines)

            try:
                parsed = parse_run_output(
                    log_text=full_log,
                    selected_keys=selected_keys,
                    mode=mode,
                    exit_code=exit_code,
                    cancelled=cancelled,
                )
            except Exception as exc:
                full_log += f"\n[{now_str()}] [面板告警] 解析任务结果异常：{exc}"
                parsed = {
                    "overall_status": "cancelled" if cancelled else "failed",
                    "ok_accounts": 0,
                    "fail_accounts": len(selected_keys),
                    "account_results": {},
                    "summary_public": {"mode": mode, "status": "failed", "accounts": []},
                }

            # 无论成功还是失败，只要引擎中途轮换了任何账号的令牌，都立刻原子回写保险库
            try:
                self.store.sync_back_from_engine_state(selected_keys, parsed["account_results"])
            except Exception as exc:
                full_log += f"\n[{now_str()}] [面板告警] 回写令牌保险库异常：{exc}"

            try:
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
            except Exception:
                pass
        finally:
            # 无论中间出现何种异常，必须取消兜底定时器并保证全局单实例状态复位，绝不永久锁死 409
            with self._state_lock:
                self._cancel_force_kill_timer_locked()
                self._current_proc = None
                self._current_run_id = None
                self._current_meta = None
                self._current_worker = None
                self._cancel_requested = False
