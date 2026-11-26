// Offline order queue for the salesman form.
// Submit tries the network first. If there is no signal (or the request fails), the order is kept in the
// phone's localStorage and sent automatically when the connection returns. Each order has a client_ref so
// a retry can never create a duplicate on the server.
(function () {
  const KEY = 'o2a_pending_orders';
  const form = document.getElementById('orderForm');
  const banner = document.getElementById('offlineBanner');

  const load = () => { try { return JSON.parse(localStorage.getItem(KEY) || '[]'); } catch (e) { return []; } };
  const save = q => localStorage.setItem(KEY, JSON.stringify(q));
  const csrf = () => (document.cookie.match(/csrftoken=([^;]+)/) || [])[1] || '';
  const uuid = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));

  function show() {
    if (!banner) return;
    const n = load().length;
    banner.style.display = n ? 'block' : 'none';
    banner.textContent = n + (n === 1 ? ' order is' : ' orders are') + ' saved on this phone and will be sent when the network returns.';
  }

  async function send(item) {
    const body = new URLSearchParams(item);
    const r = await fetch('/order/new/', { method: 'POST', body, headers: { 'X-CSRFToken': csrf() }, credentials: 'same-origin' });
    return r;   // success = server redirected to /orders/mine/
  }

  async function flush() {
    let q = load();
    if (!q.length || !navigator.onLine) { show(); return; }
    const left = [];
    for (const item of q) {
      try {
        const r = await send(item);
        if (!(r.redirected && r.url.includes('/orders/mine/'))) left.push(item);   // login expired or rejected: keep it
      } catch (e) { left.push(item); }
    }
    save(left); show();
    if (q.length !== left.length && location.pathname === '/orders/mine/') location.reload();
  }

  if (form) {
    form.addEventListener('submit', async ev => {
      ev.preventDefault();
      const data = {};
      new FormData(form).forEach((v, k) => { if (k !== 'csrfmiddlewaretoken') data[k] = v; });
      if (!data.client_ref) data.client_ref = uuid();
      try {
        if (!navigator.onLine) throw new Error('offline');
        const ctl = new AbortController(); setTimeout(() => ctl.abort(), 10000);
        const r = await fetch('/order/new/', { method: 'POST', body: new URLSearchParams(data), signal: ctl.signal,
                                               headers: { 'X-CSRFToken': csrf() }, credentials: 'same-origin' });
        if (r.redirected && r.url.includes('/orders/mine/')) { location.href = '/orders/mine/'; return; }
        // server said no (e.g. nothing entered): show its message
        const html = await r.text();
        const msg = new DOMParser().parseFromString(html, 'text/html').querySelector('.alert');
        alert(msg ? msg.textContent.trim() : 'Could not submit the order. Check the customer and quantities.');
      } catch (e) {
        const q = load(); q.push(data); save(q); show();
        form.reset();
        alert('No network. Order saved on this phone and will be sent automatically.');
      }
    });
  }

  window.addEventListener('online', flush);
  show(); flush();
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {});
})();
