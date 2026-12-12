# ملفات قاعدة بيانات PostgreSQL — لوحة تحكم SHANZA (TStore)

تم توليد هذه الملفات محلياً (دون تعديل قاعدة بيانات Supabase الحية) وتعمل على كل من:
1. **PostgreSQL المستقلة** (محلية أو خادم خاص / Docker / VPS)
2. **Supabase PostgreSQL** (ترحيل تزايدي آمن دون حذف البيانات الحالية)

## ترتيب التنفيذ

### الخيار أ: قاعدة بيانات PostgreSQL جديدة ومستقلة
نفّذ الملفات بالترتيب التالي:
```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/00_standalone_postgres_init.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/01_incremental_migration.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/02_rpcs_and_triggers.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/03_rls_and_storage.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f sql/04_seed_yemen_and_admin.sql
```

### الخيار ب: الترحيل التزايدي على قاعدة بيانات Supabase / TStore الحالية
> **تنبيه:** لا تشغّل `00_standalone_postgres_init.sql` على مشروع Supabase لأن مخطط `auth` والجداول الأساسية موجودة مسبقاً.

نفّذ الملفات من `01` إلى `04` بالترتيب:
1. `sql/01_incremental_migration.sql` — توسعة الجداول، إصلاح المفاتيح الأجنبية نحو `public.profiles(id)`، وإنشاء الجداول الجديدة.
2. `sql/02_rpcs_and_triggers.sql` — دوال RPC المخزنة (`create_order_atomic`, `update_order_status`, `verify_order_payment`, `adjust_inventory`, `validate_coupon`, `get_dashboard_metrics`, `is_staff`, `has_role`) والـ Triggers.
3. `sql/03_rls_and_storage.sql` — سياسات RLS المبنية على مصفوفة الصلاحيات (RBAC) وتوحيد Storage Buckets.
4. `sql/04_seed_yemen_and_admin.sql` — ترقية `admin@tstore.com` إلى `super_admin`، وتعبئة المحافظات الـ 21 (`shipping_zones`) وحسابات الدفع اليمنية (`payment_accounts`) وإعدادات المتجر (`store_settings`) والبيانات التجريبية الآمنة.

### إنشاء حساب مدير جديد في PostgreSQL المستقلة
تستخدم الدالة `crypt('password', gen_salt('bf'))` عبر ملحق `pgcrypto` داخل `auth.users`، ويمكنك أيضاً إنشاء الموظفين مباشرة من تبويب **إدارة الطاقم والأدوار** داخل لوحة التحكم بصلاحية `super_admin`.
