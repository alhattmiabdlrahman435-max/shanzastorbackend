'use strict';

const http = require('node:http');
const path = require('node:path');
const {
  default: makeWASocket,
  DisconnectReason,
  useMultiFileAuthState,
} = require('@whiskeysockets/baileys');
const qrcode = require('qrcode-terminal');

const PORT = Number(process.env.PORT || 3001);
const API_TOKEN = String(process.env.WHATSAPP_GATEWAY_TOKEN || '').trim();
const AUTH_DIR = path.resolve(process.env.WA_AUTH_DIR || './auth_info');

let sock = null;
let isReady = false;

async function startWhatsApp() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  sock = makeWASocket({
    auth: state,
    printQRInTerminal: false,
  });

  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('connection.update', (update) => {
    const { connection, lastDisconnect, qr } = update;
    if (qr) {
      console.log('Scan this WhatsApp QR code once to activate SHANZA OTP bridge:');
      qrcode.generate(qr, { small: true });
    }
    if (connection === 'open') {
      isReady = true;
      console.log('SHANZA WhatsApp OTP bridge connected!');
    } else if (connection === 'close') {
      isReady = false;
      const code = lastDisconnect?.error?.output?.statusCode;
      if (code !== DisconnectReason.loggedOut) {
        setTimeout(startWhatsApp, 3000);
      } else {
        console.error('WhatsApp session logged out. Delete auth_info folder and restart.');
      }
    }
  });
}

function sendJson(res, status, data) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify(data));
}

const server = http.createServer((req, res) => {
  if (req.method === 'GET' && req.url === '/health') {
    return sendJson(res, 200, { ok: true, whatsapp_ready: isReady });
  }
  if (req.method === 'POST' && (req.url === '/send-otp' || req.url === '/api/sendText')) {
    if (API_TOKEN) {
      const auth = String(req.headers.authorization || '').replace(/^Bearer\s+/i, '');
      const key = String(req.headers['x-api-key'] || '');
      if (auth !== API_TOKEN && key !== API_TOKEN) {
        return sendJson(res, 401, { detail: 'Unauthorized' });
      }
    }
    let body = '';
    req.on('data', (chunk) => { body += chunk; });
    req.on('end', async () => {
      try {
        const parsed = JSON.parse(body || '{}');
        const digits = String(parsed.phone || parsed.chatId || '').replace(/[^0-9]/g, '');
        const text = String(parsed.text || '').trim();
        if (!digits || !text) {
          return sendJson(res, 400, { detail: 'Missing phone or text' });
        }
        if (!sock || !isReady) {
          return sendJson(res, 503, { detail: 'WhatsApp session not connected yet' });
        }
        const jid = `${digits}@s.whatsapp.net`;
        await sock.sendMessage(jid, { text });
        return sendJson(res, 200, { success: true, to: digits });
      } catch (err) {
        return sendJson(res, 500, { detail: err?.message || 'Send failed' });
      }
    });
    return;
  }
  return sendJson(res, 404, { detail: 'Not Found' });
});

server.listen(PORT, '0.0.0.0', () => {
  console.log(`SHANZA WhatsApp OTP Bridge listening on :${PORT}`);
  startWhatsApp().catch((err) => console.error('Bridge boot error:', err));
});
