"""Lightweight Firebase Cloud Messaging (FCM HTTP v1) push dispatcher without heavy SDK bloat."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

import jwt

from backend.config import BASE_DIR
from backend.db import db

logger = logging.getLogger("shanza.fcm")

_FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
_FCM_SEND_URL_TEMPLATE = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
_ANDROID_CHANNEL_ID = "shanza_high_importance_v3"

_TOKEN_LOCK = threading.Lock()
_TOKEN_CACHE: dict[str, Any] = {"cache_key": "", "access_token": "", "expires_at": 0.0}


def _parse_firebase_cert_source(raw: str) -> str | dict[str, Any] | None:
    """Parse an inline JSON service account payload or validate a credential file path."""
    clean = raw.strip()
    if not clean:
        return None
    if clean.startswith("{"):
        try:
            parsed = json.loads(clean)
            if isinstance(parsed, dict) and parsed.get("private_key"):
                return parsed
        except Exception as exc:
            logger.warning("Invalid inline FIREBASE_SERVICE_ACCOUNT_JSON: %s", exc)
            return None
    return clean if os.path.isfile(clean) else None


def _load_service_account() -> dict[str, Any] | None:
    """Resolve and validate Firebase service account credentials from env or local file."""
    raw_cred = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip() or os.getenv(
        "GOOGLE_APPLICATION_CREDENTIALS", ""
    ).strip()
    if not raw_cred:
        default_path = BASE_DIR / "firebase-service-account.json"
        if default_path.is_file():
            raw_cred = str(default_path)
    cert_source = _parse_firebase_cert_source(raw_cred)
    if cert_source is None:
        return None
    if isinstance(cert_source, str):
        try:
            with open(cert_source, encoding="utf-8") as fh:
                cert_source = json.load(fh)
        except Exception as exc:
            logger.warning("Unable to read Firebase service account file %s: %s", cert_source, exc)
            return None
    if not isinstance(cert_source, dict):
        return None
    required = ("private_key", "client_email", "project_id")
    if any(not str(cert_source.get(k) or "").strip() for k in required):
        logger.debug("Firebase service account missing required fields.")
        return None
    return cert_source


def _http_post_bytes(url: str, body: bytes, headers: dict[str, str], timeout: int = 10) -> tuple[int, str]:
    """Perform an HTTP POST and return (status_code, response_body_text)."""
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="ignore") if exc.fp else str(exc)
        return int(exc.code), err_text


def _get_access_token(creds: dict[str, Any]) -> str | None:
    """Exchange a signed RS256 JWT assertion for a short-lived Google OAuth2 access token."""
    token_uri = str(creds.get("token_uri") or _DEFAULT_TOKEN_URI).strip()
    client_email = str(creds["client_email"]).strip()
    private_key = str(creds["private_key"])
    cache_key = f"{creds['project_id']}:{client_email}"

    with _TOKEN_LOCK:
        now = time.time()
        if (
            _TOKEN_CACHE["cache_key"] == cache_key
            and _TOKEN_CACHE["access_token"]
            and float(_TOKEN_CACHE["expires_at"]) - 60.0 > now
        ):
            return str(_TOKEN_CACHE["access_token"])

        iat = int(now)
        assertion = jwt.encode(
            {
                "iss": client_email,
                "scope": _FCM_SCOPE,
                "aud": token_uri,
                "iat": iat,
                "exp": iat + 3600,
            },
            private_key,
            algorithm="RS256",
        )
        form_bytes = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("utf-8")

        status, body_text = _http_post_bytes(
            token_uri,
            form_bytes,
            {"Content-Type": "application/x-www-form-urlencoded"},
            timeout=10,
        )
        if status != 200:
            logger.warning("Google OAuth2 token exchange failed (%s): %s", status, body_text[:300])
            return None

        payload = json.loads(body_text or "{}")
        access_token = str(payload.get("access_token") or "").strip()
        if not access_token:
            return None
        expires_in = int(payload.get("expires_in") or 3600)
        _TOKEN_CACHE["cache_key"] = cache_key
        _TOKEN_CACHE["access_token"] = access_token
        _TOKEN_CACHE["expires_at"] = now + max(120, expires_in)
        return access_token


def is_fcm_configured() -> bool:
    """Return True when valid Firebase service account credentials are available."""
    return _load_service_account() is not None


def _build_fcm_v1_payload(
    *,
    token: str | None = None,
    topic: str | None = None,
    title: str,
    body: str,
    data: dict[str, str],
) -> dict[str, Any]:
    """Construct an FCM HTTP v1 message payload matching SHANZA mobile notification settings."""
    message: dict[str, Any] = {
        "notification": {"title": title, "body": body},
        "data": data,
        "android": {
            "priority": "HIGH",
            "ttl": "86400s",
            "notification": {
                "channel_id": _ANDROID_CHANNEL_ID,
                "sound": "default",
                "default_sound": True,
                "default_vibrate_timings": True,
                "notification_priority": "PRIORITY_MAX",
                "visibility": "PUBLIC",
            },
        },
        "apns": {
            "headers": {
                "apns-priority": "10",
                "apns-push-type": "alert",
            },
            "payload": {
                "aps": {
                    "alert": {"title": title, "body": body},
                    "sound": "default",
                    "badge": 1,
                },
            },
        },
    }
    if topic:
        message["topic"] = topic
    elif token:
        message["token"] = token
    return {"message": message}


def _is_invalid_token_error(status_code: int, raw_body: str) -> bool:
    """Return True when FCM HTTP v1 indicates a stale or malformed registration token."""
    if status_code == 404 or "UNREGISTERED" in raw_body or "registration-token-not-registered" in raw_body:
        return True
    try:
        err = json.loads(raw_body).get("error") or {}
        err_msg = str(err.get("message") or "").lower()
        for detail in err.get("details") or []:
            code = str(detail.get("errorCode") or "").upper()
            if code == "UNREGISTERED":
                return True
            if code == "INVALID_ARGUMENT" and "registration token" in err_msg:
                return True
        if str(err.get("status") or "").upper() == "INVALID_ARGUMENT" and "registration token" in err_msg:
            return True
    except Exception:
        pass
    return False


def send_push_to_users(
    user_ids: list[str],
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Send FCM HTTP v1 push notifications to active device_tokens for the given users.

    Gracefully returns 0 if Firebase service account credentials are not configured.
    """
    clean_ids = [str(uid) for uid in user_ids if uid]
    if not clean_ids:
        return 0

    creds = _load_service_account()
    if creds is None:
        return 0

    try:
        rows = db.query(
            """
            SELECT token
            FROM public.device_tokens
            WHERE user_id = ANY(%s::uuid[]) AND is_active = true
            """,
            (clean_ids,),
        )
    except Exception as exc:
        logger.debug("Unable to query device_tokens: %s", exc)
        return 0

    tokens = [str(r["token"]) for r in rows if r.get("token")]
    if not tokens:
        return 0

    try:
        access_token = _get_access_token(creds)
        if not access_token:
            return 0

        send_url = _FCM_SEND_URL_TEMPLATE.format(project_id=str(creds["project_id"]).strip())
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=utf-8",
        }
        str_data = {str(k): str(v) for k, v in (data or {}).items() if v is not None}

        def _send_one(device_token: str) -> tuple[str, int, str]:
            payload = _build_fcm_v1_payload(token=device_token, title=title, body=body, data=str_data)
            status, resp_body = _http_post_bytes(
                send_url,
                json.dumps(payload).encode("utf-8"),
                headers,
                timeout=10,
            )
            return device_token, status, resp_body

        total_success = 0
        invalid_tokens: list[str] = []
        results: list[tuple[str, int, str]] = []
        if len(tokens) == 1:
            results.append(_send_one(tokens[0]))
        else:
            with ThreadPoolExecutor(max_workers=min(8, len(tokens))) as executor:
                futures = [executor.submit(_send_one, tok) for tok in tokens]
                for fut in as_completed(futures):
                    results.append(fut.result())

        for device_token, status, resp_body in results:
            if 200 <= status < 300:
                total_success += 1
            elif _is_invalid_token_error(status, resp_body):
                invalid_tokens.append(device_token)
            else:
                logger.warning("FCM HTTP v1 send error (%s): %s", status, resp_body[:200])

        if invalid_tokens:
            db.execute(
                "UPDATE public.device_tokens SET is_active = false WHERE token = ANY(%s)",
                (invalid_tokens,),
            )
        return total_success
    except Exception as exc:
        logger.warning("FCM send failed: %s", exc)
        return 0


def send_push_to_topic(
    topic: str,
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> bool:
    """Broadcast push notification in O(1) single HTTP request to unlimited subscribers via FCM Topic."""
    clean_topic = (topic or "").strip().removeprefix("/topics/")
    if not clean_topic:
        return False
    creds = _load_service_account()
    if creds is None:
        return False
    try:
        access_token = _get_access_token(creds)
        if not access_token:
            return False
        send_url = _FCM_SEND_URL_TEMPLATE.format(project_id=str(creds["project_id"]).strip())
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=utf-8",
        }
        str_data = {str(k): str(v) for k, v in (data or {}).items() if v is not None}
        payload = _build_fcm_v1_payload(topic=clean_topic, title=title, body=body, data=str_data)
        status, resp_body = _http_post_bytes(
            send_url,
            json.dumps(payload).encode("utf-8"),
            headers,
            timeout=10,
        )
        if 200 <= status < 300:
            return True
        logger.warning("FCM topic (%s) send error (%s): %s", clean_topic, status, resp_body[:200])
        return False
    except Exception as exc:
        logger.warning("FCM topic send failed: %s", exc)
        return False
