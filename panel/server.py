# -*- coding: utf-8 -*-
"""WorkBuddy 自动签到管理面板 HTTP 服务端与命令行入口。"""

import argparse
import json
import mimetypes
import os
import signal
import sys
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import PANEL_VERSION
from .auth import AuthManager, verify_password
from .login_client import login_with_sms, send_sms_code, verify_and_refresh_token
from .runner import RunManager, send_direct_test_notification
from .scheduler import ScheduleManager
from .storage import (
    CREDENTIAL_EXPORT_FORMATS,
    PanelStore,
    inspect_token_meta,
    mask_phone,
    now_str,
    parse_credential_payload,
)

MAX_BODY_BYTES = 1024 * 1024 * 2  # 单次请求体上限 2 MB（兼容大批量账号凭据导入）
REQUEST_SOCKET_TIMEOUT = 30.0  # 防止慢速连接长期占用工作线程
DEFAULT_TRUSTED_PROXIES = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

# 严格本地零外链内容安全策略（兼容内联样式与本地静态资源）
STATIC_CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _load_trusted_proxies() -> set:
    """加载可信反向代理来源地址集合（默认仅信任本机环回地址）。"""
    proxies = set(DEFAULT_TRUSTED_PROXIES)
    extra = os.environ.get("WBPANEL_TRUSTED_PROXIES", "").strip()
    if extra:
        for item in extra.split(","):
            clean = item.strip()
            if clean:
                proxies.add(clean)
    return proxies


