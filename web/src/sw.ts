// G6: service worker PWA — только офлайн-заглушка навигации. Ничего не кэшируем: API, /ws, котировки и ключи
// всегда идут в сеть (устаревшая цена опаснее пустого экрана). Push в браузер — не здесь: при своём сервере, позже.
// Тип ServiceWorkerGlobalScope есть только в lib "webworker", а она конфликтует с "DOM" в общем tsconfig — свой минимум.
type Waitable = Event & { waitUntil(p: Promise<unknown>): void };
type FetchEv = Waitable & { request: Request; respondWith(r: Promise<Response>): void };
const sw = self as unknown as {
  addEventListener(type: "install" | "activate", fn: (e: Waitable) => void): void;
  addEventListener(type: "fetch", fn: (e: FetchEv) => void): void;
  skipWaiting(): Promise<void>;
  clients: { claim(): Promise<void> };
};

const OFFLINE = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#07090c"><title>ArbDesk — offline</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#07090c;color:#e6e9ee;font:16px system-ui,sans-serif;text-align:center;padding:16px}
a{display:inline-block;margin-top:16px;padding:10px 18px;border-radius:8px;background:#1f6feb;color:#fff;text-decoration:none}</style></head>
<body><div><h1>ArbDesk</h1><p>Нет связи с сервером ArbDesk. Котировки и ордера недоступны.</p>
<p>No connection to your ArbDesk server. Quotes and orders are unavailable.</p><a href="/">Повторить / Retry</a></div></body></html>`;

sw.addEventListener("install", (e) => e.waitUntil(sw.skipWaiting()));
sw.addEventListener("activate", (e) => e.waitUntil(sw.clients.claim()));
sw.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return; // остальное — браузер сам, без кэша
  e.respondWith(fetch(e.request).catch(() => new Response(OFFLINE, {
    status: 503, headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" },
  })));
});

export {};
