"""Central configuration, RBAC matrix, and domain constants for SHANZA Admin."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

STAFF_ROLES: tuple[str, ...] = (
    "super_admin",
    "store_manager",
    "order_operator",
    "warehouse_staff",
    "support_agent",
)

ALL_ROLES: tuple[str, ...] = ("customer", *STAFF_ROLES)

ROLE_LABELS: dict[str, dict[str, str]] = {
    "super_admin": {"ar": "مدير النظام العام", "en": "Super Admin"},
    "store_manager": {"ar": "مدير المتجر", "en": "Store Manager"},
    "order_operator": {"ar": "منسق الطلبات والمدفوعات", "en": "Order Operator"},
    "warehouse_staff": {"ar": "أمين المستودع", "en": "Warehouse Staff"},
    "support_agent": {"ar": "موظف خدمة العملاء", "en": "Support Agent"},
    "customer": {"ar": "عميل", "en": "Customer"},
}

# Exact Order State Machine transitions (SRS FR-ORD-03)
ORDER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("confirmed", "cancelled"),
    "confirmed": ("processing", "cancelled"),
    "processing": ("shipped", "cancelled"),
    "shipped": ("delivered", "refunded"),
    "delivered": ("refunded",),
    "cancelled": (),
    "refunded": (),
}

ORDER_STATUSES: tuple[str, ...] = tuple(ORDER_TRANSITIONS.keys())
PAYMENT_STATUSES: tuple[str, ...] = (
    "pending",
    "awaiting_verification",
    "paid",
    "failed",
    "refunded",
)
ORDER_SOURCES: tuple[str, ...] = ("app", "whatsapp", "admin_manual")
INVENTORY_REASONS: tuple[str, ...] = (
    "restock",
    "adjustment",
    "damage",
    "return",
    "initial",
    "order_placed",
    "order_cancelled",
    "order_refunded",
)

# Role-Based Access Control Matrix (SRS Section 2.2)
RBAC_PERMISSIONS: dict[str, tuple[str, ...]] = {
    "dashboard.read": STAFF_ROLES,
    "dashboard.profit": ("super_admin", "store_manager"),
    "staff.read": ("super_admin", "store_manager"),
    "staff.manage": ("super_admin",),
    "catalog.read": STAFF_ROLES,
    "catalog.write": ("super_admin", "store_manager"),
    "inventory.read": ("super_admin", "store_manager", "order_operator", "warehouse_staff"),
    "inventory.write": ("super_admin", "store_manager", "warehouse_staff"),
    "orders.read": STAFF_ROLES,
    "orders.create": ("super_admin", "store_manager", "order_operator"),
    "orders.update_status": ("super_admin", "store_manager", "order_operator", "warehouse_staff"),
    "orders.update_notes": STAFF_ROLES,
    "orders.delete": ("super_admin",),
    "payments.read": STAFF_ROLES,
    "payments.verify": ("super_admin", "store_manager", "order_operator"),
    "payments.accounts_write": ("super_admin", "store_manager"),
    "shipping.read": STAFF_ROLES,
    "shipping.write": ("super_admin", "store_manager"),
    "marketing.read": ("super_admin", "store_manager", "order_operator", "support_agent"),
    "marketing.write": ("super_admin", "store_manager"),
    "customers.read": ("super_admin", "store_manager", "order_operator", "support_agent"),
    "customers.block": ("super_admin", "store_manager"),
    "reviews.read": ("super_admin", "store_manager", "order_operator", "support_agent"),
    "reviews.reply": ("super_admin", "store_manager", "support_agent"),
    "reviews.delete": ("super_admin", "store_manager"),
    "support.read": ("super_admin", "store_manager", "order_operator", "support_agent"),
    "support.write": ("super_admin", "store_manager", "support_agent"),
    "notifications.read": ("super_admin", "store_manager", "support_agent"),
    "notifications.broadcast": ("super_admin", "store_manager"),
    "notifications.single": ("super_admin", "store_manager", "order_operator", "support_agent"),
    "settings.read": STAFF_ROLES,
    "settings.write": ("super_admin", "store_manager"),
    "audit.read": ("super_admin", "store_manager"),
}


DEFAULT_DEV_AUTH_SECRET = "shanza-dev-secret-change-in-production-2026"


@dataclass(frozen=True)
class Settings:
    app_env: str
    database_url: str
    auth_secret: str
    auth_token_ttl_hours: int
    mobile_access_token_ttl_hours: int
    refresh_token_ttl_days: int
    cookie_secure: bool
    cors_origins: tuple[str, ...]
    trusted_hosts: tuple[str, ...]
    supabase_url: str
    supabase_service_role_key: str
    supabase_storage_enabled: bool
    media_storage_backend: str
    uploads_dir: Path
    private_uploads_dir: Path
    templates_dir: Path
    static_dir: Path

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def db_mode(self) -> str:
        if self.database_url:
            return "postgres"
        return "unconfigured"


def _parse_csv(raw: str, default: tuple[str, ...]) -> tuple[str, ...]:
    items = tuple(part.strip() for part in raw.split(",") if part.strip())
    return items or default


def _safe_writable_dir(preferred: Path, fallback_name: str) -> Path:
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred
    except OSError:
        import tempfile

        tmp_dir = Path(tempfile.gettempdir()) / fallback_name
        tmp_dir.mkdir(parents=True, exist_ok=True)
        return tmp_dir


def load_settings() -> Settings:
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    uploads_dir = _safe_writable_dir(BASE_DIR / "static" / "uploads", "shanza_uploads")
    private_uploads_dir = _safe_writable_dir(BASE_DIR / "private_uploads", "shanza_private_uploads")

    auth_secret = os.getenv("AUTH_SECRET", DEFAULT_DEV_AUTH_SECRET).strip()
    if app_env == "production" and (
        not auth_secret or auth_secret == DEFAULT_DEV_AUTH_SECRET or len(auth_secret) < 32
    ):
        raise RuntimeError(
            "AUTH_SECRET must be explicitly set to a strong >=32-character secret in production (APP_ENV=production)."
        )

    cookie_secure_env = os.getenv("COOKIE_SECURE", "").strip().lower()
    cookie_secure = (
        cookie_secure_env == "true" if cookie_secure_env else (app_env == "production")
    )

    default_origins = (
        "http://localhost:8001",
        "http://127.0.0.1:8001",
    )
    cors_origins_list = list(_parse_csv(os.getenv("CORS_ORIGINS", ""), default_origins))
    trusted_hosts_list = list(_parse_csv(os.getenv("TRUSTED_HOSTS", ""), ()))

    # Automatically recognize free PaaS hostnames (Render, Koyeb, Railway, Fly.io, Hugging Face, Vercel)
    paas_hosts: list[str] = []
    for env_key in (
        "RENDER_EXTERNAL_HOSTNAME",
        "KOYEB_PUBLIC_DOMAIN",
        "RAILWAY_PUBLIC_DOMAIN",
        "SPACE_HOST",
        "VERCEL_URL",
        "VERCEL_PROJECT_PRODUCTION_URL",
        "VERCEL_BRANCH_URL",
    ):
        val = os.getenv(env_key, "").strip().removeprefix("https://").removeprefix("http://").strip("/")
        if val:
            paas_hosts.append(val)
    fly_app = os.getenv("FLY_APP_NAME", "").strip()
    if fly_app:
        paas_hosts.append(f"{fly_app}.fly.dev")

    for host in paas_hosts:
        https_origin = f"https://{host}"
        if https_origin not in cors_origins_list:
            cors_origins_list.append(https_origin)
        if trusted_hosts_list and host not in trusted_hosts_list:
            trusted_hosts_list.append(host)

    if trusted_hosts_list:
        for local_host in ("127.0.0.1", "localhost"):
            if local_host not in trusted_hosts_list:
                trusted_hosts_list.append(local_host)

    supabase_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    supabase_service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    storage_flag = os.getenv("SUPABASE_STORAGE_ENABLED", "").strip().lower()
    if storage_flag in ("false", "0", "no"):
        supabase_storage_enabled = False
    else:
        supabase_storage_enabled = bool(supabase_url and supabase_service_role_key)

    database_url = os.getenv("DATABASE_URL", "").strip()
    media_backend_raw = os.getenv("MEDIA_STORAGE_BACKEND", "auto").strip().lower()
    if media_backend_raw in ("postgres", "local", "supabase"):
        media_storage_backend = media_backend_raw
    elif supabase_storage_enabled:
        media_storage_backend = "supabase"
    elif app_env == "production" and database_url:
        media_storage_backend = "postgres"
    else:
        media_storage_backend = "local"

    return Settings(
        app_env=app_env,
        database_url=database_url,
        auth_secret=auth_secret,
        auth_token_ttl_hours=int(os.getenv("AUTH_TOKEN_TTL_HOURS", "24")),
        mobile_access_token_ttl_hours=int(os.getenv("MOBILE_ACCESS_TOKEN_TTL_HOURS", "12")),
        refresh_token_ttl_days=int(os.getenv("REFRESH_TOKEN_TTL_DAYS", "30")),
        cookie_secure=cookie_secure,
        cors_origins=tuple(cors_origins_list),
        trusted_hosts=tuple(trusted_hosts_list),
        supabase_url=supabase_url,
        supabase_service_role_key=supabase_service_role_key,
        supabase_storage_enabled=supabase_storage_enabled,
        media_storage_backend=media_storage_backend,
        uploads_dir=uploads_dir,
        private_uploads_dir=private_uploads_dir,
        templates_dir=BASE_DIR / "templates",
        static_dir=BASE_DIR / "static",
    )


settings = load_settings()
