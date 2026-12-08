# -*- coding: utf-8 -*-
"""WorkBuddy 自动签到管理面板核心单元测试、回归测试与真实 HTTP 端到端测试。"""

import base64
import datetime
import gc
import json
import os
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
from panel.login_client import (
    LOGIN_URL,
    REFRESH_URL,
    SEND_SMS_URL,
    login_with_sms,
    normalize_phone,
    send_sms_code,
    verify_and_refresh_token,
)
from panel.runner import (
    MAX_LIVE_LINES,
    NOTIFY_CHANNEL_LABELS,
    RunManager,
    _parse_telegram_targets,
    build_run_telegram_report,
    parse_run_output,
    sanitize_log_line,
    send_direct_test_notification,
    send_telegram_message,
)
from panel.scheduler import ScheduleManager
from panel.server import PanelApp, create_server
from panel.storage import (
    CREDENTIAL_EXPORT_FORMATS,
    PanelStore,
    TZ_SHANGHAI,
    _atomic_write_json,
    inspect_token_meta,
    mask_secret_preview,
    now_shanghai,
    parse_credential_lines,
    parse_credential_payload,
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


# ---------------- 9. 第二轮深度对齐、并发边界与新增实用接口回归测试 ----------------


def test_login_client_aligns_with_upstream_urls_and_normalizes_plus86():
    """回归核验：登录与刷新地址须与 engine/workbuddy_login.py 完全一致，并自动清洗 +86 前缀。"""
    assert SEND_SMS_URL == "https://www.workbuddy.cn/v2/plugin/login/send-sms"
    assert LOGIN_URL == "https://www.workbuddy.cn/v2/plugin/login/token"
    assert REFRESH_URL == "https://copilot.tencent.com/v2/plugin/auth/token/refresh"

    assert normalize_phone("+86 138-0000-0001") == "13800000001"
    assert normalize_phone("008613800000001") == "13800000001"
    assert normalize_phone("86 13800000001") == "13800000001"
    assert normalize_phone("13800000001") == "13800000001"

    captured = []

    def _fake_post(_self, url, json=None, **_kwargs):
        captured.append((url, json))
        resp = MagicMock()
        resp.status_code = 200
        if url == SEND_SMS_URL:
            resp.json.return_value = {"code": 0, "data": {"expires_in": 300}}
        else:
            at = make_fake_jwt(typ="Bearer", user="13800000001", tag="sms_ok")
            rt = make_fake_jwt(typ="Offline", user="13800000001", tag="sms_ok")
            resp.json.return_value = {"code": 0, "data": {"accessToken": at, "refreshToken": rt}}
        return resp

    with patch("panel.login_client.requests.Session.post", new=_fake_post):
        r_sms = send_sms_code("+86 138-0000-0001")
        r_log = login_with_sms("+8613800000001", "123456")

    assert r_sms["ok"] is True
    assert r_log["ok"] is True and r_log["phone"] == "13800000001"
    assert captured[0] == (SEND_SMS_URL, {"phone": "13800000001"})
    assert captured[1] == (LOGIN_URL, {"login_method": "phone", "phone": "13800000001", "sms_code": "123456"})


def test_runner_subprocess_env_and_cli_strict_alignment(tmp_path, monkeypatch):
    """核验传递给引擎的全部命令行参数与环境变量与 engine/workbuddy_daily.py 100% 一致且清理外部污染。"""
    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text("print('ok')\n", encoding="utf-8")

    # 模拟宿主遗留污染变量
    for dirty in (
        "WORKBUDDY_REFRESH_TOKEN",
        "WORKBUDDY_ACCESS_TOKEN",
        "WORKBUDDY_ONLY_TASKS",
        "WORKBUDDY_ACTIVITY_STATE",
        "WORKBUDDY_BENEFIT_STATE",
        "WORKBUDDY_SIGN_RETRY",
        "WORKBUDDY_MAKEUP_MAX_PER_RUN",
    ):
        monkeypatch.setenv(dirty, "DIRTY_HOST_VAL")

    store.update_task_options(
        {
            "tasks": "checkin,travel",
            "skip_tasks": "lottery",
            "mp_gap": 20,
            "action_gap": 2.0,
            "makeup_max_per_run": 0,
            "no_desktop": True,
            "activity_chat_fallback": False,
            "activity_force_chat": True,
            "run_timeout_minutes": 15,
            "keep_runs": 50,
        }
    )
    runner = RunManager(store, str(engine_dir))
    cmd, env, timeout_sec, _ = runner._build_subprocess_cmd_and_env("full")

    assert "--no-desktop" in cmd
    assert "--activity-force-chat" in cmd
    assert "--gap" in cmd and "2.0" in cmd
    assert timeout_sec == 900
    for stripped in (
        "WORKBUDDY_REFRESH_TOKEN",
        "WORKBUDDY_ACCESS_TOKEN",
        "WORKBUDDY_ONLY_TASKS",
        "WORKBUDDY_ACTIVITY_STATE",
        "WORKBUDDY_BENEFIT_STATE",
        "WORKBUDDY_SIGN_RETRY",
        "WORKBUDDY_MAKEUP_MAX_PER_RUN",
    ):
        assert stripped not in env
    assert env["WORKBUDDY_STATE_DIR"] == str(store.state_dir)
    assert env["WORKBUDDY_TASKS"] == "checkin,travel"
    assert env["WORKBUDDY_SKIP_TASKS"] == "lottery"
    assert env["WORKBUDDY_MP_GAP"] == "20"
    assert env["WORKBUDDY_ACTIVITY_CHAT_FALLBACK"] == "0"
    assert env["WORKBUDDY_ACTIVITY_FORCE_CHAT"] == "1"

    # 若配置了正数补签上限，应透传至引擎
    store.update_task_options({"makeup_max_per_run": 3})
    _, env2, _, _ = runner._build_subprocess_cmd_and_env("full")
    assert env2["WORKBUDDY_MAKEUP_MAX_PER_RUN"] == "3"


def test_runner_upstream_rate_limit_403_corrupt_html_and_lock_release(tmp_path):
    """核验 GitHub 403 限流、损坏 HTML 响应与异常中断下锁必释放、原文件不受损且无 pycache 污染。"""
    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    orig_code = '# -*- coding: utf-8 -*-\n"""全能签到脚本 v3.55"""\nprint("orig")\n'
    (engine_dir / "workbuddy_daily.py").write_text(orig_code, encoding="utf-8")
    runner = RunManager(store, str(engine_dir))

    # 1. 403 限流应返回中文限流提示并释放锁
    rate_resp = MagicMock()
    rate_resp.status_code = 403
    rate_resp.headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 180)}
    rate_resp.json.return_value = {"message": "API rate limit exceeded"}
    with patch("panel.runner.requests.Session.get", return_value=rate_resp):
        chk = runner.check_upstream_update()
        upd = runner.update_upstream_engine()
    assert chk["ok"] is False and "403" in chk["message"] and "限流" in chk["message"]
    assert upd["ok"] is False and "限流" in upd["message"]
    assert runner._updating_engine is False

    # 2. 内容接口返回 HTML 错误页时必须拒绝替换并释放锁
    def _fake_html_get(_self, url, **_kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if url.endswith("/commits/main"):
            resp.headers = {"Content-Type": "application/json"}
            resp.json.return_value = {"sha": "1234567890abcdef", "commit": {"message": "ok"}}
        elif url.endswith("/releases/latest"):
            resp.headers = {"Content-Type": "application/json"}
            resp.json.return_value = {"tag_name": "v3.56"}
        else:
            resp.headers = {"Content-Type": "text/html; charset=utf-8"}
            resp.text = "<html>502 Bad Gateway</html>" * 2000
        return resp

    with patch("panel.runner.requests.Session.get", new=_fake_html_get):
        upd_html = runner.update_upstream_engine()
    assert upd_html["ok"] is False and "网页错误内容" in upd_html["message"]
    assert (engine_dir / "workbuddy_daily.py").read_text(encoding="utf-8") == orig_code
    assert runner._updating_engine is False

    # 3. 成功更新后不在 engine/__pycache__ 留下垃圾 .pyc
    def _fake_ok_get(_self, url, **_kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if url.endswith("/commits/main"):
            resp.headers = {"Content-Type": "application/json"}
            resp.json.return_value = {"sha": "abcdef1234567890", "commit": {"message": "release v3.56"}}
        elif url.endswith("/releases/latest"):
            resp.headers = {"Content-Type": "application/json"}
            resp.json.return_value = {"tag_name": "v3.56"}
        else:
            resp.headers = {"Content-Type": "text/plain; charset=utf-8"}
            resp.text = (
                '# -*- coding: utf-8 -*-\n"""全能签到脚本 v3.56"""\n'
                + ("# padding line\n" * 1800)
                + "def auto_refresh():\n    pass\ndef main():\n    pass\n"
            )
        return resp

    with patch("panel.runner.requests.Session.get", new=_fake_ok_get):
        upd_ok = runner.update_upstream_engine()
    assert upd_ok["ok"] is True
    assert upd_ok["engine"]["script_version"] == "v3.56"
    assert not (engine_dir / "__pycache__").exists()
    assert runner._updating_engine is False


def test_atomic_write_json_retries_transient_permission_error(tmp_path):
    """验证 Windows/Linux 瞬时文件占用（PermissionError）时 _atomic_write_json 会重试并最终成功。"""
    target = tmp_path / "config.json"
    real_replace = os.replace
    attempts = {"n": 0}

    def _flaky_replace(src, dst):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise PermissionError(13, "模拟文件短暂被占用")
        return real_replace(src, dst)

    with patch("panel.storage.os.replace", side_effect=_flaky_replace):
        _atomic_write_json(target, {"ok": True, "retry_count": 2})

    assert attempts["n"] == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"ok": True, "retry_count": 2}
    # 确认没有遗留临时文件
    assert [p.name for p in tmp_path.iterdir()] == ["config.json"]


def test_runner_concurrent_start_and_immediate_stop_race(tmp_path):
    """验证并发启动严格互斥（1 个 202 + 其余 409）与刚启动即连续中止的竞态与定时器清理。"""
    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text(
        "import time\nprint('boot', flush=True)\ntime.sleep(20)\n",
        encoding="utf-8",
    )
    at = make_fake_jwt(typ="Bearer", user="13800000001")
    rt = make_fake_jwt(typ="Offline", user="13800000001")
    store.upsert_account("13800000001", at, rt)
    runner = RunManager(store, str(engine_dir))

    barrier = threading.Barrier(5)
    codes = []
    lock = threading.Lock()

    def _try_start():
        barrier.wait()
        _, _, code = runner.start_run(mode="full")
        with lock:
            codes.append(code)

    threads = [threading.Thread(target=_try_start) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert codes.count(202) == 1
    assert codes.count(409) == 4

    # 立刻连续触发两次中止（覆盖子进程刚启动瞬间的窗口与幂等性）
    ok1, _, sc1 = runner.stop_current_run()
    ok2, _, sc2 = runner.stop_current_run()
    assert ok1 and sc1 == 200
    assert ok2 and sc2 == 200

    runner.shutdown(timeout=5.0)
    assert runner.get_active_state()["running"] is False
    assert runner._cancel_kill_timer is None


def test_sqlite_expired_session_and_old_attempt_cleanup(tmp_path):
    """验证过期会话惰性删除与周期性清理旧登录尝试记录，同时保留有效会话。"""
    store = PanelStore(str(tmp_path / "data"))
    now_ts = int(time.time())
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO sessions(token_hash, created_at, expires_at, client_ip, user_agent) VALUES (?, ?, ?, ?, ?)",
            ("expired-hash", now_ts - 7200, now_ts - 60, "127.0.0.1", "pytest"),
        )
        conn.execute(
            "INSERT INTO sessions(token_hash, created_at, expires_at, client_ip, user_agent) VALUES (?, ?, ?, ?, ?)",
            ("valid-hash", now_ts, now_ts + 3600, "127.0.0.1", "pytest"),
        )
        conn.execute(
            "INSERT INTO login_attempts(client_ip, attempted_at, success) VALUES (?, ?, 0)",
            ("127.0.0.1", now_ts - 172800),
        )

    # verify_session 命中过期会话应返回 False 并顺手删掉该行
    assert store.verify_session("expired-hash") is False
    assert store.verify_session("valid-hash") is True

    del_sess, del_att = store.prune_expired_records(force=True)
    assert del_sess == 0  # 已由 verify_session 清理
    assert del_att == 1
    assert store.verify_session("valid-hash") is True


def test_http_second_round_endpoints_export_delete_clear_trend_and_diagnostics(tmp_path):
    """真实 HTTP 端到端验证：导出日志、删除/清空运行记录（409 保护运行中）、7 天趋势与脱敏系统体检。"""
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text(
        '# -*- coding: utf-8 -*-\n"""全能签到脚本 v3.55"""\nimport time\nprint("slow running", flush=True)\ntime.sleep(30)\n',
        encoding="utf-8",
    )

    app = PanelApp(data_dir=str(tmp_path / "data"), engine_dir=str(engine_dir))
    app.auth.set_password("Round2Pass_2026!")

    # 写入测试账号与明显假通知密钥，用于强断言脱敏接口零泄露
    fake_phone = "13800000099"
    fake_at = make_fake_jwt(typ="Bearer", user=fake_phone, tag="r2_diag_at")
    fake_rt = make_fake_jwt(typ="Offline", user=fake_phone, tag="r2_diag_rt")
    fake_pp = "FAKE-PUSHPLUS-SECRET-999999"
    app.store.upsert_account(fake_phone, fake_at, fake_rt, remark="二轮测试号", enabled=True)
    app.store.update_notify_config({"policy": "fail", "pushplus_token": fake_pp})

    # 预置今日与昨日的已完成历史记录
    today_dt = now_shanghai()
    yday_str = (today_dt - datetime.timedelta(days=1)).strftime("%Y-%m-%d 08:00:00")
    r_id1 = app.store.create_run("manual", "full", "", 1)
    app.store.finish_run(r_id1, "success", 3.2, 0, 1, 0, {"status": "success"}, f"正常日志 行1\n泄露测试={fake_pp}")
    r_id2 = app.store.create_run("schedule", "full", "", 1)
    app.store.finish_run(r_id2, "failed", 1.5, 1, 0, 1, {"status": "failed"}, "失败日志 行2")
    with app.store._connect() as conn:
        conn.execute("UPDATE runs SET started_at=? WHERE id=?", (yday_str, r_id2))

    server = create_server(app, "127.0.0.1", 0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    try:
        with requests.Session() as sess:
            sess.trust_env = False
            assert sess.post(f"{base}/api/auth/login", json={"password": "Round2Pass_2026!"}, timeout=5).status_code == 200
            hdr = {"X-Requested-With": "fetch"}

            # 1. 启动一条运行中慢任务
            r_start = sess.post(f"{base}/api/runs/start", headers=hdr, json={"mode": "full"}, timeout=5)
            assert r_start.status_code == 202
            active_id = r_start.json()["run_id"]

            # 2. /api/overview 新增 daily_trend（固定 7 天）与 disk_usage_kb
            r_ov = sess.get(f"{base}/api/overview", timeout=5)
            assert r_ov.status_code == 200
            ov = r_ov.json()
            assert isinstance(ov["disk_usage_kb"], (int, float)) and ov["disk_usage_kb"] > 0
            assert len(ov["daily_trend"]) == 7
            assert ov["daily_trend"][-1]["success"] == 1
            assert ov["daily_trend"][-2]["failed"] == 1

            # 3. GET /api/runs/<id>/export 返回纯文本附件且彻底脱敏（含二次遮蔽通知密钥）
            r_exp = sess.get(f"{base}/api/runs/{r_id1}/export", timeout=5)
            assert r_exp.status_code == 200
            assert "text/plain" in r_exp.headers.get("Content-Type", "")
            assert f'filename="workbuddy-run-{r_id1}.log"' in r_exp.headers.get("Content-Disposition", "")
            assert b"\r" not in r_exp.content
            assert "正常日志 行1" in r_exp.text
            assert fake_pp not in r_exp.text
            assert "<密钥已脱敏>" in r_exp.text
            assert sess.get(f"{base}/api/runs/999999/export", timeout=5).status_code == 404

            # 4. 严禁删除运行中记录（DELETE 返回 409）
            r_del_running = sess.delete(f"{base}/api/runs/{active_id}", headers=hdr, timeout=5)
            assert r_del_running.status_code == 409

            # 5. 删除单条已完成记录成功返回 200，重复删返回 404
            r_del_ok = sess.delete(f"{base}/api/runs/{r_id1}", headers=hdr, timeout=5)
            assert r_del_ok.status_code == 200 and r_del_ok.json()["deleted"] == 1
            assert sess.delete(f"{base}/api/runs/{r_id1}", headers=hdr, timeout=5).status_code == 404

            # 6. POST /api/runs/clear 清空剩余已完成记录（r_id2）且严格保护运行中记录（active_id）
            r_clr = sess.post(f"{base}/api/runs/clear", headers=hdr, json={}, timeout=5)
            assert r_clr.status_code == 200
            clr_data = r_clr.json()
            assert clr_data["deleted"] == 1 and clr_data["kept_running"] == 1
            # 此时仅剩运行中记录，再次清空必须返回 409 拒绝
            r_clr_again = sess.post(f"{base}/api/runs/clear", headers=hdr, json={}, timeout=5)
            assert r_clr_again.status_code == 409

            # 7. 中止慢任务后校验 GET /api/diagnostics 脱敏完整性
            assert sess.post(f"{base}/api/runs/stop", headers=hdr, json={}, timeout=5).status_code == 200
            app.runner.shutdown(timeout=5.0)

            r_diag = sess.get(f"{base}/api/diagnostics", timeout=5)
            assert r_diag.status_code == 200
            diag = r_diag.json()
            assert diag["ok"] is True
            assert diag["service"]["name"] == "workbuddy-checkin-panel"
            assert diag["storage"]["db_integrity"] == "ok"
            assert diag["storage"]["disk_usage_kb"] > 0
            assert diag["accounts"]["total"] == 1
            assert diag["accounts"]["health_distribution"]["healthy"] == 1
            assert diag["notify"]["configured_channels"] == ["pushplus"]
            assert len(diag["runs_7d"]["daily_trend"]) == 7

            # 强断言：体检响应绝不含任何令牌、明文手机号、通知密钥或密码哈希
            raw_diag_text = json.dumps(diag, ensure_ascii=False)
            for forbidden in (fake_phone, fake_at, fake_rt, fake_pp, "r2_diag_at", "password_hash", "password_salt"):
                assert forbidden not in raw_diag_text
    finally:
        server.shutdown()
        app.runner.shutdown(timeout=5.0)
        server.server_close()


# ---------------- 6. 全格式账号凭据导入与导出往返闭环测试 ----------------


def test_parse_credential_payload_all_formats_and_normalization():
    """验证 12 种常见凭据导入格式自动识别、+86 手机号清洗、批内令牌合并与异常严格拦截。"""
    p1, p2 = "13800000101", "13900000202"
    at1 = make_fake_jwt(typ="Bearer", user=p1, tag="f_at1")
    rt1 = make_fake_jwt(typ="Offline", user=p1, tag="f_rt1")
    at2 = make_fake_jwt(typ="Bearer", user=p2, tag="f_at2")
    rt2 = make_fake_jwt(typ="Offline", user=p2, tag="f_rt2")

    # 1. 标准冒号四段带备注 + +86 清洗 + 仅 AT 带备注
    res_colon = parse_credential_payload(f"+86 138-0000-0101:{at1}:{rt1}:主力满级号\n{p2}:{at2}::仅访问号")
    assert res_colon["errors"] == []
    assert len(res_colon["items"]) == 2
    assert res_colon["items"][0]["phone"] == p1 and res_colon["items"][0]["remark"] == "主力满级号"
    assert res_colon["items"][1]["phone"] == p2 and res_colon["items"][1]["remark"] == "仅访问号"

    # 2. 环境变量单行与多行引号包裹（含 export 前缀与 @ 拼接）
    env_single = f'export WORKBUDDY_REFRESH_TOKEN="{p1}:{at1}:{rt1}@{p2}:{at2}:{rt2}"'
    res_env1 = parse_credential_payload(env_single, filename="prod.env")
    assert res_env1["errors"] == [] and len(res_env1["items"]) == 2
    assert "环境变量" in res_env1["detected_format"]

    env_multi = f'WORKBUDDY_REFRESH_TOKEN="\n{p1}:{at1}:{rt1}\n{p2}:{at2}:{rt2}\n"'
    res_env2 = parse_credential_payload(env_multi)
    assert res_env2["errors"] == [] and len(res_env2["items"]) == 2

    # 3. 四横杠、单竖线、双竖线与带空 AT 的单竖线
    res_dash = parse_credential_payload(f"{p1}----{at1}----{rt1}----测试横杠")
    assert res_dash["errors"] == [] and res_dash["items"][0]["remark"] == "测试横杠"
    assert "四横杠" in res_dash["detected_format"]

    res_pipe = parse_credential_payload(f"{p1}|{at1}|{rt1}|测试竖线\n{p2}||{rt2}|仅刷新带备注")
    assert res_pipe["errors"] == [] and len(res_pipe["items"]) == 2
    assert res_pipe["items"][0]["remark"] == "测试竖线"
    assert res_pipe["items"][1]["access_token"] == "" and res_pipe["items"][1]["refresh_token"] == rt2
    assert res_pipe["items"][1]["remark"] == "仅刷新带备注"

    # 4. CSV（带 UTF-8 BOM、中文表头、含逗号备注、防公式注入单引号与状态列）
    csv_text = (
        "\ufeff手机号,访问令牌,刷新令牌,备注,状态\n"
        f'{p1},{at1},{rt1},"主力,一区",启用\n'
        f'{p2},{at2},{rt2},"\'=SUM(1,2)",暂停\n'
    )
    res_csv = parse_credential_payload(csv_text, filename="accounts.csv")
    assert res_csv["errors"] == [] and len(res_csv["items"]) == 2
    assert res_csv["items"][0]["remark"] == "主力,一区" and res_csv["items"][0]["enabled"] is True
    assert res_csv["items"][1]["remark"] == "=SUM(1,2)" and res_csv["items"][1]["enabled"] is False

    # 5. TSV 制表符粘贴（无表头与带表头）
    res_tsv = parse_credential_payload(f"phone\taccess_token\trefresh_token\tremark\n{p1}\t{at1}\t{rt1}\t表格粘贴")
    assert res_tsv["errors"] == [] and res_tsv["items"][0]["remark"] == "表格粘贴"

    # 6. JSON 全形态：数组（上游 wb_login_result.json）、字典（wb_refresh_tokens.json）、登录原样响应、NDJSON
    arr_json = json.dumps([
        {"phone": p1, "accessToken": at1, "refreshToken": rt1, "note": "驼峰备注"},
        {"env_line": f"{p2}:{at2}:{rt2}"},
    ], ensure_ascii=False)
    res_arr = parse_credential_payload(arr_json, filename="wb_login_result.json")
    assert res_arr["errors"] == [] and len(res_arr["items"]) == 2
    assert res_arr["items"][0]["remark"] == "驼峰备注"

    dict_json = json.dumps({
        p1: {"access_token": at1, "refresh_token": rt1, "enabled": False, "remark": "字典暂停"},
        p2: f"{at2}:{rt2}",
    }, ensure_ascii=False)
    res_dict = parse_credential_payload(dict_json)
    assert res_dict["errors"] == [] and len(res_dict["items"]) == 2
    assert res_dict["items"][0]["enabled"] is False and res_dict["items"][0]["remark"] == "字典暂停"

    login_resp_json = json.dumps({"code": 0, "data": {"accessToken": at1, "refreshToken": rt1}})
    res_resp = parse_credential_payload(login_resp_json)
    assert res_resp["errors"] == [] and res_resp["items"][0]["phone"] == p1

    ndjson_text = json.dumps({"phone": p1, "at": at1, "rt": rt1}) + "\n" + json.dumps({"phone": p2, "at": at2, "rt": rt2})
    res_nd = parse_credential_payload(ndjson_text, filename="dump.jsonl")
    assert res_nd["errors"] == [] and len(res_nd["items"]) == 2 and "NDJSON" in res_nd["detected_format"]

    # 7. YAML、INI 与空格键值对混排
    yaml_text = f'accounts:\n  - phone: "{p1}"\n    access_token: "{at1}"\n    refresh_token: "{rt1}"\n    remark: "配置号"\n    enabled: false\n'
    res_yaml = parse_credential_payload(yaml_text, filename="accounts.yaml")
    assert res_yaml["errors"] == [] and res_yaml["items"][0]["enabled"] is False and res_yaml["items"][0]["remark"] == "配置号"

    ini_text = f"[{p1}]\naccess_token={at1}\nrefresh_token={rt1}\nremark=分段配置\n"
    res_ini = parse_credential_payload(ini_text, filename="accounts.ini")
    assert res_ini["errors"] == [] and res_ini["items"][0]["remark"] == "分段配置"

    kv_text = f'phone={p1} access_token={at1} refresh_token={rt1} remark="键值混排"'
    res_kv = parse_credential_payload(kv_text)
    assert res_kv["errors"] == [] and res_kv["items"][0]["remark"] == "键值混排"

    # 8. 批内重复账号自动合并补全 AT + RT，且仍严格拦截加密信封与反序令牌
    res_merge = parse_credential_payload(f"{p1}:{at1}\n{p1}:{rt1}\n$wbEncrypted_bad\n{p2}:{rt2}:{at2}")
    assert len(res_merge["items"]) == 1
    assert res_merge["duplicate_count"] == 1
    assert res_merge["items"][0]["access_token"] == at1 and res_merge["items"][0]["refresh_token"] == rt1
    assert len(res_merge["errors"]) == 2


def test_export_all_nine_formats_and_lossless_roundtrip(tmp_path):
    """验证 9 种导出格式（含仅 RT 模式与范围筛选）均可正常导出并 100% 往返导回。"""
    store = PanelStore(str(tmp_path / "data"))
    p1, p2, p3 = "13800000111", "18800000222", "13900000333"
    at1, rt1 = make_fake_jwt(typ="Bearer", user=p1, tag="e1a"), make_fake_jwt(typ="Offline", user=p1, tag="e1r")
    at2, rt2 = make_fake_jwt(typ="Bearer", user=p2, tag="e2a"), make_fake_jwt(typ="Offline", user=p2, tag="e2r")
    at3, rt3 = make_fake_jwt(typ="Bearer", user=p3, tag="e3a"), make_fake_jwt(typ="Offline", user=p3, tag="e3r")

    store.upsert_account(p1, at1, rt1, remark="=SUM(1,2),一区", enabled=True)
    store.upsert_account(p2, at2, rt2, remark="主力二号", enabled=True)
    store.upsert_account(p3, at3, rt3, remark="备用暂停号", enabled=False)

    # 1. 遍历全部 9 种格式：完整导出 -> 解析导回往返验证
    assert len(CREDENTIAL_EXPORT_FORMATS) == 9
    for fmt in CREDENTIAL_EXPORT_FORMATS:
        res = store.export_accounts_credentials(fmt=fmt, scope="all", rt_only=False, include_remark=True)
        assert res["count"] == 3
        assert res["filename"].endswith("." + CREDENTIAL_EXPORT_FORMATS[fmt]["ext"])
        if fmt == "csv":
            assert res["download_bytes"].startswith(b"\xef\xbb\xbf")
            # 确认表格公式注入已被转义
            assert "'=SUM(1,2),一区" in res["content"]

        parsed = parse_credential_payload(res["download_bytes"].decode("utf-8"), filename=res["filename"])
        assert parsed["errors"] == [], f"格式 {fmt} 导回出现意外错误：{parsed['errors']}"
        assert len(parsed["items"]) == 3, f"格式 {fmt} 导回数量不一致"
        by_phone = {x["phone"]: x for x in parsed["items"]}
        assert set(by_phone.keys()) == {p1, p2, p3}
        assert by_phone[p1]["access_token"] == at1 and by_phone[p1]["refresh_token"] == rt1
        assert by_phone[p3]["access_token"] == at3 and by_phone[p3]["refresh_token"] == rt3

        # 结构化格式必须 100% 无损还原备注（含公式字符与逗号）和暂停状态
        if fmt in ("json", "vault", "csv", "tsv", "yaml"):
            assert by_phone[p1]["remark"] == "=SUM(1,2),一区", f"格式 {fmt} 备注未无损还原"
            assert by_phone[p3]["enabled"] is False, f"格式 {fmt} 暂停状态未无损还原"
            assert by_phone[p2]["enabled"] is True

    # 2. 遍历全部 9 种格式：仅导出刷新令牌（rt_only=True）同样全往返无损
    for fmt in CREDENTIAL_EXPORT_FORMATS:
        res_rt = store.export_accounts_credentials(fmt=fmt, scope="all", rt_only=True, include_remark=True)
        assert at1 not in res_rt["content"]
        assert rt1 in res_rt["content"]
        parsed_rt = parse_credential_payload(res_rt["download_bytes"].decode("utf-8"), filename=res_rt["filename"])
        assert parsed_rt["errors"] == [], f"仅RT模式 {fmt} 导回报错：{parsed_rt['errors']}"
        assert len(parsed_rt["items"]) == 3
        by_phone = {x["phone"]: x for x in parsed_rt["items"]}
        assert by_phone[p1]["access_token"] == "" and by_phone[p1]["refresh_token"] == rt1

    # 3. 导出范围筛选验证（enabled / healthy / selected / 异常拦截）
    assert store.export_accounts_credentials(fmt="lines", scope="enabled")["count"] == 2
    assert store.export_accounts_credentials(fmt="lines", scope="healthy")["count"] == 2
    sel = store.export_accounts_credentials(fmt="json", scope="selected", account_ids=[p2, p3])
    assert sel["count"] == 2 and p1 not in sel["content"] and p2 in sel["content"] and p3 in sel["content"]

    with pytest.raises(ValueError, match="不支持的导出格式"):
        store.export_accounts_credentials(fmt="xml")
    with pytest.raises(ValueError, match="至少 1 个"):
        store.export_accounts_credentials(fmt="lines", scope="selected", account_ids=[])


def test_http_accounts_import_preview_conflict_and_multi_format_export(tmp_path):
    """真实 HTTP 端到端测试：导入预检不写盘、冲突跳过策略、多格式下载/复制与鉴权/CSRF 防护。"""
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text("# -*- coding: utf-8 -*-\n", encoding="utf-8")

    app = PanelApp(data_dir=str(tmp_path / "data"), engine_dir=str(engine_dir))
    app.auth.set_password("CredFlowPass_2026!")

    p1, p2 = "13800000501", "13900000502"
    at1_old = make_fake_jwt(typ="Bearer", user=p1, tag="old_at1")
    rt1_old = make_fake_jwt(typ="Offline", user=p1, tag="old_rt1")
    at1_new = make_fake_jwt(typ="Bearer", user=p1, tag="new_at1")
    rt1_new = make_fake_jwt(typ="Offline", user=p1, tag="new_rt1")
    at2 = make_fake_jwt(typ="Bearer", user=p2, tag="at2")
    rt2 = make_fake_jwt(typ="Offline", user=p2, tag="rt2")

    app.store.upsert_account(p1, at1_old, rt1_old, remark="旧主力", enabled=True)

    server = create_server(app, "127.0.0.1", 0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    hdr = {"X-Requested-With": "fetch"}
    try:
        with requests.Session() as sess:
            sess.trust_env = False
            # 1. 未登录必须被 401 拦截
            assert sess.get(f"{base}/api/accounts/export-formats", timeout=5).status_code == 401
            assert sess.post(f"{base}/api/accounts/export", headers=hdr, json={"format": "json"}, timeout=5).status_code == 401

            # 登录成功
            assert sess.post(f"{base}/api/auth/login", headers=hdr, json={"password": "CredFlowPass_2026!"}, timeout=5).status_code == 200

            # 2. 缺少 CSRF 头导出明文凭据必须被 403 拦截
            assert sess.post(f"{base}/api/accounts/export", json={"format": "json"}, timeout=5).status_code == 403

            # 3. 获取支持格式列表
            r_fmts = sess.get(f"{base}/api/accounts/export-formats", timeout=5)
            assert r_fmts.status_code == 200 and len(r_fmts.json()["formats"]) == 9

            # 4. dry_run 预检 CSV（含已存在 p1 与新号 p2，conflict_mode=skip）：不写盘且绝不回传令牌明文
            csv_payload = (
                "phone,access_token,refresh_token,remark,enabled\n"
                f"{p1},{at1_new},{rt1_new},新备注,true\n"
                f"{p2},{at2},{rt2},暂停备份号,false\n"
            )
            r_prev = sess.post(
                f"{base}/api/accounts/import",
                headers=hdr,
                json={"raw_text": csv_payload, "filename": "migrate.csv", "conflict_mode": "skip", "dry_run": True},
                timeout=5,
            )
            assert r_prev.status_code == 200
            prev_data = r_prev.json()
            assert prev_data["dry_run"] is True
            assert prev_data["create_count"] == 1 and prev_data["skip_count"] == 1
            assert at1_new not in r_prev.text and rt2 not in r_prev.text
            # 确认确实没有写入 p2
            assert p2 not in app.store.load_vault()

            # 5. 正式以 conflict_mode=skip 导入：跳过 p1（保持旧令牌），新增 p2（保持暂停态与备注）
            r_imp_skip = sess.post(
                f"{base}/api/accounts/import",
                headers=hdr,
                json={"raw_text": csv_payload, "filename": "migrate.csv", "conflict_mode": "skip"},
                timeout=5,
            )
            assert r_imp_skip.status_code == 200
            imp_skip = r_imp_skip.json()
            assert imp_skip["created_count"] == 1 and imp_skip["skipped_count"] == 1
            vault_after_skip = app.store.load_vault()
            assert vault_after_skip[p1]["access_token"] == at1_old
            assert vault_after_skip[p2]["access_token"] == at2 and vault_after_skip[p2]["enabled"] is False
            assert vault_after_skip[p2]["remark"] == "暂停备份号"

            # 6. 以 conflict_mode=merge 导入：更新 p1 到新令牌与新备注
            r_imp_merge = sess.post(
                f"{base}/api/accounts/import",
                headers=hdr,
                json={"raw_text": csv_payload, "filename": "migrate.csv", "conflict_mode": "merge"},
                timeout=5,
            )
            assert r_imp_merge.status_code == 200 and r_imp_merge.json()["updated_count"] == 2
            assert app.store.load_vault()[p1]["access_token"] == at1_new
            assert app.store.load_vault()[p1]["remark"] == "新备注"

            # 7. POST /api/accounts/export 复制模式（JSON 响应 + 严格禁止缓存头）
            r_exp_json = sess.post(
                f"{base}/api/accounts/export",
                headers=hdr,
                json={"format": "json", "scope": "selected", "account_ids": [p2], "download": False},
                timeout=5,
            )
            assert r_exp_json.status_code == 200
            assert "no-store" in r_exp_json.headers.get("Cache-Control", "").lower()
            assert "no-cache" in r_exp_json.headers.get("Pragma", "").lower()
            exp_body = r_exp_json.json()
            assert exp_body["count"] == 1 and p2 in exp_body["content"] and p1 not in exp_body["content"]

            # 8. POST /api/accounts/export 下载文件流模式（CSV 带 BOM + attachment 文件名）
            r_exp_dl = sess.post(
                f"{base}/api/accounts/export",
                headers=hdr,
                json={"format": "csv", "scope": "all", "download": True},
                timeout=5,
            )
            assert r_exp_dl.status_code == 200
            assert "attachment;" in r_exp_dl.headers.get("Content-Disposition", "")
            assert ".csv" in r_exp_dl.headers.get("Content-Disposition", "")
            assert r_exp_dl.content.startswith(b"\xef\xbb\xbf")
            assert p1.encode("utf-8") in r_exp_dl.content and p2.encode("utf-8") in r_exp_dl.content
    finally:
        server.shutdown()
        app.runner.shutdown(timeout=5.0)
        server.server_close()


# ---------------- 7. 电报机器人通知、单渠道测试与签到战报闭环测试 ----------------


def test_telegram_storage_config_validation_and_mask_preview(tmp_path):
    """验证电报 4 项配置校验规则、多目标与话题解析、清空策略及短会话/反代地址脱敏预览。"""
    store = PanelStore(str(tmp_path / "data"))
    fake_tg_tok = "123456789:AAH_FAKE_TG_TOKEN_TEST_ONLY_0000"

    # 1. 非法机器人令牌、非法会话编号、非法反代地址、非法代理地址必须抛清晰中文 ValueError
    with pytest.raises(ValueError, match="电报机器人令牌格式不正确"):
        store.update_notify_config({"policy": "fail", "telegram_bot_token": "bad-token-format"})
    with pytest.raises(ValueError, match="电报机器人令牌格式不正确"):
        store.update_notify_config({"policy": "fail", "telegram_bot_token": "123:too_short"})

    for bad_chat in ("not_a_chat_id", "@12", "-100123456:0", "-100123456:abc", "-100123:1:2", "12345678:9"):
        with pytest.raises(ValueError, match="电报"):
            store.update_notify_config({"policy": "fail", "telegram_chat_id": bad_chat})

    with pytest.raises(ValueError, match="电报机器人自定义接口地址"):
        store.update_notify_config({"policy": "fail", "telegram_api_base": "ftp://tg.example.test"})
    with pytest.raises(ValueError, match="电报机器人代理地址"):
        store.update_notify_config({"policy": "fail", "telegram_proxy": "ftp://127.0.0.1:21"})
    with pytest.raises(ValueError, match="电报机器人代理地址"):
        store.update_notify_config({"policy": "fail", "telegram_proxy": "http://127.0.0.1:badport"})

    # 2. 半配置时 configured_channels 不应把 telegram 算作就绪，补齐后才算就绪
    pub_half = store.update_notify_config({"policy": "fail", "telegram_bot_token": fake_tg_tok})
    assert "telegram" not in pub_half["configured_channels"]
    assert pub_half["fields"]["telegram_bot_token"]["configured"] is True
    assert fake_tg_tok not in json.dumps(pub_half, ensure_ascii=False)

    mixed_chats = "123456, -1001234567890，@fake_channel_01；-1009876543210:12 -1009876543210/34 123456"
    targets = _parse_telegram_targets(mixed_chats)
    assert targets == [
        ("123456", None),
        ("-1001234567890", None),
        ("@fake_channel_01", None),
        ("-1009876543210", 12),
        ("-1009876543210", 34),
    ]

    pub_full = store.update_notify_config(
        {
            "policy": "always",
            "telegram_chat_id": mixed_chats,
            "telegram_api_base": "https://tg-worker.example.test",
            "telegram_proxy": "socks5h://127.0.0.1:1080",
        }
    )
    assert "telegram" in pub_full["configured_channels"]
    assert pub_full["fields"]["telegram_api_base"]["configured"] is True
    assert pub_full["fields"]["telegram_proxy"]["configured"] is True

    # 3. clear_fields 清空指定电报字段
    pub_cleared = store.update_notify_config(
        {"policy": "fail", "clear_fields": ["telegram_bot_token", "telegram_proxy"]}
    )
    assert "telegram" not in pub_cleared["configured_channels"]
    assert pub_cleared["fields"]["telegram_bot_token"]["configured"] is False
    assert pub_cleared["fields"]["telegram_proxy"]["configured"] is False
    assert pub_cleared["fields"]["telegram_chat_id"]["configured"] is True

    # 4. mask_secret_preview 对短 chat_id、反代 URL 与带凭据代理 URL 的安全脱敏校验
    assert mask_secret_preview("") == ""
    assert mask_secret_preview("123") == "***"
    assert mask_secret_preview("654321") == "6****1"
    assert mask_secret_preview("123456789") == "12****89"
    assert mask_secret_preview("-1001234567890") == "-100****7890"
    api_prev = mask_secret_preview("https://tg-worker.example.com")
    assert api_prev.startswith("https://tg-w") and api_prev.endswith(".com") and "example" not in api_prev
    proxy_prev = mask_secret_preview("socks5h://proxyuser:FAKE_PROXY_SECRET@198.51.100.8:1080")
    assert "proxyuser" not in proxy_prev and "FAKE_PROXY_SECRET" not in proxy_prev
    assert proxy_prev.startswith("socks5h://198.") and proxy_prev.endswith("1080")


def test_telegram_url_token_sanitization_and_subprocess_extra_secrets(tmp_path):
    """验证任何异常日志中的 /bot<token>/ 路径与代理凭据均被强制脱敏，且子进程不暴露 TG 令牌环境变量。"""
    fake_tg_tok = "987654321:AAH_FAKE_URL_LEAK_TOKEN_TEST_ONLY_999"
    fake_proxy = "socks5h://u1:FAKE_PASS_999@127.0.0.1:1080"
    raw_err = (
        f"HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded with url: "
        f"/bot{fake_tg_tok}/sendMessage and encoded /bot987654321%3AAAH_FAKE_URL_LEAK_TOKEN_TEST_ONLY_999/getMe "
        f"via {fake_proxy} raw_tok={fake_tg_tok}"
    )
    safe = sanitize_log_line(raw_err, extra_secrets=[fake_tg_tok, fake_proxy])
    assert fake_tg_tok not in safe
    assert "AAH_FAKE_URL_LEAK_TOKEN_TEST_ONLY_999" not in safe
    assert "FAKE_PASS_999" not in safe
    assert "bot***[已脱敏]***" in safe

    store = PanelStore(str(tmp_path / "data"))
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text("# -*- coding: utf-8 -*-\n", encoding="utf-8")
    store.update_notify_config(
        {
            "policy": "fail",
            "telegram_bot_token": fake_tg_tok,
            "telegram_chat_id": "12345678",
            "telegram_proxy": "http://127.0.0.1:7890",
        }
    )
    runner = RunManager(store, str(engine_dir))
    _cmd, env, _timeout, extra_secrets = runner._build_subprocess_cmd_and_env("full")
    assert fake_tg_tok in extra_secrets
    assert "http://127.0.0.1:7890" in extra_secrets
    assert fake_tg_tok not in json.dumps(env, ensure_ascii=False)


def _start_local_tg_stub():
    """启动本地轻量 Telegram Bot API 模拟桩，记录收到的每次请求并返回可控响应。"""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    state = {"requests": [], "next_responses": []}

    class TgStubHandler(BaseHTTPRequestHandler):
        def log_message(self, _fmt, *_args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                body = json.loads(raw)
            except Exception:
                body = {}
            state["requests"].append({"path": self.path, "body": body})
            if state["next_responses"]:
                code, payload = state["next_responses"].pop(0)
            else:
                code, payload = 200, {"ok": True, "result": {"message_id": 100 + len(state["requests"])}}
            out = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), TgStubHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}", state


def test_send_telegram_message_with_local_http_stub_and_error_redaction():
    """验证电报多会话与超级群话题投递、反代 /bot 后缀剥离、HTML 转义截断、防假绿与网络报错强制脱敏。"""
    fake_tok = "123456789:AAH_FAKE_STUB_TOKEN_TEST_ONLY_1111"

    # 1. 未配置与半配置提示
    r_empty = send_telegram_message({}, "标题", "正文")
    assert r_empty["configured"] is False and r_empty["ok"] is False
    r_half = send_telegram_message({"telegram_bot_token": fake_tok}, "标题", "正文")
    assert r_half["configured"] is True and r_half["ok"] is False and "同时填写" in r_half["message"]

    srv, base_url, state = _start_local_tg_stub()
    try:
        # 2. 多目标（私聊 + 超级群话题）+ 末尾误带 /bot/ 自动剥离 + HTML 特殊符号转义 + 超长截断
        huge_body = "告警摘要：<令牌已脱敏> & <script>alert(1)</script>\n" + ("测试行内容" * 900)
        cfg = {
            "telegram_bot_token": fake_tok,
            "telegram_chat_id": "12345678, -10099887766:42",
            "telegram_api_base": f"{base_url}/bot/",
        }
        res_ok = send_telegram_message(cfg, "签到告警 <测试>", huge_body)
        assert res_ok["ok"] is True
        assert "2/2" in res_ok["message"]
        assert len(state["requests"]) == 2
        req1, req2 = state["requests"][0], state["requests"][1]
        assert req1["path"] == f"/bot{fake_tok}/sendMessage"
        assert req1["body"]["chat_id"] == "12345678"
        assert "message_thread_id" not in req1["body"]
        assert req2["body"]["chat_id"] == "-10099887766"
        assert req2["body"]["message_thread_id"] == 42
        sent_text = req1["body"]["text"]
        assert len(sent_text) <= 3900
        assert sent_text.startswith("<b>签到告警 &lt;测试&gt;</b>")
        assert "&lt;令牌已脱敏&gt; &amp; &lt;script&gt;" in sent_text
        assert "内容超长已截断" in sent_text

        # 3. HTTP 200 但 ok=false 严禁假绿
        state["next_responses"].append((200, {"ok": False, "description": "Bad Request: chat not found"}))
        res_fail = send_telegram_message(
            {"telegram_bot_token": fake_tok, "telegram_chat_id": "12345678", "telegram_api_base": base_url},
            "标题",
            "正文",
        )
        assert res_fail["ok"] is False
        assert "chat not found" in res_fail["message"]
    finally:
        srv.shutdown()
        srv.server_close()

    # 4. 模拟代理参数透传与网络异常中包含完整 /bot<token>/sendMessage 时的彻底脱敏
    captured_proxies = {}

    def _boom_post(_self, url, **kwargs):
        captured_proxies.update(kwargs.get("proxies") or {})
        raise requests.ConnectionError(f"Failed to connect URL {url} (connection refused)")

    with patch("panel.runner.requests.Session.post", new=_boom_post):
        res_exc = send_telegram_message(
            {
                "telegram_bot_token": fake_tok,
                "telegram_chat_id": "12345678",
                "telegram_proxy": "socks5h://127.0.0.1:1080",
            },
            "标题",
            "正文",
        )
    assert captured_proxies == {"http": "socks5h://127.0.0.1:1080", "https": "socks5h://127.0.0.1:1080"}
    assert res_exc["ok"] is False
    assert fake_tok not in res_exc["message"]
    assert "AAH_FAKE_STUB_TOKEN_TEST_ONLY_1111" not in res_exc["message"]
    assert "bot***[已脱敏]***" in res_exc["message"]


def test_send_direct_test_notification_single_channel_and_http_endpoint(tmp_path):
    """验证 7 大推送渠道键名契约、单渠道定向测试、半配置防静默提示与 HTTP /api/notify/test 接口。"""
    assert set(NOTIFY_CHANNEL_LABELS.keys()) == {
        "telegram",
        "wecom",
        "dingtalk",
        "pushplus",
        "wxpusher",
        "bark",
        "serverchan",
    }

    # 1. 未知渠道与未保存配置的单渠道测试
    r_unknown = send_direct_test_notification({}, target_channel="unknown_chan")
    assert r_unknown["ok"] is False and "未知的推送渠道标识" in r_unknown["message"]

    r_unconf = send_direct_test_notification({}, target_channel="telegram")
    assert r_unconf["ok"] is False
    assert "尚未保存配置" in r_unconf["message"]
    assert r_unconf["results"][0]["key"] == "telegram"

    # 2. wxpusher 半配置（仅填其一）在单渠道与全量测试中均须报错提示而非静默
    r_wx_half = send_direct_test_notification({"wxpusher_app_token": "AT_FAKE_ONLY"}, target_channel="wxpusher")
    assert r_wx_half["ok"] is False and "同时填写" in r_wx_half["results"][0]["message"]
    r_all_half = send_direct_test_notification({"wxpusher_uid": "UID_FAKE_ONLY"})
    assert r_all_half["ok"] is False and r_all_half["results"][0]["key"] == "wxpusher"

    # 3. 真实 HTTP 接口验证空请求体、{} 与 {"channel": "telegram"} 单渠道隔离测试
    tg_srv, tg_base, tg_state = _start_local_tg_stub()
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    (engine_dir / "workbuddy_daily.py").write_text("# -*- coding: utf-8 -*-\n", encoding="utf-8")
    app = PanelApp(data_dir=str(tmp_path / "data"), engine_dir=str(engine_dir))
    app.auth.set_password("NotifyHttpPass_2026!")

    server = create_server(app, "127.0.0.1", 0)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    hdr = {"X-Requested-With": "fetch"}
    fake_tok = "123456789:AAH_FAKE_HTTP_TEST_TOKEN_00001"
    try:
        with requests.Session() as sess:
            sess.trust_env = False
            assert sess.post(f"{base}/api/notify/test", headers=hdr, json={"channel": "telegram"}, timeout=5).status_code == 401
            assert sess.post(f"{base}/api/auth/login", headers=hdr, json={"password": "NotifyHttpPass_2026!"}, timeout=5).status_code == 200

            # 未配置时单测 telegram 返回 400
            r_pre = sess.post(f"{base}/api/notify/test", headers=hdr, json={"channel": "telegram"}, timeout=5)
            assert r_pre.status_code == 400 and "尚未保存配置" in r_pre.json()["message"]

            # 保存 telegram 配置 + 一个故意无效端口的 bark_url，验证单独测试 telegram 时不会去请求 bark
            r_save = sess.put(
                f"{base}/api/config/notify",
                headers=hdr,
                json={
                    "policy": "fail",
                    "telegram_bot_token": fake_tok,
                    "telegram_chat_id": "88886666",
                    "telegram_api_base": tg_base,
                    "bark_url": "http://127.0.0.1:9/FAKE_BARK_KEY",
                },
                timeout=5,
            )
            assert r_save.status_code == 200
            assert "telegram" in r_save.json()["notify"]["configured_channels"]

            # 单渠道测试 {"channel": "telegram"} 应 200 全绿且只返回 1 条结果
            r_single = sess.post(f"{base}/api/notify/test", headers=hdr, json={"channel": "telegram"}, timeout=5)
            assert r_single.status_code == 200
            d_single = r_single.json()
            assert d_single["ok"] is True
            assert len(d_single["results"]) == 1 and d_single["results"][0]["key"] == "telegram"
            assert len(tg_state["requests"]) == 1

            # 空请求体（无 JSON 载荷）测试全部已配置渠道（telegram 成功 + bark 失败 -> ok_any=True, 2 条结果）
            r_empty_body = sess.post(f"{base}/api/notify/test", headers=hdr, data=b"", timeout=10)
            assert r_empty_body.status_code == 200
            d_all = r_empty_body.json()
            assert len(d_all["results"]) == 2
            keys_returned = {x["key"] for x in d_all["results"]}
            assert keys_returned == {"telegram", "bark"}
    finally:
        server.shutdown()
        app.runner.shutdown(timeout=5.0)
        server.server_close()
        tg_srv.shutdown()
        tg_srv.server_close()


def test_runner_telegram_auto_report_policies_and_log_receipt(tmp_path):
    """端到端验证签到任务完成后按 fail / always / off / query 策略自动推送脱敏电报战报并记录日志回执。"""
    tg_srv, tg_base, tg_state = _start_local_tg_stub()
    data_dir = tmp_path / "data"
    engine_dir = tmp_path / "engine"
    engine_dir.mkdir()
    flag_file = tmp_path / "should_fail.txt"
    flag_file.write_text("0", encoding="utf-8")

    # 模拟引擎脚本：flag=1 时输出 401 凭据失效，flag=0 时输出积分与成长成功日志
    fake_engine_code = (
        "# -*- coding: utf-8 -*-\n"
        '"""全能签到脚本 v3.56"""\n'
        "from pathlib import Path\n"
        f"flag = Path(r'{str(flag_file)}').read_text(encoding='utf-8').strip()\n"
        "if flag == '1':\n"
        "    print('[08:00:01][账号1]   ❌ 凭据失效（HTTP 401）：AT/RT 已过期或被轮换', flush=True)\n"
        "else:\n"
        "    print('[08:00:01][账号1] ╭─ 👤 账号1  13*******88', flush=True)\n"
        "    print('[08:00:02][账号1] 💰 积分: 剩余积分合计2580.5', flush=True)\n"
        "    print('[08:00:03][账号1] 🌱 成长: 等级3 签到连签12天 活跃连签8天 能量4', flush=True)\n"
        "    print('[08:00:04][账号1] 🏁 13*******88: 桌面成长任务完成10/10 等级3 剩余: 无', flush=True)\n"
    )
    (engine_dir / "workbuddy_daily.py").write_text(fake_engine_code, encoding="utf-8")

    store = PanelStore(str(data_dir))
    raw_phone = "13800000088"
    fake_at = make_fake_jwt(typ="Bearer", user=raw_phone, tag="tg_run_at")
    fake_rt = make_fake_jwt(typ="Offline", user=raw_phone, tag="tg_run_rt")
    fake_tg_tok = "123456789:AAH_FAKE_RUNNER_REPORT_TOKEN_8888"
    store.upsert_account(raw_phone, fake_at, fake_rt, remark="电报闭环号", enabled=True)
    store.update_notify_config(
        {
            "policy": "fail",
            "telegram_bot_token": fake_tg_tok,
            "telegram_chat_id": "-10011223344:7",
            "telegram_api_base": tg_base,
        }
    )
    runner = RunManager(store, str(engine_dir))

    def _run_and_wait(mode: str) -> dict:
        ok, payload, code = runner.start_run(trigger_type="manual", mode=mode)
        assert ok is True and code == 202
        rid = payload["run_id"]
        deadline = time.monotonic() + 10.0
        while runner.is_run_active(rid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not runner.is_run_active(rid)
        return store.get_run_detail(rid)

    try:
        # 1. policy=fail 且任务成功 -> 不推送
        d1 = _run_and_wait("full")
        assert d1["status"] == "success"
        assert len(tg_state["requests"]) == 0

        # 2. policy=fail 且账号 401 失败 -> 自动触发推送且日志落库回执、零敏感信息泄漏
        flag_file.write_text("1", encoding="utf-8")
        d2 = _run_and_wait("full")
        assert d2["status"] == "failed"
        assert len(tg_state["requests"]) == 1
        sent_fail = tg_state["requests"][0]["body"]
        assert sent_fail["chat_id"] == "-10011223344" and sent_fail["message_thread_id"] == 7
        assert "执行失败" in sent_fail["text"] and "全流程签到" in sent_fail["text"]
        assert "138****88" in sent_fail["text"] and "凭据失效" in sent_fail["text"]
        for secret_val in (raw_phone, fake_at, fake_rt, fake_tg_tok, "eyJ"):
            assert secret_val not in sent_fail["text"]
        assert "[面板通知] Telegram 机器人推送已送达" in d2["log_text"]
        assert fake_tg_tok not in d2["log_text"]

        # 3. policy=always 且任务成功 -> 自动触发推送（包含积分与连签战报）
        flag_file.write_text("0", encoding="utf-8")
        store.update_notify_config({"policy": "always"})
        d3 = _run_and_wait("full")
        assert d3["status"] == "success"
        assert len(tg_state["requests"]) == 2
        sent_ok = tg_state["requests"][1]["body"]["text"]
        assert "全部成功" in sent_ok and "2580.5" in sent_ok and "连签 12 天" in sent_ok
        assert raw_phone not in sent_ok

        # 4. mode=query 即使在 policy=always 下也必须保持静默不推送
        d4 = _run_and_wait("query")
        assert d4["status"] == "success"
        assert len(tg_state["requests"]) == 2

        # 5. policy=off 即使任务失败也不推送
        flag_file.write_text("1", encoding="utf-8")
        store.update_notify_config({"policy": "off"})
        d5 = _run_and_wait("full")
        assert d5["status"] == "failed"
        assert len(tg_state["requests"]) == 2
    finally:
        runner.shutdown(timeout=5.0)
        tg_srv.shutdown()
        tg_srv.server_close()


def test_parse_credits_expiry_detail_batches_cross_day_and_year():
    """验证积分分批到期解析：同日批次合并、7日汇总不重复累加、跨天实时校准与跨年推断。"""
    from panel.storage import TZ_SHANGHAI, parse_credits_expiry_detail

    raw_line = (
        "⏰ 12-09 到期 100 分（1 天后）｜12-09 到期 10 分（1 天后）"
        "｜7 天内共 21 批 844 分｜12-16 到期 100 分（8 天后）｜12-31 月包清零 500 分（23 天后）"
    )
    now_dec08 = datetime.datetime(2026, 12, 8, 23, 50, 0, tzinfo=TZ_SHANGHAI)
    d_same_day = parse_credits_expiry_detail(
        raw_line,
        ref_run_at="2026-12-08 12:24:29",
        now_dt=now_dec08,
    )
    assert d_same_day["has_data"] is True
    assert d_same_day["urgency"] == "soon"
    assert d_same_day["nearest_date"] == "12-09"
    assert d_same_day["nearest_full_date"] == "2026-12-09"
    assert d_same_day["nearest_tag"] == "到期"
    assert d_same_day["nearest_points"] == 110
    assert d_same_day["nearest_batches"] == 2
    assert d_same_day["nearest_days_left"] == 1
    assert d_same_day["nearest_when"] == "明天到期"
    # 7 天内总积分必须直接等于汇总段 844，绝不能把 100+10 重复累加成 954
    assert d_same_day["soon_points"] == 844
    assert d_same_day["soon_batches"] == 21
    assert d_same_day["next_later_full_date"] == "2026-12-16"
    assert d_same_day["next_later_points"] == 100
    assert d_same_day["monthly_full_date"] == "2026-12-31"
    assert d_same_day["monthly_points"] == 500

    # 跨到次日（2026-12-09）尚未跑新任务时，12-09 自动升级为“今天到期”与 today 紧急度
    now_dec09 = datetime.datetime(2026, 12, 9, 6, 30, 0, tzinfo=TZ_SHANGHAI)
    d_next_day = parse_credits_expiry_detail(
        raw_line,
        ref_run_at="2026-12-08 12:24:29",
        now_dt=now_dec09,
    )
    assert d_next_day["urgency"] == "today"
    assert d_next_day["nearest_days_left"] == 0
    assert d_next_day["nearest_when"] == "今天到期"
    assert d_next_day["soon_points"] == 844

    # 跨到 2026-12-10 时，12-09 的 110 分已过期，7 日有效积分自动扣减已过期部分
    now_dec10 = datetime.datetime(2026, 12, 10, 8, 0, 0, tzinfo=TZ_SHANGHAI)
    d_after_exp = parse_credits_expiry_detail(
        raw_line,
        ref_run_at="2026-12-08 12:24:29",
        now_dt=now_dec10,
    )
    assert d_after_exp["soon_points"] == 734
    assert d_after_exp["nearest_full_date"] == "2026-12-16"

    # 跨年场景：2026-12-28 跑出的 01-03 必须识别为 2027-01-03
    now_dec28 = datetime.datetime(2026, 12, 28, 10, 0, 0, tzinfo=TZ_SHANGHAI)
    d_cross_year = parse_credits_expiry_detail(
        "⏰ 01-03 到期 50.5 分（6 天后）｜01-31 月包清零 500 分（34 天后）",
        ref_run_at="2026-12-28 07:00:00",
        now_dt=now_dec28,
    )
    assert d_cross_year["nearest_full_date"] == "2027-01-03"
    assert d_cross_year["nearest_points"] == 50.5
    assert d_cross_year["soon_points"] == 50.5
    assert d_cross_year["monthly_full_date"] == "2027-01-31"


def test_parse_output_and_overview_expose_monthly_only_and_expiring_stats(tmp_path):
    """验证仅含月包清零的日志行不被漏抓，且总览接口与电报战报同步输出到期积分统计。"""
    from panel.runner import build_run_telegram_report, parse_run_output

    phone = "13900001234"
    live_only_monthly = (
        "[12:00:03][账号1] 💰 积分: 剩余积分合计500（加量包1剩余500(共500,已用0)）\n"
        "   ⏰ 12-31 月包清零 500 分（23 天后）\n"
        "[12:00:05][账号1] 🌱 成长: 等级2 签到连签10天 活跃连签5天 能量3 累签10天\n"
        "[12:00:08][账号1] 🏁 13*******34: 桌面成长任务完成10/10 等级2 剩余: 无\n"
    )
    parsed = parse_run_output(live_only_monthly, [phone], mode="full", exit_code=0)
    assert parsed["overall_status"] == "success"
    sm = parsed["account_results"][phone]["summary"]
    assert "月包清零 500 分" in sm["credits_expiry"]
    assert sm["credits_expiry_detail"]["monthly_points"] == 500
    assert sm["credits_expiry_detail"]["nearest_tag"] == "月包清零"

    _title, report_body = build_run_telegram_report("full", parsed, 5.2)
    assert "月包清零 500 分" in report_body
