'use strict';

const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { URL } = require('node:url');
const {
  default: makeWASocket,
  Browsers,
  DisconnectReason,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} = require('@whiskeysockets/baileys');
const QRCode = require('qrcode');
const qrcodeTerminal = require('qrcode-terminal');

const PORT = Number(process.env.PORT || 3001);
const API_TOKEN = String(process.env.WHATSAPP_GATEWAY_TOKEN || '').trim();
const AUTH_DIR = path.resolve(process.env.WA_AUTH_DIR || './auth_info');
const DEFAULT_COUNTRY_CODE = String(process.env.DEFAULT_COUNTRY_CODE || '967').replace(/[^0-9]/g, '') || '967';
const MAX_BODY_BYTES = 64 * 1024;

const silentLogger = {
  level: 'silent',
  fatal() {},
  error() {},
  warn() {},
  info() {},
  debug() {},
  trace() {},
  child() {
    return silentLogger;
  },
};

let sock = null;
let isReady = false;
let latestQr = null;
let connectedJid = null;
let lastError = null;
let reconnectTimer = null;
let isShuttingDown = false;
const startedAt = new Date().toISOString();

function normalizeWhatsAppDigits(raw) {
  let digits = String(raw || '').split('@')[0].replace(/[^0-9]/g, '');
  if (digits.startsWith('00')) {
    digits = digits.slice(2);
  }
  if (!digits) {
    return '';
  }
  if (digits.length === 10 && digits.startsWith('07') && DEFAULT_COUNTRY_CODE === '967') {
    return `967${digits.slice(1)}`;
  }
  if (digits.length === 9 && digits.startsWith('7') && DEFAULT_COUNTRY_CODE === '967') {
    return `967${digits}`;
  }
  if (digits.startsWith('0') && digits.length >= 9 && digits.length <= 10) {
    return `${DEFAULT_COUNTRY_CODE}${digits.slice(1)}`;
  }
  return digits;
}

function scheduleReconnect(delayMs = 3000) {
  if (isShuttingDown || reconnectTimer) {
    return;
  }
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    startWhatsApp().catch((err) => {
      lastError = err?.message || 'Reconnect failed';
      console.error('WhatsApp reconnect error:', lastError);
      scheduleReconnect(5000);
    });
  }, delayMs);
}

async function startWhatsApp() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);

  let version;
  try {
    const latest = await fetchLatestBaileysVersion();
    version = latest?.version;
  } catch (err) {
    lastError = `Version lookup warning: ${err?.message || err}`;
  }

  sock = makeWASocket({
    ...(version ? { version } : {}),
    auth: state,
    logger: silentLogger,
    browser: Browsers.macOS('Desktop'),
    printQRInTerminal: false,
    syncFullHistory: false,
    markOnlineOnConnect: false,
  });

  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('connection.update', (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      latestQr = qr;
      isReady = false;
      console.log('Scan this WhatsApp QR code once (or open /qr in your browser):');
      qrcodeTerminal.generate(qr, { small: true });
    }
    if (connection === 'open') {
      isReady = true;
      latestQr = null;
      lastError = null;
      connectedJid = sock?.user?.id || null;
      console.log(`SHANZA WhatsApp OTP bridge connected as ${connectedJid || 'unknown'}`);
    } else if (connection === 'close') {
      isReady = false;
      connectedJid = null;
      const statusCode = lastDisconnect?.error?.output?.statusCode;
      lastError = lastDisconnect?.error?.message || `Closed (${statusCode || 'unknown'})`;
      if (statusCode === DisconnectReason.loggedOut) {
        console.error('WhatsApp session logged out. Clear auth_info or POST /logout and scan QR again.');
      } else {
        scheduleReconnect(3000);
      }
    }
  });
}

function sendJson(res, status, data) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(data));
}

function sendHtml(res, status, html) {
  res.writeHead(status, {
    'Content-Type': 'text/html; charset=utf-8',
    'Cache-Control': 'no-store',
  });
  res.end(html);
}

