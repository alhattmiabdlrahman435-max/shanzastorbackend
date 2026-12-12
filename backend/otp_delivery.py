"""Free multi-channel OTP delivery dispatcher (WhatsApp bridge, Email SMTP/Resend, Telegram relay)."""

from __future__ import annotations

from email.message import EmailMessage
import json
import logging
import os
import re
import smtplib
import ssl
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from backend.db import db

logger = logging.getLogger("shanza.otp")

_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_DEFAULT_SUPPORT_PHONE = "967733271647"


def format_whatsapp_digits(raw_phone: str | None, default_country_code: str = "967") -> str:
    """Normalize phone into WhatsApp digits without '+' (auto-prefixing Yemen 967 for 9-digit numbers)."""
    if not raw_phone:
        return ""
    translated = str(raw_phone).strip().translate(_ARABIC_INDIC)
    digits = re.sub(r"[^0-9]", "", translated)
    if digits.startswith("00"):
        digits = digits[2:]
    if not digits:
        return ""
    cc = re.sub(r"[^0-9]", "", str(default_country_code or "967")) or "967"
    if len(digits) == 9 and digits.startswith("7"):
        return f"{cc}{digits}"
    return digits


def mask_otp_target(raw_target: str | None) -> str:
    """Mask email or phone identifier cleanly for user-facing confirmation messages."""
    clean = str(raw_target or "").strip()
    if not clean:
        return ""
    if "@" in clean:
        local, _, domain = clean.partition("@")
        prefix = local[:2] if len(local) >= 2 else local[:1]
        return f"{prefix}***@{domain}"
    digits = re.sub(r"[^0-9]", "", clean.translate(_ARABIC_INDIC))
    if len(digits) <= 4:
        return "***"
    return f"+{digits[:3]}***{digits[-3:]}"


def _read_store_setting(key: str) -> dict[str, Any]:
    try:
        row = db.query_one("SELECT value FROM public.store_settings WHERE key = %s LIMIT 1", (key,))
        val = row.get("value") if row else None
        return dict(val) if isinstance(val, dict) else {}
    except Exception:
        return {}


def _load_otp_config() -> dict[str, Any]:
    otp_settings = _read_store_setting("otp_channels")
    support_settings = _read_store_setting("whatsapp_support")

    def _pick(env_key: str, json_key: str, default: str = "") -> str:
        env_val = os.getenv(env_key, "").strip()
        if env_val:
            return env_val
        return str(otp_settings.get(json_key) or default).strip()

    default_cc = _pick("DEFAULT_COUNTRY_CODE", "default_country_code", "967")
    support_raw = str(support_settings.get("phone") or _DEFAULT_SUPPORT_PHONE).strip()
    support_digits = format_whatsapp_digits(support_raw, default_country_code=default_cc) or _DEFAULT_SUPPORT_PHONE

    return {
        "default_country_code": default_cc,
        "support_whatsapp": support_digits,
        "whatsapp_gateway_url": _pick("WHATSAPP_GATEWAY_URL", "whatsapp_gateway_url"),
        "whatsapp_gateway_token": _pick("WHATSAPP_GATEWAY_TOKEN", "whatsapp_gateway_token"),
        "whatsapp_session_name": _pick("WHATSAPP_SESSION_NAME", "whatsapp_session_name", "default"),
        "smtp_host": _pick("SMTP_HOST", "smtp_host", "smtp.gmail.com"),
        "smtp_port": int(_pick("SMTP_PORT", "smtp_port", "465") or 465),
        "smtp_user": _pick("SMTP_USER", "smtp_user"),
        "smtp_pass": _pick("SMTP_PASS", "smtp_pass"),
        "smtp_from": _pick("SMTP_FROM", "smtp_from"),
        "resend_api_key": _pick("RESEND_API_KEY", "resend_api_key"),
        "telegram_bot_token": _pick("TELEGRAM_BOT_TOKEN", "telegram_bot_token"),
        "telegram_admin_chat_id": _pick("TELEGRAM_ADMIN_CHAT_ID", "telegram_admin_chat_id"),
    }


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
) -> tuple[int, str]:
    req_headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="ignore") if exc.fp else str(exc)
        return int(exc.code), err_text


def _build_otp_text(code: str, ttl_minutes: int, full_name: str = "") -> str:
    greeting = f"مرحباً {full_name.strip()}،\n" if full_name and full_name.strip() else "مرحباً بك في متجر SHANZA،\n"
    return (
        f"{greeting}"
        f"رمز التحقق الخاص بك لاستعادة كلمة المرور هو:\n"
        f"🔐 *{code}*\n\n"
        f"صالح لمدة {ttl_minutes} دقيقة. لا تشارك هذا الرمز مع أي شخص."
    )


