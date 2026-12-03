# -*- coding: utf-8 -*-
"""国内版短信验证码登录与单账号令牌刷新接口封装（逻辑对齐上游 workbuddy_login.py）。"""

import re
import requests

from .storage import decode_jwt_payload, validate_credential_pair

# 国内版官方登录与令牌刷新接口常量
CN_BASE = "https://www.codebuddy.cn"
SEND_SMS_URL = f"{CN_BASE}/v2/plugin/auth/phone/send-sms"
LOGIN_URL = f"{CN_BASE}/v2/plugin/auth/login"
REFRESH_URL = f"{CN_BASE}/v2/plugin/auth/token/refresh"
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
)

PHONE_RE = re.compile(r"^\+?\d{6,15}$")
SMS_CODE_RE = re.compile(r"^\d{4,8}$")


def _headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json, text/plain, */*",
        "Origin": CN_BASE,
        "Referer": f"{CN_BASE}/",
        "User-Agent": DEFAULT_UA,
    }


def _new_session() -> requests.Session:
    sess = requests.Session()
    sess.trust_env = False
    return sess


def send_sms_code(phone: str) -> dict:
    """向国内版手机号发送短信验证码。"""
    clean_phone = str(phone or "").strip()
    if not PHONE_RE.match(clean_phone):
        return {"ok": False, "message": "手机号格式不正确，请输入 11 位国内手机号"}
    try:
        resp = _new_session().post(
            SEND_SMS_URL,
            headers=_headers(),
            json={"phone": clean_phone},
            timeout=20,
        )
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "message": f"发送短信请求异常：{str(exc)[:100]}"}

    if data.get("code") == 0:
        expires_in = (data.get("data") or {}).get("expires_in", 300)
        return {
            "ok": True,
            "expires_in": expires_in,
            "message": f"验证码已发送，有效期约 {expires_in} 秒，请尽快输入",
        }

    raw_msg = str(data.get("msg") or "未知错误")
    low = raw_msg.lower()
    hint = raw_msg
    if "keycloak spi" in low or "400" in low:
        hint = f"{raw_msg}（手机号格式可能有误或暂不支持短信登录）"
    elif "频繁" in raw_msg or "frequent" in low or "too many" in low:
        hint = f"{raw_msg}（发送过于频繁，请稍后再试）"
    return {"ok": False, "message": f"发送失败：{hint}"}


def verify_and_refresh_token(refresh_token: str, access_token: str = "") -> dict:
    """用刷新令牌向国内版接口换发一对新凭据并做结构校验。"""
    rt = str(refresh_token or "").strip()
    at = str(access_token or "").strip()
    if not rt:
        return {"ok": False, "message": "缺少刷新令牌，无法续期"}
    headers = {
        "X-Refresh-Token": rt,
        "X-Auth-Refresh-Source": "plugin",
        "Content-Type": "application/json",
    }
    if at:
        headers["Authorization"] = f"Bearer {at}"
        uid = str(decode_jwt_payload(at).get("sub") or "").strip()
        if uid:
            headers["X-User-Id"] = uid
    try:
        resp = _new_session().post(REFRESH_URL, headers=headers, json={}, timeout=20)
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "message": f"刷新请求异常：{str(exc)[:100]}"}

    inner = data.get("data") or {}
    if data.get("code") == 0 and inner.get("accessToken"):
        new_at = str(inner["accessToken"]).strip()
        new_rt = str(inner.get("refreshToken") or rt).strip()
        errs = validate_credential_pair(new_at, new_rt)
        if errs:
            return {"ok": False, "message": "刷新后凭据校验未通过：" + "；".join(errs)}
        return {
            "ok": True,
            "access_token": new_at,
            "refresh_token": new_rt,
            "message": "刷新令牌有效，已换发最新凭据",
        }
    return {"ok": False, "message": f"刷新失败：{str(data.get('msg') or resp.status_code)[:120]}"}


def login_with_sms(phone: str, sms_code: str, verify_refresh: bool = False) -> dict:
    """使用手机号与短信验证码登录国内版，校验结构后返回新令牌对。"""
    clean_phone = str(phone or "").strip()
    clean_code = str(sms_code or "").strip()
    if not PHONE_RE.match(clean_phone):
        return {"ok": False, "message": "手机号格式不正确"}
    if not SMS_CODE_RE.match(clean_code):
        return {"ok": False, "message": "验证码格式不正确，请输入短信中的数字验证码"}

    try:
        resp = _new_session().post(
            LOGIN_URL,
            headers=_headers(),
            json={"login_method": "phone", "phone": clean_phone, "sms_code": clean_code},
            timeout=30,
        )
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "message": f"登录请求异常：{str(exc)[:100]}"}

    if data.get("code") != 0:
        raw_msg = str(data.get("msg") or "未知错误")
        low = raw_msg.lower()
        if "code" in low or "验证码" in raw_msg or "expire" in low:
            raw_msg = f"{raw_msg}（验证码可能已过期或填错）"
        return {"ok": False, "message": f"登录失败：{raw_msg}"}

    body = data.get("data") or {}
    at = str(body.get("accessToken") or body.get("access_token") or "").strip()
    rt = str(body.get("refreshToken") or body.get("refresh_token") or "").strip()
    errs = validate_credential_pair(at, rt)
    if errs:
        return {"ok": False, "message": "服务端返回凭据校验未通过：" + "；".join(errs)}

    if verify_refresh:
        ref = verify_and_refresh_token(rt, at)
        if not ref["ok"]:
            return {"ok": False, "message": f"登录成功但刷新自检未通过：{ref['message']}"}
        at = ref["access_token"]
        rt = ref["refresh_token"]

    resolved_phone = str(decode_jwt_payload(at).get("preferred_username") or clean_phone).strip()
    return {
        "ok": True,
        "phone": resolved_phone or clean_phone,
        "access_token": at,
        "refresh_token": rt,
        "message": "短信登录成功，凭据校验通过",
    }
