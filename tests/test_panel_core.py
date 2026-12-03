# -*- coding: utf-8 -*-
"""WorkBuddy 自动签到管理面板核心单元测试与真实 HTTP 端到端测试。"""

import base64
import datetime
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from panel.auth import AuthManager
from panel.runner import RunManager, parse_run_output, sanitize_log_line
from panel.scheduler import ScheduleManager
from panel.server import PanelApp, create_server
from panel.storage import (
    PanelStore,
    TZ_SHANGHAI,
    parse_credential_lines,
    validate_credential_pair,
)


def make_fake_jwt(
    typ: str = "Bearer",
    iss: str = "https://www.codebuddy.cn/auth/realms/copilot",
    user: str = "13800000001",
    exp_offset_days: int = 25,
    tag: str = "init",
) -> str:
    """构造测试专用的明显假签名三段式令牌，不含任何真实密钥。"""
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {
        "typ": typ,
        "iss": iss,
        "sub": f"fake-uid-{user}",
        "preferred_username": user,
        "iat": now,
        "exp": now + exp_offset_days * 86400,
        "jti": f"fake-test-only-{tag}",
    }

    def _b64(obj):
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    return f"{_b64(header)}.{_b64(payload)}.fake_sig_test_only_{tag}"


# ---------------- 1. 凭据解析与校验测试 ----------------


def test_credential_validation_blocks_bad_inputs():
    at = make_fake_jwt(typ="Bearer", user="13800000001")
    rt = make_fake_jwt(typ="Offline", user="13800000001")
    assert validate_credential_pair(at, rt) == []

    # 顺序写反必须被拦截
    swapped_errs = validate_credential_pair(rt, at)
    assert len(swapped_errs) >= 2

    # 加密信封必须被拦截
    enc_errs = validate_credential_pair('{"$wbEncrypted":true,"envelope":"abc"}', rt)
    assert any("加密信封" in e for e in enc_errs)

    # 非国内签发域必须被拦截
    bad_iss = make_fake_jwt(typ="Bearer", iss="https://intl.example.com/auth")
    iss_errs = validate_credential_pair(bad_iss, rt)
    assert any("签发域" in e for e in iss_errs)


def test_parse_credential_lines_mixed():
    at1 = make_fake_jwt(typ="Bearer", user="13800000001")
    rt1 = make_fake_jwt(typ="Offline", user="13800000001")
    at2 = make_fake_jwt(typ="Bearer", user="13800000002")
    rt2 = make_fake_jwt(typ="Offline", user="13800000002")
    raw = "\n".join(
        [
            f"13800000001:{at1}:{rt1}",
            f"{at2}:{rt2}",
            '{"$wbEncrypted":true}',
            "invalid-line-without-jwt",
        ]
    )
    items, errs = parse_credential_lines(raw)
    assert len(items) == 2
    assert items[0]["phone"] == "13800000001"
    assert items[1]["phone"] == "13800000002"
    assert len(errs) == 2


# ---------------- 2. 令牌保险库隔离与脱敏测试 ----------------


