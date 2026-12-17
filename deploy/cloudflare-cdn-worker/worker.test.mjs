import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildCanonicalCacheRequest,
  handleRequest,
  isCacheableRequest,
  isPublicStorefrontPath,
  parseCacheDirectives,
} from './worker.js';

function createMemoryCache() {
  const store = new Map();
  return {
    async match(req) {
      const key = typeof req === 'string' ? req : req.url;
      const entry = store.get(key);
      return entry ? entry.clone() : undefined;
    },
    async put(req, resp) {
      const key = typeof req === 'string' ? req : req.url;
      store.set(key, resp.clone());
    },
    size() {
      return store.size;
    },
  };
}

test('classifies public storefront paths vs private/mutating routes', () => {
  assert.equal(isPublicStorefrontPath('/api/mobile/products'), true);
  assert.equal(isPublicStorefrontPath('/api/mobile/products/1234/reviews'), true);
  assert.equal(isPublicStorefrontPath('/api/mobile/categories'), true);
  assert.equal(isPublicStorefrontPath('/api/mobile/storefront/flash-sales/active'), true);
  assert.equal(isPublicStorefrontPath('/api/mobile/orders'), false);
  assert.equal(isPublicStorefrontPath('/api/mobile/cart'), false);

  assert.equal(
    isCacheableRequest(new Request('https://cdn.shanza.test/api/mobile/products?limit=20')),
    true
  );
  assert.equal(
    isCacheableRequest(
      new Request('https://cdn.shanza.test/api/mobile/products', { method: 'POST' })
    ),
    false
  );
  assert.equal(
    isCacheableRequest(
      new Request('https://cdn.shanza.test/api/in-app-messages/active', {
        headers: { Authorization: 'Bearer secret' },
      })
    ),
    false
  );
  assert.equal(
    isCacheableRequest(new Request('https://cdn.shanza.test/api/in-app-messages/active')),
    true
  );
});

test('parses Cache-Control s-maxage and stale-while-revalidate directives accurately', () => {
  const d = parseCacheDirectives('public, max-age=20, s-maxage=90, stale-while-revalidate=180');
  assert.equal(d.noStore, false);
  assert.equal(d.maxAge, 20);
  assert.equal(d.sMaxAge, 90);
  assert.equal(d.swr, 180);

  const p = parseCacheDirectives('private, no-store');
  assert.equal(p.noStore, true);
});

test('canonical cache key sorts query parameters cleanly', () => {
  const r1 = buildCanonicalCacheRequest(new Request('https://cdn.shanza.test/api/mobile/products?limit=20&offset=0'));
  const r2 = buildCanonicalCacheRequest(new Request('https://cdn.shanza.test/api/mobile/products?offset=0&limit=20'));
  assert.equal(r1.url, r2.url);
});

test('public GET hits Origin once, strips Auth header on origin fetch, then serves Edge HIT', async () => {
  const origFetch = globalThis.fetch;
  const edgeCache = createMemoryCache();
  let originHits = 0;
  let seenAuthHeader = 'unset';

  globalThis.fetch = async (url, init) => {
    originHits += 1;
    seenAuthHeader = new Headers(init?.headers || {}).get('authorization');
    return new Response(JSON.stringify({ success: true, items: [1, 2, 3] }), {
      status: 200,
      headers: {
        'Content-Type': 'application/json',
        'Cache-Control': 'public, max-age=20, s-maxage=120, stale-while-revalidate=240',
      },
    });
  };

  try {
    const waiters = [];
    const ctx = { waitUntil: (p) => waiters.push(p) };
    const env = { ORIGIN_URL: 'https://origin.shanza.test', __EDGE_CACHE: edgeCache };

    // Request 1 even WITH Authorization header -> still strips Auth & caches publicly
    const r1 = await handleRequest(
      new Request('https://cdn.shanza.test/api/mobile/products?limit=10', {
        headers: { Authorization: 'Bearer customer-jwt' },
      }),
      env,
      ctx
    );
    assert.equal(r1.status, 200);
    assert.equal(r1.headers.get('X-Shanza-Edge'), 'MISS');
    assert.equal(seenAuthHeader, null);
    await Promise.all(waiters);

    // Request 2 -> pure Edge HIT, 0 Origin invocations
    const r2 = await handleRequest(
      new Request('https://cdn.shanza.test/api/mobile/products?limit=10'),
      env,
      ctx
    );
    assert.equal(r2.status, 200);
    assert.equal(r2.headers.get('X-Shanza-Edge'), 'HIT');
    assert.equal(originHits, 1);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('private/authenticated endpoints BYPASS Edge cache and keep Authorization intact', async () => {
  const origFetch = globalThis.fetch;
  const edgeCache = createMemoryCache();
  let forwardedAuth = null;

  globalThis.fetch = async (_url, init) => {
    forwardedAuth = new Headers(init?.headers || {}).get('authorization');
    return new Response(JSON.stringify({ success: true, orders: [] }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };

  try {
    const r = await handleRequest(
      new Request('https://cdn.shanza.test/api/mobile/orders', {
        headers: { Authorization: 'Bearer user-token' },
      }),
      { ORIGIN_URL: 'https://origin.shanza.test', __EDGE_CACHE: edgeCache },
      { waitUntil: () => {} }
    );
    assert.equal(r.status, 200);
    assert.equal(r.headers.get('X-Shanza-Edge'), 'BYPASS');
    assert.equal(forwardedAuth, 'Bearer user-token');
    assert.equal(edgeCache.size(), 0);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test('R2 /media route serves public images as immutable and blocks private buckets', async () => {
  const edgeCache = createMemoryCache();
  const waiters = [];
  const env = {
    __EDGE_CACHE: edgeCache,
    MEDIA_BUCKET: {
      async get(key) {
        if (key === 'product-images/phone.webp') {
          return {
            body: new Uint8Array([1, 2, 3, 4]),
            httpEtag: '"abc123"',
          };
        }
        return null;
      },
    },
  };

  // Private receipt must ALWAYS be blocked with 403
  const privResp = await handleRequest(
    new Request('https://cdn.shanza.test/media/payment-receipts/secret.png'),
    env,
    { waitUntil: () => {} }
  );
  assert.equal(privResp.status, 403);

  // Public product image -> R2-MISS then R2-CACHE-HIT with immutable Cache-Control
  const pubResp = await handleRequest(
    new Request('https://cdn.shanza.test/media/product-images/phone.webp'),
    env,
    { waitUntil: (p) => waiters.push(p) }
  );
  assert.equal(pubResp.status, 200);
  assert.equal(pubResp.headers.get('X-Shanza-Edge'), 'R2-MISS');
  assert.equal(pubResp.headers.get('Content-Type'), 'image/webp');
  assert.match(pubResp.headers.get('Cache-Control') || '', /immutable/);
  await Promise.all(waiters);

  const pubHit = await handleRequest(
    new Request('https://cdn.shanza.test/media/product-images/phone.webp'),
    env,
    { waitUntil: () => {} }
  );
  assert.equal(pubHit.status, 200);
  assert.equal(pubHit.headers.get('X-Shanza-Edge'), 'R2-CACHE-HIT');
});

test('/cdn-health reports status without touching origin', async () => {
  const r = await handleRequest(new Request('https://cdn.shanza.test/cdn-health'), {
    ORIGIN_URL: 'https://shanzastorbackend.vercel.app',
  });
  assert.equal(r.status, 200);
  const body = await r.json();
  assert.equal(body.ok, true);
  assert.equal(body.service, 'shanza-edge-cdn-worker');
});
