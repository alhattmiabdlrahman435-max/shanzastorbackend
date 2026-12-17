/**
 * SHANZA (TStore) Edge CDN + R2 Media Worker (Free Plan compatible — zero credit card required).
 *
 * Responsibilities:
 * 1) Serve public R2 media at `/media/<bucket>/<filename>` directly from Edge with zero egress
 *    and `Cache-Control: public, max-age=31536000, immutable`, while blocking private buckets (403).
 * 2) Cache public storefront catalog GET responses (`/api/mobile/categories`, `/brands`,
 *    `/banners`, `/products*`, `/storefront/*`, `/privacy`, `/terms`, `/.well-known/*`) in
 *    Cloudflare's Edge Cache API (`caches.default`) using `s-maxage` + `stale-while-revalidate`.
 * 3) Strip cookies & accidental `Authorization` headers only on strictly public catalog GETs so
 *    both logged-in shoppers and guests hit Edge cache instead of draining the 512MB DB / RAM.
 * 4) Pass all authenticated, cart, order, auth, admin, and mutation traffic straight to Origin
 *    (`BYPASS`) untouched.
 */

export const PUBLIC_MEDIA_BUCKETS = new Set([
  'product-images',
  'category-images',
  'brand-logos',
  'banner-images',
  'in-app-messages',
  'avatars',
  'review-images',
  'general',
]);

export const PRIVATE_MEDIA_BUCKETS = new Set(['payment-receipts', 'chat-attachments']);

const PUBLIC_STOREFRONT_EXACT = new Set([
  '/api/mobile/categories',
  '/api/mobile/brands',
  '/api/mobile/banners',
  '/api/mobile/products',
  '/api/mobile/storefront/payment-accounts',
  '/api/mobile/storefront/shipping-zones',
  '/api/mobile/storefront/flash-sales/active',
  '/api/mobile/storefront/settings',
  '/privacy',
  '/terms',
  '/.well-known/assetlinks.json',
  '/.well-known/apple-app-site-association',
]);

export function isPublicStorefrontPath(pathname) {
  if (!pathname) return false;
  if (PUBLIC_STOREFRONT_EXACT.has(pathname)) return true;
  if (pathname.startsWith('/api/mobile/products/')) {
    return true;
  }
  if (pathname.startsWith('/api/media/public/')) {
    return true;
  }
  return false;
}

export function isCacheableRequest(request) {
  const method = (request.method || 'GET').toUpperCase();
  if (method !== 'GET' && method !== 'HEAD') return false;
  const url = new URL(request.url);
  if (url.pathname === '/api/in-app-messages/active') {
    const auth = request.headers.get('authorization');
    return !auth;
  }
  return isPublicStorefrontPath(url.pathname);
}

export function parseCacheDirectives(cacheControlHeader) {
  const raw = String(cacheControlHeader || '');
  const extractNum = (name) => {
    const m = raw.match(new RegExp(`${name}=([0-9]+)`, 'i'));
    return m ? Number.parseInt(m[1], 10) : 0;
  };
  return {
    noStore: /no-store|private/i.test(raw),
    sMaxAge: extractNum('s-maxage'),
    maxAge: extractNum('max-age'),
    swr: extractNum('stale-while-revalidate'),
  };
}

export function buildCanonicalCacheRequest(request) {
  const url = new URL(request.url);
  url.searchParams.sort();
  return new Request(url.toString(), {
    method: 'GET',
    headers: {
      Accept: request.headers.get('accept') || 'application/json',
    },
  });
}

