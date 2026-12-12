# SHANZA Free WhatsApp OTP Bridge (Optional External Worker)

Vercel Serverless functions cannot keep a persistent WhatsApp WebSocket open, so if you want **100% free automated WhatsApp OTP**, run this tiny bridge on any always-on machine (Mac/PC/VPS/Docker) and point Vercel's `WHATSAPP_GATEWAY_URL` to it:

```bash
cd dashboard/deploy/whatsapp-bridge
npm install
WHATSAPP_GATEWAY_TOKEN="change-me-strong-token" npm start
```

1. Scan the terminal QR code once using your SHANZA support WhatsApp (`967733271647`).
2. Expose port `3001` via a Cloudflare Tunnel / public HTTPS URL, and set in Vercel Environment Variables (or in Admin Dashboard `store_settings['otp_channels']`):
   - `WHATSAPP_GATEWAY_URL=https://your-bridge-url/send-otp`
   - `WHATSAPP_GATEWAY_TOKEN=change-me-strong-token`
   - `DEFAULT_COUNTRY_CODE=967`
