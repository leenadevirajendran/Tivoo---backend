/* Admin panel sections, in menu order. */
(function () {
  'use strict';
  const { h, api, fmtDate, section, safeUrl } = window.Admin;

  // ------------------------------------------------------------------ Dashboard
  section({
    id: 'dashboard',
    title: 'Dashboard',
    async render(page) {
      const d = await api('GET', '/api/admin/dashboard');
      const stat = (num, lbl, alert) => h('div', { class: 'card stat' + (alert ? ' alert' : '') },
        h('div', { class: 'num' }, num.toLocaleString()), h('div', { class: 'lbl' }, lbl));
      page.replaceChildren(h('div', { class: 'stats' },
        stat(d.users, 'Users'),
        stat(d.newUsers7d, 'New users (7 days)'),
        stat(d.reels, 'Reels'),
        stat(d.liveNow, 'Live now'),
        stat(d.openReports, 'Open reports', d.openReports > 0),
      ));
      // How the server is set up (admin-only; the public health page shows just "ok").
      const s = await api('GET', '/api/admin/server');
      const yes = (v) => h('span', { class: 'pill ' + (v ? 'green' : 'red') }, v ? 'Yes' : 'No');
      const fact = (label, value) => h('div', {}, h('div', { class: 'muted' }, label), h('div', {}, value));
      const db = s.database || {}, tr = s.transcoding || {}, mail = s.emailOtp || {};
      const live = s.liveStreaming || {}, pay = s.payments || {};
      page.append(h('div', { class: 'card list' },
        h('h3', {}, 'Server'),
        h('div', { class: 'facts' },
          fact('Status', s.status === 'ok' ? h('span', { class: 'pill green' }, 'OK') : h('span', { class: 'pill red' }, s.status)),
          fact('Environment', s.environment || '–'),
          fact('Database', h('span', {}, yes(db.connected), ' ' + (db.name || '') + ' @ ' + (db.host || '') + ':' + (db.port || ''))),
          fact('Storage', (s.storage || {}).backend || '–'),
          fact('Reel processing (FFmpeg)', yes(tr.enabled && tr.ffmpegAvailable && tr.ffprobeAvailable)),
          fact('Email codes', h('span', {}, yes(mail.configured), ' ' + (mail.provider || '') + (mail.sender ? ' · ' + mail.sender : ''))),
          fact('Live video (LiveKit)', yes(live.livekitConfigured)),
          fact('Payments', h('span', {}, 'Google Play ', yes(pay.googlePlayConfigured), ' Apple ', yes(pay.appleIapConfigured), ' Stripe ', yes(pay.stripeConfigured))),
          fact('Push notifications', yes((s.fcm || {}).configured)))));
    },
  });

  // ------------------------------------------------------------------ Reports
  const REASONS = {
    spam: 'Spam', nudity: 'Nudity or sexual content', harassment: 'Bullying or harassment', hate: 'Hate speech',
    violence: 'Violence or threats', self_harm: 'Self-harm', scam: 'Scam or fraud', underage: 'Under 18',
    false_info: 'False information', ip: 'Copyright', other: 'Other', bug: 'Bug', account: 'Account',
    payment: 'Payment', live: 'Live problem',
  };
  const KINDS = { user: 'User', reel: 'Reel', comment: 'Reel comment', live: 'Live', live_comment: 'Live comment',
    message: 'Message', problem: 'Problem report' };
  const ACTION_LABELS = { dismiss: 'Dismissed', remove_content: 'Content removed', end_live: 'Live ended',
    ban_user: 'User banned' };

  section({
    id: 'reports',
    title: 'Reports',
    badge: async () => (await api('GET', '/api/admin/dashboard')).openReports,
    async render(page) {
      let status = 'open';
      let kind = '';
      let pageNo = 1;
      const list = h('div', { class: 'list' });
      const pager = h('div', { class: 'pager' });
      const tabs = h('div', { class: 'tabs' });
      const kindSelect = h('select', { onchange: (e) => { kind = e.target.value; pageNo = 1; load(); } },
        h('option', { value: '' }, 'All types'),
        Object.entries(KINDS).map(([k, v]) => h('option', { value: k }, v)));
      kindSelect.style.width = 'auto';

      const drawTabs = () => tabs.replaceChildren(...['open', 'resolved', 'dismissed', 'all'].map((st) =>
        h('button', { class: 'tab' + (st === status ? ' active' : ''),
          onclick: () => { status = st; pageNo = 1; drawTabs(); load(); } }, st[0].toUpperCase() + st.slice(1))));

      async function act(r, action) {
        const what = { dismiss: 'Dismiss this report', remove_content: 'Delete this ' + KINDS[r.targetType].toLowerCase(),
          end_live: 'End this live now', ban_user: 'Ban @' + (r.targetUser ? r.targetUser.username : '') +
          ' (they are signed out and cannot use Tivoo)' }[action];
        if (!confirm(what + '?' + (r.openReportsOnTarget > 1 ? '\n\nThis closes all ' + r.openReportsOnTarget +
          ' open reports on it.' : ''))) return;
        const note = prompt('Note for the log (optional):', '') || '';
        try {
          await api('POST', '/api/admin/reports/' + r.id + '/resolve', { action, note });
          Admin.toast(ACTION_LABELS[action] + '.');
          Admin.refreshNav();
          load();
        } catch (e) { Admin.toast(e.message, true); }
      }

      function person(u, label) {
        if (!u) return h('div', { class: 'muted' }, label + ': (account removed)');
        return h('div', {}, h('span', { class: 'muted' }, label + ': '), u.name + ' @' + u.username, ' ',
          u.isActive ? null : h('span', { class: 'pill red' }, 'banned'));
      }

      function snapshotView(r) {
        const s = r.snapshot || {};
        const parts = [];
        if (safeUrl(s.thumbnailUrl)) parts.push(h('img', { class: 'thumb', src: safeUrl(s.thumbnailUrl), alt: 'Reel cover' }));
        const text = s.text || s.caption || s.title || s.bio || '';
        if (text) parts.push(h('div', { class: 'quote grow' }, text));
        if (safeUrl(s.mediaUrl)) parts.push(h('a', { href: safeUrl(s.mediaUrl), target: '_blank', rel: 'noopener' }, 'Open photo'));
        if (safeUrl(s.videoUrl)) parts.push(h('a', { href: safeUrl(s.videoUrl), target: '_blank', rel: 'noopener' }, 'Open video'));
        return parts.length ? h('div', { class: 'row' }, parts) : null;
      }

      function card(r) {
        const isOpen = r.status === 'open';
        const buttons = [];
        if (isOpen) {
          buttons.push(h('button', { class: 'btn small', onclick: () => act(r, 'dismiss') }, 'Dismiss'));
          if (['reel', 'comment', 'live_comment', 'message'].includes(r.targetType)) {
            buttons.push(h('button', { class: 'btn small danger', onclick: () => act(r, 'remove_content') }, 'Remove content'));
          }
          if (r.targetType === 'live') {
            buttons.push(h('button', { class: 'btn small danger', onclick: () => act(r, 'end_live') }, 'End live'));
          }
          if (r.targetUser && r.targetUser.isActive) {
            buttons.push(h('button', { class: 'btn small danger', onclick: () => act(r, 'ban_user') }, 'Ban user'));
          }
        }
        return h('div', { class: 'card' },
          h('div', { class: 'row' },
            h('div', { class: 'grow' },
              h('div', {}, h('span', { class: 'pill gold' }, KINDS[r.targetType] || r.targetType), ' ',
                h('strong', {}, REASONS[r.reason] || r.reason), ' ',
                r.openReportsOnTarget > 1 ? h('span', { class: 'pill red' }, r.openReportsOnTarget + ' reports') : null),
              h('div', { class: 'muted' }, Admin.fmtDate(r.createdAt))),
            isOpen ? null : h('span', { class: 'pill ' + (r.status === 'resolved' ? 'green' : '') },
              ACTION_LABELS[r.actionTaken] || r.status)),
          h('div', { class: 'list' },
            r.targetType === 'problem' ? null : person(r.targetUser, 'Reported'),
            person(r.reporter, 'From'),
            snapshotView(r),
            r.details ? h('div', {}, h('div', { class: 'muted' }, r.targetType === 'problem' ? 'Problem:' : 'Reporter says:'),
              h('div', { class: 'quote' }, r.details)) : null,
            r.adminNote ? h('div', { class: 'muted' }, 'Admin note: ' + r.adminNote) : null,
            buttons.length ? h('div', { class: 'toolbar' }, buttons) : null));
      }

      async function load() {
        const q = '?status=' + status + (kind ? '&target_type=' + kind : '') + '&page=' + pageNo + '&page_size=30';
        const d = await api('GET', '/api/admin/reports' + q);
        list.replaceChildren(...(d.reports.length ? d.reports.map(card)
          : [h('div', { class: 'card empty' }, status === 'open' ? 'No open reports. All clear.' : 'Nothing here.')]));
        pager.replaceChildren(
          h('button', { class: 'btn small', disabled: pageNo === 1, onclick: () => { pageNo--; load(); } }, 'Newer'),
          h('button', { class: 'btn small', disabled: !d.hasMore, onclick: () => { pageNo++; load(); } }, 'Older'));
      }

      drawTabs();
      page.replaceChildren(h('div', { class: 'toolbar' }, tabs, kindSelect), list, pager);
      await load();
    },
  });
  // ------------------------------------------------------------------ Home banners
  const LINKS = {
    none: ['No link', ''], live: ['Live tab', ''], pk: ['PK lobby', ''], chat_room: ['Chat rooms', ''],
    wallet: ['Coin shop (wallet)', ''], profile: ['A profile', '@username'], reel: ['A reel', 'Reel link or id'],
    url: ['Web page', 'https://…'],
  };
  const STATE_PILL = { live: ['Showing', 'green'], scheduled: ['Scheduled', 'gold'], ended: ['Ended', ''], off: ['Off', ''] };

  /** "2026-12-30T09:30:00" (UTC from the server) -> value for <input type=datetime-local> in local time. */
  function toLocalInput(iso) {
    if (!iso) return '';
    const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : iso + 'Z');
    const pad = (n) => String(n).padStart(2, '0');
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }

  section({
    id: 'banners',
    title: 'Home banners',
    async render(page, actions) {
      const list = h('div', { class: 'list' });

      async function load() {
        const d = await api('GET', '/api/admin/banners');
        if (!d.banners.length) {
          list.replaceChildren(h('div', { class: 'card empty' },
            'No banners yet. Until you add one, the app shows its built-in slides.'));
          return;
        }
        list.replaceChildren(...d.banners.map((b) => {
          const [label, color] = STATE_PILL[b.state] || [b.state, ''];
          const link = LINKS[b.linkType] ? LINKS[b.linkType][0] : b.linkType;
          const linkText = b.linkType === 'profile' ? link + ' @' + (b.linkLabel || '?')
            : (b.linkValue ? link + ': ' + b.linkValue : link);
          return h('div', { class: 'card bn-row' },
            safeUrl(b.imageUrl) ? h('img', { src: safeUrl(b.imageUrl), alt: '' }) : h('div', {}),
            h('div', { class: 'list' },
              h('div', {}, h('strong', {}, [b.title, b.highlight].filter(Boolean).join(' ') || b.tag || '(no text)'), ' ',
                h('span', { class: 'pill ' + color }, label)),
              h('div', { class: 'muted' }, b.subtitle),
              h('div', { class: 'hint' }, 'Tap opens: ' + linkText + ' · Order ' + b.sortOrder +
                (b.startsAt ? ' · From ' + fmtDate(b.startsAt) : '') + (b.endsAt ? ' · Until ' + fmtDate(b.endsAt) : ''))),
            h('div', { class: 'toolbar' },
              h('button', { class: 'btn small', onclick: () => editor(b) }, 'Edit'),
              h('button', { class: 'btn small', onclick: () => toggle(b) }, b.isActive ? 'Turn off' : 'Turn on'),
              h('button', { class: 'btn small danger', onclick: () => remove(b) }, 'Delete')));
        }));
      }

      async function toggle(b) {
        const form = new FormData();
        form.append('isActive', b.isActive ? 'false' : 'true');
        try { await api('PATCH', '/api/admin/banners/' + b.id, form); Admin.toast(b.isActive ? 'Banner turned off.' : 'Banner turned on.'); load(); }
        catch (e) { Admin.toast(e.message, true); }
      }

      async function remove(b) {
        if (!confirm('Delete this banner? Its image is deleted too.')) return;
        try { await api('DELETE', '/api/admin/banners/' + b.id); Admin.toast('Banner deleted.'); load(); }
        catch (e) { Admin.toast(e.message, true); }
      }

      function editor(b) {
        const isNew = !b;
        b = b || { tag: '', title: '', highlight: '', subtitle: '', ctaText: '', linkType: 'none', linkValue: '',
          sortOrder: 0, isActive: true, startsAt: null, endsAt: null, imageUrl: '' };
        const field = (label, input, hint) => h('label', {}, label, input, hint ? h('span', { class: 'hint' }, hint) : null);
        const text = (value, max) => h('input', { value: value || '', maxlength: max });
        const f = {
          image: h('input', { type: 'file', accept: 'image/jpeg,image/png,image/webp' }),
          tag: text(b.tag, 24), title: text(b.title, 40), highlight: text(b.highlight, 40),
          subtitle: text(b.subtitle, 80), ctaText: text(b.ctaText, 20),
          linkType: h('select', {}, Object.entries(LINKS).map(([k, v]) => h('option', { value: k }, v[0]))),
          linkValue: h('input', { value: b.linkType === 'profile' ? (b.linkLabel ? '@' + b.linkLabel : '') : (b.linkValue || '') }),
          sortOrder: h('input', { type: 'number', value: b.sortOrder, min: 0, max: 999 }),
          isActive: h('input', { type: 'checkbox' }),
          startsAt: h('input', { type: 'datetime-local', value: toLocalInput(b.startsAt) }),
          endsAt: h('input', { type: 'datetime-local', value: toLocalInput(b.endsAt) }),
        };
        f.linkType.value = b.linkType;
        f.isActive.checked = b.isActive;

        // Live preview
        const pImg = h('img', { alt: '', hidden: !safeUrl(b.imageUrl), src: safeUrl(b.imageUrl) || undefined });
        const pTag = h('span', { class: 'bn-tag' }); const pTitle = h('div', { class: 'bn-title' });
        const pHl = h('div', { class: 'bn-hl' }); const pSub = h('div', { class: 'bn-sub' });
        const pCta = h('span', { class: 'bn-cta' });
        const preview = h('div', { class: 'bn-preview' }, pImg, h('div', { class: 'shade' }),
          h('div', { class: 'txt' }, pTag, pTitle, pHl, pSub, pCta));
        const sample = (t) => t.replace('{viewers}', '1,240').replace('{lives}', '8');
        const linkRow = field('Link', f.linkValue);
        function refresh() {
          pTag.textContent = f.tag.value; pTag.hidden = !f.tag.value;
          pTitle.textContent = sample(f.title.value); pHl.textContent = sample(f.highlight.value);
          pSub.textContent = sample(f.subtitle.value); pCta.textContent = f.ctaText.value; pCta.hidden = !f.ctaText.value;
          const ph = LINKS[f.linkType.value][1];
          linkRow.style.visibility = ph ? 'visible' : 'hidden'; f.linkValue.placeholder = ph;
        }
        Object.values(f).forEach((el) => el.addEventListener('input', refresh));
        f.linkType.addEventListener('change', refresh);
        f.image.addEventListener('change', () => {
          const file = f.image.files[0];
          if (file) { pImg.src = URL.createObjectURL(file); pImg.hidden = false; }
        });
        refresh();

        const err = h('p', { class: 'error' });
        const save = h('button', { class: 'btn primary', onclick: submit }, isNew ? 'Create banner' : 'Save changes');
        async function submit() {
          err.textContent = '';
          const form = new FormData();
          if (f.image.files[0]) form.append('image', f.image.files[0]);
          else if (isNew) { err.textContent = 'Choose a banner image.'; return; }
          for (const k of ['tag', 'title', 'highlight', 'subtitle', 'ctaText', 'linkType', 'linkValue', 'sortOrder']) {
            form.append(k, f[k].value.trim());
          }
          form.append('isActive', f.isActive.checked ? 'true' : 'false');
          // Local time from the inputs -> UTC for the server; empty clears it.
          form.append('startsAt', f.startsAt.value ? new Date(f.startsAt.value).toISOString() : '');
          form.append('endsAt', f.endsAt.value ? new Date(f.endsAt.value).toISOString() : '');
          save.disabled = true;
          try {
            if (isNew) await api('POST', '/api/admin/banners', form);
            else await api('PATCH', '/api/admin/banners/' + b.id, form);
            Admin.toast(isNew ? 'Banner created.' : 'Banner saved.');
            show();
          } catch (e) { err.textContent = e.message; } finally { save.disabled = false; }
        }

        actions.replaceChildren(h('button', { class: 'btn', onclick: show }, 'Back to list'));
        page.replaceChildren(h('div', { class: 'editor' },
          h('div', { class: 'card' }, h('div', { class: 'form-grid' },
            h('div', { class: 'full' }, field('Image', f.image, 'Wide picture, about 1320 × 600. JPG or PNG. Keep the left side calm so the text stays readable.')),
            field('Small tag', f.tag, 'e.g. LIVE NOW, PK BATTLE'),
            field('Button text', f.ctaText, 'e.g. Join PK'),
            field('Title', f.title),
            field('Gold line', f.highlight),
            h('div', { class: 'full' }, field('Subtitle', f.subtitle, 'Use {viewers} or {lives} to show the real live numbers.')),
            field('When tapped, open', f.linkType),
            linkRow,
            field('Order', f.sortOrder, 'Lower numbers show first.'),
            h('label', { class: 'check', style: 'align-self:center' }, f.isActive, 'Show this banner'),
            field('Start (optional)', f.startsAt, 'Your local time.'),
            field('End (optional)', f.endsAt),
            h('div', { class: 'full toolbar' }, save, err))),
          h('div', {}, h('h2', {}, 'Preview'), preview,
            h('p', { class: 'hint' }, 'Live numbers show sample values here.'))));
      }

      function show() {
        actions.replaceChildren(h('button', { class: 'btn primary', onclick: () => editor(null) }, 'New banner'));
        page.replaceChildren(h('p', { class: 'hint' },
          'Up to 10 banners that are on and inside their dates show on Home, in order. With none, the app shows its built-in slides.'),
          list);
        return load();
      }
      await show();
    },
  });
  // ------------------------------------------------------------------ Users
  const STATE = { active: ['Active', 'green'], deactivated: ['Turned off by owner', ''], banned: ['Banned', 'red'],
    deleted: ['Deleted', ''] };

  section({
    id: 'users',
    title: 'Users',
    async render(page, actions) {
      let q = '';
      let status = 'all';
      let pageNo = 1;
      const list = h('div', { class: 'card' });
      const pager = h('div', { class: 'pager' });
      const tabs = h('div', { class: 'tabs' });
      const search = h('input', { placeholder: 'Search @username, name, email or user id', maxlength: 100 });
      search.style.maxWidth = '360px';
      let timer = null;
      search.addEventListener('input', () => {
        clearTimeout(timer);
        timer = setTimeout(() => { q = search.value.trim(); pageNo = 1; load(); }, 300);
      });
      const TABS = { all: 'All', verified: 'Verified', inactive: 'Banned or off' };
      const drawTabs = () => tabs.replaceChildren(...Object.entries(TABS).map(([k, v]) =>
        h('button', { class: 'tab' + (k === status ? ' active' : ''),
          onclick: () => { status = k; pageNo = 1; drawTabs(); load(); } }, v)));

      const avatar = (u, size) => {
        const el = safeUrl(u.avatarUrl) ? h('img', { class: 'avatar', alt: '', src: safeUrl(u.avatarUrl) })
          : h('span', { class: 'avatar' }, (u.username || '?')[0].toUpperCase());
        el.style.width = el.style.height = size + 'px';
        return el;
      };
      const nameLine = (u) => h('span', {}, h('strong', {}, u.name || u.username), ' ',
        u.isVerified ? h('span', { class: 'tick', title: 'Verified' }, '✔') : null, ' ',
        h('span', { class: 'muted' }, '@' + u.username),
        u.isAdmin ? h('span', { class: 'pill gold', style: 'margin-left:6px' }, 'Admin') : null);
      const statePill = (u) => { const [l, c] = STATE[u.state] || [u.state, '']; return h('span', { class: 'pill ' + c }, l); };

      async function load() {
        const d = await api('GET', '/api/admin/users?status=' + status + '&page=' + pageNo + '&page_size=30' +
          (q ? '&q=' + encodeURIComponent(q) : ''));
        if (!d.users.length) {
          list.replaceChildren(h('div', { class: 'empty' }, q ? 'No one matches “' + q + '”.' : 'No users here.'));
        } else {
          list.replaceChildren(h('table', {},
            h('thead', {}, h('tr', {}, h('th', {}, 'User'), h('th', {}, 'Level'), h('th', {}, 'Followers'),
              h('th', {}, 'Status'), h('th', {}, 'Joined'))),
            h('tbody', {}, d.users.map((u) => h('tr', { class: 'click', onclick: () => detail(u.id) },
              h('td', {}, h('div', { class: 'row', style: 'align-items:center' }, avatar(u, 32), nameLine(u))),
              h('td', {}, u.gifterLevel ? 'Lv ' + u.gifterLevel : h('span', { class: 'muted' }, '–')),
              h('td', {}, u.followersCount.toLocaleString()),
              h('td', {}, statePill(u)),
              h('td', { class: 'muted' }, fmtDate(u.createdAt)))))));
        }
        pager.replaceChildren(h('span', { class: 'muted', style: 'margin-right:auto' }, d.total.toLocaleString() + ' users'),
          h('button', { class: 'btn small', disabled: pageNo === 1, onclick: () => { pageNo--; load(); } }, 'Previous'),
          h('button', { class: 'btn small', disabled: !d.hasMore, onclick: () => { pageNo++; load(); } }, 'Next'));
      }

      async function change(u, path, body, question, done) {
        if (!confirm(question)) return;
        const note = prompt('Note for the log (optional):', '') || '';
        try {
          const fresh = await api('POST', '/api/admin/users/' + u.id + '/' + path, Object.assign(body, { note }));
          Admin.toast(done);
          drawDetail(fresh);
        } catch (e) { Admin.toast(e.message, true); }
      }

      function drawDetail(u) {
        const fact = (label, value) => h('div', {}, h('div', { class: 'muted' }, label), h('div', {}, value));
        const buttons = [];
        if (u.state !== 'deleted') {
          buttons.push(u.isVerified
            ? h('button', { class: 'btn', onclick: () => change(u, 'verify', { verified: false },
              'Remove the verified tick from @' + u.username + '?', 'Tick removed.') }, 'Remove tick')
            : h('button', { class: 'btn primary', onclick: () => change(u, 'verify', { verified: true },
              'Give @' + u.username + ' the verified tick?', 'Verified.') }, 'Verify'));
          if (u.state === 'banned') {
            buttons.push(h('button', { class: 'btn', onclick: () => change(u, 'ban', { banned: false },
              'Lift the ban on @' + u.username + '? They can log in again.', 'Ban lifted.') }, 'Unban'));
          } else if (!u.isAdmin) {
            buttons.push(h('button', { class: 'btn danger', onclick: () => change(u, 'ban', { banned: true },
              'Ban @' + u.username + '? They are signed out everywhere, their lives end and they cannot log in.',
              'User banned.') }, 'Ban'));
          }
        }
        page.replaceChildren(h('div', { class: 'card list' },
          h('div', { class: 'row', style: 'align-items:center' }, avatar(u, 64),
            h('div', { class: 'grow' }, nameLine(u), h('div', {}, statePill(u))),
            h('div', { class: 'toolbar', style: 'margin:0' }, buttons)),
          u.bio ? h('div', { class: 'quote' }, u.bio) : null,
          h('div', { class: 'facts' },
            fact('Email', u.email || '–'),
            fact('User id', u.id),
            fact('Joined', fmtDate(u.createdAt)),
            fact('Last login', u.lastLoginAt ? fmtDate(u.lastLoginAt) : '–'),
            fact('Followers / following', u.followersCount.toLocaleString() + ' / ' + u.followingCount.toLocaleString()),
            fact('Reels', u.reelsCount.toLocaleString()),
            fact('Gifter level', u.gifterLevel ? 'Lv ' + u.gifterLevel : 'None yet'),
            fact('Coins spent on gifts', u.totalCoinsSpent.toLocaleString()),
            fact('Coins / diamonds now', u.coins.toLocaleString() + ' / ' + u.diamonds.toLocaleString()),
            fact('Open reports about them', u.openReports ? h('span', { class: 'pill red' }, String(u.openReports)) : '0'))));
      }

      async function detail(id) {
        actions.replaceChildren(h('button', { class: 'btn', onclick: show }, 'Back to list'));
        try { drawDetail(await api('GET', '/api/admin/users/' + id)); } catch (e) { Admin.toast(e.message, true); }
      }

      function show() {
        actions.replaceChildren();
        drawTabs();
        page.replaceChildren(h('div', { class: 'toolbar' }, search, tabs), list, pager);
        return load();
      }
      await show();
    },
  });
  section({ id: 'gifts', title: 'Gifts & coins', soon: true });
  section({ id: 'payouts', title: 'Payouts', soon: true });

  // ------------------------------------------------------------------ Activity log
  section({
    id: 'log',
    title: 'Activity log',
    async render(page) {
      let pageNo = 1;
      const load = async () => {
        const d = await api('GET', '/api/admin/actions?page=' + pageNo + '&page_size=50');
        if (!d.actions.length) {
          page.replaceChildren(h('div', { class: 'card empty' }, 'No admin changes yet.'));
          return;
        }
        page.replaceChildren(
          h('div', { class: 'card' }, h('table', {},
            h('thead', {}, h('tr', {}, h('th', {}, 'When'), h('th', {}, 'Admin'), h('th', {}, 'Action'),
              h('th', {}, 'Item'), h('th', {}, 'Details'))),
            h('tbody', {}, d.actions.map((a) => h('tr', {},
              h('td', { class: 'muted' }, fmtDate(a.createdAt)),
              h('td', {}, '@' + a.adminUsername),
              h('td', {}, a.action),
              h('td', { class: 'muted' }, a.targetType ? a.targetType + ' ' + a.targetId.slice(0, 8) : ''),
              h('td', { class: 'muted' }, Object.entries(a.details || {}).map(([k, v]) => k + ': ' + v).join(', ')),
            ))),
          )),
          h('div', { class: 'pager' },
            h('button', { class: 'btn small', disabled: pageNo === 1, onclick: () => { pageNo--; load(); } }, 'Newer'),
            h('button', { class: 'btn small', disabled: !d.hasMore, onclick: () => { pageNo++; load(); } }, 'Older'),
          ),
        );
      };
      await load();
    },
  });
})();