def test_vault_isolation_and_no_secret_leak(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    at1 = make_fake_jwt(typ="Bearer", user="13800000001", tag="a1")
    rt1 = make_fake_jwt(typ="Offline", user="13800000001", tag="r1")
    at2 = make_fake_jwt(typ="Bearer", user="13800000002", tag="a2")
    rt2 = make_fake_jwt(typ="Offline", user="13800000002", tag="r2")

    store.upsert_account("13800000001", at1, rt1, remark="主力号", enabled=True)
    store.upsert_account("13800000002", at2, rt2, remark="暂停号", enabled=False)

    public_list = store.list_accounts_public()
    dumped = json.dumps(public_list, ensure_ascii=False)
    assert at1 not in dumped
    assert rt1 not in dumped
    assert "fake_sig_test_only" not in dumped

    # 同步到引擎状态目录时，仅应包含已启用的账号 1
    selected = store.prepare_engine_state()
    assert selected == ["13800000001"]
    state_json = json.loads((store.state_dir / "wb_refresh_tokens.json").read_text(encoding="utf-8"))
    assert list(state_json.keys()) == ["13800000001"]

    # 模拟引擎轮换了账号 1 的新令牌并回写
    new_at1 = make_fake_jwt(typ="Bearer", user="13800000001", tag="rotated_a1")
    new_rt1 = make_fake_jwt(typ="Offline", user="13800000001", tag="rotated_r1")
    state_json["13800000001"] = {
        "access_token": new_at1,
        "refresh_token": new_rt1,
        "updated": "2026-12-03 10:00",
    }
    (store.state_dir / "wb_refresh_tokens.json").write_text(json.dumps(state_json), encoding="utf-8")
    store.sync_back_from_engine_state(
        selected,
        {"13800000001": {"status": "ok", "message": "任务全部完成", "summary": {"credits_num": 5120.5}}},
    )

    vault = store.load_vault()
    assert vault["13800000001"]["refresh_token"] == new_rt1
    assert vault["13800000001"]["access_token"] == new_at1
    # 暂停账号凭据必须原样保留
    assert vault["13800000002"]["refresh_token"] == rt2
    assert vault["13800000002"]["enabled"] is False


# ---------------- 3. 日志脱敏与杜绝死号假绿 ----------------


def test_log_sanitization_strips_jwt_and_bearer():
    fake_tok = make_fake_jwt(typ="Bearer", user="13800000001", tag="leakcheck")
    line = f"\x1b[32mAuthorization: Bearer {fake_tok} raw={fake_tok}\x1b[0m"
    safe = sanitize_log_line(line)
    assert "eyJ" not in safe
    assert "leakcheck" not in safe
    assert "<令牌已脱敏>" in safe


def test_parse_output_never_false_green_on_all_401():
    """核心回归用例：即便引擎返回退出码 0，若全部账号凭据失效，必须判定为 failed 而非 success。"""
    sample_log = """
[07:56:46][账号1]   ❌ 凭据失效（HTTP 401）：AT/RT 已过期或被轮换
[07:56:49][账号2]   ❌ 凭据失效（HTTP 401）：AT/RT 已过期或被轮换
📊 各账号运行报告

👤 账号1  13*******01
   💰 暂无数据
   📊 暂无数据
   🌱 等级? | 签到连签?天 | 活跃连签?天 | 能量?
   ⏳ 未完成: 凭据失效

👤 账号2  13*******02
   💰 暂无数据
   📊 暂无数据
   🌱 等级? | 签到连签?天 | 活跃连签?天 | 能量?
   ⏳ 未完成: 凭据失效

📊 ══ 总计 ══
"""
    res = parse_run_output(
        sample_log,
        selected_keys=["13800000001", "13800000002"],
        mode="full",
        exit_code=0,
        cancelled=False,
    )
    assert res["overall_status"] == "failed"
    assert res["ok_accounts"] == 0
    assert res["fail_accounts"] == 2
    assert res["account_results"]["13800000001"]["status"] == "auth_failed"


def test_parse_output_partial_and_success():
    sample_log = """
📊 各账号运行报告

👤 账号1  13*******01
   💰 积分: 4489.44 → 4494.63（本轮 +5.19）
   📊 共74类资源，本月已使用4494次
   🌱 等级4 | 签到连签58天 | 活跃连签26天 | 能量5
   ✅ 桌面成长任务已全部完成！

👤 账号2  13*******02
   💰 暂无数据
   📊 暂无数据
   🌱 等级? | 签到连签?天 | 活跃连签?天 | 能量?
   ⏳ 桌面任务未完成: 凭据失效

📊 ══ 总计 ══
"""
    res = parse_run_output(
        sample_log,
        selected_keys=["13800000001", "13800000002"],
        mode="full",
        exit_code=0,
    )
    assert res["overall_status"] == "partial"
    assert res["ok_accounts"] == 1
    assert res["fail_accounts"] == 1
    sm1 = res["account_results"]["13800000001"]["summary"]
    assert sm1["credits_num"] == 4494.63
    assert sm1["level"] == "4"
    assert sm1["checkin_streak"] == "58"
    assert sm1["active_streak"] == "26"
    assert sm1["energy"] == "5"


# ---------------- 4. 认证限流与会话吊销测试 ----------------


def test_auth_bruteforce_and_session_revocation(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    auth = AuthManager(store)
    auth.set_password("StrongPass_2026")

    # 连续 5 次错密后第 6 次触发 429 锁定
    for _ in range(5):
        ok, _, code = auth.login("wrong-pass", "10.0.0.9", "pytest")
        assert not ok and code == 401
    ok, msg, code = auth.login("StrongPass_2026", "10.0.0.9", "pytest")
    assert not ok and code == 429 and "5 分钟" in msg

    # 另一来源 IP 使用正确密码登录成功
    ok, raw_tok, code = auth.login("10.0.0.10-pass-nope", "10.0.0.10", "pytest")
    assert not ok
    ok, raw_tok, code = auth.login("StrongPass_2026", "10.0.0.10", "pytest")
    assert ok and code == 200
    cookie = f"wb_panel_session={raw_tok}"
    assert auth.is_authenticated(cookie) is True

    # 修改密码后旧会话必须立即失效
    auth.set_password("NewStrongPass_2026", clear_sessions=True)
    assert auth.is_authenticated(cookie) is False


# ---------------- 5. 定时调度器逻辑测试 ----------------


def test_scheduler_fires_once_per_minute_and_computes_next(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text("print('ok')\n", encoding="utf-8")

    runner = RunManager(store, str(engine_dir))
    calls = []

    def fake_start(trigger_type="manual", mode="full", target_account=""):
        calls.append((trigger_type, mode, target_account))
        return True, {"run_id": len(calls)}, 202

    runner.start_run = fake_start
    sched = ScheduleManager(store, runner)

    dt = datetime.datetime(2026, 12, 3, 7, 0, 15, tzinfo=TZ_SHANGHAI)
    assert sched.tick_once(dt) == [1]
    # 同一分钟内再次轮询绝不重复触发
    assert sched.tick_once(dt + datetime.timedelta(seconds=20)) == []
    assert calls == [("schedule", "full", "")]

    nxt = sched.get_next_run_info(dt)
    assert nxt["enabled"] is True
    assert nxt["next_run"]["time"] == "12:00"
    assert nxt["next_run"]["in_seconds"] == 5 * 3600 - 15


# ---------------- 6. 真实 HTTP 服务 + 假引擎全链路闭环测试 ----------------


def test_http_end_to_end_with_fake_engine(tmp_path, monkeypatch):
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    new_at = make_fake_jwt(typ="Bearer", user="13800000009", tag="e2e_new_at")
    new_rt = make_fake_jwt(typ="Offline", user="13800000009", tag="e2e_new_rt")

    # 假国内版引擎：验证外部旧 WORKBUDDY_REFRESH_TOKEN 已被清除，轮换令牌并打印标准中文报告
    fake_engine = f"""# -*- coding: utf-8 -*-
\"\"\"WorkBuddy Daily - 全能签到脚本 v3.55\"\"\"
import json, os, sys
from pathlib import Path

assert "WORKBUDDY_REFRESH_TOKEN" not in os.environ, "旧环境变量未清除，存在覆写风险"
state_dir = Path(os.environ["WORKBUDDY_STATE_DIR"])
store_file = state_dir / "wb_refresh_tokens.json"
data = json.loads(store_file.read_text(encoding="utf-8"))
phone = next(iter(data.keys()))
data[phone]["access_token"] = {new_at!r}
data[phone]["refresh_token"] = {new_rt!r}
data[phone]["updated"] = "2026-12-03 10:15"
store_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

print("故意打印测试令牌检查脱敏：" + {new_at!r})
print("📊 各账号运行报告")
print("")
print("👤 账号1  138****09")
print("   💰 积分: 1000 → 1050（本轮 +50）")
print("   📊 共20类资源，本月已使用12次")
print("   🌱 等级3 | 签到连签15天 | 活跃连签9天 | 能量8")
print("   ✅ 桌面成长任务已全部完成！")
print("")
print("📊 ══ 总计 ══")
"""
    (engine_dir / "workbuddy_daily.py").write_text(fake_engine, encoding="utf-8")
    monkeypatch.setenv("WORKBUDDY_REFRESH_TOKEN", "STALE_ENV_MUST_BE_STRIPPED")

    app = PanelApp(data_dir=str(tmp_path / "data"), engine_dir=str(engine_dir))
    app.auth.set_password("E2E_Pass_2026!")
    server = create_server(app, "127.0.0.1", 0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        sess = requests.Session()
        sess.trust_env = False

        # 健康探针公开可用
        r_health = sess.get(f"{base}/api/health", timeout=5)
        assert r_health.status_code == 200 and r_health.json()["ok"] is True

        # 未登录访问总览被拦 401
        assert sess.get(f"{base}/api/overview", timeout=5).status_code == 401

        # 登录成功拿到 HttpOnly Cookie
        r_login = sess.post(f"{base}/api/auth/login", json={"password": "E2E_Pass_2026!"}, timeout=5)
        assert r_login.status_code == 200

        # 缺少 CSRF 头写操作被拦 403
        r_no_csrf = sess.post(f"{base}/api/runs/start", json={"mode": "full"}, timeout=5)
        assert r_no_csrf.status_code == 403

        hdr = {"X-Requested-With": "fetch"}

        # 导入假账号
        init_at = make_fake_jwt(typ="Bearer", user="13800000009", tag="e2e_old_at")
        init_rt = make_fake_jwt(typ="Offline", user="13800000009", tag="e2e_old_rt")
        r_imp = sess.post(
            f"{base}/api/accounts/import",
            headers=hdr,
            json={"raw_text": f"13800000009:{init_at}:{init_rt}", "remark": "端到端账号"},
            timeout=5,
        )
        assert r_imp.status_code == 200 and len(r_imp.json()["imported"]) == 1

        # 启动任务并轮询直到结束
        r_start = sess.post(f"{base}/api/runs/start", headers=hdr, json={"mode": "full"}, timeout=5)
        assert r_start.status_code == 202
        run_id = r_start.json()["run_id"]

        final_detail = None
        for _ in range(50):
            r_live = sess.get(f"{base}/api/runs/{run_id}/live?offset=0", timeout=5)
            body = r_live.json()
            if not body["running"]:
                final_detail = body["run"]
                break
            time.sleep(0.1)

        assert final_detail is not None
        assert final_detail["status"] == "success"
        assert final_detail["ok_accounts"] == 1
        assert "e2e_new_at" not in final_detail["log_text"]
        assert "<令牌已脱敏>" in final_detail["log_text"]

        # 核验轮换后的新令牌已原子回写保险库，且前端概览拿到最新积分
        vault = app.store.load_vault()
        assert vault["13800000009"]["refresh_token"] == new_rt
        r_ov = sess.get(f"{base}/api/overview", timeout=5).json()
        acc = r_ov["accounts"][0]
        assert acc["last_summary"]["credits_num"] == 1050.0
        assert acc["last_summary"]["checkin_streak"] == "15"
    finally:
        server.shutdown()
        server.server_close()
