---
title: SHANZA Store API
emoji: 🛍️
colorFrom: yellow
colorTo: gray
sdk: docker
app_port: 8001
---

# SHANZA (TStore) — لوحة التحكم الإدارية (Python FastAPI + PostgreSQL)

لوحة تحكم إدارية متكاملة لمتجر **SHANZA (TStore)** مبنية بـ **Python (FastAPI)** و **PostgreSQL** مع واجهة عربية أصيلة (`RTL` كافتراضي + دعم `EN / LTR`)، مصممة وفق وثيقة تحليل المتطلبات (**SRS**) ومخطط قاعدة البيانات (**ERD**).

---

## البنية الهندسية للمشروع

```text
dashboard/
├── server.py                  # نقطة تشغيل FastAPI الرئيسية
├── run_dashboard.sh           # سكربت التشغيل المحلي
├── requirements.txt           # الاعتماديات (FastAPI, psycopg3, bcrypt, PyJWT, pytest)
├── .env.example               # نموذج متغيرات البيئة (DATABASE_URL و AUTH_SECRET)
├── backend/
│   ├── config.py              # الإعدادات، الأدوار، مصفوفة RBAC، وآلة حالات الطلب
│   ├── db.py                  # طبقة PostgreSQL (psycopg_pool) + بوابة Supabase الاختيارية
│   ├── security.py            # تشفير كلمات المرور، JWT، Cookies، وحماية المسارات (RBAC)
│   ├── helpers.py             # التسلسل JSON والترقيم Pagination
│   └── routers/
│       ├── auth.py            # تسجيل الدخول، الملف الشخصي، وإدارة الطاقم
│       ├── dashboard.py       # المؤشرات KPIs والرسوم البيانية وتنبيهات المخزون
│       ├── catalog.py         # التصنيفات، الماركات، المنتجات، المتغيرات، ودفتر المخزون
│       ├── orders.py          # الطلبات، State Machine، الطلب اليدوي/واتساب، والمندوب
│       ├── payments.py        # مراجعة الحوالات اليمنية وحسابات الدفع
│       ├── shipping.py        # مناطق الشحن للمحافظات الـ 21 ومديرياتها
│       ├── marketing.py       # البانرات، الكوبونات + تقارير الاستخدام، والعروض الخاطفة
│       ├── customers.py       # العملاء 360° والحظر
│       ├── reviews.py         # التقييمات ورد المتجر والإخفاء
│       ├── support.py         # صندوق الدعم المباشر والقوالب الجاهزة
│       ├── notifications.py   # حملات الإشعارات الجماعية والموجهة
│       └── settings.py        # إعدادات المتجر، سجل التدقيق، فحص النظام، ورفع الصور
├── sql/
│   ├── README.md
│   ├── 00_standalone_postgres_init.sql
│   ├── 01_incremental_migration.sql
│   ├── 02_rpcs_and_triggers.sql
│   ├── 03_rls_and_storage.sql
│   └── 04_seed_yemen_and_admin.sql
├── static/js/
│   ├── i18n.js                # القاموس ثنائي اللغة والعملة (ر.ي / YER) والمحافظات الـ 21
│   └── app.js                 # وحدة تحكم Alpine.js لجميع الوحدات الـ 15
├── templates/index.html       # واجهة لوحة التحكم والفاتورة القابلة للطباعة
└── tests/test_dashboard.py    # اختبارات pytest للـ API والـ RBAC ومطابقة SQL
```

---

## خطوات التشغيل

### 1) إعداد قاعدة بيانات PostgreSQL محلياً
راجع التعليمات التفصيلية في [sql/README.md](sql/README.md):
- لقاعدة PostgreSQL جديدة مستقلة: شغّل `00` ثم `01` إلى `04`.
- لترقية قاعدة بيانات Supabase/TStore حالية دون مسح البيانات: شغّل `01` إلى `04`.

### 2) ضبط ملف `.env`
انسخ القيم من `.env.example` إلى `.env` واضبط:
```env
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/shanza_store
AUTH_SECRET=your-long-random-secret-key
```

### 3) تشغيل لوحة التحكم والاختبارات
```bash
cd dashboard
./run_dashboard.sh
```
ثم افتح المتصفح على: `http://localhost:8001`

لتشغيل الاختبارات الآلية:
```bash
.venv/bin/python -m pytest -v
```
