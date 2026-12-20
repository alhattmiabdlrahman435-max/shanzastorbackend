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

ALL_ROLES: tuple[str, ...] = ("customer", "driver", *STAFF_ROLES)

ROLE_LABELS: dict[str, dict[str, str]] = {
    "super_admin": {"ar": "مدير النظام العام", "en": "Super Admin"},
    "store_manager": {"ar": "مدير المتجر", "en": "Store Manager"},
    "order_operator": {"ar": "منسق الطلبات والمدفوعات", "en": "Order Operator"},
    "warehouse_staff": {"ar": "أمين المستودع", "en": "Warehouse Staff"},
    "support_agent": {"ar": "موظف خدمة العملاء", "en": "Support Agent"},
    "driver": {"ar": "كابتن توصيل", "en": "Delivery Captain"},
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

# Safe forward-only transitions permitted for assigned delivery captains.
# Destructive/financial transitions (cancelled, refunded) remain admin-only.
DRIVER_ORDER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("confirmed",),
    "confirmed": ("processing",),
    "processing": ("shipped",),
    "shipped": ("delivered",),
    "delivered": (),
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

# Role-Based Access Control Matrix (SRS Section 2.2 + Per-Page Granular Permissions)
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
    "finance.read": ("super_admin", "store_manager"),
    "finance.write": ("super_admin", "store_manager"),
    "reports.read": STAFF_ROLES,
    "shipping.read": STAFF_ROLES,
    "shipping.write": ("super_admin", "store_manager"),
    "drivers.read": STAFF_ROLES,
    "drivers.write": ("super_admin", "store_manager"),
    "driver_cashboxes.read": STAFF_ROLES,
    "drivers.settle": ("super_admin", "store_manager", "order_operator"),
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

ALL_PERMISSION_KEYS: frozenset[str] = frozenset(RBAC_PERMISSIONS.keys())


def default_permissions_for_role(role: str) -> list[str]:
    return [perm for perm, roles in RBAC_PERMISSIONS.items() if role in roles]


# Structured Per-Page Permission Catalog (Single source of truth for UI & API)
PERMISSION_CATALOG: list[dict] = [
    {
        "page_key": "overview",
        "department_ar": "الرئيسية",
        "department_en": "Home",
        "title_ar": "المؤشرات والتحليلات",
        "title_en": "Overview & KPIs",
        "read_key": "dashboard.read",
        "permissions": [
            {"key": "dashboard.read", "label_ar": "عرض الصفحة والمؤشرات", "label_en": "View Overview", "kind": "read"},
            {"key": "dashboard.profit", "label_ar": "عرض الأرباح والهوامش", "label_en": "View Profits & Margins", "kind": "sensitive"},
        ],
    },
    {
        "page_key": "orders",
        "department_ar": "الطلبات",
        "department_en": "Orders",
        "title_ar": "الطلبات وسير العمل",
        "title_en": "Orders & Workflow",
        "read_key": "orders.read",
        "permissions": [
            {"key": "orders.read", "label_ar": "عرض الطلبات", "label_en": "View Orders", "kind": "read"},
            {"key": "orders.create", "label_ar": "إنشاء طلب يدوي", "label_en": "Create Manual Order", "kind": "write"},
            {"key": "orders.update_status", "label_ar": "تغيير الحالة وتعيين مندوب", "label_en": "Update Status & Assign Driver", "kind": "write"},
            {"key": "orders.update_notes", "label_ar": "تعديل الملاحظات", "label_en": "Update Notes", "kind": "write"},
            {"key": "orders.delete", "label_ar": "حذف الطلبات", "label_en": "Delete Orders", "kind": "danger"},
        ],
    },
    {
        "page_key": "shipping",
        "department_ar": "الطلبات",
        "department_en": "Orders",
        "title_ar": "مناطق الشحن اليمنية",
        "title_en": "Yemen Shipping Zones",
        "read_key": "shipping.read",
        "permissions": [
            {"key": "shipping.read", "label_ar": "عرض مناطق الشحن", "label_en": "View Zones", "kind": "read"},
            {"key": "shipping.write", "label_ar": "إضافة وتعديل وحذف المناطق", "label_en": "Manage Zones", "kind": "write"},
        ],
    },
    {
        "page_key": "catalog",
        "department_ar": "المنتجات",
        "department_en": "Catalog",
        "title_ar": "المنتجات والتصنيفات والماركات والموردون",
        "title_en": "Products, Categories, Brands & Suppliers",
        "read_key": "catalog.read",
        "permissions": [
            {"key": "catalog.read", "label_ar": "عرض الكتالوج والموردين", "label_en": "View Catalog & Suppliers", "kind": "read"},
            {"key": "catalog.write", "label_ar": "إضافة وتعديل وحذف المنتجات والأصناف", "label_en": "Manage Catalog & Suppliers", "kind": "write"},
        ],
    },
    {
        "page_key": "inventory",
        "department_ar": "المنتجات",
        "department_en": "Catalog",
        "title_ar": "دفتر حركات المخزون",
        "title_en": "Inventory Ledger",
        "read_key": "inventory.read",
        "permissions": [
            {"key": "inventory.read", "label_ar": "عرض المخزون والنواقص", "label_en": "View Inventory", "kind": "read"},
            {"key": "inventory.write", "label_ar": "تعديل وتسوية الكميات", "label_en": "Adjust Stock", "kind": "write"},
        ],
    },
    {
        "page_key": "finance",
        "department_ar": "المالية والمحاسبة",
        "department_en": "Finance",
        "title_ar": "الإدارة المالية والمحاسبة (القيد المزدوج)",
        "title_en": "Finance & Double-Entry Accounting",
        "read_key": "finance.read",
        "permissions": [
            {"key": "finance.read", "label_ar": "عرض القوائم والخزينة وذمم الموردين", "label_en": "View Finance & Trial Balance", "kind": "read"},
            {"key": "finance.write", "label_ar": "تسجيل وعكس القيود والمصروفات وسداد الموردين", "label_en": "Post/Reverse Journals, Expenses & Payouts", "kind": "sensitive"},
        ],
    },
    {
        "page_key": "payments",
        "department_ar": "المالية والمحاسبة",
        "department_en": "Finance",
        "title_ar": "الحوالات ووسائل الدفع",
        "title_en": "Transfers & Payment Accounts",
        "read_key": "payments.read",
        "permissions": [
            {"key": "payments.read", "label_ar": "عرض الحوالات وحسابات الدفع", "label_en": "View Transfers & Accounts", "kind": "read"},
            {"key": "payments.verify", "label_ar": "اعتماد أو رفض الحوالات", "label_en": "Verify / Reject Transfers", "kind": "write"},
            {"key": "payments.accounts_write", "label_ar": "تعديل الحسابات وسياسة COD", "label_en": "Manage Payment Accounts & Policy", "kind": "sensitive"},
        ],
    },
    {
        "page_key": "reports",
        "department_ar": "المالية والمحاسبة",
        "department_en": "Finance",
        "title_ar": "التقارير الشاملة",
        "title_en": "Comprehensive Reports",
        "read_key": "reports.read",
        "permissions": [
            {"key": "reports.read", "label_ar": "عرض وطباعة وتصدير التقارير", "label_en": "View, Print & Export Reports", "kind": "read"},
        ],
    },
    {
        "page_key": "drivers",
        "department_ar": "الكباتن والتوصيل",
        "department_en": "Captains",
        "title_ar": "إدارة المناديب (الكباتن)",
        "title_en": "Drivers Directory",
        "read_key": "drivers.read",
        "permissions": [
            {"key": "drivers.read", "label_ar": "عرض دليل المناديب", "label_en": "View Drivers", "kind": "read"},
            {"key": "drivers.write", "label_ar": "إضافة وتعديل وحذف المناديب والعمولة", "label_en": "Manage Drivers & Split", "kind": "write"},
        ],
    },
    {
        "page_key": "driver_cashboxes",
        "department_ar": "الكباتن والتوصيل",
        "department_en": "Captains",
        "title_ar": "إدارة الصناديق والتصفيات",
        "title_en": "Driver Cashboxes & Settlements",
        "read_key": "driver_cashboxes.read",
        "permissions": [
            {"key": "driver_cashboxes.read", "label_ar": "عرض الصناديق وكشوف الحساب", "label_en": "View Cashboxes & Statements", "kind": "read"},
            {"key": "drivers.settle", "label_ar": "تسجيل التسديد والصرف والتصفية وعكس القيد", "label_en": "Remit, Payout, Settle & Reverse", "kind": "sensitive"},
        ],
    },
    {
        "page_key": "marketing",
        "department_ar": "التسويق والإشعارات",
        "department_en": "Marketing",
        "title_ar": "البانرات والكوبونات والعروض والرسائل",
        "title_en": "Banners, Coupons, Flash Sales & In-App",
        "read_key": "marketing.read",
        "permissions": [
            {"key": "marketing.read", "label_ar": "عرض الحملات والعروض", "label_en": "View Marketing", "kind": "read"},
            {"key": "marketing.write", "label_ar": "إنشاء وتعديل وحذف العروض", "label_en": "Manage Marketing", "kind": "write"},
        ],
    },
    {
        "page_key": "notifications",
        "department_ar": "التسويق والإشعارات",
        "department_en": "Marketing",
        "title_ar": "حملات الإشعارات",
        "title_en": "Push Notifications",
        "read_key": "notifications.read",
        "permissions": [
            {"key": "notifications.read", "label_ar": "عرض سجل الإشعارات", "label_en": "View Campaigns", "kind": "read"},
            {"key": "notifications.single", "label_ar": "إرسال إشعار لعميل محدد", "label_en": "Send Single Notification", "kind": "write"},
            {"key": "notifications.broadcast", "label_ar": "إرسال إشعار جماعي للكل/محافظة", "label_en": "Broadcast to All / Governorate", "kind": "sensitive"},
        ],
    },
    {
        "page_key": "customers",
        "department_ar": "العملاء والـ CRM",
        "department_en": "CRM",
        "title_ar": "بيانات العملاء (CRM)",
        "title_en": "Customers CRM",
        "read_key": "customers.read",
        "permissions": [
            {"key": "customers.read", "label_ar": "عرض بيانات وطلبات العملاء", "label_en": "View Customers", "kind": "read"},
            {"key": "customers.block", "label_ar": "حظر وفك حظر العملاء", "label_en": "Block / Unblock Customers", "kind": "danger"},
        ],
    },
    {
        "page_key": "reviews",
        "department_ar": "العملاء والـ CRM",
        "department_en": "CRM",
        "title_ar": "التقييمات والردود",
        "title_en": "Reviews & Replies",
        "read_key": "reviews.read",
        "permissions": [
            {"key": "reviews.read", "label_ar": "عرض التقييمات", "label_en": "View Reviews", "kind": "read"},
            {"key": "reviews.reply", "label_ar": "الرد وإخفاء/اعتماد التقييمات", "label_en": "Reply & Moderate", "kind": "write"},
            {"key": "reviews.delete", "label_ar": "حذف التقييمات", "label_en": "Delete Reviews", "kind": "danger"},
        ],
    },
    {
        "page_key": "support",
        "department_ar": "العملاء والـ CRM",
        "department_en": "CRM",
        "title_ar": "صندوق الدعم المباشر",
        "title_en": "Live Support Inbox",
        "read_key": "support.read",
        "permissions": [
            {"key": "support.read", "label_ar": "عرض محادثات الدعم", "label_en": "View Support Tickets", "kind": "read"},
            {"key": "support.write", "label_ar": "الرد وإدارة المحادثات", "label_en": "Reply & Manage Tickets", "kind": "write"},
        ],
    },
    {
        "page_key": "settings",
        "department_ar": "الإدارة والنظام",
        "department_en": "System",
        "title_ar": "الإعدادات والطاقم وسجل التدقيق",
        "title_en": "Settings, Staff RBAC & Audit Logs",
        "read_key": "settings.read",
        "permissions": [
            {"key": "settings.read", "label_ar": "عرض إعدادات المتجر والنظام", "label_en": "View Settings & Health", "kind": "read"},
            {"key": "settings.write", "label_ar": "تعديل الإعدادات والـ OTP والكاش", "label_en": "Edit Settings & Cache", "kind": "sensitive"},
            {"key": "staff.read", "label_ar": "عرض مستخدمي لوحة التحكم", "label_en": "View Staff Accounts", "kind": "read"},
            {"key": "staff.manage", "label_ar": "إضافة وتعديل وحظر المستخدمين وصلاحياتهم", "label_en": "Manage Staff & Permissions", "kind": "danger"},
            {"key": "audit.read", "label_ar": "عرض سجل التدقيق الأمني", "label_en": "View Audit Logs", "kind": "read"},
        ],
    },
]


DEFAULT_DEV_AUTH_SECRET = "shanza-dev-secret-change-in-production-2026"


@dataclass(frozen=True)
class Settings:
    app_env: str
    is_serverless: bool
    database_url: str
    db_pool_min: int
    db_pool_max: int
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
    s3_endpoint_url: str
    s3_bucket: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_region: str
    s3_public_base_url: str
    s3_storage_enabled: bool
    cloudinary_cloud_name: str
    cloudinary_api_key: str
    cloudinary_api_secret: str
    cloudinary_storage_enabled: bool
    media_storage_backend: str
    media_webp_optimize: bool
    cdn_base_url: str
    cloudflare_zone_id: str
    cloudflare_api_token: str
    cloudflare_purge_enabled: bool
    r2_free_quota_gb: float
    neon_free_quota_mb: float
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
    is_serverless = bool(os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"))
    uploads_dir = _safe_writable_dir(BASE_DIR / "static" / "uploads", "shanza_uploads")
    private_uploads_dir = _safe_writable_dir(BASE_DIR / "private_uploads", "shanza_private_uploads")

    default_pool_max = 3 if is_serverless else 15
    db_pool_min = max(1, int(os.getenv("DB_POOL_MIN", "1")))
    db_pool_max = max(db_pool_min, int(os.getenv("DB_POOL_MAX", str(default_pool_max))))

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

    r2_account_id = os.getenv("R2_ACCOUNT_ID", "").strip()
    s3_endpoint_url = (
        os.getenv("S3_ENDPOINT_URL", "").strip()
        or os.getenv("R2_ENDPOINT_URL", "").strip()
        or (f"https://{r2_account_id}.r2.cloudflarestorage.com" if r2_account_id else "")
    ).rstrip("/")
    s3_bucket = os.getenv("S3_BUCKET", "").strip() or os.getenv("R2_BUCKET", "").strip()
    s3_access_key_id = (
        os.getenv("S3_ACCESS_KEY_ID", "").strip() or os.getenv("R2_ACCESS_KEY_ID", "").strip()
    )
    s3_secret_access_key = (
        os.getenv("S3_SECRET_ACCESS_KEY", "").strip() or os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
    )
    s3_region = os.getenv("S3_REGION", "").strip() or os.getenv("R2_REGION", "").strip() or "auto"
    s3_public_base_url = (
        os.getenv("S3_PUBLIC_BASE_URL", "").strip() or os.getenv("R2_PUBLIC_BASE_URL", "").strip()
    ).rstrip("/")
    s3_storage_enabled = bool(s3_endpoint_url and s3_bucket and s3_access_key_id and s3_secret_access_key)

    cloudinary_cloud_name = os.getenv("CLOUDINARY_CLOUD_NAME", "").strip()
    cloudinary_api_key = os.getenv("CLOUDINARY_API_KEY", "").strip()
    cloudinary_api_secret = os.getenv("CLOUDINARY_API_SECRET", "").strip()
    cloudinary_url_env = os.getenv("CLOUDINARY_URL", "").strip()
    if cloudinary_url_env.startswith("cloudinary://") and not (
        cloudinary_cloud_name and cloudinary_api_key and cloudinary_api_secret
    ):
        from urllib.parse import unquote, urlparse

        parsed_cl = urlparse(cloudinary_url_env)
        cloudinary_cloud_name = cloudinary_cloud_name or (parsed_cl.hostname or "").strip()
        cloudinary_api_key = cloudinary_api_key or unquote(parsed_cl.username or "").strip()
        cloudinary_api_secret = cloudinary_api_secret or unquote(parsed_cl.password or "").strip()
    cloudinary_storage_enabled = bool(cloudinary_cloud_name and cloudinary_api_key and cloudinary_api_secret)

    database_url = os.getenv("DATABASE_URL", "").strip()
    media_backend_raw = os.getenv("MEDIA_STORAGE_BACKEND", "auto").strip().lower()
    if media_backend_raw in ("s3", "r2"):
        media_storage_backend = "s3" if s3_storage_enabled else ("postgres" if database_url else "local")
    elif media_backend_raw == "cloudinary":
        media_storage_backend = "cloudinary" if cloudinary_storage_enabled else ("postgres" if database_url else "local")
    elif media_backend_raw in ("postgres", "local", "supabase"):
        media_storage_backend = media_backend_raw
    elif s3_storage_enabled:
        media_storage_backend = "s3"
    elif cloudinary_storage_enabled:
        media_storage_backend = "cloudinary"
    elif supabase_storage_enabled:
        media_storage_backend = "supabase"
    elif app_env == "production" and database_url:
        media_storage_backend = "postgres"
    else:
        media_storage_backend = "local"

    webp_flag = os.getenv("MEDIA_WEBP_OPTIMIZE", "true").strip().lower()
    media_webp_optimize = webp_flag not in ("false", "0", "no")

    cdn_base_url = (
        os.getenv("CDN_BASE_URL", "").strip().rstrip("/")
        or (f"https://{paas_hosts[0]}" if paas_hosts else "")
    )
    cloudflare_zone_id = os.getenv("CLOUDFLARE_ZONE_ID", "").strip()
    cloudflare_api_token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    cloudflare_purge_enabled = bool(cloudflare_zone_id and cloudflare_api_token and cdn_base_url)

    r2_free_quota_gb = max(1.0, float(os.getenv("R2_FREE_QUOTA_GB", "10.0")))
    neon_free_quota_mb = max(64.0, float(os.getenv("NEON_FREE_QUOTA_MB", "512.0")))

    return Settings(
        app_env=app_env,
        is_serverless=is_serverless,
        database_url=database_url,
        db_pool_min=db_pool_min,
        db_pool_max=db_pool_max,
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
        s3_endpoint_url=s3_endpoint_url,
        s3_bucket=s3_bucket,
        s3_access_key_id=s3_access_key_id,
        s3_secret_access_key=s3_secret_access_key,
        s3_region=s3_region,
        s3_public_base_url=s3_public_base_url,
        s3_storage_enabled=s3_storage_enabled,
        cloudinary_cloud_name=cloudinary_cloud_name,
        cloudinary_api_key=cloudinary_api_key,
        cloudinary_api_secret=cloudinary_api_secret,
        cloudinary_storage_enabled=cloudinary_storage_enabled,
        media_storage_backend=media_storage_backend,
        media_webp_optimize=media_webp_optimize,
        cdn_base_url=cdn_base_url,
        cloudflare_zone_id=cloudflare_zone_id,
        cloudflare_api_token=cloudflare_api_token,
        cloudflare_purge_enabled=cloudflare_purge_enabled,
        r2_free_quota_gb=r2_free_quota_gb,
        neon_free_quota_mb=neon_free_quota_mb,
        uploads_dir=uploads_dir,
        private_uploads_dir=private_uploads_dir,
        templates_dir=BASE_DIR / "templates",
        static_dir=BASE_DIR / "static",
    )


settings = load_settings()