function isAuthorized(req, parsedUrl, { allowQueryToken = false } = {}) {
  if (!API_TOKEN) {
    return true;
  }
  const auth = String(req.headers.authorization || '').replace(/^Bearer\s+/i, '').trim();
  const headerKey = String(req.headers['x-api-key'] || '').trim();
  const queryToken = allowQueryToken ? String(parsedUrl.searchParams.get('token') || '').trim() : '';
  return auth === API_TOKEN || headerKey === API_TOKEN || (allowQueryToken && queryToken === API_TOKEN);
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let bytes = 0;
    const chunks = [];
    req.on('data', (chunk) => {
      bytes += chunk.length;
      if (bytes > MAX_BODY_BYTES) {
        reject(Object.assign(new Error('Request body too large'), { statusCode: 413 }));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      try {
        const raw = Buffer.concat(chunks).toString('utf8');
        resolve(JSON.parse(raw || '{}'));
      } catch {
        reject(Object.assign(new Error('Invalid JSON payload'), { statusCode: 400 }));
      }
    });
    req.on('error', (err) => reject(Object.assign(err, { statusCode: 400 })));
  });
}

function renderPage(title, bodyHtml, { refreshSeconds = 0 } = {}) {
  const refreshTag = refreshSeconds > 0 ? `<meta http-equiv="refresh" content="${refreshSeconds}">` : '';
  return `<!doctype html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  ${refreshTag}
  <title>${title}</title>
  <style>
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #faf6f0; color: #2b1d0e; margin: 0; padding: 24px; display: flex; align-items: center; justify-content: center; min-height: 100vh; }
    .card { max-width: 440px; width: 100%; background: #fff; border: 1px solid #eadfd1; border-radius: 18px; padding: 24px; text-align: center; box-shadow: 0 10px 30px rgba(43,29,14,0.08); }
    h1 { font-size: 20px; margin: 0 0 10px; }
    p { font-size: 14px; color: #6b5a48; line-height: 1.6; }
    .badge { display: inline-block; padding: 6px 12px; border-radius: 999px; font-size: 13px; font-weight: 700; margin-bottom: 14px; }
    .ok { background: #e6f6ec; color: #166534; }
    .wait { background: #fef3c7; color: #92400e; }
    img { width: 280px; height: 280px; border-radius: 12px; border: 1px solid #eadfd1; margin: 12px auto; display: block; background: #fff; }
    code { background: #f4eee6; padding: 2px 6px; border-radius: 6px; direction: ltr; display: inline-block; }
  </style>
</head>
<body>
  <div class="card">${bodyHtml}</div>
</body>
</html>`;
}

