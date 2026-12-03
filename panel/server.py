# -*- coding: utf-8 -*-
"""WorkBuddy 自动签到管理面板 HTTP 服务端与命令行入口。"""

import argparse
import json
import mimetypes
import os
import signal
import sys
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import PANEL_VERSION
from .auth import AuthManager
from .login_client import login_with_sms, send_sms_code, verify_and_refresh_token
from .runner import RunManager, send_direct_test_notification
from .scheduler import ScheduleManager
from .storage import PanelStore, parse_credential_lines

MAX_BODY_BYTES = 1024 * 512  # 单次请求体上限 512 KB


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

    def uptime_seconds(self) -> int:
        return int(time.monotonic() - self.started_monotonic)


def make_handler(app: PanelApp):
    """构造绑定到指定 PanelApp 的请求处理器类。"""

    class PanelRequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def handle_one_request(self):
            self._body_consumed = False
            return super().handle_one_request()

        def log_message(self, format_str, *args):
            # 静默常规访问日志，仅保留关键输出减少磁盘噪音
            return

        def _client_ip(self) -> str:
            fwd = self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            real = self.headers.get("X-Real-IP", "").strip()
            return real or fwd or (self.client_address[0] if self.client_address else "unknown")

        def _is_https(self) -> bool:
            proto = self.headers.get("X-Forwarded-Proto", "").strip().lower()
            return proto == "https"

        def _send_bytes(
            self,
            status: int,
            payload: bytes,
            content_type: str,
            extra_headers: list = None,
            no_store: bool = False,
        ) -> None:
            # 写请求在提前拦截（如 401/403）且未读完请求体时主动关闭长连接，防止 HTTP/1.1 复用流错位
            has_unread_body = (
                self.command in ("POST", "PUT", "PATCH")
                and int(self.headers.get("Content-Length") or "0") > 0
                and not getattr(self, "_body_consumed", False)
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
            if no_store:
                self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for key, val in extra_headers:
                    self.send_header(key, val)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(payload)

        def _send_json(self, status: int, data: dict, extra_headers: list = None) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(
                status,
                raw,
                "application/json; charset=utf-8",
                extra_headers=extra_headers,
                no_store=True,
            )

        def _read_json_body(self) -> tuple:
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                return None, "请求长度格式错误"
            if length < 0 or length > MAX_BODY_BYTES:
                return None, "请求体过大，已拒绝处理"
            if length == 0:
                self._body_consumed = True
                return {}, ""
            raw = self.rfile.read(length)
            self._body_consumed = True
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except Exception:
                return None, "请求内容不是合法的数据格式"
            if not isinstance(parsed, dict):
                return None, "请求体根节点须为对象"
            return parsed, ""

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
            clean = rel_path.lstrip("/") or "index.html"
            if ".." in clean or clean.startswith("/"):
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": "非法文件路径"})
                return
            file_path = (app.static_dir / clean).resolve()
            if not str(file_path).startswith(str(app.static_dir)) or not file_path.is_file():
                # 前端单页兜底返回首页
                file_path = (app.static_dir / "index.html").resolve()
                if not file_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "页面资源缺失"})
                    return
            mime, _ = mimetypes.guess_type(str(file_path))
            ctype = mime or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype = f"{ctype}; charset=utf-8"
            self._send_bytes(HTTPStatus.OK, file_path.read_bytes(), ctype, no_store=(file_path.name == "index.html"))

        # ---------------- 路由分发 ----------------

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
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
                expired_cnt = sum(1 for a in accounts if a["health"] == "expired")
                enabled_cnt = sum(1 for a in accounts if a["enabled"])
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
                        "stats": {
                            "total_accounts": len(accounts),
                            "enabled_accounts": enabled_cnt,
                            "healthy_accounts": healthy_cnt,
                            "expired_accounts": expired_cnt,
                        },
                        "accounts": accounts,
                        "active_run": app.runner.get_active_state(),
                        "scheduler": sch_info,
                        "recent_runs": runs,
                        "engine": app.runner.get_engine_info(),
                        "notify_configured": pub_cfg["notify"]["configured_channels"],
                    },
                )
                return

            if path == "/api/accounts":
                self._send_json(HTTPStatus.OK, {"ok": True, "accounts": app.store.list_accounts_public()})
                return

            if path == "/api/runs":
                limit = int((query.get("limit") or ["30"])[0])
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
                    offset = int((query.get("offset") or ["0"])[0])
                    data = app.runner.get_live_slice(run_id, offset=offset)
                    if data.get("not_found"):
                        self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "找不到该条运行记录"})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True, **data})
                    return

            if path == "/api/config":
                self._send_json(HTTPStatus.OK, {"ok": True, "config": app.store.get_public_config()})
                return

            if path == "/api/engine/info":
                self._send_json(HTTPStatus.OK, {"ok": True, "engine": app.runner.get_engine_info()})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "接口地址不存在"})

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            if path == "/api/auth/login":
                body, err = self._read_json_body()
                if err:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": err})
                    return
                ok, result, code = app.auth.login(
                    password=str(body.get("password") or ""),
                    client_ip=self._client_ip(),
                    user_agent=self.headers.get("User-Agent", ""),
                )
                if not ok:
                    self._send_json(code, {"ok": False, "message": result})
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

            body, err = self._read_json_body()
            if err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": err})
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
                from .auth import verify_password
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
                code = HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST
                self._send_json(code, res)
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
                remark = str(body.get("remark") or "").strip()
                valid_items, errors = parse_credential_lines(raw_text)
                if not valid_items:
                    msg = "未解析到有效凭据" if not errors else "；".join(errors[:3])
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": msg, "errors": errors})
                    return
                saved = []
                for item in valid_items:
                    acc = app.store.upsert_account(
                        phone=item["phone"],
                        access_token=item["access_token"],
                        refresh_token=item["refresh_token"],
                        remark=remark if len(valid_items) == 1 else "",
                        enabled=True,
                        source="import",
                    )
                    saved.append(acc)
                msg = f"成功导入 {len(saved)} 个账号"
                if errors:
                    msg += f"，另有 {len(errors)} 行被拦截"
                self._send_json(HTTPStatus.OK, {"ok": True, "message": msg, "imported": saved, "errors": errors})
                return

            if path.startswith("/api/accounts/") and path.endswith("/refresh"):
                account_id = urllib.parse.unquote(path[len("/api/accounts/"):-len("/refresh")].strip("/"))
                vault = app.store.load_vault()
                ent = vault.get(account_id)
                if not ent:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "账号不存在"})
                    return
                ref = verify_and_refresh_token(ent.get("refresh_token", ""), ent.get("access_token", ""))
                if not ref["ok"]:
                    self._send_json(HTTPStatus.BAD_REQUEST, ref)
                    return
                acc = app.store.upsert_account(
                    phone=account_id,
                    access_token=ref["access_token"],
                    refresh_token=ref["refresh_token"],
                    remark=ent.get("remark", ""),
                    enabled=ent.get("enabled", True),
                    source=ent.get("source", "sms"),
                )
                self._send_json(HTTPStatus.OK, {"ok": True, "message": "单账号令牌已刷新并保存", "account": acc})
                return

            if path == "/api/runs/start":
                mode = str(body.get("mode") or "full").strip()
                target = str(body.get("target_account") or "").strip()
                ok, payload, code = app.runner.start_run(trigger_type="manual", mode=mode, target_account=target)
                self._send_json(code, {"ok": ok, **payload})
                return

            if path == "/api/runs/stop":
                ok, payload, code = app.runner.stop_current_run()
                self._send_json(code, {"ok": ok, **payload})
                return

            if path == "/api/notify/test":
                notify_cfg = app.store.load_config().get("notify") or {}
                res = send_direct_test_notification(notify_cfg)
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

        def do_PUT(self):
            if not self._require_auth(require_csrf=True):
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body, err = self._read_json_body()
            if err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": err})
                return
            try:
                if path == "/api/config/scheduler":
                    res = app.store.update_scheduler_config(
                        enabled=bool(body.get("enabled", True)),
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

        def do_PATCH(self):
            if not self._require_auth(require_csrf=True):
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            body, err = self._read_json_body()
            if err:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "message": err})
                return
            if path.startswith("/api/accounts/"):
                account_id = urllib.parse.unquote(path[len("/api/accounts/"):].strip("/"))
                try:
                    acc = app.store.set_account_meta(
                        account_id,
                        enabled=body.get("enabled") if "enabled" in body else None,
                        remark=body.get("remark") if "remark" in body else None,
                    )
                except KeyError:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "账号不存在"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": "账号配置已更新", "account": acc})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "接口地址不存在"})

        def do_DELETE(self):
            if not self._require_auth(require_csrf=True):
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            if path.startswith("/api/accounts/"):
                account_id = urllib.parse.unquote(path[len("/api/accounts/"):].strip("/"))
                removed = app.store.delete_account(account_id)
                if not removed:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "message": "账号不存在"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True, "message": "账号已删除"})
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
        import threading as _th
        _th.Thread(target=server.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _handle_stop)
        signal.signal(signal.SIGINT, _handle_stop)
    except Exception:
        pass

    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        app.scheduler.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
