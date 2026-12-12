"""Optional Firebase Cloud Messaging (FCM) push dispatcher for mobile devices."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from backend.config import BASE_DIR
from backend.db import db

logger = logging.getLogger("shanza.fcm")


def _parse_firebase_cert_source(raw: str) -> str | dict[str, Any] | None:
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


def _try_get_firebase_app():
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
    try:
        import firebase_admin  # type: ignore
        from firebase_admin import credentials  # type: ignore

        if not firebase_admin._apps:
            cred = credentials.Certificate(cert_source)
            firebase_admin.initialize_app(cred)
        return firebase_admin.get_app()
    except Exception as exc:
        logger.debug("firebase_admin unavailable: %s", exc)
        return None


def send_push_to_users(
    user_ids: list[str],
    *,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Send FCM push notifications to active device_tokens for the given users.

    Gracefully returns 0 if firebase_admin / service account credentials are not configured.
    """
    clean_ids = [str(uid) for uid in user_ids if uid]
    if not clean_ids:
        return 0

    app = _try_get_firebase_app()
    if app is None:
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

    tokens = [r["token"] for r in rows if r.get("token")]
    if not tokens:
        return 0

    try:
        from firebase_admin import messaging  # type: ignore

        str_data = {str(k): str(v) for k, v in (data or {}).items() if v is not None}
        total_success = 0
        invalid_tokens: list[str] = []

        # Chunk sends in batches of 500 (FCM multicast limit) so large broadcasts never drop users
        for start in range(0, len(tokens), 500):
            batch = tokens[start : start + 500]
            msg = messaging.MulticastMessage(
                notification=messaging.Notification(title=title, body=body),
                data=str_data,
                android=messaging.AndroidConfig(
                    priority="high",
                    notification=messaging.AndroidNotification(
                        channel_id="shanza_high_importance_v2",
                        sound="default",
                        default_vibrate_timings=True,
                    ),
                ),
                apns=messaging.APNSConfig(
                    payload=messaging.APNSPayload(
                        aps=messaging.Aps(sound="default"),
                    ),
                ),
                tokens=batch,
            )
            resp = messaging.send_each_for_multicast(msg)
            total_success += resp.success_count
            for idx, send_res in enumerate(resp.responses):
                if not send_res.success:
                    err_str = str(send_res.exception or "")
                    if "registration-token-not-registered" in err_str or "invalid-argument" in err_str:
                        invalid_tokens.append(batch[idx])

        if invalid_tokens:
            db.execute(
                "UPDATE public.device_tokens SET is_active = false WHERE token = ANY(%s)",
                (invalid_tokens,),
            )
        return total_success
    except Exception as exc:
        logger.warning("FCM send failed: %s", exc)
        return 0