function withEdgeHeaders(response, statusTag, extra = {}) {
  const headers = new Headers(response.headers);
  headers.set('X-Shanza-Edge', statusTag);
  for (const [k, v] of Object.entries(extra)) {
    if (v !== undefined && v !== null) headers.set(k, String(v));
  }
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

async function handleR2MediaRequest(request, env, ctx, pathname) {
  const rel = pathname.slice('/media/'.length);
  const slashIdx = rel.indexOf('/');
  if (slashIdx <= 0 || slashIdx === rel.length - 1) {
    return new Response(JSON.stringify({ detail: 'Invalid media path' }), {
      status: 404,
      headers: { 'Content-Type': 'application/json' },
    });
  }
  const bucket = rel.slice(0, slashIdx);
  const filename = rel.slice(slashIdx + 1);
  if (filename.includes('..') || filename.includes('/') || filename.includes('\\')) {
    return new Response(JSON.stringify({ detail: 'Forbidden' }), {
      status: 403,
      headers: { 'Content-Type': 'application/json' },
    });
  }
  if (PRIVATE_MEDIA_BUCKETS.has(bucket) || !PUBLIC_MEDIA_BUCKETS.has(bucket)) {
    return new Response(JSON.stringify({ detail: 'غير مصرح بالوصول العام لهذا المجلد' }), {
      status: 403,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'private, no-store' },
    });
  }

  const cache = env.__EDGE_CACHE || (typeof caches !== 'undefined' ? caches.default : null);
  const cacheReq = buildCanonicalCacheRequest(request);
  if (cache) {
    const cached = await cache.match(cacheReq);
    if (cached) {
      return withEdgeHeaders(cached, 'R2-CACHE-HIT');
    }
  }

  if (!env.MEDIA_BUCKET) {
    return new Response(JSON.stringify({ detail: 'R2 MEDIA_BUCKET binding not configured' }), {
      status: 503,
      headers: { 'Content-Type': 'application/json' },
    });
  }

  const objectKey = `${bucket}/${filename}`;
  const obj = await env.MEDIA_BUCKET.get(objectKey);
  if (!obj) {
    return new Response(JSON.stringify({ detail: 'الملف غير موجود' }), {
      status: 404,
      headers: { 'Content-Type': 'application/json' },
    });
  }

  const etag = obj.httpEtag || (obj.etag ? `"${obj.etag}"` : '');
  const reqInm = (request.headers.get('if-none-match') || '').trim();
  const headers = new Headers();
  if (typeof obj.writeHttpMetadata === 'function') {
    obj.writeHttpMetadata(headers);
  }
  if (!headers.get('content-type')) {
    const lower = filename.toLowerCase();
    headers.set(
      'content-type',
      lower.endsWith('.webp')
        ? 'image/webp'
        : lower.endsWith('.png')
          ? 'image/png'
          : lower.endsWith('.gif')
            ? 'image/gif'
            : 'image/jpeg'
    );
  }
  headers.set('Cache-Control', 'public, max-age=31536000, immutable');
  headers.set('CDN-Cache-Control', 'public, max-age=31536000, immutable');
  headers.set('X-Content-Type-Options', 'nosniff');
  if (etag) headers.set('ETag', etag);

  if (etag && reqInm && reqInm === etag) {
    return new Response(null, { status: 304, headers });
  }

  const resp = new Response(obj.body, { status: 200, headers });
  if (cache && ctx?.waitUntil) {
    ctx.waitUntil(cache.put(cacheReq, resp.clone()));
  }
  return withEdgeHeaders(resp, 'R2-MISS');
}

async function fetchOriginPublic(request, originBase) {
  const incomingUrl = new URL(request.url);
  const targetUrl = new URL(incomingUrl.pathname + incomingUrl.search, originBase);
  const headers = new Headers(request.headers);
  // Prevent client Authorization / Cookie from forcing Origin/Vercel BYPASS on public catalog GETs
  headers.delete('authorization');
  headers.delete('cookie');
  return fetch(targetUrl.toString(), {
    method: 'GET',
    headers,
    redirect: 'follow',
  });
}

async function proxyOriginPassThrough(request, originBase) {
  const incomingUrl = new URL(request.url);
  const targetUrl = new URL(incomingUrl.pathname + incomingUrl.search, originBase);
  const reqInit = {
    method: request.method,
    headers: request.headers,
    redirect: 'manual',
  };
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    reqInit.body = request.body;
  }
  const resp = await fetch(targetUrl.toString(), reqInit);
  const out = withEdgeHeaders(resp, 'BYPASS');
  if (!out.headers.has('cache-control')) {
    out.headers.set('Cache-Control', 'private, no-store');
  }
  return out;
}

