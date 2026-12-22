// Pane router: one visible section, hash-synced, no page scroll.
// Runs on the home page only (it has the #sidebar); the guide pages keep
// their own single static section and only use the pickers / theme below.
const main = document.getElementById('main');
if (document.getElementById('sidebar')) {
  const links = [...document.querySelectorAll('nav.side a[data-pane]')];
  document.querySelectorAll('a[data-pane]:not(nav.side a)').forEach(a =>
    a.addEventListener('click', () => show(a.dataset.pane)));
  const panes = [...document.querySelectorAll('.pane')];
  function show(name, push) {
    if (!document.getElementById('pane-' + name)) name = 'overview';
    panes.forEach(p => p.classList.toggle('on', p.id === 'pane-' + name));
    links.forEach(a => {
      const on = a.dataset.pane === name;
      a.classList.toggle('on', on);
      if (on) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
    if (push !== false && location.hash !== '#' + name) history.replaceState(null, '', '#' + name);
    main.scrollTop = 0;
    document.getElementById('sidebar').classList.remove('open');
  }
  // Nav clicks route instantly; the hash change would do it a tick later anyway.
  links.forEach(a => a.addEventListener('click', () => show(a.dataset.pane)));
  window.addEventListener('hashchange', () => show(location.hash.slice(1) || 'overview', false));
  show(location.hash.slice(1) || 'overview', false);
}
// Theme toggle, persisted.
const t = document.getElementById('themeBtn');
function paintThemeBtn() {
  if (!t) return;
  const dark = document.documentElement.dataset.theme === 'dark';
  t.textContent = dark ? '☾' : '☀';
  t.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
}
const saved = localStorage.getItem('fm-theme');
if (saved) document.documentElement.dataset.theme = saved;
paintThemeBtn();
if (t) t.onclick = () => {
  const el = document.documentElement;
  el.dataset.theme = el.dataset.theme === 'dark' ? 'light' : 'dark';
  localStorage.setItem('fm-theme', el.dataset.theme);
  paintThemeBtn();
};
const menuBtn = document.getElementById('menuBtn');
if (menuBtn) menuBtn.onclick = e => {
  const open = document.getElementById('sidebar').classList.toggle('open');
  e.currentTarget.setAttribute('aria-expanded', open ? 'true' : 'false');
};
// Skip link: focus main without touching the hash (unknown hashes fall back to Overview).
const skipLink = document.querySelector('.skip');
if (skipLink) skipLink.addEventListener('click', e => {
  e.preventDefault();
  main.focus();
});
// Screenshot pickers: each pane's list drives that pane's own viewer.
const allPicks = [];
document.querySelectorAll('.picker').forEach(picker => {
  const picks = [...picker.querySelectorAll('.picklist .pick')];
  const shotFig = picker.querySelector('.shot.viewer');
  const shotView = picker.querySelector('.shotview');
  const shotDesc = picker.querySelector('.shotdesc');
  picks.forEach(p => p.setAttribute('aria-controls', shotFig.id));
  function selectShot(el, focus) {
    picks.forEach(p => {
      const on = p === el;
      p.setAttribute('aria-selected', on ? 'true' : 'false');
      p.tabIndex = on ? 0 : -1;
    });
    shotView.src = el.getAttribute('href');
    shotView.alt = el.dataset.alt;
    shotView.width = el.dataset.w;
    shotView.height = el.dataset.h;
    shotView.setAttribute('aria-labelledby', el.id);
    if (el.dataset.desc) {
      shotDesc.innerHTML = el.dataset.desc;
      shotDesc.style.display = 'block';
    } else {
      shotDesc.style.display = 'none';
    }
    shotFig.hidden = false;
    if (focus) el.focus();
  }
  picks.forEach((el, i) => {
    el.addEventListener('click', e => { e.preventDefault(); selectShot(el); });
    el.addEventListener('keydown', e => {
      const step = (e.key === 'ArrowDown' || e.key === 'ArrowRight') ? 1
                 : (e.key === 'ArrowUp' || e.key === 'ArrowLeft') ? -1 : 0;
      if (!step) return;
      e.preventDefault();
      selectShot(picks[(i + step + picks.length) % picks.length], true);
    });
  });
  selectShot(picks[0], false);
  allPicks.push(...picks);
});
// Release tiles and the combined Releases pane share one fetch per window.
(function () {
  const KEY = 'fm-rel8';
  const isVer = t => /^v?\d+\.\d+/i.test(t || '');
  const put = (id, value, url) => {
    const el = document.getElementById(id);
    if (!el) return;
    if (value) el.textContent = value;
    if (url) el.closest('a').href = url;
  };
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const inline = s => s.split(/(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\(https:\/\/[^)\s]+\))/g).map(part => {
    let m;
    if ((m = /^\*\*(.+)\*\*$/.exec(part))) return '<b>' + esc(m[1]) + '</b>';
    if ((m = /^`(.+)`$/.exec(part))) return '<code>' + esc(m[1]) + '</code>';
    if ((m = /^\[([^\]]+)\]\((https:\/\/[^)\s]+)\)$/.exec(part))) {
      try { const u = new URL(m[2]); if (u.protocol === 'https:') return '<a href="' + esc(u.href) + '" rel="noopener">' + esc(m[1]) + '</a>'; } catch (e) {}
    }
    return esc(part);
  }).join('');
  const md = src => {
    let html = '', inList = false;
    for (const raw of String(src || '').split(/\r?\n/)) {
      const line = raw.trim();
      if (/^[-*] /.test(line)) { if (!inList) { html += '<ul>'; inList = true; } html += '<li>' + inline(line.slice(2)) + '</li>'; continue; }
      if (inList) { html += '</ul>'; inList = false; }
      if (!line) continue;
      if (/^#{1,4} /.test(line)) { html += '<h3>' + inline(line.replace(/^#+ /, '')) + '</h3>'; continue; }
      html += '<p>' + inline(line) + '</p>';
    }
    return html + (inList ? '</ul>' : '');
  };
  const date = s => s ? new Date(s).toLocaleDateString(undefined, { day: '2-digit', month: 'short', year: 'numeric' }) : '';
  function render(list) {
    const box = document.getElementById('releaseList');
    if (!box || !list || !list.length) return;
    const latest = list.find(r => !r.prerelease) || list[0];
    box.replaceChildren();
    const current = document.createElement('details');
    current.className = 'rel release-current';
    current.name = 'releases';
    current.open = true;
    const head = document.createElement('summary'); head.className = 'release-head';
    const title = document.createElement('h2'); title.textContent = latest.tag_name;
    const time = document.createElement('time'); time.textContent = date(latest.published_at);
    head.append(title, time); current.append(head);
    const body = document.createElement('div'); body.className = 'release-body'; body.innerHTML = md(latest.body);
    current.append(body);
    box.append(current);
    const older = list.filter(r => r !== latest);
    if (!older.length) return;
    const section = document.createElement('section'); section.className = 'release-older';
    const heading = document.createElement('h2'); heading.textContent = 'Earlier releases'; section.append(heading);
    older.forEach(r => {
      const d = document.createElement('details'); d.className = 'rel'; d.name = 'releases';
      const summary = document.createElement('summary');
      const tag = document.createElement('span'); tag.className = 'tag'; tag.textContent = r.tag_name;
      const when = document.createElement('time'); when.textContent = date(r.published_at);
      summary.append(tag);
      if (r.prerelease) { const chip = document.createElement('span'); chip.className = 'chip'; chip.textContent = 'pre-release'; summary.append(chip); }
      summary.append(when); d.append(summary);
      const notes = document.createElement('div'); notes.className = 'release-body'; notes.innerHTML = md(r.body);
      d.append(notes);
      section.append(d);
    });
    box.append(section);
  }
  const apply = data => {
    put('verLatest', data.latest, data.latestUrl);
    render(data.releases);
  };
  try { const cached = JSON.parse(sessionStorage.getItem(KEY)); if (cached) { apply(cached); return; } } catch (e) {}
  fetch('https://api.github.com/repos/Kohan-Mucan/FareverMod/releases?per_page=10')
    .then(r => r.ok ? r.json() : Promise.reject(r.status))
    .then(list => {
      const stable = list.find(r => !r.prerelease && isVer(r.tag_name));
      const data = {
        latest: (list.find(r => !r.prerelease && isVer(r.tag_name)) || {}).tag_name,
        latestUrl: stable && stable.html_url,
        releases: list.slice(0, 10)
      };
      apply(data);
      try { sessionStorage.setItem(KEY, JSON.stringify(data)); } catch (e) {}
    })
    .catch(() => {}); // release links and notes remain available on GitHub
})();

// Lightbox: click any screenshot to open it large. Esc, the close button or a click outside closes it.
(function () {
  const box = document.createElement('dialog');
  box.className = 'lightbox';
  const card = document.createElement('div');
  card.className = 'lb-card';
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'lb-close';
  close.setAttribute('aria-label', 'Close');
  close.textContent = '✕';
  const big = document.createElement('img');
  const cap = document.createElement('p');
  cap.className = 'lb-cap';
  const hint = document.createElement('p');
  hint.className = 'lb-hint';
  hint.textContent = 'Click outside the picture or press Esc to close';
  card.append(close, big, cap, hint);
  box.append(card);
  document.body.append(box);
  close.addEventListener('click', () => box.close());
  document.addEventListener('click', e => {
    const img = e.target.closest('.shot img');
    if (!img || img.closest('dialog') || img.closest('#ov-shot')) return;
    big.src = img.currentSrc || img.src;
    big.alt = img.alt || '';
    const first = img.closest('figure') && img.closest('figure').querySelector('.shotdesc p');
    cap.textContent = first ? first.textContent : (img.alt || '');
    cap.hidden = !cap.textContent;
    box.showModal();
  });
  box.addEventListener('click', e => { if (e.target === box) box.close(); });
})();
