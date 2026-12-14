# SHANZA Free Self-Hosted WhatsApp OTP Bridge (Baileys)

جسر مجاني 100% (`$0` لكل رسالة) لإرسال رموز التحقق (OTP) تلقائياً عبر رقم واتساب المتجر دون رسوم Twilio أو Meta Business.

> **ملاحظة مهمة:** خادم لوحة التحكم على Vercel يعمل كـ Serverless ولا يستطيع إبقاء اتصال WebSocket دائم مع واتساب. لذلك يجب تشغيل هذا الجسر على جهاز دائم الاتصال (خادم/VPS أو Render/Railway/Fly.io أو جهازك المحلي مع نفق HTTPS أثناء التطوير).

## 1) التشغيل محلياً (مباشرة عبر Node.js)

```bash
cd /Users/abdurahmanal-hattami/tecommers/dashboard/deploy/whatsapp-bridge
npm install
WHATSAPP_GATEWAY_TOKEN="اختر-رمز-حماية-قوي" PORT=3001 npm start
```

- افتح في المتصفح: `http://localhost:3001/qr?token=اختر-رمز-حماية-قوي` (أو امسح رمز QR الظاهر في التيرمنال).
- من تطبيق واتساب في جوال المتجر: **الأجهزة المرتبطة (Linked Devices) ← ربط جهاز (Link a device)**.
- افحص الحالة:

```bash
curl -sS http://localhost:3001/health
```

## 2) ربط الجسر مع السيرفر (Vercel أو المحلي)

من **لوحة تحكم SHANZA ← الإعدادات ← إعدادات المتجر ← قنوات OTP المجانية**:
- **رابط بوابة واتساب**:
  - إذا كان الخادم والجسر على نفس الجهاز: `http://127.0.0.1:3001`
  - إذا كان الخادم على Vercel (`https://shanzastorbackend.vercel.app`): ضع رابط HTTPS العام للجسر (سواء نفق مثل `cloudflared tunnel --url http://localhost:3001` للتجربة، أو رابط خادم دائم مثل Railway / Render / VPS).
- **رمز الحماية (Token)**: نفس قيمة `WHATSAPP_GATEWAY_TOKEN`.
- **رمز الدولة الافتراضي**: `967`.
- اضغط **حفظ إعدادات OTP** ثم **إرسال OTP تجريبي** للتأكد من وصول الرسالة خلال ثوانٍ.

## 3) النقاط البرمجية (Endpoints)

- `GET /health` — حالة الجسر واتصال واتساب (`whatsapp_ready`, `needs_qr`, `connected_jid`).
- `GET /qr?token=...` — صفحة ويب تعرض رمز QR محدثاً تلقائياً للمسح من أي متصفح.
- `POST /send-otp` — إرسال رسالة OTP (`Authorization: Bearer <token>` أو `X-Api-Key: <token>`).
- `POST /logout` — تسجيل الخروج ومسح مجلد الجلسة لإعادة ربط رقم جديد.