export async function handleRequest(request, env = {}, ctx = { waitUntil: () => {} }) {
  const url = new URL(request.url);
  const originBase = (env.ORIGIN_URL || 'https://shanzastorbackend.vercel.app').replace(/\/+$/, '');

  if (url.pathname === '/cdn-health') {
    return new Response(
      JSON.stringify({
        ok: true,
        service: 'shanza-edge-cdn-worker',
        origin: originBase,
        r2_bound: Boolean(env.MEDIA_BUCKET),
        edge_cache_enabled: true,
      }),
      {
        status: 200,
        headers: {
          'Content-Type': 'application/json',
          'Cache-Control': 'no-store',
          'X-Shanza-Edge': 'HEALTH',
        },
      }
    );
  }

  if (url.pathname.startsWith('/media/')) {
    return handleR2MediaRequest(request, env, ctx, url.pathname);
  }

  if (!isCacheableRequest(request)) {
    return proxyOriginPassThrough(request, originBase);
  }

  const cache = env.__EDGE_CACHE || (typeof caches !== 'undefined' ? caches.default : null);
  const cacheReq = buildCanonicalCacheRequest(request);
  const nowSec = Math.floor(Date.now() / 1000);

  if (cache) {
    const cached = await cache.match(cacheReq);
    if (cached) {
      const storedAt = Number.parseInt(cached.headers.get('X-Shanza-Cached-At') || '0', 10);
      const edgeTtl = Number.parseInt(cached.headers.get('X-Shanza-Edge-TTL') || '60', 10);
      const swrWindow = Number.parseInt(cached.headers.get('X-Shanza-Edge-SWR') || '120', 10);
      const age = Math.max(0, nowSec - storedAt);

      if (age <= edgeTtl) {
        return withEdgeHeaders(cached, 'HIT', { Age: age });
      }
      if (age <= edgeTtl + swrWindow) {
        if (ctx?.waitUntil) {
          ctx.waitUntil(
            fetchOriginPublic(request, originBase).then(async (freshResp) => {
              if (freshResp.ok) {
                const prepared = prepareEdgeCacheableResponse(freshResp, Math.floor(Date.now() / 1000));
                if (prepared) await cache.put(cacheReq, prepared);
              }
            }).catch(() => {})
          );
        }
        return withEdgeHeaders(cached, 'STALE', { Age: age });
      }
    }
  }

  const originResp = await fetchOriginPublic(request, originBase);
  if (!originResp.ok) {
    return withEdgeHeaders(originResp, 'ORIGIN-ERROR');
  }

  const prepared = prepareEdgeCacheableResponse(originResp, nowSec);
  if (prepared && cache && ctx?.waitUntil) {
    ctx.waitUntil(cache.put(cacheReq, prepared.clone()));
  }
  return withEdgeHeaders(prepared || originResp, 'MISS');
}

function prepareEdgeCacheableResponse(originResp, nowSec) {
  const cc =
    originResp.headers.get('Cloudflare-CDN-Cache-Control') ||
    originResp.headers.get('CDN-Cache-Control') ||
    originResp.headers.get('Cache-Control') ||
    '';
  const parsed = parseCacheDirectives(cc);
  if (parsed.noStore) return null;

  const edgeTtl = parsed.sMaxAge || parsed.maxAge || 60;
  const swrWindow = parsed.swr || edgeTtl * 2;
  const headers = new Headers(originResp.headers);
  headers.set('X-Shanza-Cached-At', String(nowSec));
  headers.set('X-Shanza-Edge-TTL', String(edgeTtl));
  headers.set('X-Shanza-Edge-SWR', String(swrWindow));
  headers.set('Cache-Control', `public, max-age=${parsed.maxAge || 20}, s-maxage=${edgeTtl}, stale-while-revalidate=${swrWindow}`);
  return new Response(originResp.body, {
    status: originResp.status,
    statusText: originResp.statusText,
    headers,
  });
}

export default {
  fetch(request, env, ctx) {
    return handleRequest(request, env, ctx);
  },
};