def _read_process_rss_mb() -> float:
    """读取当前面板进程常驻内存占用（兆字节，兼容不支持的平台）。"""
    try:
        status_file = Path("/proc/self/status")
        if status_file.exists():
            for line in status_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return round(kb / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def _parse_single_account_id(path: str, prefix: str, suffix: str = "") -> str:
    """从单段账号路由中安全解析账号标识，禁止空值与多级路径。"""
    if not path.startswith(prefix):
        return ""
    if suffix:
        if not path.endswith(suffix):
            return ""
        raw_seg = path[len(prefix):-len(suffix)]
    else:
        raw_seg = path[len(prefix):]
    if not raw_seg or "/" in raw_seg:
        return ""
    decoded = urllib.parse.unquote(raw_seg).strip()
    if not decoded or "/" in decoded or "\\" in decoded or ".." in decoded:
        return ""
    return decoded


def _parse_query_int(query: dict, key: str, default: int, min_val: int, max_val: int, label: str) -> tuple:
    """安全解析查询参数整数，返回 (整数值, 错误信息)。"""
    raw_list = query.get(key)
    if not raw_list:
        return default, ""
    raw = str(raw_list[0]).strip()
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default, f"参数 {label} 格式无效，应为整数"
    return max(min_val, min(val, max_val)), ""


class PanelApp:
    """面板应用容器，统一持有存储、认证、执行器与调度器实例。"""

    def __init__(self, data_dir: str, engine_dir: str, static_dir: str = ""):
        self.started_monotonic = time.monotonic()
        self.store = PanelStore(data_dir)
        self.store.mark_stale_runs_interrupted()
        self.auth = AuthManager(self.store)
        self.runner = RunManager(self.store, engine_dir)
        self.scheduler = ScheduleManager(self.store, self.runner)
        self.static_dir = Path(static_dir).resolve() if static_dir else (Path(__file__).resolve().parent / "static")
        self.trusted_proxies = _load_trusted_proxies()

    def uptime_seconds(self) -> int:
        return int(time.monotonic() - self.started_monotonic)


def make_handler(app: PanelApp):
    """构造绑定到指定 PanelApp 的请求处理器类。"""

    class PanelRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            try:
                self.request.settimeout(REQUEST_SOCKET_TIMEOUT)
            except OSError:
                pass

        def handle_one_request(self):
            self._body_consumed = False
            try:
                return super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                self.close_connection = True
            except Exception:
                self.close_connection = True

        def log_message(self, format_str, *args):
            # 静默常规访问日志，仅保留关键输出减少磁盘噪音
            return

        def _peer_ip(self) -> str:
            if self.client_address and len(self.client_address) >= 1:
                return str(self.client_address[0] or "unknown").strip()
            return "unknown"

        def _is_trusted_proxy(self) -> bool:
            return self._peer_ip() in app.trusted_proxies

        def _client_ip(self) -> str:
            """仅当对端属于可信反代时采信转发头，阻断客户端伪造来源绕过防爆破。"""
            peer = self._peer_ip()
            if self._is_trusted_proxy():
                real = self.headers.get("X-Real-IP", "").strip()
                fwd = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
                candidate = real or fwd
                if candidate:
                    return candidate[:64]
            return peer[:64]

        def _is_https(self) -> bool:
            if not self._is_trusted_proxy():
                return False
            proto = self.headers.get("X-Forwarded-Proto", "").strip().lower()
            return proto == "https"

        def _safe_content_length(self) -> tuple:
            """安全解析 Content-Length，返回 (字节数, 是否合法)。"""
            raw = self.headers.get("Content-Length")
            if raw is None or raw == "":
                return 0, True
            try:
                val = int(raw.strip())
                return (val, val >= 0)
            except ValueError:
                return -1, False

        def _send_bytes(
            self,
            status: int,
            payload: bytes,
            content_type: str,
            extra_headers: list = None,
            no_store: bool = False,
            with_csp: bool = False,
        ) -> None:
            # 提前拦截、存在未读完请求体或请求头畸形时主动关闭长连接，防止 HTTP/1.1 复用流错位
            length, length_valid = self._safe_content_length()
            has_chunked = "chunked" in str(self.headers.get("Transfer-Encoding") or "").lower()
            has_unread_body = (
                not length_valid
                or has_chunked
                or (length > 0 and not getattr(self, "_body_consumed", False))
            )
            if has_unread_body:
                self.close_connection = True
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            if has_unread_body:
                self.send_header("Connection", "close")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            if with_csp:
                self.send_header("Content-Security-Policy", STATIC_CSP_POLICY)
            if no_store:
                self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for key, val in extra_headers:
                    self.send_header(key, val)
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    self.close_connection = True

        def _send_json(self, status: int, data: dict, extra_headers: list = None) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(
                status,
                raw,
                "application/json; charset=utf-8",
                extra_headers=extra_headers,
                no_store=True,
                with_csp=False,
            )

        def _read_json_body(self) -> tuple:
            """读取并校验 JSON 对象请求体，返回 (对象或None, 错误消息, 状态码)。"""
            if "chunked" in str(self.headers.get("Transfer-Encoding") or "").lower():
                return None, "暂不支持分块传输请求，请提供明确的请求长度", HTTPStatus.LENGTH_REQUIRED
            length, valid = self._safe_content_length()
            if not valid:
                return None, "请求长度格式错误", HTTPStatus.BAD_REQUEST
            if length > MAX_BODY_BYTES:
                return None, "请求体过大，已拒绝处理", HTTPStatus.REQUEST_ENTITY_TOO_LARGE
            if length == 0:
                self._body_consumed = True
                return {}, "", HTTPStatus.OK
            raw = self.rfile.read(length)
            self._body_consumed = True
            if len(raw) < length:
                return None, "请求体传输不完整", HTTPStatus.BAD_REQUEST
            if not raw.strip():
                return {}, "", HTTPStatus.OK
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                return None, "请求内容不是合法的数据格式", HTTPStatus.BAD_REQUEST
            if not isinstance(parsed, dict):
                return None, "请求体根节点须为对象", HTTPStatus.BAD_REQUEST
            return parsed, "", HTTPStatus.OK

        def _require_auth(self, require_csrf: bool = False) -> bool:
            cookie_hdr = self.headers.get("Cookie", "")
            if not app.auth.is_authenticated(cookie_hdr):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "message": "未登录或登录态已过期，请重新登录"})
                return False
            if require_csrf:
                hdr = self.headers.get("X-Requested-With", "").strip().lower()
                if hdr != "fetch":
                    self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "message": "缺少安全校验请求头，操作已拦截"})
                    return False
            return True

        def _serve_static(self, rel_path: str) -> None:
            decoded = urllib.parse.unquote(str(rel_path or ""))
            if "\x00" in decoded or "\\" in decoded:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "非法文件路径"})
                return
            clean = decoded.lstrip("/") or "index.html"
            if ".." in Path(clean).parts or clean.startswith("/"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "非法文件路径"})
                return
            file_path = (app.static_dir / clean).resolve()
            if not file_path.is_relative_to(app.static_dir) or not file_path.is_file():
                # 前端单页兜底返回首页
                file_path = (app.static_dir / "index.html").resolve()
                if not file_path.is_relative_to(app.static_dir) or not file_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "页面资源缺失"})
                    return
            mime, _ = mimetypes.guess_type(str(file_path))
            ctype = mime or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype = f"{ctype}; charset=utf-8"
            is_html = file_path.suffix.lower() in (".html", ".htm")
            self._send_bytes(
                HTTPStatus.OK,
                file_path.read_bytes(),
                ctype,
                no_store=(file_path.name == "index.html"),
                with_csp=is_html,
            )

        def _dispatch_safe(self, handler_fn) -> None:
            """统一拦截未预期异常，避免泄漏内部堆栈并保障响应完整。"""
            try:
                handler_fn()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                self.close_connection = True
            except Exception:
                self.close_connection = True
                try:
                    self._send_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {"ok": False, "message": "服务端处理请求时发生内部异常，请稍后重试"},
                    )
                except Exception:
                    pass

        # ---------------- 路由分发 ----------------

        def do_HEAD(self):
            self._dispatch_safe(self._handle_get)

        def do_GET(self):
            self._dispatch_safe(self._handle_get)

        def do_POST(self):
            self._dispatch_safe(self._handle_post)

        def do_PUT(self):
            self._dispatch_safe(self._handle_put)

        def do_PATCH(self):
            self._dispatch_safe(self._handle_patch)

        def do_DELETE(self):
            self._dispatch_safe(self._handle_delete)

        def _handle_get(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            if path == "/api/health":
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "service": "workbuddy-checkin-panel",
                        "version": PANEL_VERSION,
                        "uptime_sec": app.uptime_seconds(),
                    },
                )
                return

            if path == "/api/auth/status":
                authed = app.auth.is_authenticated(self.headers.get("Cookie", ""))
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "authenticated": authed,
                        "initialized": app.auth.is_initialized(),
                        "version": PANEL_VERSION,
                    },
                )
                return

            if not path.startswith("/api/"):
                self._serve_static(path)
                return

            if not self._require_auth(require_csrf=False):
                return

            if path == "/api/overview":
                accounts = app.store.list_accounts_public()
                runs = app.store.list_runs(limit=15)
                healthy_cnt = sum(1 for a in accounts if a["health"] == "healthy")
                expiring_cnt = sum(1 for a in accounts if a["health"] == "expiring")
                expired_cnt = sum(1 for a in accounts if a["health"] == "expired")
                paused_cnt = sum(1 for a in accounts if a["health"] == "paused")
                enabled_cnt = sum(1 for a in accounts if a["enabled"])
                total_credits = 0.0
                expiring_soon_credits = 0.0
                expiring_soon_accounts = 0
                nearest_credit_dates = []
                for acc in accounts:
                    sm = acc.get("last_summary") or {}
                    c_num = sm.get("credits_num")
                    if isinstance(c_num, (int, float)) and c_num > 0:
                        total_credits += float(c_num)
                    ed = sm.get("credits_expiry_detail") if isinstance(sm.get("credits_expiry_detail"), dict) else {}
                    soon_pts = ed.get("soon_points")
                    if isinstance(soon_pts, (int, float)) and soon_pts > 0:
                        expiring_soon_credits += float(soon_pts)
                        expiring_soon_accounts += 1
                    nd = str(ed.get("nearest_full_date") or "")
                    n_left = ed.get("nearest_days_left")
                    if nd and (n_left is None or n_left >= 0):
                        nearest_credit_dates.append(nd)
                from .storage import clean_points_number

                pub_cfg = app.store.get_public_config()
                sch_info = app.scheduler.get_next_run_info()
                sch_info["schedules"] = (pub_cfg.get("scheduler") or {}).get("schedules") or []
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "version": PANEL_VERSION,
                        "uptime_sec": app.uptime_seconds(),
                        "rss_mb": _read_process_rss_mb(),
                        "disk_usage_kb": app.store.get_disk_usage_kb(),
                        "stats": {
                            "total_accounts": len(accounts),
                            "enabled_accounts": enabled_cnt,
                            "healthy_accounts": healthy_cnt,
                            "expiring_accounts": expiring_cnt,
                            "expired_accounts": expired_cnt,
                            "paused_accounts": paused_cnt,
                            "total_credits": clean_points_number(total_credits),
                            "expiring_soon_credits": clean_points_number(expiring_soon_credits),
                            "expiring_soon_accounts": expiring_soon_accounts,
                            "nearest_credit_expiry_date": min(nearest_credit_dates) if nearest_credit_dates else "",
                        },
                        "accounts": accounts,
                        "active_run": app.runner.get_active_state(),
                        "scheduler": sch_info,
                        "recent_runs": runs,
                        "daily_trend": app.store.get_daily_trend(days=7),
                        "engine": app.runner.get_engine_info(),
                        "notify_configured": pub_cfg["notify"]["configured_channels"],
                    },
                )
                return

            if path == "/api/diagnostics":
                accounts = app.store.list_accounts_public()
                pub_cfg = app.store.get_public_config()
                sch_cfg = pub_cfg.get("scheduler") or {}
                schedules = sch_cfg.get("schedules") or []
                sch_next = app.scheduler.get_next_run_info()
                trend = app.store.get_daily_trend(days=7)
                t_success = sum(d["success"] for d in trend)
                t_partial = sum(d["partial"] for d in trend)
                t_failed = sum(d["failed"] for d in trend)
                t_cancelled = sum(d["cancelled"] for d in trend)
                t_total = sum(d["total"] for d in trend)
                success_rate = round((t_success * 100.0) / t_total, 1) if t_total > 0 else 0.0
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "generated_at": now_str(),
                        "service": {
                            "name": "workbuddy-checkin-panel",
                            "version": PANEL_VERSION,
                            "uptime_sec": app.uptime_seconds(),
                            "rss_mb": _read_process_rss_mb(),
                            "python_version": sys.version.split()[0],
                            "platform": sys.platform,
                        },
                        "storage": app.store.get_storage_diagnostics(),
                        "engine": app.runner.get_engine_info(),
                        "scheduler": {
                            "enabled": bool(sch_cfg.get("enabled", True)),
                            "schedule_count": len(schedules),
                            "enabled_schedule_count": sum(1 for x in schedules if x.get("enabled", True)),
                            "schedules": schedules,
                            "next_run": sch_next.get("next_run"),
                        },
                        "accounts": {
                            "total": len(accounts),
                            "enabled": sum(1 for a in accounts if a["enabled"]),
                            "health_distribution": {
                                "healthy": sum(1 for a in accounts if a["health"] == "healthy"),
                                "expiring": sum(1 for a in accounts if a["health"] == "expiring"),
                                "expired": sum(1 for a in accounts if a["health"] == "expired"),
                                "paused": sum(1 for a in accounts if a["health"] == "paused"),
                            },
                        },
                        "runs_7d": {
                            "total": t_total,
                            "success": t_success,
                            "partial": t_partial,
                            "failed": t_failed,
                            "cancelled": t_cancelled,
                            "success_rate": success_rate,
                            "daily_trend": trend,
                        },
                        "notify": {
                            "policy": pub_cfg["notify"]["policy"],
                            "configured_channels": pub_cfg["notify"]["configured_channels"],
                        },
                        "active_run": app.runner.get_active_state(),
                    },
                )
                return

            if path == "/api/accounts":
                self._send_json(HTTPStatus.OK, {"ok": True, "accounts": app.store.list_accounts_public()})
                return

            if path == "/api/accounts/export-formats":
                formats = [
                    {
                        "id": k,
                        "label": v["label"],
                        "ext": v["ext"],
                        "desc": v["desc"],
                    }
                    for k, v in CREDENTIAL_EXPORT_FORMATS.items()
                ]
                self._send_json(HTTPStatus.OK, {"ok": True, "formats": formats})
                return

            if path == "/api/runs":
                limit, qerr = _parse_query_int(query, "limit", 30, 1, 200, "条数上限")
                if qerr:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": qerr})
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "active_run": app.runner.get_active_state(),
                        "runs": app.store.list_runs(limit=limit),
                    },
                )
                return

            if path.startswith("/api/runs/"):
                tail = path[len("/api/runs/"):].strip("/")
                parts = tail.split("/")
                if not parts[0].isdigit():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "任务编号无效"})
                    return
                run_id = int(parts[0])
                if len(parts) == 1:
                    detail = app.store.get_run_detail(run_id)
                    if not detail:
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "找不到该条运行记录"})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True, "run": detail})
                    return
                if len(parts) == 2 and parts[1] == "live":
                    offset, qerr = _parse_query_int(query, "offset", 0, 0, 10**9, "日志偏移量")
                    if qerr:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": qerr})
                        return
                    data = app.runner.get_live_slice(run_id, offset=offset)
                    if data.get("not_found"):
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "找不到该条运行记录"})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True, **data})
                    return
                if len(parts) == 2 and parts[1] == "export":
                    exported = app.runner.get_export_log(run_id)
                    if not exported:
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "找不到该条运行记录"})
                        return
                    filename, text_body = exported
                    self._send_bytes(
                        HTTPStatus.OK,
                        text_body.encode("utf-8"),
                        "text/plain; charset=utf-8",
                        extra_headers=[("Content-Disposition", f'attachment; filename="{filename}"')],
                        no_store=True,
                        with_csp=False,
                    )
                    return

            if path == "/api/config":
                self._send_json(HTTPStatus.OK, {"ok": True, "config": app.store.get_public_config()})
                return

            if path == "/api/engine/info":
                self._send_json(HTTPStatus.OK, {"ok": True, "engine": app.runner.get_engine_info()})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "接口地址不存在"})

        def _handle_post(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            if path == "/api/auth/login":
                body, err, code = self._read_json_body()
                if err:
                    self._send_json(code, {"ok": False, "message": err})
                    return
                ok, result, login_code = app.auth.login(
                    password=str(body.get("password") or ""),
                    client_ip=self._client_ip(),
                    user_agent=self.headers.get("User-Agent", ""),
                )
                if not ok:
                    self._send_json(login_code, {"ok": False, "message": result})
                    return
                cookie_val = app.auth.build_set_cookie_header(result, is_https=self._is_https())
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "登录成功"},
                    extra_headers=[("Set-Cookie", cookie_val)],
                )
                return

            if not self._require_auth(require_csrf=True):
                return

            body, err, code = self._read_json_body()
            if err:
                self._send_json(code, {"ok": False, "message": err})
                return

            if path == "/api/auth/logout":
                app.auth.logout(self.headers.get("Cookie", ""))
                clear_hdr = app.auth.build_clear_cookie_header(is_https=self._is_https())
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "已安全退出登录"},
                    extra_headers=[("Set-Cookie", clear_hdr)],
                )
                return

            if path == "/api/auth/logout-all":
                app.store.clear_all_sessions()
                clear_hdr = app.auth.build_clear_cookie_header(is_https=self._is_https())
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "已注销全部在线终端会话"},
                    extra_headers=[("Set-Cookie", clear_hdr)],
                )
                return

            if path == "/api/auth/password":
                old_pwd = str(body.get("old_password") or "")
                new_pwd = str(body.get("new_password") or "")
                auth_cfg = app.store.load_config().get("auth") or {}
                if not verify_password(old_pwd, auth_cfg.get("password_salt", ""), auth_cfg.get("password_hash", "")):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "原密码不正确"})
                    return
                try:
                    app.auth.set_password(new_pwd, clear_sessions=True)
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": str(exc)})
                    return
                clear_hdr = app.auth.build_clear_cookie_header(is_https=self._is_https())
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "message": "密码修改成功，请使用新密码重新登录"},
                    extra_headers=[("Set-Cookie", clear_hdr)],
                )
                return

            if path == "/api/accounts/sms/send":
                res = send_sms_code(str(body.get("phone") or ""))
                status = HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST
                self._send_json(status, res)
                return

            if path == "/api/accounts/sms/login":
                phone = str(body.get("phone") or "").strip()
                sms_code = str(body.get("sms_code") or "").strip()
                remark = str(body.get("remark") or "").strip()
                verify_ref = bool(body.get("verify_refresh", False))
                res = login_with_sms(phone, sms_code, verify_refresh=verify_ref)
                if not res["ok"]:
                    self._send_json(HTTPStatus.BAD_REQUEST, res)
                    return
                try:
                    acc = app.store.upsert_account(
                        phone=res["phone"],
                        access_token=res["access_token"],
                        refresh_token=res["refresh_token"],
                        remark=remark,
                        enabled=True,
                        source="sms",
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": "账号登录并保存成功", "account": acc})
                return

            if path == "/api/accounts/import":
                raw_text = str(body.get("raw_text") or "")
                filename = str(body.get("filename") or "").strip()[:120]
                remark = str(body.get("remark") or "").strip()
                conflict_mode = str(body.get("conflict_mode") or "merge").strip().lower()
                if conflict_mode not in ("merge", "skip"):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "message": "无效的冲突处理策略，请选用 merge 或 skip"},
                    )
                    return
                dry_run = bool(body.get("dry_run", False))

                parsed = parse_credential_payload(raw_text, filename=filename)
                valid_items = parsed["items"]
                errors = list(parsed["errors"])
                detected_format = parsed["detected_format"]
                duplicate_count = parsed["duplicate_count"]

                if not valid_items:
                    msg = "未解析到有效凭据" if not errors else "；".join(errors[:3])
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {
                            "ok": False,
                            "message": msg,
                            "detected_format": detected_format,
                            "errors": errors,
                            "preview": [],
                        },
                    )
                    return

                existing_vault = app.store.load_vault()
                if dry_run:
                    preview = []
                    create_cnt = 0
                    update_cnt = 0
                    skip_cnt = 0
                    for item in valid_items:
                        exists = item["phone"] in existing_vault
                        if exists and conflict_mode == "skip":
                            action = "skip"
                            skip_cnt += 1
                        elif exists:
                            action = "update"
                            update_cnt += 1
                        else:
                            action = "create"
                            create_cnt += 1
                        at_meta = inspect_token_meta(item["access_token"])
                        rt_meta = inspect_token_meta(item["refresh_token"])
                        eff_remark = remark if (len(valid_items) == 1 and remark) else item.get("remark", "")
                        preview.append(
                            {
                                "masked_phone": mask_phone(item["phone"]),
                                "action": action,
                                "remark": eff_remark,
                                "enabled": item.get("enabled"),
                                "has_at": at_meta["present"],
                                "has_rt": rt_meta["present"],
                                "at_exp": at_meta["exp_str"],
                                "rt_exp": rt_meta["exp_str"],
                                "rt_days_left": rt_meta["days_left"],
                            }
                        )
                    summary_parts = [f"识别格式：{detected_format}", f"有效 {len(valid_items)} 条"]
                    if create_cnt:
                        summary_parts.append(f"新增 {create_cnt}")
                    if update_cnt:
                        summary_parts.append(f"更新 {update_cnt}")
                    if skip_cnt:
                        summary_parts.append(f"跳过已存在 {skip_cnt}")
                    if duplicate_count:
                        summary_parts.append(f"批内去重 {duplicate_count}")
                    if errors:
                        summary_parts.append(f"拦截 {len(errors)}")
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "dry_run": True,
                            "detected_format": detected_format,
                            "message": "，".join(summary_parts),
                            "valid_count": len(valid_items),
                            "create_count": create_cnt,
                            "update_count": update_cnt,
                            "skip_count": skip_cnt,
                            "duplicate_count": duplicate_count,
                            "preview": preview,
                            "errors": errors,
                        },
                    )
                    return

                saved = []
                created_count = 0
                updated_count = 0
                skipped_count = 0
                for item in valid_items:
                    exists = item["phone"] in existing_vault
                    if exists and conflict_mode == "skip":
                        skipped_count += 1
                        continue
                    eff_remark = remark if (len(valid_items) == 1 and remark) else item.get("remark", "")
                    item_enabled = item.get("enabled")
                    try:
                        acc = app.store.upsert_account(
                            phone=item["phone"],
                            access_token=item["access_token"],
                            refresh_token=item["refresh_token"],
                            remark=eff_remark,
                            enabled=True if item_enabled is None else bool(item_enabled),
                            source="import",
                            explicit_enabled=item_enabled,
                        )
                        saved.append(acc)
                        if exists:
                            updated_count += 1
                        else:
                            created_count += 1
                    except ValueError as exc:
                        errors.append(str(exc))

                if not saved and skipped_count == 0:
                    msg = "；".join(errors[:3]) if errors else "未成功导入任何账号"
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "message": msg, "detected_format": detected_format, "errors": errors},
                    )
                    return

                parts_msg = [f"识别为「{detected_format}」"]
                if saved:
                    parts_msg.append(f"成功导入 {len(saved)} 个账号（新增 {created_count} / 更新 {updated_count}）")
                if skipped_count:
                    parts_msg.append(f"跳过已存在 {skipped_count} 个")
                if duplicate_count:
                    parts_msg.append(f"批内去重 {duplicate_count} 条")
                if errors:
                    parts_msg.append(f"另有 {len(errors)} 条被拦截")
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "detected_format": detected_format,
                        "message": "，".join(parts_msg),
                        "imported": saved,
                        "created_count": created_count,
                        "updated_count": updated_count,
                        "skipped_count": skipped_count,
                        "duplicate_count": duplicate_count,
                        "errors": errors,
                    },
                )
                return

            if path == "/api/accounts/export":
                fmt = str(body.get("format") or "lines").strip().lower()
                scope = str(body.get("scope") or "all").strip().lower()
                account_ids = body.get("account_ids")
                rt_only = bool(body.get("rt_only", False))
                default_inc_remark = fmt not in ("lines", "env")
                include_remark = bool(body.get("include_remark", default_inc_remark))
                download = bool(body.get("download", False))
                try:
                    exported = app.store.export_accounts_credentials(
                        fmt=fmt,
                        scope=scope,
                        account_ids=account_ids,
                        rt_only=rt_only,
                        include_remark=include_remark,
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": str(exc)})
                    return

                if download:
                    self._send_bytes(
                        HTTPStatus.OK,
                        exported["download_bytes"],
                        exported["mime"],
                        extra_headers=[
                            ("Content-Disposition", f'attachment; filename="{exported["filename"]}"'),
                            ("Pragma", "no-cache"),
                        ],
                        no_store=True,
                        with_csp=False,
                    )
                    return

                self._send_json(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "format": exported["format"],
                        "format_label": exported["format_label"],
                        "filename": exported["filename"],
                        "mime": exported["mime"],
                        "count": exported["count"],
                        "content": exported["content"],
                    },
                    extra_headers=[("Pragma", "no-cache")],
                )
                return

            if path.startswith("/api/accounts/") and path.endswith("/refresh"):
                account_id = _parse_single_account_id(path, "/api/accounts/", "/refresh")
                if not account_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "账号标识无效"})
                    return
                vault = app.store.load_vault()
                ent = vault.get(account_id)
                if not ent:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "账号不存在"})
                    return
                ref = verify_and_refresh_token(ent.get("refresh_token", ""), ent.get("access_token", ""))
                if not ref["ok"]:
                    self._send_json(HTTPStatus.BAD_REQUEST, ref)
                    return
                try:
                    acc = app.store.upsert_account(
                        phone=account_id,
                        access_token=ref["access_token"],
                        refresh_token=ref["refresh_token"],
                        remark=ent.get("remark", ""),
                        enabled=ent.get("enabled", True),
                        source=ent.get("source", "sms"),
                    )
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": str(exc)})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": "单账号令牌已刷新并保存", "account": acc})
                return

            if path == "/api/runs/start":
                mode = str(body.get("mode") or "full").strip()
                target = str(body.get("target_account") or "").strip()
                ok, payload, run_code = app.runner.start_run(trigger_type="manual", mode=mode, target_account=target)
                self._send_json(run_code, {"ok": ok, **payload})
                return

            if path == "/api/runs/stop":
                ok, payload, stop_code = app.runner.stop_current_run()
                self._send_json(stop_code, {"ok": ok, **payload})
                return

            if path == "/api/runs/clear":
                active_id = app.runner.get_active_run_id()
                deleted, kept_running = app.store.clear_finished_runs(active_run_id=active_id)
                if deleted == 0 and kept_running > 0:
                    self._send_json(
                        HTTPStatus.CONFLICT,
                        {
                            "ok": False,
                            "deleted": 0,
                            "kept_running": kept_running,
                            "message": "当前仅有运行中任务，严禁删除运行中记录",
                        },
                    )
                    return
                if kept_running > 0:
                    msg = f"已清空 {deleted} 条已完成历史记录（已保护 {kept_running} 条运行中记录）"
                elif deleted > 0:
                    msg = f"已清空 {deleted} 条历史运行记录"
                else:
                    msg = "当前没有可清空的历史记录"
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "deleted": deleted, "kept_running": kept_running, "message": msg},
                )
                return

            if path == "/api/notify/test":
                raw_ch = body.get("channel")
                if raw_ch is not None and not isinstance(raw_ch, str):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"ok": False, "message": "推送渠道参数格式不正确", "results": []},
                    )
                    return
                channel = str(raw_ch or "").strip().lower()
                notify_cfg = app.store.load_config().get("notify") or {}
                res = send_direct_test_notification(notify_cfg, target_channel=channel)
                self._send_json(HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST, res)
                return

            if path == "/api/engine/check-update":
                res = app.runner.check_upstream_update()
                self._send_json(HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_GATEWAY, res)
                return

            if path == "/api/engine/update":
                res = app.runner.update_upstream_engine()
                self._send_json(HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST, res)
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "接口地址不存在"})

        def _handle_put(self):
            if not self._require_auth(require_csrf=True):
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body, err, code = self._read_json_body()
            if err:
                self._send_json(code, {"ok": False, "message": err})
                return
            try:
                if path == "/api/config/scheduler":
                    enabled_raw = body.get("enabled", True)
                    if not isinstance(enabled_raw, bool):
                        raise ValueError("定时开关字段须为布尔值")
                    res = app.store.update_scheduler_config(
                        enabled=enabled_raw,
                        schedules=body.get("schedules", []),
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "message": "定时计划已保存并立即生效",
                            "scheduler": res,
                            "next_info": app.scheduler.get_next_run_info(),
                        },
                    )
                    return
                if path == "/api/config/task-options":
                    res = app.store.update_task_options(body)
                    self._send_json(HTTPStatus.OK, {"ok": True, "message": "任务策略参数已保存", "task_options": res})
                    return
                if path == "/api/config/notify":
                    res = app.store.update_notify_config(body)
                    self._send_json(HTTPStatus.OK, {"ok": True, "message": "推送告警配置已保存", "notify": res})
                    return
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": str(exc)})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "接口地址不存在"})

        def _handle_patch(self):
            if not self._require_auth(require_csrf=True):
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body, err, code = self._read_json_body()
            if err:
                self._send_json(code, {"ok": False, "message": err})
                return
            if path.startswith("/api/accounts/"):
                account_id = _parse_single_account_id(path, "/api/accounts/")
                if not account_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "账号标识无效"})
                    return
                enabled_val = None
                if "enabled" in body:
                    if not isinstance(body.get("enabled"), bool):
                        self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "启用状态字段须为布尔值"})
                        return
                    enabled_val = body.get("enabled")
                remark_val = body.get("remark") if "remark" in body else None
                try:
                    acc = app.store.set_account_meta(
                        account_id,
                        enabled=enabled_val,
                        remark=remark_val,
                    )
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "账号不存在"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": "账号配置已更新", "account": acc})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "接口地址不存在"})

        def _handle_delete(self):
            if not self._require_auth(require_csrf=True):
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            if path.startswith("/api/accounts/"):
                account_id = _parse_single_account_id(path, "/api/accounts/")
                if not account_id:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "账号标识无效"})
                    return
                removed = app.store.delete_account(account_id)
                if not removed:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "账号不存在"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": "账号已删除"})
                return
            if path.startswith("/api/runs/"):
                tail = path[len("/api/runs/"):].strip("/")
                if not tail or "/" in tail or not tail.isdigit():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "任务编号无效"})
                    return
                run_id = int(tail)
                if app.runner.is_run_active(run_id):
                    self._send_json(
                        HTTPStatus.CONFLICT,
                        {"ok": False, "message": "该任务正在运行中，严禁删除运行中记录"},
                    )
                    return
                outcome = app.store.delete_run(run_id)
                if outcome == "running":
                    self._send_json(
                        HTTPStatus.CONFLICT,
                        {"ok": False, "message": "该任务正在运行中，严禁删除运行中记录"},
                    )
                    return
                if outcome == "not_found":
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "找不到该条运行记录"})
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {"ok": True, "deleted": 1, "run_id": run_id, "message": f"运行记录 #{run_id} 已删除"},
                )
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "接口地址不存在"})

    return PanelRequestHandler