def _send_via_whatsapp_gateway(
    phone_digits: str,
    *,
    code: str,
    ttl_minutes: int,
    full_name: str,
    cfg: dict[str, Any],
) -> bool:
    gateway_url = str(cfg.get("whatsapp_gateway_url") or "").strip()
    if not gateway_url or not phone_digits:
        return False

    text = _build_otp_text(code, ttl_minutes, full_name)
    token = str(cfg.get("whatsapp_gateway_token") or "").strip()
    headers: dict[str, str] = {}
    if token:
        headers["X-Api-Key"] = token
        headers["Authorization"] = f"Bearer {token}"

    is_waha = gateway_url.rstrip("/").endswith("/api/sendText") or ":3000" in gateway_url
    payload: dict[str, Any] = {
        "session": str(cfg.get("whatsapp_session_name") or "default"),
        "chatId": f"{phone_digits}@c.us",
        "phone": phone_digits,
        "text": text,
        "code": code,
        "expires_minutes": ttl_minutes,
        "customer_name": full_name,
    }
    target_url = gateway_url.rstrip("/")
    if not is_waha and target_url.count("/") <= 2:
        target_url = f"{target_url}/send-otp"
    try:
        status, resp_body = _http_post_json(target_url, payload, headers=headers, timeout=8.0)
        if 200 <= status < 300:
            return True
        logger.warning("WhatsApp gateway returned HTTP %s: %s", status, resp_body[:200])
    except Exception as exc:
        logger.warning("WhatsApp gateway request failed: %s", exc)
    return False


def _send_via_email(
    recipient_email: str,
    *,
    code: str,
    ttl_minutes: int,
    full_name: str,
    cfg: dict[str, Any],
) -> bool:
    clean_email = str(recipient_email or "").strip()
    if not clean_email or "@" not in clean_email:
        return False

    resend_key = str(cfg.get("resend_api_key") or "").strip()
    sender_display = str(cfg.get("smtp_from") or cfg.get("smtp_user") or "SHANZA Store <onboarding@resend.dev>").strip()
    subject = f"رمز التحقق لاستعادة كلمة المرور - SHANZA ({code})"
    plain_text = (
        f"مرحباً {full_name or 'عميلنا العزيز'}،\n\n"
        f"رمز التحقق الخاص بك في متجر SHANZA هو: {code}\n"
        f"الرمز صالح لمدة {ttl_minutes} دقيقة.\n"
        "إذا لم تطلب هذا الرمز يمكنك تجاهل الرسالة."
    )
    html_body = (
        '<div dir="rtl" style="font-family:Arial,sans-serif;max-width:480px;margin:auto;padding:24px;'
        'border:1px solid #eadfd4;border-radius:16px;background:#fffaf5;color:#1e1915">'
        '<h2 style="margin:0 0 12px;color:#5c3a1e">SHANZA Store • رمز التحقق</h2>'
        f'<p style="margin:0 0 16px">مرحباً {full_name or "عميلنا العزيز"}، استخدم الرمز التالي لإعادة تعيين كلمة المرور:</p>'
        f'<div style="font-size:28px;font-weight:800;letter-spacing:6px;text-align:center;'
        f'background:#5c3a1e;color:#ffffff;padding:14px 20px;border-radius:12px;margin:16px 0">{code}</div>'
        f'<p style="font-size:13px;color:#6b5e54">الرمز صالح لمدة {ttl_minutes} دقيقة ولا تشاركه مع أي شخص.</p>'
        "</div>"
    )

    if resend_key:
        try:
            status, resp_body = _http_post_json(
                "https://api.resend.com/emails",
                {
                    "from": sender_display,
                    "to": [clean_email],
                    "subject": subject,
                    "text": plain_text,
                    "html": html_body,
                },
                headers={"Authorization": f"Bearer {resend_key}"},
                timeout=8.0,
            )
            if 200 <= status < 300:
                return True
            logger.warning("Resend API returned HTTP %s: %s", status, resp_body[:200])
        except Exception as exc:
            logger.warning("Resend API request failed: %s", exc)

    smtp_user = str(cfg.get("smtp_user") or "").strip()
    smtp_pass = str(cfg.get("smtp_pass") or "").strip()
    smtp_host = str(cfg.get("smtp_host") or "smtp.gmail.com").strip()
    smtp_port = int(cfg.get("smtp_port") or 465)
    if not (smtp_user and smtp_pass and smtp_host):
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = str(cfg.get("smtp_from") or smtp_user)
    msg["To"] = clean_email
    msg.set_content(plain_text)
    msg.add_alternative(html_body, subtype="html")

    try:
        ctx = ssl.create_default_context()
        if smtp_port == 465:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, context=ctx, timeout=10) as server:
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        else:
            with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
                server.starttls(context=ctx)
                server.login(smtp_user, smtp_pass)
                server.send_message(msg)
        return True
    except Exception as exc:
        logger.warning("SMTP OTP delivery failed: %s", exc)
        return False


