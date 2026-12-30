/* Tivoo admin panel: sign-in, API calls, page switching. No framework.
 *
 * Safety: user-written text (reports, names, captions) is only ever put on the page with
 * textContent through h(), never as HTML. The login token lives in sessionStorage, so it is
 * gone when the tab closes. The server checks admin rights on every /api/admin call.
 */
(function () {
  'use strict';

  const TOKEN_KEY = 'tivoo_admin_token';
  const sections = [];
  let current = null;

  /** Builds an element. Strings and numbers become text nodes (never HTML). */
  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else if (k === 'value') el.value = v;
      // Set through the style object: the page's CSP blocks style="..." attributes.
      else if (k === 'style') el.style.cssText = String(v);
      else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, String(v));
    }
    for (const c of children.flat()) {
      if (c === null || c === undefined || c === false) continue;
      el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
  }

  /** Only web links (http, https or this server's own paths) may become href/src. */
  function safeUrl(url) {
    const u = String(url || '').trim();
    return /^(https?:\/\/|\/(?!\/))/i.test(u) ? u : null;
  }

  function token() { return sessionStorage.getItem(TOKEN_KEY); }

  /** Calls the API. Throws Error(message) on failure; signs out on 401/403. */
  async function api(method, path, body) {
    const headers = { Authorization: 'Bearer ' + token() };
    let payload;
    if (body instanceof FormData) payload = body;
    else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body); }
    const res = await fetch(path, { method, headers, body: payload });
    let data = null;
    try { data = await res.json(); } catch (_) { /* empty body */ }
    if (res.status === 401) { signOut('Your session ended. Please sign in again.'); throw new Error('Signed out'); }
    if (!res.ok) {
      let msg = (data && (data.error || data.detail)) || ('Request failed (' + res.status + ')');
      if (Array.isArray(msg)) msg = msg.map((d) => d.msg || '').join(', ');
      throw new Error(String(msg));
    }
    return data;
  }

  let toastTimer;
  function toast(text, isError) {
    const t = document.getElementById('toast');
    t.textContent = text;
    t.className = 'toast' + (isError ? ' err' : '');
    t.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.hidden = true; }, 3200);
  }

  function fmtDate(iso) {
    if (!iso) return '';
    // The server sends UTC without a zone; show it in the admin's local time.
    const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z');
    return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  }

  /** Registers a section: { id, title, soon, badge(): Promise<number>, render(page, actions) }. */
  function section(def) { sections.push(def); }

  function renderNav() {
    const nav = document.getElementById('nav');
    nav.replaceChildren(...sections.map((s) => {
      const badge = h('span', { class: 'pill', hidden: !s.soon }, 'soon');
      const a = h('a', { class: 'nav-item' + (s.soon ? ' soon' : '') + (current === s.id ? ' active' : ''),
        href: '#' + s.id, 'data-id': s.id }, s.title, badge);
      if (s.badge && !s.soon) {
        s.badge().then((n) => {
          if (n > 0) { badge.textContent = String(n); badge.className = 'pill red'; badge.hidden = false; }
        }).catch(() => {});
      }
      return a;
    }));
  }

  async function show(id) {
    const s = sections.find((x) => x.id === id) || sections[0];
    current = s.id;
    renderNav();
    document.getElementById('page-title').textContent = s.title;
    const page = document.getElementById('page');
    const actions = document.getElementById('page-actions');
    actions.replaceChildren();
    page.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    if (s.soon) {
      page.replaceChildren(h('div', { class: 'card empty' }, s.title + ' is coming in a later update.'));
      return;
    }
    try {
      await s.render(page, actions);
    } catch (e) {
      if (e.message !== 'Signed out') page.replaceChildren(h('div', { class: 'card error' }, e.message));
    }
  }

  function signOut(message) {
    sessionStorage.removeItem(TOKEN_KEY);
    document.getElementById('app').hidden = true;
    document.getElementById('login').hidden = false;
    document.getElementById('login-error').textContent = message || '';
  }

  async function start() {
    try {
      const me = await api('GET', '/api/admin/me');
      document.getElementById('me-name').textContent = (me.name || me.username) + ' (@' + me.username + ')';
      document.getElementById('login').hidden = true;
      document.getElementById('app').hidden = false;
      await show(location.hash.slice(1));
    } catch (e) {
      if (e.message === 'Signed out') return;
      signOut(/admin/i.test(e.message) ? 'This account is not an admin.' : e.message);
    }
  }

  document.getElementById('login-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const btn = document.getElementById('login-btn');
    const err = document.getElementById('login-error');
    err.textContent = '';
    btn.disabled = true;
    try {
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          identifier: document.getElementById('login-id').value.trim(),
          password: document.getElementById('login-pw').value,
          deviceInfo: 'admin-panel',
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.accessToken) throw new Error(data.error || data.detail || 'Sign in failed.');
      sessionStorage.setItem(TOKEN_KEY, data.accessToken);
      document.getElementById('login-pw').value = '';
      await start();
    } catch (e) {
      err.textContent = String(e.message || e);
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById('logout').addEventListener('click', () => signOut(''));
  window.addEventListener('hashchange', () => { if (token()) show(location.hash.slice(1)); });

  window.Admin = { h, api, toast, fmtDate, section, safeUrl, refreshNav: renderNav };
  window.addEventListener('DOMContentLoaded', () => { if (token()) start(); else signOut(''); });
})();