const server = http.createServer(async (req, res) => {
  const parsedUrl = new URL(req.url || '/', `http://${req.headers.host || 'localhost'}`);
  const pathname = parsedUrl.pathname;

  if (req.method === 'GET' && pathname === '/health') {
    return sendJson(res, 200, {
      ok: true,
      whatsapp_ready: isReady,
      needs_qr: Boolean(latestQr && !isReady),
      connected_jid: connectedJid,
      started_at: startedAt,
      ...(lastError ? { last_error: lastError } : {}),
    });
  }

  if (req.method === 'GET' && pathname === '/qr') {
    if (!isAuthorized(req, parsedUrl, { allowQueryToken: true })) {
      return sendJson(res, 401, { detail: 'Unauthorized' });
    }
    if (isReady) {
      return sendHtml(
        res,
        200,
        renderPage(
          'SHANZA WhatsApp OTP Bridge',
          `<span class="badge ok">متصل وجاهز للإرسال</span>
           <h1>جسر واتساب يعمل الآن</h1>
           <p>الحساب المرتبط: <code>${connectedJid || 'Connected'}</code></p>
           <p>يمكنك الآن إرسال رموز التحقق (OTP) تلقائياً مجاناً.</p>`
        )
      );
    }
    if (latestQr) {
      const dataUrl = await QRCode.toDataURL(latestQr, { width: 320, margin: 2 });
      return sendHtml(
        res,
        200,
        renderPage(
          'ربط واتساب - SHANZA OTP',
          `<span class="badge wait">بانتظار مسح الرمز</span>
           <h1>امسح رمز QR من تطبيق واتساب</h1>
           <img src="${dataUrl}" alt="WhatsApp QR Code" />
           <p>افتح واتساب ← الأجهزة المرتبطة ← ربط جهاز، ثم امسح هذا الرمز. تتحدث الصفحة تلقائياً كل 10 ثوانٍ.</p>`,
          { refreshSeconds: 10 }
        )
      );
    }
    return sendHtml(
      res,
      200,
      renderPage(
        'تهيئة جسر واتساب',
        `<span class="badge wait">جاري التهيئة</span>
         <h1>جاري الاتصال بخوادم واتساب...</h1>
         <p>انتظر لحظات، ستتحدث الصفحة تلقائياً عند جاهزية رمز QR.</p>
         ${lastError ? `<p>آخر حالة: <code>${String(lastError).replace(/[<>&]/g, '')}</code></p>` : ''}`,
        { refreshSeconds: 5 }
      )
    );
  }

  if (req.method === 'POST' && (pathname === '/send-otp' || pathname === '/api/sendText')) {
    if (!isAuthorized(req, parsedUrl)) {
      return sendJson(res, 401, { detail: 'Unauthorized' });
    }
    try {
      const parsed = await readJsonBody(req);
      const digits = normalizeWhatsAppDigits(parsed.phone || parsed.chatId);
      const text = String(parsed.text || '').trim();
      if (!digits || !text) {
        return sendJson(res, 400, { detail: 'Missing phone or text' });
      }
      if (!sock || !isReady) {
        return sendJson(res, 503, { detail: 'WhatsApp session not connected yet. Open /qr to scan QR.' });
      }

      let targetJid = `${digits}@s.whatsapp.net`;
      try {
        const lookup = await sock.onWhatsApp(digits);
        if (Array.isArray(lookup)) {
          const matched = lookup.find((entry) => entry && entry.exists && entry.jid);
          if (!matched) {
            return sendJson(res, 404, { detail: `Phone number ${digits} is not registered on WhatsApp` });
          }
          targetJid = matched.jid;
        }
      } catch (lookupErr) {
        console.warn('onWhatsApp lookup fallback:', lookupErr?.message || lookupErr);
      }

      const result = await sock.sendMessage(targetJid, { text });
      return sendJson(res, 200, {
        success: true,
        to: digits,
        jid: targetJid,
        message_id: result?.key?.id || null,
      });
    } catch (err) {
      return sendJson(res, err?.statusCode || 500, { detail: err?.message || 'Send failed' });
    }
  }

  if (req.method === 'POST' && pathname === '/logout') {
    if (!isAuthorized(req, parsedUrl)) {
      return sendJson(res, 401, { detail: 'Unauthorized' });
    }
    try {
      if (sock && isReady) {
        await sock.logout().catch(() => {});
      }
      isReady = false;
      connectedJid = null;
      latestQr = null;
      fs.rmSync(AUTH_DIR, { recursive: true, force: true });
      scheduleReconnect(1000);
      return sendJson(res, 200, { success: true, message: 'Session cleared; reinitializing QR.' });
    } catch (err) {
      return sendJson(res, 500, { detail: err?.message || 'Logout failed' });
    }
  }

  return sendJson(res, 404, { detail: 'Not Found' });
});

function shutdown() {
  isShuttingDown = true;
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  server.close(() => process.exit(0));
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

server.listen(PORT, '0.0.0.0', () => {
  console.log(`SHANZA WhatsApp OTP Bridge listening on :${PORT}`);
  startWhatsApp().catch((err) => {
    lastError = err?.message || 'Bridge boot error';
    console.error('Bridge boot error:', lastError);
    scheduleReconnect(5000);
  });
});
