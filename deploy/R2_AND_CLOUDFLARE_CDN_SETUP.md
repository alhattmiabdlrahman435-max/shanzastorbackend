# دليل تفعيل Cloudflare R2 (10 GB مجاناً) + Cloudflare CDN بدون بطاقة ائتمان

هذا الدليل يربط متجر **SHANZA (TStore)** ببنية:
- **Neon PostgreSQL Free (512 MB)**: لحسابات العملاء (`10,000+`) والطلبات والمخزون فقط.
- **Cloudflare R2 Free (10 GB / 0$ رسوم نقل بيانات)**: لتخزين حتى `~50,000` صورة مضغوطة بصيغة `WebP`.
- **Edge CDN (`s-maxage`)**: لمنع وصول زيارات التصفح المتكررة إلى خادم Vercel/Neon.

---

## الخطوة 1: إنشاء Bucket مجاني في Cloudflare R2 (بدون بطاقة)
1. أنشئ حساباً مجانياً في Cloudflare Dashboard.
2. ادخل إلى **R2 Object Storage** ← **Create bucket** وسمّه: `shanza-media`.
3. من **Manage R2 API Tokens** ← **Create API token**:
   - الصلاحيات: `Object Read & Write` على `shanza-media`.
   - انسخ: `Account ID`، و`Access Key ID`، و`Secret Access Key`.
4. (اختياري) من إعدادات الـ Bucket ← **Settings → Public Development URL (`r2.dev`)** فعّل الرابط العام `https://pub-xxxx.r2.dev`.

---

## الخطوة 2: ضبط المتغيرات في Vercel (مشروع الخادم)
أضف المتغيرات التالية في **Vercel → Project Settings → Environment Variables**:

```env
MEDIA_STORAGE_BACKEND=r2
R2_ACCOUNT_ID=<Account_ID>
R2_BUCKET=shanza-media
R2_ACCESS_KEY_ID=<Access_Key_ID>
R2_SECRET_ACCESS_KEY=<Secret_Access_Key>
R2_PUBLIC_BASE_URL=https://pub-xxxxxxxxxxxxxxxx.r2.dev
MEDIA_WEBP_OPTIMIZE=true
```

> **ملاحظة**: بمجرد ضبط هذه المتغيرات وإعادة نشر Vercel، كل صورة جديدة تُرفع من لوحة التحكم أو التطبيق تُضغط تلقائياً وتُرفع مباشرة إلى R2 بترويسة `Cache-Control: public, max-age=31536000, immutable` (وإيصالات التحويل تبقى محمية بتوقيع رقمي مؤقت `s3-private://`).

---

## الخطوة 3: نقل الصور القديمة من Neon (512 MB) إلى R2 دون توقف
من مجلد `dashboard` (بعد وضع متغيرات `DATABASE_URL` و`R2_*` في `.env` أو البيئة):

```bash
# 1. معاينة عدد الصور والحجم الموفّر (تجربة بدون تعديل)
.venv/bin/python deploy/migrate_media_to_r2.py --dry-run

# 2. تنفيذ النقل إلى R2 وتحديث روابط قاعدة البيانات مع ضغط WebP وتحرير مساحة Neon:
.venv/bin/python deploy/migrate_media_to_r2.py --prune-pg-media
```

---

## الخطوة 4 (موصى به جداً): نشر Cloudflare CDN Worker المجاني
ملف `deploy/cloudflare-cdn-worker/worker.js` يعمل كطبقة Edge أمام `shanzastorbackend.vercel.app` (100,000 طلب يومياً مجاناً، بدون بطاقة):

```bash
cd deploy/cloudflare-cdn-worker
npx wrangler login
npx wrangler deploy
```

بعد النشر ستحصل على رابط مجاني مثل:
`https://shanza-cdn.<subdomain>.workers.dev`

- يمكن تمريره لتطبيق Flutter عند بناء الإنتاج:
  ```bash
  flutter build appbundle --flavor production --dart-define=API_BASE_URL=https://shanza-cdn.<subdomain>.workers.dev
  ```
- ويمكن التحقق من عمله عبر زيارة `/cdn-health` أو فحص ترويسة `X-Shanza-Edge: HIT / STALE / MISS` و `R2-CACHE-HIT`.