def create_server(app: PanelApp, host: str, port: int) -> ThreadingHTTPServer:
    """创建多线程面板服务器实例。"""
    server = ThreadingHTTPServer((host, int(port)), make_handler(app))
    server.daemon_threads = True
    return server


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="WorkBuddy 自动签到管理面板服务")
    base_dir = Path(__file__).resolve().parent.parent
    parser.add_argument("--host", default=os.environ.get("WBPANEL_HOST", "127.0.0.1"), help="监听地址")
    parser.add_argument("--port", type=int, default=int(os.environ.get("WBPANEL_PORT", "8765")), help="监听端口")
    parser.add_argument(
        "--data-dir",
        default=os.environ.get("WBPANEL_DATA_DIR", str(base_dir / "data")),
        help="数据与令牌保险库存放目录",
    )
    parser.add_argument(
        "--engine-dir",
        default=os.environ.get("WBPANEL_ENGINE_DIR", str(base_dir / "engine")),
        help="上游国内版签到引擎目录",
    )
    parser.add_argument("--init-password", default="", help="仅初始化或覆盖管理员密码后退出")
    parser.add_argument("--init-if-empty", action="store_true", help="仅在尚未设置密码时生成初始密码并输出")
    args = parser.parse_args(argv)

    app = PanelApp(data_dir=args.data_dir, engine_dir=args.engine_dir)

    if args.init_password:
        try:
            app.auth.set_password(args.init_password, clear_sessions=True)
            print("管理员密码已更新。")
            return 0
        except ValueError as exc:
            print(f"设置密码失败：{exc}")
            return 1

    if args.init_if_empty:
        created, pwd = app.auth.ensure_initial_password()
        if created:
            print(f"INITIAL_PASSWORD={pwd}")
        else:
            print("ALREADY_INITIALIZED")
        return 0

    created, pwd = app.auth.ensure_initial_password()
    if created:
        print(f"首次启动已自动生成随机管理员密码：{pwd}")

    app.scheduler.start()
    server = create_server(app, args.host, args.port)
    print(f"WorkBuddy 自动签到面板 v{PANEL_VERSION} 已启动：http://{args.host}:{args.port}")

    def _handle_stop(signum, _frame):
        print(f"收到停止信号（{signum}），正在安全关闭面板服务...")
        app.scheduler._stop_event.set()
        # server.shutdown() 必须在非 serve_forever 线程调用，否则在信号处理器内会死锁
        threading.Thread(target=server.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _handle_stop)
        signal.signal(signal.SIGINT, _handle_stop)
    except Exception:
        pass

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        app.scheduler.stop()
        app.runner.shutdown(timeout=5.0)
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
