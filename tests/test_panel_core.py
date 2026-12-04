# -*- coding: utf-8 -*-
"""WorkBuddy 自动签到管理面板核心单元测试、回归测试与真实 HTTP 端到端测试。"""

import base64
import datetime
import gc
import json
import socket
import sys
import threading
import time
import warnings
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from panel.auth import AuthManager
from panel.login_client import login_with_sms, send_sms_code, verify_and_refresh_token
from panel.runner import (
    MAX_LIVE_LINES,
    RunManager,
    parse_run_output,
    sanitize_log_line,
    send_direct_test_notification,
)
from panel.scheduler import ScheduleManager
from panel.server import PanelApp, create_server
from panel.storage import (
    PanelStore,
    TZ_SHANGHAI,
    inspect_token_meta,
    parse_credential_lines,
    validate_credential_pair,
)


def make_fake_jwt(
    typ: str = "Bearer",
    iss: str = "https://www.codebuddy.cn/auth/realms/copilot",
    user: str = "13800000001",
    exp_offset_days: int = 25,
    tag: str = "init",
    sub: str = "",
    raw_exp=None,
) -> str:
    """构造测试专用的明显假签名三段式令牌，不含任何真实密钥。"""
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {
        "typ": typ,
        "iss": iss,
        "sub": sub or f"fake-uid-{user}",
        "preferred_username": user,
        "iat": now,
        "exp": (now + exp_offset_days * 86400) if raw_exp is None else raw_exp,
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


def test_credential_validation_blocks_mismatched_subject_and_whitespace():
    at1 = make_fake_jwt(typ="Bearer", user="13800000001", sub="fake-sub-aaa")
    rt2 = make_fake_jwt(typ="Offline", user="13800000002", sub="fake-sub-bbb")
    errs = validate_credential_pair(at1, rt2)
    assert any("主体不一致" in e for e in errs)

    # 签名段夹杂空格或换行必须被拦截
    bad_space = at1 + " trailing"
    space_errs = validate_credential_pair(bad_space, "")
    assert any("格式不正确" in e for e in space_errs)

    # 异常溢出时间戳不应导致 inspect_token_meta 崩溃
    huge_exp_tok = make_fake_jwt(typ="Bearer", user="13800000001", raw_exp=999999999999999999)
    meta = inspect_token_meta(huge_exp_tok)
    assert meta["present"] is True
    assert meta["exp_ts"] == 0
    assert meta["exp_str"] == ""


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


def test_parse_credential_lines_two_parts_at_and_email_with_at():
    at1 = make_fake_jwt(typ="Bearer", user="13800000001")
    rt1 = make_fake_jwt(typ="Offline", user="13800000001")
    at2 = make_fake_jwt(typ="Bearer", user="demo@example.test")
    rt2 = make_fake_jwt(typ="Offline", user="demo@example.test")
    # 两段式 手机号:AT 应正确识别为访问令牌；含 @ 的邮箱标识不应被拆行；@eyJ 仍能拆行
    raw = f"13800000001:{at1}\ndemo@example.test:{at2}:{rt2}@{rt1}"
    items, errs = parse_credential_lines(raw)
    assert errs == []
    assert len(items) == 3
    assert items[0]["access_token"] == at1 and items[0]["refresh_token"] == ""
    assert items[1]["phone"] == "demo@example.test" and items[1]["refresh_token"] == rt2
    assert items[2]["phone"] == "13800000001" and items[2]["refresh_token"] == rt1


# ---------------- 2. 令牌保险库隔离、状态恢复、配置校验与连接关闭测试 ----------------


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


def test_upsert_clears_auth_failed_preserves_rt_and_rejects_corrupt_sync(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    at_old = make_fake_jwt(typ="Bearer", user="13800000001", tag="old_at")
    rt_old = make_fake_jwt(typ="Offline", user="13800000001", tag="old_rt")
    store.upsert_account("13800000001", at_old, rt_old, remark="旧号", enabled=True)

    # 先模拟一次鉴权失败
    store.prepare_engine_state()
    store.sync_back_from_engine_state(
        ["13800000001"],
        {"13800000001": {"status": "auth_failed", "message": "凭据失效", "summary": {}}},
    )
    pub_bad = store.list_accounts_public()[0]
    assert pub_bad["health"] == "expired"

    # 重新登录后换发新凭据，必须立即解除旧的 auth_failed 告警
    at_new = make_fake_jwt(typ="Bearer", user="13800000001", tag="new_at")
    rt_new = make_fake_jwt(typ="Offline", user="13800000001", tag="new_rt")
    pub_ok = store.upsert_account("13800000001", at_new, rt_new, source="sms")
    assert pub_ok["health"] == "healthy"
    assert pub_ok["last_status"] == "pending"

    # 若后续仅导入新的 AT 而未附带 RT，应自动保留旧的同账号 RT
    at_new2 = make_fake_jwt(typ="Bearer", user="13800000001", tag="new_at2")
    store.upsert_account("13800000001", at_new2, "", source="import")
    vault = store.load_vault()
    assert vault["13800000001"]["access_token"] == at_new2
    assert vault["13800000001"]["refresh_token"] == rt_new

    # 若引擎状态文件被写入损坏的假令牌，sync_back 绝不能覆盖掉保险库内的合法令牌
    (store.state_dir / "wb_refresh_tokens.json").write_text(
        json.dumps({"13800000001": {"access_token": "corrupted-token", "refresh_token": "bad"}}),
        encoding="utf-8",
    )
    store.sync_back_from_engine_state(
        ["13800000001"],
        {"13800000001": {"status": "ok", "message": "正常", "summary": {}}},
    )
    vault_after = store.load_vault()
    assert vault_after["13800000001"]["access_token"] == at_new2
    assert vault_after["13800000001"]["refresh_token"] == rt_new


def test_config_validation_boundaries(tmp_path):
    store = PanelStore(str(tmp_path / "data"))

    # 任务参数拒绝 NaN、Inf、布尔值与非法字符串
    with pytest.raises(ValueError, match="有效数值"):
        store.update_task_options({"action_gap": float("nan")})
    with pytest.raises(ValueError, match="有效数值"):
        store.update_task_options({"action_gap": float("inf")})
    with pytest.raises(ValueError, match="整数"):
        store.update_task_options({"mp_gap": True})
    with pytest.raises(ValueError, match="整数"):
        store.update_task_options({"keep_runs": "abc"})

    # 定时计划拒绝重复的启用时间点，但允许一条启用、一条禁用
    with pytest.raises(ValueError, match="重复的启用时间点"):
        store.update_scheduler_config(
            True,
            [
                {"name": "早签1", "time": "07:00", "mode": "full", "enabled": True},
                {"name": "早签2", "time": "07:00", "mode": "query", "enabled": True},
            ],
        )
    res_sch = store.update_scheduler_config(
        True,
        [
            {"name": "早签1", "time": "07:00", "mode": "full", "enabled": True},
            {"name": "备用", "time": "07:00", "mode": "query", "enabled": False},
        ],
    )
    assert len(res_sch["schedules"]) == 2

    # 通知配置校验 URL 协议与 clear_fields 类型，同时允许企业微信仅填纯密钥
    with pytest.raises(ValueError, match="清空字段清单"):
        store.update_notify_config({"policy": "fail", "clear_fields": "bark_url"})
    with pytest.raises(ValueError, match="http:// 或 https://"):
        store.update_notify_config({"policy": "fail", "bark_url": "file:///etc/passwd"})
    notify_pub = store.update_notify_config({"policy": "fail", "wecom_webhook": "FAKE-WECOM-KEY-0000"})
    assert "wecom" in notify_pub["configured_channels"]


def test_sqlite_connections_closed_without_resource_warning(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        for i in range(15):
            rid = store.create_run("manual", "full", "", 1)
            store.finish_run(rid, "success", 0.5, 0, 1, 0, {}, f"日志 {i}")
            store.list_runs(limit=10)
            store.get_run_detail(rid)
            store.create_session(f"fake-hash-{i}", 3600, "127.0.0.1", "pytest")
            assert store.verify_session(f"fake-hash-{i}") is True
            store.record_login_attempt("127.0.0.1", False)
            store.count_recent_failures("127.0.0.1")
        gc.collect()
    res_warns = [w for w in caught if issubclass(w.category, ResourceWarning)]
    assert res_warns == []


# ---------------- 3. 日志脱敏与多模式结果解析测试 ----------------


def test_log_sanitization_strips_jwt_and_bearer():
    fake_tok = make_fake_jwt(typ="Bearer", user="13800000001", tag="leakcheck")
    line = f"\x1b[32mAuthorization: Bearer {fake_tok} raw={fake_tok}\x1b[0m"
    safe = sanitize_log_line(line)
    assert "eyJ" not in safe
    assert "leakcheck" not in safe
    assert "<令牌已脱敏>" in safe


def test_log_sanitization_strips_headers_json_and_notify_secrets():
    raw = (
        'X-Refresh-Token: FAKE_RT_SECRET_9999 '
        '{"accessToken":"FAKE_AT_VAL_8888","refreshToken":"FAKE_RT_VAL_7777"} '
        'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=FAKE-WECOM-KEY-1234 '
        'sctp1234tFAKEKEY99999 custom=FAKE-PUSHPLUS-SECRET-6666'
    )
    safe = sanitize_log_line(raw, extra_secrets=["FAKE-PUSHPLUS-SECRET-6666"])
    for leaked in (
        "FAKE_RT_SECRET_9999",
        "FAKE_AT_VAL_8888",
        "FAKE_RT_VAL_7777",
        "FAKE-WECOM-KEY-1234",
        "sctp1234tFAKEKEY99999",
        "FAKE-PUSHPLUS-SECRET-6666",
    ):
        assert leaked not in safe
    assert "<令牌已脱敏>" in safe
    assert "<密钥已脱敏>" in safe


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


def test_parse_output_real_engine_live_logs_without_report_block():
    """核心回归：真实引擎在 WORKBUDDY_NOTIFY=fail/off 时不会打印「各账号运行报告」区块，必须准确解析实时 stdout。"""
    full_live_log = """
[07:00:01][账号1] ╭─ 👤 账号1  13*******01
[07:00:02][账号1] 💰 积分: 剩余积分合计4494.63（主套餐剩余4494.63(共5000,已用505.37)）
   ⏳ 积分有效期：最早到期 2027-01-01
[07:00:03][账号1] 📊 用量: 共74类资源，本月已使用4494次
[07:00:04][账号1] 🌱 成长: 等级4 签到连签58天 活跃连签26天 能量5 累签100天
[07:01:20][账号1] 🏁 13*******01: 桌面成长任务完成23/23（任务行 桌面23 / 小程序6 / 等级3） 等级4 剩余: 无
ℹ️ 本轮无异常，按 WORKBUDDY_NOTIFY=fail 跳过推送
"""
    res_full = parse_run_output(full_live_log, selected_keys=["13800000001"], mode="full", exit_code=0)
    assert res_full["overall_status"] == "success"
    assert res_full["ok_accounts"] == 1
    sm = res_full["account_results"]["13800000001"]["summary"]
    assert sm["credits_num"] == 4494.63
    assert "最早到期 2027-01-01" in sm["credits_expiry"]
    assert sm["usage_text"] == "共74类资源，本月已使用4494次"
    assert sm["level"] == "4"
    assert sm["checkin_streak"] == "58"
    assert sm["active_streak"] == "26"
    assert sm["energy"] == "5"
    assert sm["all_done"] is True

    # 并发查询模式（无 🏁 行且两账号交错输出）
    query_live_log = """
[07:05:01][账号1] ╭─ 👤 账号1  13*******01
[07:05:01][账号2] ╭─ 👤 账号2  13*******02
[07:05:02][账号2] 💰 积分: 剩余积分合计1200（主套餐剩余1200(共2000,已用800)）
[07:05:02][账号1] 💰 积分: 剩余积分合计3300.5（主套餐剩余3300.5(共5000,已用1699.5)）
[07:05:03][账号2] 📊 用量: 共10类资源，本月已使用20次
[07:05:03][账号2] 🌱 成长: 等级2 签到连签5天 活跃连签3天 能量2 累签10天
[07:05:04][账号1] 📊 用量: 共74类资源，本月已使用4494次
[07:05:04][账号1] 🌱 成长: 等级4 签到连签58天 活跃连签26天 能量5 累签100天
"""
    res_q = parse_run_output(
        query_live_log,
        selected_keys=["13800000001", "13800000002"],
        mode="query",
        exit_code=0,
    )
    assert res_q["overall_status"] == "success"
    assert res_q["ok_accounts"] == 2
    assert res_q["account_results"]["13800000001"]["summary"]["credits_num"] == 3300.5
    assert res_q["account_results"]["13800000002"]["summary"]["credits_num"] == 1200.0


def test_parse_output_refresh_mode_matches_engine_masked_phone_and_no_false_green():
    """核心回归：refresh 模式引擎输出脱敏号 13*******01，必须精准匹配成功/失败，杜绝失败假绿。"""
    refresh_log = """
╔═══════════════════════════════════╗
║ 🔐 WorkBuddy Token 续期工具       ║
╚═══════════════════════════════════╝
   🔄 13*******01 token已续期
   ⚠️ 13*******02 续期失败: invalid_grant
✅ 共续期 1 个账号: 13800000001
📄 WORKBUDDY_ACCESS_TOKEN.txt 已同步更新
"""
    res = parse_run_output(
        refresh_log,
        selected_keys=["13800000001", "13800000002"],
        mode="refresh",
        exit_code=0,
    )
    assert res["overall_status"] == "partial"
    assert res["ok_accounts"] == 1
    assert res["fail_accounts"] == 1
    assert res["account_results"]["13800000001"]["status"] == "ok"
    assert res["account_results"]["13800000002"]["status"] == "auth_failed"
    assert "invalid_grant" in res["account_results"]["13800000002"]["message"]

    # 全部续期失败时必须判 failed，绝不因 exit_code==0 判绿
    all_fail_log = """
   ⚠️ 13*******01 续期失败: token revoked
⚠️ 无账号续期（检查 wb_refresh_tokens.json 是否存在）
"""
    res_fail = parse_run_output(all_fail_log, selected_keys=["13800000001"], mode="refresh", exit_code=0)
    assert res_fail["overall_status"] == "failed"
    assert res_fail["account_results"]["13800000001"]["status"] == "auth_failed"


def test_parse_output_special_statuses_and_401_recovery():
    # 账号 1：401 后自动续期恢复成功；账号 2：企业版跳过；账号 3：账号受限 11140
    log = """
[07:00:01][账号1]   🔄 401 后已续期一次，重试当前账号
[07:00:02][账号1] 💰 积分: 剩余积分合计500（主套餐剩余500(共500,已用0)）
[07:00:03][账号1] 🌱 成长: 等级2 签到连签3天 活跃连签2天 能量1 累签5天
[07:00:10][账号1] 🏁 13*******01: 桌面成长任务完成5/5 等级2 剩余: 无
[07:00:11][账号2]   🏢 企业版账号：无个人成长体系（上游对签到/成长端点一律拒绝，实测口径）
[07:00:12][账号3]   🚫 WorkBuddy 账号受限（HTTP 403 / 11140）：本轮停止，不刷新、不重试
"""
    res = parse_run_output(
        log,
        selected_keys=["13800000001", "13800000002", "13800000003"],
        mode="full",
        exit_code=0,
    )
    assert res["overall_status"] == "partial"
    assert res["account_results"]["13800000001"]["status"] == "ok"
    assert res["account_results"]["13800000002"]["status"] == "error"
    assert "企业版" in res["account_results"]["13800000002"]["message"]
    assert res["account_results"]["13800000003"]["status"] == "error"
    assert "11140" in res["account_results"]["13800000003"]["message"]

    # 补签重试模式：账号 1 成功、账号 2 AT 为空鉴权失败
    sr_log = """
[07:10:01][账号1] ✅补签完成
[07:10:02][账号2] ❌ AT 为空，跳过
🏁 本次补签检查完成，触发账号数: 1
"""
    res_sr = parse_run_output(
        sr_log,
        selected_keys=["13800000001", "13800000002"],
        mode="sign_retry",
        exit_code=0,
    )
    assert res_sr["overall_status"] == "partial"
    assert res_sr["account_results"]["13800000001"]["status"] == "ok"
    assert res_sr["account_results"]["13800000002"]["status"] == "auth_failed"


# ---------------- 4. 认证限流、并发防爆破与会话吊销测试 ----------------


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

    # 另一来源 IP 先错 4 次再成功登录，成功后历史失败计数应清零，再错 1 次不应立即被锁
    for _ in range(4):
        ok, _, code = auth.login("wrong-again", "10.0.0.10", "pytest")
        assert not ok and code == 401
    ok, raw_tok, code = auth.login("StrongPass_2026", "10.0.0.10", "pytest")
    assert ok and code == 200
    ok_after, _, code_after = auth.login("wrong-once-more", "10.0.0.10", "pytest")
    assert not ok_after and code_after == 401

    cookie = f"wb_panel_session={raw_tok}"
    assert auth.is_authenticated(cookie) is True

    # 修改密码后旧会话必须立即失效
    auth.set_password("NewStrongPass_2026", clear_sessions=True)
    assert auth.is_authenticated(cookie) is False


def test_auth_concurrent_bruteforce_serialized(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    auth = AuthManager(store)
    auth.set_password("StrongPass_2026")

    codes = []
    lock = threading.Lock()
    barrier = threading.Barrier(8)

    def _attack():
        barrier.wait()
        _, _, c = auth.login("bad-password", "10.0.0.88", "pytest-concurrent")
        with lock:
            codes.append(c)

    threads = [threading.Thread(target=_attack) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # 严格只允许 5 次进入密码校验返回 401，剩余 3 次必被拦截返回 429
    assert codes.count(401) == 5
    assert codes.count(429) == 3


# ---------------- 5. 短信登录与刷新客户端边界测试 ----------------


def test_login_client_non_json_and_upstream_headers():
    bad_resp = MagicMock()
    bad_resp.status_code = 502
    bad_resp.json.side_effect = ValueError("not json")
    with patch("panel.login_client.requests.Session.post", return_value=bad_resp):
        r1 = send_sms_code("13800000001")
        assert r1["ok"] is False and "502" in r1["message"]

    list_resp = MagicMock()
    list_resp.status_code = 200
    list_resp.json.return_value = ["unexpected-list"]
    with patch("panel.login_client.requests.Session.post", return_value=list_resp):
        r2 = login_with_sms("13800000001", "123456")
        assert r2["ok"] is False and "格式异常" in r2["message"]

    # 验证单账号刷新携带上游所需 X-Domain、X-Request-ID 及从 RT 反推的 X-User-Id
    rt = make_fake_jwt(typ="Offline", user="13800000001", sub="fake-sub-rt-only")
    new_at = make_fake_jwt(typ="Bearer", user="13800000001", sub="fake-sub-rt-only", tag="refreshed")
    new_rt = make_fake_jwt(typ="Offline", user="13800000001", sub="fake-sub-rt-only", tag="refreshed")
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"code": 0, "data": {"accessToken": new_at, "refreshToken": new_rt}}
    captured_headers = {}

    def _fake_post(_self, _url, headers=None, **_kwargs):
        captured_headers.update(headers or {})
        return ok_resp

    with patch("panel.login_client.requests.Session.post", new=_fake_post):
        r3 = verify_and_refresh_token(rt, "")
        assert r3["ok"] is True
        assert captured_headers.get("X-Domain") == "www.workbuddy.cn"
        assert len(captured_headers.get("X-Request-ID", "")) == 32
        assert captured_headers.get("X-User-Id") == "fake-sub-rt-only"


# ---------------- 6. 测试通知与执行器健壮性测试 ----------------


def test_send_direct_test_notification_sctp_wecom_and_wxpusher():
    calls = []

    def _fake_post(_self, url, **_kwargs):
        calls.append(url)
        resp = MagicMock()
        resp.status_code = 200
        if "push.ft07.com" in url:
            resp.json.return_value = {"code": 0, "message": "ok"}
        elif "qyapi.weixin.qq.com" in url:
            resp.json.return_value = {"errcode": 0, "errmsg": "ok"}
        elif "wxpusher.zjiecode.com" in url:
            # 模拟外层受理 1000 但实际接收人未送达，必须判为失败而非假绿
            resp.json.return_value = {"code": 1000, "data": [{"code": 1006, "status": "用户未关注"}]}
        else:
            resp.json.return_value = {}
        return resp

    cfg = {
        "serverchan_sendkey": "sctp9876tFAKEKEYTESTONLY",
        "wecom_webhook": "FAKE-WECOM-KEY-TEST-ONLY",
        "wxpusher_app_token": "AT_FAKE_TEST_ONLY",
        "wxpusher_uid": "UID_FAKE_1，UID_FAKE_2",
    }
    with patch("panel.runner.requests.Session.post", new=_fake_post):
        res = send_direct_test_notification(cfg)

    assert any(u == "https://9876.push.ft07.com/send/sctp9876tFAKEKEYTESTONLY.send" for u in calls)
    assert any(u == "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=FAKE-WECOM-KEY-TEST-ONLY" for u in calls)
    by_ch = {x["channel"]: x for x in res["results"]}
    assert by_ch["Server 酱"]["ok"] is True
    assert by_ch["企业微信机器人"]["ok"] is True
    assert by_ch["微信推送（WxPusher）"]["ok"] is False
    assert "未关注" in by_ch["微信推送（WxPusher）"]["message"]


def test_runner_live_slice_truncation_offset_and_engine_update_rollback(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    orig_code = '# -*- coding: utf-8 -*-\n"""全能签到脚本 v3.55"""\nprint("orig")\n'
    (engine_dir / "workbuddy_daily.py").write_text(orig_code, encoding="utf-8")
    runner = RunManager(store, str(engine_dir))

    # 1. 验证日志超过 MAX_LIVE_LINES 截断后，offset 连续增长且不丢新行
    with runner._state_lock:
        runner._current_run_id = 99
        runner._live_base_offset = 0
        runner._live_lines = []
        for i in range(MAX_LIVE_LINES + 50):
            runner._append_live_line_locked(f"line-{i}")

    sl1 = runner.get_live_slice(99, offset=MAX_LIVE_LINES + 40)
    assert sl1["running"] is True
    assert len(sl1["lines"]) == 10
    assert sl1["lines"][-1] == f"line-{MAX_LIVE_LINES + 49}"
    assert sl1["next_offset"] == MAX_LIVE_LINES + 50
    with runner._state_lock:
        runner._current_run_id = None

    # 2. 验证空 commit.message 不会触发 IndexError
    def _fake_gh_get(_self, url, **_kwargs):
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        if url.endswith("/commits/main"):
            resp.json.return_value = {"sha": "abcdef1234567890", "commit": {"message": "", "author": {"date": ""}}}
        elif url.endswith("/releases/latest"):
            resp.json.return_value = {"tag_name": "v3.56"}
        else:
            resp.text = ("# padding\n" * 2500) + "def auto_refresh():\n    pass\ndef main():\n    pass\n"
        return resp

    with patch("panel.runner.requests.Session.get", new=_fake_gh_get):
        chk = runner.check_upstream_update()
        assert chk["ok"] is True
        assert chk["remote"]["commit_message"] == ""

        # 3. 模拟写 upstream_meta.json 失败时自动回滚原 workbuddy_daily.py
        with patch("panel.runner._atomic_write_json", side_effect=OSError("模拟磁盘写失败")):
            upd = runner.update_upstream_engine()
        assert upd["ok"] is False
        assert (engine_dir / "workbuddy_daily.py").read_text(encoding="utf-8") == orig_code
        assert runner._updating_engine is False


def test_runner_stop_and_shutdown_cleans_slow_subprocess(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text(
        "import time\nprint('started', flush=True)\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    at = make_fake_jwt(typ="Bearer", user="13800000001")
    rt = make_fake_jwt(typ="Offline", user="13800000001")
    store.upsert_account("13800000001", at, rt)

    runner = RunManager(store, str(engine_dir))
    ok, payload, code = runner.start_run(mode="full")
    assert ok and code == 202
    run_id = payload["run_id"]

    # 等待子进程确实启动
    for _ in range(30):
        if runner._current_proc is not None:
            break
        time.sleep(0.05)
    assert runner._current_proc is not None

    ok_stop, _, stop_code = runner.stop_current_run()
    assert ok_stop and stop_code == 200
    runner.shutdown(timeout=5.0)

    # 确认状态完全复位，不再永久锁死 409
    assert runner.get_active_state()["running"] is False
    detail = store.get_run_detail(run_id)
    assert detail is not None and detail["status"] == "cancelled"


# ---------------- 7. 定时调度器边界测试 ----------------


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


def test_scheduler_handles_409_retry_timezone_and_corrupt_time(tmp_path):
    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text("print('ok')\n", encoding="utf-8")
    runner = RunManager(store, str(engine_dir))

    # 第一次忙碌返回 409，第二次空闲返回 202
    state = {"busy": True}

    def fake_start(trigger_type="manual", mode="full", target_account=""):
        if state["busy"]:
            return False, {"message": "忙碌"}, 409
        return True, {"run_id": 7}, 202

    runner.start_run = fake_start
    sched = ScheduleManager(store, runner)

    # 传入 UTC 23:00:05 == 北京次日 07:00:05
    utc_dt = datetime.datetime(2026, 12, 2, 23, 0, 5, tzinfo=datetime.timezone.utc)
    assert sched.tick_once(utc_dt) == []
    state["busy"] = False
    assert sched.tick_once(utc_dt + datetime.timedelta(seconds=15)) == [7]

    # 若配置文件中意外被手改写入非法时间 25:99，get_next_run_info 不应崩溃
    cfg = store.load_config()
    cfg["scheduler"]["schedules"].append({"id": "bad", "name": "坏数据", "time": "25:99", "mode": "full", "enabled": True})
    store.save_config(cfg)
    nxt = sched.get_next_run_info(datetime.datetime(2026, 12, 3, 7, 1, 0))
    assert nxt["enabled"] is True
    assert nxt["next_run"]["time"] == "12:00"


# ---------------- 8. 真实 HTTP 服务 + 假引擎全链路与安全边界测试 ----------------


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
        with requests.Session() as sess:
            sess.trust_env = False

            # 健康探针公开可用
            r_health = sess.get(f"{base}/api/health", timeout=5)
            assert r_health.status_code == 200 and r_health.json()["ok"] is True

            # 首页附带 CSP 安全头
            r_home = sess.get(f"{base}/", timeout=5)
            assert r_home.status_code == 200
            assert "default-src 'self'" in r_home.headers.get("Content-Security-Policy", "")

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

            # 核验轮换后的新令牌已原子回写保险库，且前端概览拿到最新积分与新增统计字段
            vault = app.store.load_vault()
            assert vault["13800000009"]["refresh_token"] == new_rt
            r_ov = sess.get(f"{base}/api/overview", timeout=5).json()
            assert "expiring_accounts" in r_ov["stats"]
            assert "paused_accounts" in r_ov["stats"]
            acc = r_ov["accounts"][0]
            assert acc["last_summary"]["credits_num"] == 1050.0
            assert acc["last_summary"]["checkin_streak"] == "15"
    finally:
        server.shutdown()
        app.runner.shutdown(timeout=5.0)
        server.server_close()


def test_http_security_boundaries_and_malformed_requests(tmp_path):
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text("print('ok')\n", encoding="utf-8")

    # 构造兄弟目录验证路径前缀穿越防护（static vs static_secret）
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    (static_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")
    sibling_dir = tmp_path / "static_secret"
    sibling_dir.mkdir()
    (sibling_dir / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")

    app = PanelApp(data_dir=str(tmp_path / "data"), engine_dir=str(engine_dir), static_dir=str(static_dir))
    app.auth.set_password("SecPass_2026!")
    # 清空可信反代以模拟非可信公网直连，测试伪造 X-Real-IP 无法绕过防爆破
    app.trusted_proxies = set()

    server = create_server(app, "127.0.0.1", 0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        with requests.Session() as sess:
            sess.trust_env = False

            # 1. URL 编码路径穿越必须返回 400
            r_trav = sess.get(f"{base}/%2e%2e/static_secret/secret.txt", timeout=5)
            assert r_trav.status_code == 400
            assert "TOP_SECRET" not in r_trav.text

            # 2. 畸形 Content-Length: abc 不得引发服务端 500/断连，必须正常返回 400 JSON
            with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
                sock.sendall(
                    b"POST /api/auth/login HTTP/1.1\r\n"
                    b"Host: 127.0.0.1\r\n"
                    b"Content-Length: abc\r\n\r\n"
                )
                chunks = []
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
                raw_resp = b"".join(chunks).decode("utf-8", errors="ignore")
            assert "400" in raw_resp and "请求长度格式错误" in raw_resp

            # 3. 非可信直连伪造不同 X-Real-IP 尝试爆破，第 6 次必须依然触发 429 锁定
            for i in range(5):
                r_bad = sess.post(
                    f"{base}/api/auth/login",
                    headers={"X-Real-IP": f"203.0.113.{i + 1}"},
                    json={"password": "wrong-password"},
                    timeout=5,
                )
                assert r_bad.status_code == 401
            r_lock = sess.post(
                f"{base}/api/auth/login",
                headers={"X-Real-IP": "203.0.113.99"},
                json={"password": "SecPass_2026!"},
                timeout=5,
            )
            assert r_lock.status_code == 429

            # 恢复可信反代后用另一来源登录检查参数边界
            app.trusted_proxies = {"127.0.0.1"}
            r_ok = sess.post(
                f"{base}/api/auth/login",
                headers={"X-Real-IP": "198.51.100.2"},
                json={"password": "SecPass_2026!"},
                timeout=5,
            )
            assert r_ok.status_code == 200
            hdr = {"X-Requested-With": "fetch", "X-Real-IP": "198.51.100.2"}

            # 4. 非法查询参数 limit/offset 返回 400 而非 500
            r_lim = sess.get(f"{base}/api/runs?limit=abc", headers=hdr, timeout=5)
            assert r_lim.status_code == 400
            r_off = sess.get(f"{base}/api/runs/1/live?offset=xyz", headers=hdr, timeout=5)
            assert r_off.status_code == 400

            # 5. PATCH enabled 传字符串 "false" 必须拦截 400，空 ID 路由返回 400
            r_patch = sess.patch(
                f"{base}/api/accounts/13800000001",
                headers=hdr,
                json={"enabled": "false"},
                timeout=5,
            )
            assert r_patch.status_code == 400 and "布尔值" in r_patch.json()["message"]

            r_empty_del = sess.delete(f"{base}/api/accounts/", headers=hdr, timeout=5)
            assert r_empty_del.status_code == 400
    finally:
        server.shutdown()
        app.runner.shutdown(timeout=5.0)
        server.server_close()