def _notify_telegram_admin(
    *,
    phone_digits: str,
    email: str | None,
    full_name: str,
    code: str,
    ttl_minutes: int,
    cfg: dict[str, Any],
) -> bool:
    bot_token = str(cfg.get("telegram_bot_token") or "").strip()
    chat_id = str(cfg.get("telegram_admin_chat_id") or "").strip()
    if not (bot_token and chat_id):
        return False

    wa_link = ""
    if phone_digits:
        wa_msg = urllib.parse.quote(_build_otp_text(code, ttl_minutes, full_name))
        wa_link = f"\nرابط الإرسال المباشر عبر واتساب:\nhttps://wa.me/{phone_digits}?text={wa_msg}"

    text = (
        "🔐 طلب استعادة كلمة مرور (SHANZA)\n"
        f"العميل: {full_name or 'عميل'}\n"
        f"الجوال: +{phone_digits or '—'}\n"
        f"البريد: {email or '—'}\n"
        f"رمز التحقق (صالح {ttl_minutes} دقيقة): {code}"
        f"{wa_link}"
    )
    try:
        status, resp_body = _http_post_json(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            {"chat_id": chat_id, "text": text},
            timeout=6.0,
        )
        if 200 <= status < 300:
            return True
        logger.warning("Telegram admin OTP alert failed (%s): %s", status, resp_body[:200])
    except Exception as exc:
        logger.warning("Telegram admin OTP alert error: %s", exc)
    return False


def build_manual_support_response(*, identifier: str) -> dict[str, Any]:
    """Generic safe fallback response when no account match or automated gateway is available."""
    cfg = _load_otp_config()
    return {
        "delivered": False,
        "channel": "support",
        "masked_target": mask_otp_target(identifier),
        "support_whatsapp": cfg["support_whatsapp"],
        "telegram_relayed": False,
        "message": "تم استلام طلب استعادة كلمة المرور. يرجى التواصل مع دعم SHANZA عبر واتساب لاستلام رمز التحقق أو إدخال الرمز المرسل إليك.",
    }


def dispatch_password_reset_otp(
    *,
    identifier: str,
    user_id: str,
    email: str | None,
    phone: str | None,
    full_name: str,
    code: str,
    ttl_minutes: int = 15,
    preferred_channel: str = "auto",
) -> dict[str, Any]:
    """Send password reset OTP over the best available free channel with safe fallback."""
    cfg = _load_otp_config()
    phone_digits = format_whatsapp_digits(phone or (identifier if "@" not in identifier else ""), cfg["default_country_code"])
    support_whatsapp = cfg["support_whatsapp"]

    try_whatsapp_first = preferred_channel in ("auto", "whatsapp")
    try_email_first = preferred_channel in ("auto", "email")

    if preferred_channel == "email":
        order = ("email", "whatsapp")
    else:
        order = ("whatsapp", "email")

    for ch in order:
        if ch == "whatsapp" and try_whatsapp_first and phone_digits:
            if _send_via_whatsapp_gateway(phone_digits, code=code, ttl_minutes=ttl_minutes, full_name=full_name, cfg=cfg):
                masked = mask_otp_target(f"+{phone_digits}")
                return {
                    "delivered": True,
                    "channel": "whatsapp",
                    "masked_target": masked,
                    "support_whatsapp": support_whatsapp,
                    "telegram_relayed": False,
                    "message": f"تم إرسال رمز التحقق المكوّن من 6 أرقام عبر واتساب إلى {masked}",
                }
        if ch == "email" and try_email_first and email:
            if _send_via_email(email, code=code, ttl_minutes=ttl_minutes, full_name=full_name, cfg=cfg):
                masked = mask_otp_target(email)
                return {
                    "delivered": True,
                    "channel": "email",
                    "masked_target": masked,
                    "support_whatsapp": support_whatsapp,
                    "telegram_relayed": False,
                    "message": f"تم إرسال رمز التحقق المكوّن من 6 أرقام إلى بريدك الإلكتروني ({masked})",
                }

    telegram_relayed = _notify_telegram_admin(
        phone_digits=phone_digits,
        email=email,
        full_name=full_name,
        code=code,
        ttl_minutes=ttl_minutes,
        cfg=cfg,
    )
    try:
        db.audit(
            user_id,
            "customer.password_reset_requested",
            "profile",
            user_id,
            new_data={"channel": "telegram_support" if telegram_relayed else "support"},
        )
    except Exception:
        pass

    return {
        "delivered": False,
        "channel": "support",
        "masked_target": mask_otp_target(email or (f"+{phone_digits}" if phone_digits else identifier)),
        "support_whatsapp": support_whatsapp,
        "telegram_relayed": telegram_relayed,
        "message": (
            "تم إرسال طلبك لفريق دعم SHANZA بنجاح. اضغط «طلب رمز التحقق عبر واتساب» لاستلام الرمز فوراً."
            if telegram_relayed
            else "تم تسجيل طلب استعادة كلمة المرور. يرجى الضغط على «طلب رمز التحقق عبر واتساب» للتواصل مع دعم SHANZA واستلام الرمز."
        ),
    }
