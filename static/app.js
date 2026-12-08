const ICON_LOCKED = `<svg viewBox="0 0 64 64" width="18" height="18" xmlns="http://www.w3.org/2000/svg">
  <rect x="10" y="26" width="44" height="34" rx="6" fill="#E21B1B" stroke="#fff" stroke-width="2" stroke-opacity="0.35"/>
  <path d="M18 26 V18 A14 14 0 0 1 46 18 V26" fill="none" stroke="#C0392B" stroke-width="8" stroke-linecap="round"/>
  <circle cx="32" cy="43" r="5" fill="#fff"/>
  <rect x="28" y="43" width="8" height="12" rx="2" fill="#fff"/>
</svg>`;

const ICON_UNLOCKED = `<svg viewBox="0 0 64 64" width="18" height="18" xmlns="http://www.w3.org/2000/svg">
  <rect x="10" y="26" width="44" height="34" rx="6" fill="#4CAF50" stroke="#fff" stroke-width="2" stroke-opacity="0.35"/>
  <path d="M18 26 V18 A14 14 0 0 1 50 12" fill="none" stroke="#388E3C" stroke-width="8" stroke-linecap="round"/>
  <path d="M18 26 H50" fill="none" stroke="#388E3C" stroke-width="8" stroke-linecap="round"/>
  <circle cx="32" cy="43" r="5" fill="#fff"/>
  <rect x="28" y="43" width="8" height="12" rx="2" fill="#fff"/>
</svg>`;

let bwChart = null;
let bwPeaks = [];
let bwEvents = [];
let bwTimes = [];

function formatDuration(minutes) {
  if (minutes === null || minutes === undefined || isNaN(minutes)) return '—';
  if (minutes < 60) return `${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (m === 0) return `${h} h`;
  return `${h} h ${m} min`;
}

const DEVICE_ICONS = {
  smartphone: '📱', phone: '📱', tablet: '📱',
  desktop: '🖥️',
  laptop: '💻',
  tv: '📺', television: '📺',
  console: '🎮', game_console: '🎮',
  printer: '🖨️',
  robot: '🤖',
  light: '💡',
  speaker: '🎵',
  music: '🎶',
  wearable: '⌚',
  other: '🔌',
  default: '🌐'
};

const TYPE_CHOICES = ['smartphone','laptop','desktop','tablet','tv','console','printer','robot','light','speaker','wearable','other'];

const SERVICE_LABELS = {
  tiktok: 'TikTok', youtube: 'YouTube', instagram: 'Instagram', snapchat: 'Snapchat',
  facebook: 'Facebook', twitter: 'X / Twitter', discord: 'Discord', whatsapp: 'WhatsApp',
  telegram: 'Telegram', netflix: 'Netflix', spotify: 'Spotify', apple: 'Apple',
  google: 'Google', openai: 'IA / ChatGPT', copilot: 'Copilot', gemini: 'Gemini',
  roblox: 'Roblox', minecraft: 'Minecraft', fortnite: 'Fortnite', epicgames: 'Epic Games',
  steam: 'Steam',
  amazon: 'Amazon', microsoft: 'Microsoft', cloudflare: 'Cloudflare'
};

const SERVICE_COLORS = {
  tiktok: '#ff0050', youtube: '#ff0000', instagram: '#e1306c', snapchat: '#f7c800',
  facebook: '#1877f2', twitter: '#1d9bf0', discord: '#5865f2', whatsapp: '#25d366',
  telegram: '#229ed9', netflix: '#e50914', spotify: '#1db954', apple: '#a2aaad',
  google: '#4285f4', openai: '#10a37f', copilot: '#0f6cbd', gemini: '#4e8df5',
  roblox: '#e2231a', minecraft: '#44a340', fortnite: '#2a9df4', epicgames: '#2a2a2a',
  amazon: '#ff9900', microsoft: '#00a4ef', cloudflare: '#f6821f', steam: '#66c0f4',
  gaming: '#8b5cf6'
};

function colorForService(key) {
  if (SERVICE_COLORS[key]) return SERVICE_COLORS[key];
  if (!key) return '#9ca3af';
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) % 360;
  return `hsl(${h}, 70%, 45%)`;
}

function relativeTime(ts) {
  const diff = Math.floor((Date.now() - new Date(ts).getTime()) / 1000);
  if (diff < 5) return "à l'instant";
  if (diff < 60) return `il y a ${diff} s`;
  if (diff < 5400) return `il y a ${Math.floor(diff / 60)} min`;
  return new Date(ts).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

let profilesCache = [];
let staticLeasesCache = [];
let staticLeaseSort = {col: 'mac', asc: true};

function navigateTo(section) {
  const targetId = (section === 'devices' || section === 'bandwidth') ? '' : section;
  window.location.hash = targetId;
  updateSectionSelect();
  if (targetId) {
    const el = document.getElementById(targetId);
    if (el) el.scrollIntoView({ behavior: 'smooth' });
  } else {
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }
  if (section === 'history') historyMaybeLoad();
  if (section === 'profiling') loadProfiling();
  if (section === 'live') loadLiveFeed();
  if (section === 'wifi') loadWifiSchedules();
}

function updateSectionSelect() {
  const select = document.getElementById('section-select');
  if (!select) return;
  const hash = window.location.hash.replace('#', '') || 'bandwidth';
  select.value = ['profiling', 'live', 'bandwidth', 'devices', 'history', 'wifi', 'static-leases', 'blocks'].includes(hash) ? hash : 'bandwidth';
}

window.addEventListener('hashchange', () => { updateSectionSelect(); historyMaybeLoad(); });
window.addEventListener('load', () => {
  updateSectionSelect();
  const hash = window.location.hash.replace('#', '');
  if (hash) {
    const el = document.getElementById(hash);
    if (el) setTimeout(() => el.scrollIntoView({ behavior: 'smooth' }), 100);
  }
  historyMaybeLoad();
  loadProfiling();
  loadLiveFeed();
});

function initTheme() {
  const saved = localStorage.getItem('theme');
  const isDark = saved === 'dark' || (!saved && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.body.classList.toggle('dark', isDark);
  updateThemeIcon(isDark);
}

function updateThemeIcon(isDark) {
  const btn = document.getElementById('theme-toggle');
  if (btn) btn.textContent = isDark ? '☀️' : '🌙';
}

function toggleTheme() {
  const isDark = document.body.classList.toggle('dark');
  localStorage.setItem('theme', isDark ? 'dark' : 'light');
  updateThemeIcon(isDark);
}

function deviceIcon(type) {
  return DEVICE_ICONS[type?.toLowerCase()] || DEVICE_ICONS.default;
}

function formatRate(rate) {
  if (rate === null || rate === undefined || rate === '') return '—';
  const n = Number(rate);
  if (isNaN(n)) return '—';
  if (n > 1_000_000) return (n / 1_000_000).toFixed(1) + ' Mo/s';
  if (n > 1000) return (n / 1000).toFixed(1) + ' ko/s';
  return n.toFixed(0) + ' o/s';
}

function formatDate(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString();
}

async function api(path, opts = {}) {
  if (opts.body && !opts.headers) opts.headers = { 'Content-Type': 'application/json' };
  // AbortController: si le tunnel SSH est coupé, le fetch reste pending
  // indéfiniment et les panneaux restent bloqués sur « Chargement ».
  if (!opts.signal) {
    const ac = new AbortController();
    setTimeout(() => ac.abort(), 15000);
    opts.signal = ac.signal;
  }
  const res = await fetch(path, { cache: 'no-store', ...opts });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`${res.status}: ${text}`);
  }
  return res.json();
}

// ==================== Widget coupures WiFi (sidebar) ====================

function wifiCutUntilLabel(endTime) {
  // "désactivé jusqu'à 6h du matin" (format Free Connect)
  const [h, m] = (endTime || '').split(':');
  if (h === undefined) return '';
  const hour = parseInt(h, 10);
  const suffix = (m && parseInt(m, 10) !== 0) ? `h${m}` : 'h';
  const morning = hour < 12 ? ' du matin' : '';
  return `désactivé jusqu'à ${hour}${suffix}${morning}`;
}

async function loadWifiCutsWidget() {
  const wrap = document.getElementById('wifi-cuts-widget');
  if (!wrap) return;
  try {
    const [data, external] = await Promise.all([
      api('/api/wifi-schedule'),
      api('/api/wifi-schedule/external').catch(() => []),
    ]);
    if (!data.length && !external.length) {
      wrap.style.display = 'none';
      return;
    }
    wrap.style.display = '';
    const items = data.map(s => {
      const nameOf = m => {
        const dev = allDevices.find(d => (d.mac || '').toLowerCase() === (m || '').toLowerCase());
        return dev ? (dev.custom_name || dev.name) : m;
      };
      const stateCls = s.applied ? 'cut-on' : (s.active_now ? 'cut-pending' : 'cut-off');
      const stateIcon = s.applied ? '🔴' : (s.active_now ? '⏳' : '⚪');
      const detail = s.applied
        ? wifiCutUntilLabel(s.end_time)
        : `${escapeHtml(s.start_time)} → ${escapeHtml(s.end_time)}`;
      const daysMini = (s.days_labels || []).map(d => d.slice(0, 2)).join(' ') || '—';
      return `<div class="wifi-cut-row ${stateCls}" onclick="location.hash='wifi'" title="${s.applied ? wifiCutUntilLabel(s.end_time) : (s.active_now ? 'fenêtre en cours' : (s.enabled ? 'hors fenêtre' : 'plan désactivé'))}">
        <span class="wifi-cut-state">${stateIcon}</span>
        <div class="wifi-cut-info">
          <div class="wifi-cut-name">${escapeHtml(s.profile_name)}</div>
          <div class="wifi-cut-detail">${detail}</div>
          <div class="wifi-cut-days">${daysMini}${(s.excluded_macs || []).length ? ' · 🛡 ' + s.excluded_macs.map(nameOf).join(', ') : ''}</div>
        </div>
      </div>`;
    }).join('');
    const extItems = external.map(x => `
      <div class="wifi-cut-row cut-on" title="Coupure créée depuis l'appli Free Connect (non gérée ici)">
        <span class="wifi-cut-state">📵</span>
        <div class="wifi-cut-info">
          <div class="wifi-cut-name">${escapeHtml(x.hostname || x.mac)}</div>
          <div class="wifi-cut-detail">coupure manuelle · appli Free Connect</div>
        </div>
      </div>`).join('');
    wrap.innerHTML = `<div class="wifi-cut-title">🌙 Coupures WiFi</div>${items}${extItems}`;
  } catch (e) {
    wrap.style.display = 'none';
  }
}

setInterval(loadWifiCutsWidget, 30000);
loadWifiCutsWidget();

function escapeHtml(str) {
  return String(str ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

async function loadToggle() {
  const label = document.getElementById('mode-dns-label');
  const input = document.getElementById('toggle-input');
  const row = document.getElementById('toggle-row');
  const hint = document.getElementById('toggle-hint');
  const textOn = document.getElementById('toggle-text-on');
  const textOff = document.getElementById('toggle-text-off');

  try {
    const state = await api('/api/toggle/state');
    const desired = state.desired || 'proxy';
    const ready = state.ready;
    const proxyActive = desired === 'proxy';

    input.checked = proxyActive;
    input.disabled = !ready;

    if (!ready) {
      label.textContent = 'API Freebox non configurée';
      hint.textContent = 'Exécutez scripts/pair_freebox.py';
      textOn.classList.toggle('active', false);
      textOff.classList.toggle('active', false);
      return;
    }

    label.textContent = proxyActive ? 'Mode proxy actif' : 'Mode classique actif';
    textOn.classList.toggle('active', proxyActive);
    textOff.classList.toggle('active', !proxyActive);
    hint.textContent = state.actual?.error ? 'Erreur lecture Freebox' : '';
  } catch (e) {
    label.textContent = 'Toggle indisponible';
    input.disabled = true;
    hint.textContent = e.message;
  }
}

const toggleInput = document.getElementById('toggle-input');
toggleInput.addEventListener('change', async () => {
  toggleInput.disabled = true;
  try {
    const next = toggleInput.checked ? '/api/toggle/proxy' : '/api/toggle/classic';
    await api(next, { method: 'POST' });
    await loadToggle();
  } catch (e) {
    alert('Erreur toggle : ' + e.message);
    await loadToggle();
  } finally {
    toggleInput.disabled = false;
  }
});

let allDevices = [];

async function loadDevices() {
  const [data, profiles] = await Promise.all([api('/api/devices'), api('/api/profiles')]);
  allDevices = data;
  profilesCache = profiles;
  populateLiveFilters(profiles);
  ensureWifiProfileSelect();
  const online = data.filter(d => d.connected).length;
  document.getElementById('kpi-devices').textContent = data.length;
  document.getElementById('kpi-online').textContent = online;
  renderDevices();
}

function renderDevices() {
  const container = document.getElementById('device-list');
  const query = '';
  const statusFilter = document.getElementById('device-status-filter')?.value || 'online';
  let data = allDevices;
  if (statusFilter === 'online') data = data.filter(d => d.connected);
  else if (statusFilter === 'offline') data = data.filter(d => !d.connected);
  if (!data.length) {
    container.innerHTML = '<p class="empty">Aucun appareil trouvé</p>';
    return;
  }
  const profileOptions = [
    '<option value="">— Profil —</option>',
    ...profilesCache.map(p => `<option value="${p.id}">${p.avatar || '👤'} ${p.name}</option>`),
    '<option value="__new__">+ Nouveau profil</option>'
  ].join('');
  container.innerHTML = data.map(d => `
    <div class="device-card ${d.connected ? 'online' : 'offline'}">
      <div class="device-header">
        <div class="device-type-wrap">
          <button class="device-icon" onclick="openTypePicker('${d.mac}')" title="Changer l'icône">${deviceIcon(d.type)}</button>
          <div id="type-picker-${d.mac}" class="type-picker" style="display:none">
            ${TYPE_CHOICES.map(t => `<button class="type-choice" onclick="changeDeviceType('${d.mac}', '${t}')" title="${t}">${deviceIcon(t)}</button>`).join('')}
          </div>
        </div>
        <div class="device-badges">
          <div class="device-status ${d.connected ? 'online' : 'offline'}">
            <span class="status-dot ${d.connected ? 'online' : 'offline'}"></span>
            ${d.connected ? 'En ligne' : 'Hors ligne'}
          </div>
          ${d.interface_type && d.interface_type !== 'unknown' ? `<div class="device-interface ${d.interface_type}">${d.interface_type.toUpperCase()}</div>` : ''}
        </div>
      </div>
      <h4 class="device-name">${d.name || d.mac}</h4>
      <div class="device-edit" id="device-edit-${d.mac}" style="display:none">
        <input type="text" id="device-name-input-${d.mac}" class="input" value="${(d.name || '').replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;')}" placeholder="Nom de l'appareil">
        <select id="device-type-input-${d.mac}" class="input">
          <option value="">Type…</option>
          ${TYPE_CHOICES.map(t => `<option value="${t}" ${d.type === t ? 'selected' : ''}>${deviceIcon(t)} ${t}</option>`).join('')}
        </select>
        <button class="btn btn-primary" onclick="saveDeviceEdit('${d.mac}')">💾 Enregistrer</button>
        <button class="btn btn-secondary" onclick="toggleDeviceEdit('${d.mac}')">✕</button>
      </div>
      <div class="device-meta">
        ${d.mac}${d.ip ? ' · ' + d.ip : ''}${d.interface_type && d.interface_type !== 'unknown' ? ' · ' + d.interface_type.toUpperCase() : ''}
      </div>
      ${d.vendor ? `<div class="device-vendor">🏢 ${d.vendor}${d.type_hint ? ` · type probable : <strong>${d.type_hint}</strong>` : ''}</div>` : ''}
      ${d.os_info ? `<div class="device-os"><strong>OS</strong> ${d.os_info}</div>` : ''}
      ${d.open_ports ? `<div class="device-ports"><strong>Ports</strong> ${Array.isArray(d.open_ports) ? d.open_ports.join(', ') : d.open_ports}</div>` : ''}
      <div class="device-stats">
        <div class="device-stat">
          <span>Débit descendant</span>
          <strong>${formatRate(d.rx_rate)}</strong>
        </div>
        <div class="device-stat">
          <span>Débit montant</span>
          <strong>${formatRate(d.tx_rate)}</strong>
        </div>
      </div>
      <select class="profile-select" onchange="handleProfileChange('${d.mac}', this)">
        ${profileOptions.replace(`value="${d.profile_id}"`, `value="${d.profile_id}" selected`)}
      </select>
      <div class="device-actions">
        <button class="btn btn-icon ${d.blocked ? 'btn-blocked' : ''}" onclick="toggleDeviceBlock('${d.mac}', this)" title="${d.blocked ? 'Débloquer' : 'Bloquer'}">${d.blocked ? ICON_LOCKED : ICON_UNLOCKED}</button>
        <button class="btn btn-icon" onclick="toggleDeviceEdit('${d.mac}')" title="Éditer / Renommer">✏️</button>
        <button class="btn btn-pause" onclick="pauseDevice('${d.mac}', '${(d.name || d.mac).replace(/'/g, "\\'")}')" title="Pause temporaire">⏸</button>
        ${d.connected && d.ip ? `<button class="btn btn-icon" onclick="scanDevice('${d.mac}', '${(d.name || d.mac).replace(/'/g, "\\'")}')" title="Scanner nmap">🔍</button>` : ''}
        ${d.connected && d.ip && !staticLeasesCache.some(l => l.mac.toLowerCase() === d.mac.toLowerCase()) ? `<button class="btn btn-icon" onclick="pinDevice('${d.mac}', '${d.ip}', '${(d.name || '').replace(/'/g, "\\'")}')">📌</button>` : ''}
      </div>
      <div id="nmap-result-${d.mac}" class="nmap-result" style="display:none"></div>
    </div>
  `).join('');
}

async function handleProfileChange(mac, select) {
  const value = select.value;
  if (value === '__new__') {
    const name = prompt('Nom du profil (ex: Enfant3) :');
    if (!name) { loadDevices(); return; }
    const color = prompt('Couleur hex (#3b82f6) :') || '#3b82f6';
    const avatar = prompt('Emoji (👤) :') || '👤';
    const res = await api('/api/profiles', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name, color, avatar})
    });
    await api(`/api/devices/${mac}/profile`, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({profile_id: res.id})
    });
  } else {
    const profileId = value ? parseInt(value, 10) : null;
    await api(`/api/devices/${mac}/profile`, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({profile_id: profileId})
    });
  }
  loadDevices();
}

function toggleDeviceEdit(mac) {
  const el = document.getElementById('device-edit-' + mac);
  if (!el) return;
  el.style.display = el.style.display === 'none' ? 'flex' : 'none';
  if (el.style.display !== 'none') {
    document.getElementById('device-name-input-' + mac)?.focus();
  }
}

async function saveDeviceEdit(mac) {
  const name = (document.getElementById('device-name-input-' + mac)?.value || '').trim();
  const type = document.getElementById('device-type-input-' + mac)?.value || null;
  const payload = {};
  if (name) payload.name = name;
  if (type) payload.type = type;
  if (!Object.keys(payload).length) {
    toggleDeviceEdit(mac);
    return;
  }
  try {
    await api(`/api/devices/${mac}`, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
  } catch (e) {
    alert('Échec de la sauvegarde : ' + e.message);
    return;
  }
  toggleDeviceEdit(mac);
  await loadDevices();
}

async function pauseDevice(mac, label) {
  const mins = prompt(`Pause ${label} pendant combien de minutes ?`, '15');
  if (!mins) return;
  await api('/api/pause', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({target_type: 'device', target_id: mac, duration_minutes: parseInt(mins)})
  });
  loadBlocks();
}

async function toggleDeviceBlock(mac, btn) {
  btn.disabled = true;
  try {
    const blocked = btn.classList.contains('btn-blocked');
    if (!blocked) {
      await api(`/api/devices/${mac}/block`, {method: 'POST'});
    } else {
      await api(`/api/devices/${mac}/unblock`, {method: 'POST'});
    }
    loadDevices();
    loadBlocks();
  } finally {
    btn.disabled = false;
  }
}

async function loadBandwidth() {
  try {
    const current = await api('/api/connection');
    const history = await api('/api/connection/history');
    if (history.points && history.points.length) {
      const from = new Date(history.points[0].time * 1000).toISOString();
      const to = new Date(history.points[history.points.length - 1].time * 1000).toISOString();
      try {
        bwEvents = await api(`/api/events?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`) || [];
      } catch (e) {
        bwEvents = [];
      }
    }
    const downPct = current.bandwidth_down ? Math.min(100, (current.rate_down / current.bandwidth_down) * 100) : 0;
    const upPct = current.bandwidth_up ? Math.min(100, (current.rate_up / current.bandwidth_up) * 100) : 0;
    const downPoints = history.points.map(p => p.rate_down);
    const upPoints = history.points.map(p => p.rate_up);
    const downAvg = downPoints.reduce((a,b)=>a+b,0) / downPoints.length;
    const upAvg = upPoints.reduce((a,b)=>a+b,0) / upPoints.length;
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    set('bw-down-cur', formatBits(current.rate_down));
    set('bw-up-cur', formatBits(current.rate_up));
    set('bw-down-avg', formatBits(downAvg));
    set('bw-up-avg', formatBits(upAvg));
    set('bw-down-max', formatBits(Math.max(...downPoints)));
    set('bw-up-max', formatBits(Math.max(...upPoints)));
    const downBar = document.getElementById('bw-down-bar');
    const upBar = document.getElementById('bw-up-bar');
    if (downBar) downBar.style.width = downPct + '%';
    if (upBar) upBar.style.width = upPct + '%';
    document.getElementById('bw-state').textContent = `${current.media ? current.media.toUpperCase() : ''} · ${current.state || ''}`;
    bwPeaks = history.peaks || [];
    renderBandwidthSparkline(history.points);
  } catch (e) {
    document.getElementById('bw-state').textContent = 'Indisponible';
  }
}

function renderBandwidthPeaks(points) {
  const peaks = bwPeaks || (points && points.__peaks) || [];
  if (bwChart) { bwChart.$peaks = peaks; bwChart.update('none'); }
  renderBandwidthPeakList(peaks);
  return peaks;
}

// Légende des pics : service + profils consommateurs avec compteur de temps
function renderBandwidthPeakList(peaks) {
  const el = document.getElementById('bw-peaks');
  if (!el) return;
  if (!peaks || !peaks.length) { el.innerHTML = ''; return; }
  el.innerHTML = peaks.map(pk => {
    const t = new Date(pk.time * 1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'});
    const svc = pk.service
      ? `${SERVICE_ICONS[pk.service] || ''} ${SERVICE_LABELS[pk.service] || pk.service}`
      : 'non résolu';
    const pro = (pk.profiles || []).slice(0, 4).map(p =>
      `<span class="bw-peak-profile"${p.color ? ` style="border-color:${p.color}"` : ''}>` +
      `${p.avatar || '👤'} ${p.name} · ${formatDuration(p.minutes)}</span>`).join('');
    return `<div class="bw-peak-row">` +
      `<span class="bw-peak-time">▲ ${t}</span>` +
      `<span class="bw-peak-service">${svc}</span>${pro}</div>`;
  }).join('');
}

const bwPeakPlugin = {
  id: 'bwPeakLabels',
  afterDatasetsDraw(chart) {
    const peaks = chart.$peaks || [];
    if (!peaks.length) return;
    const meta = chart.getDatasetMeta(0);
    if (!meta || !meta.data) return;
    const ctx = chart.ctx;
    const area = chart.chartArea;
    peaks.forEach((pk, rank) => {
      const el = meta.data[pk.idx];
      if (!el || el.x < area.left || el.x > area.right) return;
      const label = pk.service
        ? `${(SERVICE_ICONS[pk.service] || '')} ${(SERVICE_LABELS[pk.service] || pk.service).slice(0, 16)}`
        : 'non résolu';
      const color = pk.service ? colorForService(pk.service) : '#94a3b8';
      const y = Math.max(area.top + 12, el.y - 14 - (rank % 3) * 11);
      ctx.save();
      ctx.font = '600 10.5px Inter, system-ui, sans-serif';
      const w = ctx.measureText(label).width + 10;
      const x = Math.min(Math.max(el.x - w / 2, area.left + 2), area.right - w - 2);
      ctx.fillStyle = 'rgba(10,12,20,0.78)';
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      if (ctx.roundRect) {
        ctx.beginPath(); ctx.roundRect(x, y - 11, w, 14, 4); ctx.fill(); ctx.stroke();
      } else {
        ctx.fillRect(x, y - 11, w, 14);
      }
      ctx.fillStyle = '#fff';
      ctx.textBaseline = 'middle';
      ctx.fillText(label, x + 5, y - 4);
      ctx.strokeStyle = color;
      ctx.setLineDash([2, 3]);
      ctx.beginPath();
      ctx.moveTo(el.x, el.y - 2);
      ctx.lineTo(el.x, y + 3);
      ctx.stroke();
      ctx.restore();
    });
  }
};

window.addEventListener('resize', () => {
  if (!bwChart || !bwTimes.length) return;
  const c = document.getElementById('bw-chart');
  const w = c && c.closest('.bw-chart-wrap');
  const s = c && c.parentElement;
  if (w && s) s.style.width = Math.max(w.clientWidth, bwTimes.length * 6) + 'px';
});

function formatBits(bps) {
  if (!bps) return '0 bps';
  const units = ['bps', 'Kbps', 'Mbps', 'Gbps'];
  let i = 0;
  let v = bps;
  while (v >= 1000 && i < units.length - 1) { v /= 1000; i++; }
  return v.toFixed(1).replace(/\.0$/, '') + ' ' + units[i];
}

// ==================== Fil temps réel (wireshark) ====================

let wireMode = localStorage.getItem('fbc-wire-mode') === '1';
let wirePaused = false;
let wireLines = [];
const wireKeys = new Set();
const QTYPES = {'1': 'A', '28': 'AAAA', '5': 'CNAME', '16': 'TXT', '12': 'PTR', '33': 'SRV', '65': 'HTTPS', '15': 'MX', '255': 'ANY'};
let liveFeedTimer = null;

function applyLiveInterval() {
  if (liveFeedTimer) clearInterval(liveFeedTimer);
  liveFeedTimer = setInterval(loadLiveFeed, wireMode && !wirePaused ? 2000 : 5000);
}

function toggleWireMode() {
  wireMode = !wireMode;
  localStorage.setItem('fbc-wire-mode', wireMode ? '1' : '0');
  updateWireToolbar();
  document.getElementById('live-feed')?.classList.toggle('wire-mode', wireMode);
  document.getElementById('live-feed')?.closest('.card')?.classList.toggle('wire-full', wireMode);
  if (!wireMode) { wireLines = []; wireKeys.clear(); }
  loadLiveFeed();
}

function toggleWirePause() {
  wirePaused = !wirePaused;
  updateWireToolbar();
  applyLiveInterval();
}

function clearWireLog() {
  wireLines = [];
  wireKeys.clear();
  renderWireLog();
}

function updateWireToolbar() {
  const modeBtn = document.getElementById('wire-mode-btn');
  const pauseBtn = document.getElementById('wire-pause-btn');
  const clearBtn = document.getElementById('wire-clear-btn');
  if (modeBtn) modeBtn.textContent = wireMode ? '📋 Cartes' : '🖥 Fil (wireshark)';
  if (pauseBtn) { pauseBtn.disabled = !wireMode; pauseBtn.textContent = wirePaused ? '▶ Reprendre' : '⏸ Pause'; }
  if (clearBtn) clearBtn.disabled = !wireMode;
}

function wireRowHtml(q) {
  const ts = new Date(q.timestamp).toLocaleTimeString([], {hour12: false});
  const qtype = QTYPES[String(q.query_type)] || 'A';
  const dev = q.device_name || q.source_ip || '?';
  const prof = q.profile_name ? `${q.profile_avatar || '👤'} ${q.profile_name}` : '—';
  const svc = SERVICE_LABELS[q.service_key] || q.service_key || '';
  return `<div class="wire-row ${q.blocked ? 'wire-blocked' : ''}">
    <span class="w-time">${ts}</span>
    <span class="w-type">${qtype}</span>
    <span class="w-status">${q.blocked ? '🚫' : '✅'}</span>
    <span class="w-device" title="${q.source_ip}">${dev}</span>
    <span class="w-profile">${prof}</span>
    <span class="w-domain wire-domain-click" title="Capturer le trafic de cet hôte" onclick="startCapture('${q.domain.replace(/'/g, "\\'")}')">${q.domain}</span>
    <span class="w-service">${svc}</span>
  </div>`;
}

function renderWireLog() {
  const container = document.getElementById('live-feed');
  if (!container) return;
  if (!wireLines.length) {
    container.innerHTML = '<p class="empty">En attente de requêtes DNS...</p>';
    return;
  }
  const nearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 60;
  container.innerHTML = wireLines.join('');
  if (nearBottom) container.scrollTop = container.scrollHeight;
}

async function loadLiveFeed() {
  if (wireMode && wirePaused) return;
  const profileFilter = document.getElementById('live-profile-filter');
  const deviceFilter = document.getElementById('live-device-filter');
  const profileId = profileFilter ? profileFilter.value : '';
  const device = deviceFilter ? deviceFilter.value : '';
  const params = new URLSearchParams({limit: '30'});
  if (profileId) params.append('profile_id', profileId);
  if (device) params.append('device', device);
  const data = await api(`/api/queries/recent?${params.toString()}`);
  const container = document.getElementById('live-feed');
  if (wireMode) {
    for (const q of data.slice().reverse()) {
      const key = `${q.timestamp}|${q.source_ip}|${q.domain}|${q.query_type}`;
      if (!wireKeys.has(key)) {
        wireKeys.add(key);
        wireLines.push(wireRowHtml(q));
      }
    }
    if (wireLines.length > 400) wireLines = wireLines.slice(wireLines.length - 400);
    renderWireLog();
    return;
  }
  if (!data.length) {
    container.innerHTML = '<p class="empty">En attente de requêtes DNS...</p>';
    return;
  }
  container.innerHTML = data.map(q => {
    const dev = allDevices.find(d => (d.mac && d.mac === q.source_mac) || (d.ip && d.ip === q.source_ip));
    const icon = deviceIcon(dev && dev.type);
    const profileTag = q.profile_name
      ? `<span class="profile-tag" title="Profil ${q.profile_name}">${q.profile_avatar || '👤'} ${q.profile_name}</span>` : '';
    const svcColor = colorForService(q.service_key);
    const svcLabel = SERVICE_LABELS[q.service_key] || q.service_key || 'Autre';
    return `
    <div class="feed-item ${q.blocked ? 'blocked' : ''}">
      <div class="feed-main">
        <div class="feed-title">
          <span class="feed-status">${q.blocked ? '🚫' : '✅'}</span>
          <span class="feed-domain feed-domain-click" title="Capturer le trafic de cet hôte" onclick="startCapture('${q.domain.replace(/'/g, "\\'")}')">${q.domain}</span>
        </div>
        <div class="feed-meta">
          <span class="feed-device" title="${q.source_ip}">${icon} ${q.device_name || q.source_ip}</span>
          ${profileTag}
          <span class="service-pill" style="background:${svcColor}1f;color:${svcColor};border:1px solid ${svcColor}44">${svcLabel}</span>
          <span class="feed-time" title="${new Date(q.timestamp).toLocaleString()}">${relativeTime(q.timestamp)}</span>
        </div>
      </div>
    </div>
  `}).join('');
}

async function loadServiceBars() {
  const usage = await api('/api/usage');
  const container = document.getElementById('service-bars');
  if (!usage.length) {
    container.innerHTML = '<p class="empty">Aucune donnée sur la période</p>';
    return;
  }
  const minutesByService = {};
  usage.forEach(u => minutesByService[u.service] = (minutesByService[u.service] || 0) + u.minutes);
  const maxMinutes = Math.max(1, ...Object.values(minutesByService));
  const services = Object.keys(minutesByService)
    .sort((a, b) => minutesByService[b] - minutesByService[a])
    .slice(0, 6);
  container.innerHTML = services.map(svc => {
    const minutes = minutesByService[svc];
    const pct = Math.round((minutes / maxMinutes) * 100);
    const label = SERVICE_LABELS[svc] || svc;
    return `
      <div class="service-row service-row-clickable" data-service="${svc}" onclick="openServiceDetail('${svc}')" title="Cliquer pour le détail">
        <div class="label">${label}</div>
        <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
        <div class="value">${formatDuration(minutes)}</div>
      </div>
    `;
  }).join('');
}

async function adjustBonus(profileId, delta) {
  await api(`/api/profiles/${profileId}/bonus`, {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({delta_minutes: delta})
  });
}

async function changeDeviceType(mac, type) {
  await api(`/api/devices/${mac}`, {
    method: 'PUT',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({type})
  });
  closeTypePickers();
  loadDevices();
}

function openTypePicker(mac) {
  closeTypePickers();
  const picker = document.getElementById(`type-picker-${mac}`);
  if (picker) picker.style.display = 'grid';
}

function closeTypePickers() {
  document.querySelectorAll('.type-picker').forEach(el => el.style.display = 'none');
}

document.addEventListener('click', (e) => {
  if (!e.target.closest('.device-type-wrap')) closeTypePickers();
});

async function scanDevice(mac, name) {
  const el = document.getElementById(`nmap-result-${mac}`);
  el.style.display = 'block';
  el.innerHTML = '<small>Scan en cours...</small>';
  try {
    const data = await api(`/api/devices/${mac}/nmap`);
    const os = data.os && data.os.length ? data.os[0].replace(/^(Running:|OS details:|Aggressive OS guesses:)\s*/, '') : 'Non détecté';
    const ports = data.ports.length ? data.ports.map(p => `<code>${p}</code>`).join('<br>') : 'Aucun port ouvert détecté';
    const services = (data.services || []).length
      ? data.services.map(s => `<code>${s}</code>`).join('<br>') : '';
    el.innerHTML = `
      ${data.vendor ? `<div><strong>🏢 Constructeur (OUI) :</strong> ${data.vendor}</div>` : ''}
      <div style="margin-top:6px"><strong>OS :</strong> ${os}</div>
      <div style="margin-top:6px"><strong>Ports ouverts :</strong></div>
      <div class="nmap-ports">${ports}</div>
      ${services ? `<div style="margin-top:6px"><strong>Empreintes (-sV) :</strong></div><div class="nmap-ports">${services}</div>` : ''}
      <button class="btn btn-secondary" style="margin-top:6px" onclick="document.getElementById('nmap-result-${mac}').style.display='none'">Masquer</button>
    `;
  } catch (e) {
    el.innerHTML = `<small style="color:var(--danger)">Erreur scan : ${e.message}</small>`;
  }
}

async function pinDevice(mac, ip, name) {
  const hostname = name || prompt('Nom pour le bail statique') || `device-${mac.replace(/:/g, '')}`;
  await api('/api/static-leases', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({mac, ip, hostname, comment: 'Ajouté depuis Freebox DNS Control'})
  });
  loadStaticLeases();
}


async function loadSummary() {
  const blocked = data.reduce((acc, d) => acc + d.blocked_count, 0);
  document.getElementById('kpi-queries').textContent = queries;
  document.getElementById('kpi-blocked').textContent = blocked;
}

function populateLiveFilters(profiles) {
  const liveFilter = document.getElementById('live-profile-filter');
  if (liveFilter) {
    const current = liveFilter.value;
    const options = '<option value="">Tous les profils</option>' +
      profiles.map(p => `<option value="${p.id}">${p.avatar || '👤'} ${p.name}</option>`).join('');
    if (liveFilter.innerHTML !== options) {
      liveFilter.innerHTML = options;
      liveFilter.value = current;
    }
  }
  const deviceFilter = document.getElementById('live-device-filter');
  if (deviceFilter && allDevices.length) {
    const current = deviceFilter.value;
    const options = '<option value="">Tous les appareils</option>' +
      allDevices.map(d => `<option value="${d.ip || d.mac}">${d.name || d.ip || d.mac}</option>`).join('');
    if (deviceFilter.innerHTML !== options) {
      deviceFilter.innerHTML = options;
      deviceFilter.value = current;
    }
  }
  const historyDevice = document.getElementById('history-device');
  if (historyDevice && allDevices.length) {
    const current = historyDevice.value;
    const options = '<option value="">Tous les appareils</option>' +
      allDevices.map(d => `<option value="${d.ip || d.mac}">${d.name || d.ip || d.mac}</option>`).join('');
    if (historyDevice.innerHTML !== options) {
      historyDevice.innerHTML = options;
      historyDevice.value = current;
    }
  }
  const historyProfile = document.getElementById('history-profile');
  if (historyProfile && profiles.length) {
    const current = historyProfile.value;
    const options = '<option value="">Tous les profils</option>' +
      profiles.map(p => `<option value="${p.id}">${p.avatar || '👤'} ${p.name}</option>`).join('');
    if (historyProfile.innerHTML !== options) {
      historyProfile.innerHTML = options;
      historyProfile.value = current;
    }
  }
}

async function loadBandwidth() {
  try {
    const current = await api('/api/connection');
    const history = await api('/api/connection/history');
    if (history.points && history.points.length) {
      const from = new Date(history.points[0].time * 1000).toISOString();
      const to = new Date(history.points[history.points.length - 1].time * 1000).toISOString();
      try {
        bwEvents = await api(`/api/events?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`) || [];
      } catch (e) {
        bwEvents = [];
      }
    }
    const downPct = current.bandwidth_down ? Math.min(100, (current.rate_down / current.bandwidth_down) * 100) : 0;
    const upPct = current.bandwidth_up ? Math.min(100, (current.rate_up / current.bandwidth_up) * 100) : 0;
    const downPoints = history.points.map(p => p.rate_down);
    const upPoints = history.points.map(p => p.rate_up);
    const downAvg = downPoints.reduce((a,b)=>a+b,0) / downPoints.length;
    const upAvg = upPoints.reduce((a,b)=>a+b,0) / upPoints.length;
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
    set('bw-down-cur', formatBits(current.rate_down));
    set('bw-up-cur', formatBits(current.rate_up));
    set('bw-down-avg', formatBits(downAvg));
    set('bw-up-avg', formatBits(upAvg));
    set('bw-down-max', formatBits(Math.max(...downPoints)));
    set('bw-up-max', formatBits(Math.max(...upPoints)));
    const downBar = document.getElementById('bw-down-bar');
    const upBar = document.getElementById('bw-up-bar');
    if (downBar) downBar.style.width = downPct + '%';
    if (upBar) upBar.style.width = upPct + '%';
    document.getElementById('bw-state').textContent = `${current.media ? current.media.toUpperCase() : ''} · ${current.state || ''}`;
    bwPeaks = history.peaks || [];
    renderBandwidthSparkline(history.points);
  } catch (e) {
    document.getElementById('bw-state').textContent = 'Indisponible';
  }
}

function renderBandwidthSparkline(points) {
  const canvas = document.getElementById('bw-chart');
  if (!canvas || !points || points.length < 2) return;
  const ctx = canvas.getContext('2d');
  const labels = points.map(p => new Date(p.time * 1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}));
  bwTimes = points.map(p => p.time);
  const downData = points.map(p => p.rate_down);
  const upData = points.map(p => p.rate_up);
  renderBandwidthPeaks(points);
  // Consultation : fenêtre = 100% de l'écran, scroll 6 px/point, live épinglé à droite
  const bwWrap = canvas.closest('.bw-chart-wrap');
  const bwScroller = canvas.parentElement;
  if (bwWrap && bwScroller) {
    const pinnedLive = bwWrap.scrollLeft + bwWrap.clientWidth >= bwWrap.scrollWidth - 40;
    const nextW = Math.max(bwWrap.clientWidth, points.length * 6);
    bwScroller.style.width = nextW + 'px';
    if (pinnedLive) bwWrap.scrollLeft = bwWrap.scrollWidth;
  }
  if (bwChart) {
    bwChart.data.labels = labels;
    bwChart.data.datasets[0].data = downData;
    bwChart.data.datasets[1].data = upData;
    bwChart.update('none');
    return;
  }
  bwChart = new Chart(ctx, {
    type: 'line',
    plugins: [bwPeakPlugin],
    data: {
      labels,
      datasets: [
        { label: 'Down', data: downData, borderColor: '#facc15', backgroundColor: 'rgba(250,204,21,0.10)', fill: true, borderWidth: 1, pointRadius: 0, tension: 0.1 },
        { label: 'Up', data: upData, borderColor: '#ef4444', backgroundColor: 'rgba(239,68,68,0.10)', fill: true, borderWidth: 1, pointRadius: 0, tension: 0.1 }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      color: '#e2e8f0',
      plugins: { legend: { display: false }, tooltip: { enabled: true, mode: 'index', intersect: false, backgroundColor: 'rgba(0,0,0,0.85)', titleColor: '#facc15', bodyColor: '#e2e8f0', borderColor: 'rgba(255,255,255,0.15)', borderWidth: 1, callbacks: { labelColor: (ctx) => ({ borderColor: ctx.dataset.borderColor, backgroundColor: ctx.dataset.borderColor }), label: (ctx) => `${ctx.dataset.label}: ${formatBits(ctx.raw)}`, afterBody: (items) => { const idx = items[0]?.dataIndex; if (idx == null || !bwTimes.length) return []; const t = bwTimes[idx]; const lines = []; const pk = (bwPeaks || []).find(p => Math.abs(p.time - t) <= 120); if (pk && pk.service && pk.profiles && pk.profiles.length) { lines.push(`🎯 ${(SERVICE_LABELS[pk.service] || pk.service)} — profils sur le pic`); pk.profiles.slice(0, 4).forEach(p => lines.push(`${p.avatar || '👤'} ${p.name} : ${formatDuration(p.minutes)}`)); } if (bwEvents.length) { const nearby = bwEvents.filter(e => { const et = new Date(e.created_at).getTime() / 1000; return Math.abs(et - t) <= 120; }); if (lines.length && nearby.length) lines.push(''); const actionLabel = { block: 'bloqué', unblock: 'débloqué', create_rule: 'règle créée', delete_rule: 'règle supprimée' }; nearby.forEach(e => { const icon = e.action === 'block' ? '🚫' : e.action === 'unblock' ? '✅' : e.action === 'create_rule' ? '📵' : e.action === 'delete_rule' ? '🆗' : '•'; const name = e.device_name || e.target_id || 'inconnu'; const time = new Date(e.created_at).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}); lines.push(`${icon} ${actionLabel[e.action] || e.action} · ${name} · ${time}`); }); } return lines.length ? lines : []; } } } },
      scales: {
        x: { grid: { color: 'rgba(255,255,255,0.10)', drawBorder: false }, ticks: { color: 'rgba(226,232,240,0.85)', maxTicksLimit: 8, maxRotation: 0 } },
        y: { beginAtZero: true, grid: { color: 'rgba(255,255,255,0.10)', drawBorder: false }, ticks: { color: 'rgba(226,232,240,0.85)', callback: formatBits } }
      }
    }
  });
}

function formatBits(bps) {
  if (!bps) return '0 bps';
  const units = ['bps', 'Kbps', 'Mbps', 'Gbps'];
  let i = 0;
  let v = bps;
  while (v >= 1000 && i < units.length - 1) { v /= 1000; i++; }
  return v.toFixed(1).replace(/\.0$/, '') + ' ' + units[i];
}

async function loadBlocks() {
  const [data, rules, profiles] = await Promise.all([
    api('/api/blocks'),
    api('/api/block-rules?state=active'),
    api('/api/profiles')
  ]);
  populateLiveFilters(profiles);
  const ul = document.getElementById('block-list');
  if (!data.length) {
    ul.innerHTML = '<li class="empty">Aucun blocage actif</li>';
  } else {
    ul.innerHTML = data.map(b => {
      let label = b.target_id;
      if (b.target_type === 'device') {
        const dev = allDevices.find(d => d.mac.toLowerCase() === b.target_id.toLowerCase());
        if (dev) label = dev.name || dev.mac;
      }
      return `
      <li>
        <span>
          <strong>${b.target_type === 'device' ? 'Appareil' : 'Service'} : ${label}</strong>
          <small>${b.reason || 'sans raison'} · jusqu'à ${formatDate(b.expires_at)}</small>
        </span>
        <button class="btn btn-secondary" onclick="unblock(${b.id})">Débloquer</button>
      </li>
    `;
    }).join('');
  }

  const ruleSelect = document.getElementById('rule-profile');
  if (ruleSelect) {
    ruleSelect.innerHTML = '<option value="">Tous les profils</option>' +
      profiles.map(p => `<option value="${p.id}">${p.avatar || '👤'} ${p.name}</option>`).join('');
  }

  const ruleUl = document.getElementById('block-rule-list');
  if (!rules.length) {
    ruleUl.innerHTML = '<li class="empty">Aucune règle active</li>';
    return;
  }
  ruleUl.innerHTML = rules.map(r => `
    <li>
      <span>
        <strong>${r.profile_name ? (r.profile_avatar || '👤') + ' ' + r.profile_name : 'Tous profils'}</strong>
        <small>Service ${SERVICE_LABELS[r.service] || r.service} · ${r.duration_minutes ? formatDuration(r.duration_minutes) : 'illimité'} · ${r.is_active ? 'active' : 'inactive'}</small>
      </span>
      <button class="btn btn-secondary" onclick="deleteBlockRule(${r.id})">Supprimer</button>
    </li>
  `).join('');
}

async function deleteBlockRule(id) {
  await api(`/api/block-rules/${id}`, { method: 'DELETE' });
  loadBlocks();
}

document.getElementById('block-rule-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const profileId = document.getElementById('rule-profile').value;
  const body = {
    profile_id: profileId ? parseInt(profileId) : null,
    service: document.getElementById('rule-service').value,
    duration_minutes: parseInt(document.getElementById('rule-duration').value)
  };
  await api('/api/block-rules', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  loadBlocks();
});

async function unblock(id) {
  await api(`/api/blocks/${id}`, { method: 'DELETE' });
  loadBlocks();
}

document.getElementById('block-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const body = {
    target_type: document.getElementById('target-type').value,
    target_id: document.getElementById('target-id').value,
    duration_minutes: parseInt(document.getElementById('duration').value),
    reason: document.getElementById('block-reason').value
  };
  await api('/api/blocks', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  document.getElementById('target-id').value = '';
  document.getElementById('duration').value = '';
  document.getElementById('block-reason').value = '';
  loadBlocks();
});

document.getElementById('refresh-devices').addEventListener('click', async () => {
  await api('/api/devices/refresh', {method: 'POST'});
  loadDevices();
});


async function loadStaticLeases() {
  const saved = localStorage.getItem('staticLeaseSort');
  if (saved) {
    try { staticLeaseSort = JSON.parse(saved); } catch {}
  }
  const data = await api('/api/static-leases');
  staticLeasesCache = data;
  data.sort((a, b) => {
    const col = staticLeaseSort.col;
    let av = (a[col] || '').toString().toLowerCase();
    let bv = (b[col] || '').toString().toLowerCase();
    if (col === 'ip') {
      av = av.split('.').map(n => parseInt(n).toString().padStart(3, '0')).join('.');
      bv = bv.split('.').map(n => parseInt(n).toString().padStart(3, '0')).join('.');
    }
    if (av < bv) return staticLeaseSort.asc ? -1 : 1;
    if (av > bv) return staticLeaseSort.asc ? 1 : -1;
    return 0;
  });
  updateStaticLeaseSortIndicators();
  const tbody = document.getElementById('static-lease-list');
  if (!data.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty">Aucun bail statique</td></tr>';
    return;
  }
  const visible = data.slice(0, 3);
  const hidden = data.slice(3);
  let html = visible.map(l => renderStaticLeaseRow(l)).join('');
  if (hidden.length) {
    html += `<tr class="static-lease-toggle"><td colspan="5"><button class="btn btn-link" id="static-lease-toggle" onclick="toggleStaticLeases(this)">Afficher ${hidden.length} baux supplémentaires ▼</button></td></tr>`;
    html += hidden.map((l, i) => `<tr class="static-lease-extra hidden">${renderStaticLeaseRow(l, true)}</tr>`).join('');
  }
  tbody.innerHTML = html;
}

function sortStaticLeases(col) {
  if (staticLeaseSort.col === col) {
    staticLeaseSort.asc = !staticLeaseSort.asc;
  } else {
    staticLeaseSort = {col, asc: true};
  }
  localStorage.setItem('staticLeaseSort', JSON.stringify(staticLeaseSort));
  loadStaticLeases();
}

function updateStaticLeaseSortIndicators() {
  document.querySelectorAll('#static-leases-table th.sortable').forEach(th => {
    const col = th.dataset.col;
    let text = th.textContent.replace(/ [▲▼]$/, '');
    if (col === staticLeaseSort.col) {
      text += staticLeaseSort.asc ? ' ▲' : ' ▼';
    }
    th.textContent = text;
  });
}

function renderStaticLeaseRow(l, raw = false) {
  if (raw) {
    return `
      <td>${l.mac}</td>
      <td>${l.ip}</td>
      <td>${l.hostname || '—'}</td>
      <td>${l.comment || '—'}</td>
      <td><button class="btn btn-secondary btn-sm" onclick="deleteStaticLease('${l.id}')">Supprimer</button></td>
    `;
  }
  return `
    <tr>
      <td>${l.mac}</td>
      <td>${l.ip}</td>
      <td>${l.hostname || '—'}</td>
      <td>${l.comment || '—'}</td>
      <td><button class="btn btn-secondary btn-sm" onclick="deleteStaticLease('${l.id}')">Supprimer</button></td>
    </tr>
  `;
}

function toggleStaticLeases(btn) {
  const extras = document.querySelectorAll('.static-lease-extra');
  const hidden = extras[0]?.classList.contains('hidden');
  extras.forEach(tr => tr.classList.toggle('hidden'));
  const count = extras.length;
  btn.textContent = hidden ? `Réduire ▲` : `Afficher ${count} baux supplémentaires ▼`;
}

async function deleteStaticLease(id) {
  if (!confirm('Supprimer ce bail statique ?')) return;
  await api(`/api/static-leases/${id}`, {method: 'DELETE'});
  loadStaticLeases();
}

document.getElementById('static-lease-form')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const body = {
    mac: document.getElementById('lease-mac').value,
    ip: document.getElementById('lease-ip').value,
    hostname: document.getElementById('lease-hostname').value,
    comment: document.getElementById('lease-comment').value,
  };
  await api('/api/static-leases', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)
  });
  document.getElementById('static-lease-form').reset();
  loadStaticLeases();
});

document.getElementById('refresh-static-leases')?.addEventListener('click', loadStaticLeases);

document.getElementById('theme-toggle').addEventListener('click', toggleTheme);

async function loadSystemSensors() {
  try {
    const data = await api('/api/system');
    const container = document.getElementById('system-sensors');
    if (!container) return;
    const sensors = data.sensors || [];
    if (!sensors.length) {
      container.innerHTML = '';
      return;
    }
    container.innerHTML = sensors.map(s => {
      const name = s.name || s.id || 'Capteur';
      const value = s.value !== null && s.value !== undefined ? s.value : '—';
      let unit = s.unit || '';
      if (!unit) {
        const lower = name.toLowerCase();
        if (lower.includes('temp') || lower.includes('température')) unit = '°C';
        else if (lower.includes('fan') || lower.includes('ventil')) unit = 'rpm';
      }
      return `<div class="system-sensor" title="${name}"><span>${name}</span><span class="value">${value}</span><span class="unit">${unit}</span></div>`;
    }).join('');
  } catch (e) {
    console.error('loadSystemSensors failed', e);
  }
}

async function refreshAll() {
  await loadStaticLeases();
  loadToggle();
  loadDevices();
  loadLiveFeed();
  loadSummary();
  loadBlocks();
  loadBandwidth();
  loadRecentActions();
  loadSystemSensors();
  loadWifiSchedules();
}

applyLiveInterval();
updateWireToolbar();
document.getElementById('live-feed')?.classList.toggle('wire-mode', wireMode);

setInterval(loadBlocks, 30000);
setInterval(loadDevices, 30000);
setInterval(loadSummary, 60000);
setInterval(loadToggle, 30000);
setInterval(loadBandwidth, 5000);
setInterval(loadRecentActions, 30000);
// Auto-recuperation profiling : si le panneau est reste sur « Chargement »
// (select deja sur profiling => plus d event change, ou fetch mort), on
// relance loadProfiling toutes les 30 s tant qu il est bloque.
setInterval(loadProfiling, 30000);
// Au retour sur l onglet : recharge immediatement si bloque.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState !== 'visible') return;
  const cards = document.getElementById('profiling-cards');
  if (cards && /Chargement/i.test(cards.textContent || '')) loadProfiling();
});
setInterval(loadSystemSensors, 30000);
initTheme();
const AGENT_STATE_META = {
  optimizing: {cls: 'status-optimizing', icon: '⚙️', anim: 'spin'},
  healthcheck: {cls: 'status-health', icon: '🩺', anim: 'pulse'},
  warning: {cls: 'status-warning', icon: '⚠️', anim: 'blink'},
  critical: {cls: 'status-critical', icon: '🚨', anim: 'flash'},
  idle: {cls: 'status-idle', icon: '🟢', anim: 'pulse-soft'}
};

function renderAgentStatusPill(status) {
  const pill = document.getElementById('agent-status-pill');
  const text = document.getElementById('agent-status-text');
  if (!pill || !text) return;
  const state = (status && status.state) || 'idle';
  const meta = AGENT_STATE_META[state] || AGENT_STATE_META.idle;
  pill.className = `status-pill ${meta.cls}`;
  const ago = status && status.since ? ` · ${relativeTime(status.since)}` : '';
  const label = state === 'idle'
    ? 'Vibe coding repos'
    : (status && status.label ? `${meta.icon} ${status.label}` : `${meta.icon} ${state}`);
  text.textContent = label + (state === 'idle' ? '' : ago);
  pill.title = state === 'idle'
    ? "Vibe coding : aucune activité en cours"
    : `Activité de l'agent : ${status && status.label || state}`;
}

async function loadRecentActions() {
  try {
    const agentStatus = await api('/api/agent-status').catch(() => null);
    renderAgentStatusPill(agentStatus);
  } catch (e) {
    console.error('loadRecentActions failed', e);
  }
}

refreshAll();

// ==================== Historique ====================

let historyPage = 1;
let historyChart = null;
let historySearchTimer = null;
let historyPending = 0;

function historySpinnerShow() {
  historyPending++;
  const el = document.getElementById('history-spinner');
  if (el) el.style.display = 'inline-block';
}

function historySpinnerHide() {
  historyPending = Math.max(0, historyPending - 1);
  if (!historyPending) {
    const el = document.getElementById('history-spinner');
    if (el) el.style.display = 'none';
  }
}

function historyMaybeLoad() {
  const hash = window.location.hash.replace('#', '');
  if (hash !== 'history') return;
  populateHistorySelects();
  loadHistory(1);
  loadHistorySummary();
}

function populateHistorySelects() {
  const sel = document.getElementById('history-service');
  if (!sel || sel.options.length > 1) return;
  sel.innerHTML = '<option value="">Tous les services</option>' +
    Object.entries(SERVICE_LABELS).map(([k, v]) => `<option value="${k}">${v}</option>`).join('');
}

function historySearchDebounced() {
  clearTimeout(historySearchTimer);
  historySearchTimer = setTimeout(() => historyFilterChanged(), 600);
}

// Un changement de filtre rafraîchit la liste ET les KPIs/graphes résumés
function historyFilterChanged() {
  loadHistory(1);
  loadHistorySummary();
}

function historyPrevPage() { if (historyPage > 1) loadHistory(historyPage - 1); }
function historyNextPage() { loadHistory(historyPage + 1); }

function historyParams() {
  const device = document.getElementById('history-device')?.value || '';
  const profileId = document.getElementById('history-profile')?.value || '';
  const service = document.getElementById('history-service')?.value || '';
  const days = parseInt(document.getElementById('history-range')?.value || '7', 10);
  const status = document.getElementById('history-status')?.value || 'all';
  const domain = document.getElementById('history-search')?.value.trim() || '';
  const params = new URLSearchParams();
  if (device) params.append('device', device);
  if (profileId) params.append('profile_id', profileId);
  if (service) params.append('service', service);
  if (status !== 'all') params.append('status', status);
  if (domain) params.append('domain', domain);
  params.append('from_ts', new Date(Date.now() - days * 86400000).toISOString());
  params.append('to_ts', new Date().toISOString());
  return params;
}

function renderHistoryRow(q) {
  const when = new Date(q.timestamp).toLocaleString([], {weekday: 'short', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'});
  const svc = SERVICE_LABELS[q.service_key] || q.service_key || 'autre';
  const profileTag = q.profile_name ? `${q.profile_avatar || '👤'} ${q.profile_name}` : '—';
  return `<tr class="${q.blocked ? 'history-row-blocked' : ''}">
    <td class="history-ts">${when}</td>
    <td class="history-domain" title="${q.domain}">${q.domain}</td>
    <td>${svc}</td>
    <td title="${q.source_ip || ''}">${q.device_name || q.source_ip || '?'}</td>
    <td><span class="profile-tag">${profileTag}</span> ${q.blocked ? '<span class="history-status-blocked">🚫</span>' : '<span class="history-status-ok">✅</span>'}</td>
  </tr>`;
}

async function loadHistory(page) {
  if (page) historyPage = page;
  const params = historyParams();
  params.append('page', historyPage);
  params.append('per_page', '50');
  const tbody = document.getElementById('history-tbody');
  if (!tbody) return;
  historySpinnerShow();
  try {
    const data = await api(`/api/history?${params.toString()}`);
    historyPage = data.page;
    tbody.innerHTML = data.rows.length
      ? data.rows.map(renderHistoryRow).join('')
      : '<tr><td colspan="5" class="empty">Aucune requête pour ces filtres</td></tr>';
    document.getElementById('history-page-info').textContent =
      `Page ${data.page} / ${data.pages} · ${data.total.toLocaleString('fr-FR')} requêtes`;
    document.getElementById('history-prev').disabled = data.page <= 1;
    document.getElementById('history-next').disabled = data.page >= data.pages;
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty">Erreur : ${e.message}</td></tr>`;
  } finally {
    historySpinnerHide();
  }
}

function historyBars(containerId, rows, labelFn, valueFn, clickFn = null) {
  const container = document.getElementById(containerId);
  if (!container) return;
  if (!rows.length) {
    container.innerHTML = '<p class="empty">Aucune donnée sur la période</p>';
    return;
  }
  const values = rows.map(valueFn);
  const max = Math.max(1, ...values);
  container.innerHTML = rows.map((r, i) => {
    const pct = Math.round((values[i] / max) * 100);
    const clickable = clickFn ? ' service-row-clickable' : '';
    const action = clickFn ? ` onclick="${clickFn(r)}"` : '';
    const title = clickFn ? ' title="Cliquer pour filtrer l\'historique"' : ` title="${r.requests.toLocaleString('fr-FR')} requêtes"`;
    return `
      <div class="service-row${clickable}"${action}${title}>
        <div class="label">${labelFn(r)}</div>
        <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
        <div class="value">${formatDuration(r.minutes)} · ${r.requests.toLocaleString('fr-FR')}</div>
      </div>`;
  }).join('');
}

async function loadHistorySummary() {
  historySpinnerShow();
  try {
    const s = await api(`/api/history/summary?${historyParams().toString()}`);
    document.getElementById('h-kpi-requests').textContent = s.total.toLocaleString('fr-FR');
    document.getElementById('h-kpi-domains').textContent = s.unique_domains.toLocaleString('fr-FR');
    document.getElementById('h-kpi-minutes').textContent = formatDuration(s.total_minutes);
    historyBars('history-top-domains', s.top_domains,
      d => `<span title="${d.domain}">${d.domain}</span>`, d => d.requests,
      d => `historyFilterDomain('${d.domain.replace(/'/g, "\\'")}')`);
    historyBars('history-service-bars', s.per_service,
      r => SERVICE_LABELS[r.service] || r.service, r => r.minutes,
      r => `historyFilterService('${r.service.replace(/'/g, "\\'")}')`);
    renderHistoryHourly(s.hourly);
  } catch (e) {
    console.error('loadHistorySummary failed', e);
  } finally {
    historySpinnerHide();
  }
}

function renderHistoryHourly(hourly) {
  const ctx = document.getElementById('history-hourly-chart');
  if (!ctx) return;
  if (historyChart) historyChart.destroy();
  const labels = hourly.map(h => {
    const d = new Date(h.hour + 'Z');
    return d.toLocaleString([], {weekday: 'short', day: '2-digit', hour: '2-digit'});
  });
  historyChart = new Chart(ctx, {
    type: 'bar',
    data: {
      labels,
      datasets: [{
        label: 'Requêtes DNS',
        data: hourly.map(h => h.requests),
        backgroundColor: 'rgba(250, 204, 21, 0.25)',
        borderColor: '#facc15',
        borderWidth: 1,
        pointRadius: 0
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        x: { ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 14, font: { size: 9 } } },
        y: { beginAtZero: true, ticks: { font: { size: 9 } } }
      }
    }
  });
}

// ==================== Rubriques compactables (+/-) ====================

function initSectionCollapse() {
  document.querySelectorAll('.section').forEach(section => {
    const id = section.id;
    if (!id) return;
    const header = section.querySelector('.section-header');
    if (!header) return;
    header.style.position = 'relative';
    const btn = document.createElement('button');
    btn.className = 'section-collapse-btn';
    btn.type = 'button';
    const setLabel = () => {
      const collapsed = section.classList.contains('collapsed');
      btn.textContent = collapsed ? '+' : '−';
      btn.title = collapsed ? 'Déplier la rubrique' : 'Replier la rubrique';
      btn.setAttribute('aria-expanded', String(!collapsed));
    };
    const apply = (collapsed, persist = true) => {
      section.classList.toggle('collapsed', collapsed);
      if (persist) localStorage.setItem('fbc-collapse-' + id, collapsed ? '1' : '0');
      setLabel();
      if (id === 'history' && historyChart) setTimeout(() => historyChart.resize(), 50);
    };
    btn.addEventListener('click', () => apply(!section.classList.contains('collapsed')));
    header.appendChild(btn);
    setLabel();
    if (localStorage.getItem('fbc-collapse-' + id) === '1') apply(true, false);
  });
}
initSectionCollapse();

// ==================== Détail service cliquable ====================

function serviceDetailOverlay() {
  let overlay = document.getElementById('service-detail-overlay');
  if (!overlay) {
    overlay = document.createElement('div');
    overlay.id = 'service-detail-overlay';
    overlay.innerHTML = `
      <div class="service-detail-backdrop" onclick="closeServiceDetail()"></div>
      <div class="service-detail-panel">
        <div class="service-detail-header">
          <h3 id="service-detail-title">—</h3>
          <button class="btn btn-secondary service-detail-close" onclick="closeServiceDetail()">✕</button>
        </div>
        <div id="service-detail-body">Chargement…</div>
      </div>`;
    document.body.appendChild(overlay);
  }
  return overlay;
}

function closeServiceDetail() {
  document.getElementById('service-detail-overlay')?.remove();
}

async function openServiceDetail(serviceKey) {
  const overlay = serviceDetailOverlay();
  const label = SERVICE_LABELS[serviceKey] || serviceKey;
  document.getElementById('service-detail-title').textContent = `${label} — dernières 24 h`;
  const body = document.getElementById('service-detail-body');
  body.innerHTML = '<p class="empty">Chargement…</p>';
  const params = new URLSearchParams({
    service: serviceKey,
    from_ts: new Date(Date.now() - 24 * 3600000).toISOString(),
  });
  try {
    const [s, hist] = await Promise.all([
      api(`/api/history/summary?${params.toString()}`),
      api(`/api/history?${params.toString()}&per_page=10&page=1`),
    ]);
    if (!s.total) {
      body.innerHTML = '<p class="empty">Aucune activité sur les dernières 24 h</p>';
      return;
    }
    const profileTag = d => d.profile_name
      ? `<span class="profile-tag">${d.profile_avatar || '👤'} ${d.profile_name}</span>` : '—';
    body.innerHTML = `
      <div class="history-kpis">
        <div class="kpi"><span>${s.total.toLocaleString('fr-FR')}</span><label>Requêtes</label></div>
        <div class="kpi"><span>${formatDuration(s.total_minutes)}</span><label>Temps actif</label></div>
        <div class="kpi"><span>${s.per_device.length}</span><label>Appareils</label></div>
        <div class="kpi"><span>${s.blocked_count.toLocaleString('fr-FR')}</span><label>Bloquées</label></div>
      </div>
      <div class="grid-2">
        <div class="card"><h3>Par appareil / profil</h3><div class="service-bars" id="sd-devices"></div></div>
        <div class="card"><h3>Top domaines (cliquer = historique)</h3><div class="service-bars" id="sd-domains"></div></div>
      </div>
      <div class="card"><h3>Dernières visites</h3>
        <table class="data-table"><thead><tr><th>Heure</th><th>Domaine</th><th>Appareil</th><th>Profil</th><th>Statut</th></tr></thead>
        <tbody>${hist.rows.length ? hist.rows.map(r => {
          const when = new Date(r.timestamp).toLocaleString([], {hour: '2-digit', minute: '2-digit', weekday: 'short', day: '2-digit'});
          return `<tr class="${r.blocked ? 'history-row-blocked' : ''}">
            <td class="history-ts">${when}</td>
            <td class="history-domain" title="${r.domain}">${r.domain}</td>
            <td>${r.device_name || r.source_ip || '?'}</td>
            <td>${r.profile_name ? `${r.profile_avatar || ''} ${r.profile_name}` : '—'}</td>
            <td>${r.blocked ? '<span class="history-status-blocked">🚫</span>' : '<span class="history-status-ok">✅</span>'}</td>
          </tr>`;
        }).join('') : '<tr><td colspan="5" class="empty">—</td></tr>'}</tbody></table>
      </div>`;
    historyBars('sd-devices', s.per_device, d => `${d.profile_avatar || '🏠'} ${d.device}`,
      d => d.minutes);
    historyBars('sd-domains', s.top_domains.slice(0, 8),
      d => `<span title="${d.domain}">${d.domain}</span>`, d => d.requests,
      d => `historyFilterDomain('${d.domain.replace(/'/g, "\\\\'")}')`);
  } catch (e) {
    body.innerHTML = `<p class="empty">Erreur : ${e.message}</p>`;
  }
}

function historyFilterService(serviceKey) {
  const sel = document.getElementById('history-service');
  if (sel) {
    if (!sel.options.length) populateHistorySelects();
    sel.value = serviceKey;
  }
  window.location.hash = 'history';
  updateSectionSelect();
  document.getElementById('history')?.scrollIntoView({ behavior: 'smooth' });
  loadHistory(1);
  loadHistorySummary();
}

function historyFilterDomain(domain) {
  closeServiceDetail();
  const input = document.getElementById('history-search');
  if (input) input.value = domain;
  window.location.hash = 'history';
  updateSectionSelect();
  document.getElementById('history')?.scrollIntoView({ behavior: 'smooth' });
  loadHistory(1);
  loadHistorySummary();
}

// ==================== Profiling 24 h ====================

const SERVICE_ICONS = {
  tiktok: '🎵', youtube: '▶️', instagram: '📸', snapchat: '👻', facebook: '📘',
  twitter: '🐦', discord: '💬', whatsapp: '🟢', telegram: '✈️', netflix: '🎬',
  spotify: '🎧', apple: '', google: '🔎', openai: '🤖', copilot: '🤖', gemini: '✨',
  roblox: '🎮', minecraft: '⛏️', fortnite: '🔫', epicgames: '🎯', gaming: '🎮',
  amazon: '📦', microsoft: '🪟', cloudflare: '🛡️', steam: '🎮'
};

function profileRow(icon, label, minutes, requests, maxMinutes, color, clickJs) {
  const pct = Math.min(100, Math.round((minutes / maxMinutes) * 100));
  const clickable = clickJs ? ' profile-row-clickable' : '';
  const action = clickJs ? ` onclick="${clickJs}"` : '';
  return `
    <div class="profile-row${clickable}"${action}>
      <div class="profile-row-label">${icon ? icon + ' ' : ''}${label}</div>
      <div class="profile-row-bar"><div class="profile-row-fill" style="width:${pct}%;${color ? `background:${color}` : ''}"></div></div>
      <div class="profile-row-value">
        <span class="profile-row-time">${formatDuration(minutes)}</span>
        ${requests ? `<span class="profile-row-req">${requests.toLocaleString('fr-FR')} req</span>` : ''}
      </div>
    </div>`;
}

function profileEmptyRow(msg) {
  return `<div class="profile-row profile-row-empty">${msg}</div>`;
}

function profileStackedBar(services, totalMinutes) {
  if (!services.length || !totalMinutes) return '';
  const parts = services.slice(0, 6).map(s => {
    const pct = Math.max(1, (s.minutes / totalMinutes) * 100);
    return `<div class="profile-stack-seg" style="width:${pct}%;background:${colorForService(s.service)}" title="${SERVICE_LABELS[s.service] || s.service} : ${formatDuration(s.minutes)}"></div>`;
  }).join('');
  return `<div class="profile-stack">${parts}</div>`;
}

const NIGHT_START = 22; // 22h -> 7h (heures locales)
const NIGHT_END = 7;
const NIGHT_THRESHOLD = 15; // minutes

function nightMinutes(hours) {
  if (!hours) return 0;
  let n = 0;
  hours.forEach((m, h) => { if (h >= NIGHT_START || h < NIGHT_END) n += m; });
  return n;
}

function hourStrip(hours) {
  if (!hours || !hours.some(m => m > 0)) return '';
  const maxH = Math.max(1, ...hours);
  const cells = hours.map((m, h) => {
    const pct = m ? Math.max(25, Math.round((m / maxH) * 100)) : 0;
    const night = (h >= NIGHT_START || h < NIGHT_END) ? ' hour-night' : '';
    const title = `${String(h).padStart(2, '0')}h — ${m ? formatDuration(m) : 'inactif'}`;
    return `<div class="hour-cell${night}" style="${m ? `--h:${pct}%;background:rgba(59,130,246,${(pct / 100) * 0.85 + 0.1})` : ''}" title="${title}"></div>`;
  }).join('');
  const labels = ['00','06','12','18'].map(h => `<span style="left:${(h / 24) * 100}%">${h}h</span>`).join('');
  return `<div class="hour-strip">${cells}<div class="hour-labels">${labels}</div></div>`;
}

function renderNightServices(services) {
  if (!services || !services.length) return '';
  return services.map(s => {
    const icon = SERVICE_ICONS[s.service] || '🌐';
    const label = SERVICE_LABELS[s.service] || s.service;
    const run = s.longest_run > 30 ? ` <span class="night-run" title="Session continue la plus longue">⏱ ${formatDuration(s.longest_run)} d'affilée</span>` : '';
    return `<span class="night-svc">${icon} ${label} <strong>${formatDuration(s.minutes)}</strong>${run}</span>`;
  }).join('');
}

function renderNightBlock(p) {
  const rows = (p.devices || [])
    .filter(d => d.hours && d.hours.some(m => m > 0))
    .map(d => ({ ...d, night: nightMinutes(d.hours) }));
  if (!rows.length) return '';
  const flagged = rows.filter(d => d.night >= NIGHT_THRESHOLD);
  const body = rows.map(d => `
    <div class="night-row${d.night >= NIGHT_THRESHOLD ? ' night-flagged' : ''}">
      <div class="night-device">${d.device}${d.night >= NIGHT_THRESHOLD ? ` <span class="night-badge">🌙 ${formatDuration(d.night)} entre 22h et 7h</span>` : ''}</div>
      ${renderNightServices(d.night_services)}
      ${hourStrip(d.hours)}
    </div>`).join('');
  return `
    <div class="profiling-night">
      <div class="profiling-col-title">🕒 Activité par heure ${flagged.length ? '— <span class="night-alert">usage nocturne détecté</span>' : ''}</div>
      ${body}
    </div>`;
}

function renderProfileCard(p) {
  const total = p.total_minutes || 0;
  const services = p.services.slice(0, 7);
  const devices = p.devices.slice(0, 5);
  const maxSvc = Math.max(1, ...services.map(s => s.minutes));
  const maxDev = Math.max(1, ...devices.map(d => d.minutes));

  const svcRows = services.length
    ? services.map(s => {
        const label = SERVICE_LABELS[s.service] || s.service || 'Autre';
        const icon = SERVICE_ICONS[s.service] || '🌐';
        const js = `historyFilterService('${String(s.service).replace(/'/g, "\\'")}')`;
        return profileRow(icon, label, s.minutes, s.requests, maxSvc, colorForService(s.service), js);
      }).join('')
    : profileEmptyRow('Aucune application identifiée sur 24 h');

  const devRows = devices.length
    ? devices.map(d => {
        const icon = d.type ? (DEVICE_ICONS[d.type] || '📱') : '📱';
        return profileRow(icon, d.device, d.minutes, d.requests, maxDev, null, null);
      }).join('')
    : profileEmptyRow('Aucun appareil actif');

  return `
    <div class="card profiling-card" style="border-left:4px solid ${p.color || 'var(--primary)'}">
      <div class="profiling-head">
        <span class="profiling-avatar">${p.avatar || '👤'}</span>
        <div class="profiling-title">
          <span class="profiling-name">${p.profile_name}</span>
          <span class="profiling-sub">${(p.services || []).length} application${(p.services || []).length > 1 ? 's' : ''} · ${(p.devices || []).length} appareil${(p.devices || []).length > 1 ? 's' : ''}</span>
        </div>
        <div class="profiling-total">
          <span class="profiling-total-label">24 h</span>
          <span class="profiling-total-value">${formatDuration(total)}</span>
        </div>
      </div>
      ${profileStackedBar(services, total)}
      <div class="profiling-cols">
        <div class="profiling-col">
          <div class="profiling-col-title">Par application</div>
          ${svcRows}
        </div>
        <div class="profiling-col">
          <div class="profiling-col-title">Par appareil</div>
          ${devRows}
        </div>
      </div>
      ${renderNightBlock(p)}
    </div>`;
}

async function loadProfiling() {
  const container = document.getElementById('profiling-cards');
  if (!container) return;
  loadNightlySessions();
  loadQuotas();
  try {
    const data = await api('/api/profiles/usage24');
    const cards = data.profiles.map(renderProfileCard).join('');
    const unassigned = data.unassigned && data.unassigned.total_minutes > 0
      ? renderUnassignedCard(data.unassigned) : '';
    container.innerHTML = cards + unassigned;
  } catch (e) {
    container.innerHTML = `<p class="empty">Erreur : ${e.message}</p>`;
  }
}

// ==================== Sessions nocturnes (22h -> 7h) ====================

async function loadNightlySessions() {
  const container = document.getElementById('nightly-sessions');
  if (!container) return;
  try {
    const data = await api('/api/nightly-sessions?days=7&start_hour=22&end_hour=7');
    const blocks = (data.profiles || []).map(p => {
      const devRows = (p.devices || []).map(d => {
        const svcRows = (d.services || []).map(s => {
          const icon = SERVICE_ICONS[s.service] || '🌐';
          const label = SERVICE_LABELS[s.service] || s.service;
          const chips = (s.sessions || []).slice(-5).map(x =>
            `<span class="sess-chip">${x.date.slice(8)}/${x.date.slice(5, 7)} · ${x.ranges.join(' + ')}</span>`
          ).join('');
          return `
            <div class="sess-svc">
              <span class="sess-svc-name">${icon} ${label}</span>
              <span class="sess-req">${s.requests.toLocaleString('fr-FR')} req · ${s.nights} nuit${s.nights > 1 ? 's' : ''}</span>
              <span class="sess-chips">${chips}</span>
              <span class="sess-last">dernier ${s.last}</span>
            </div>`;
        }).join('');
        return `
          <div class="sess-dev">
            <div class="sess-dev-name">${d.device}</div>
            ${svcRows}
          </div>`;
      }).join('');
      if (!devRows) return '';
      return `
        <div class="card nightly-card" style="border-left:4px solid ${p.color || 'var(--border)'}">
          <div class="profiling-head">
            <span class="profiling-avatar">${p.avatar || '👤'}</span>
            <div class="profiling-title">
              <span class="profiling-name">${p.profile_name}</span>
              <span class="profiling-sub">🌙 Sessions nocturnes 22h → 7h · 7 jours</span>
            </div>
          </div>
          ${devRows}
        </div>`;
    }).join('');
    const un = data.unassigned && (data.unassigned.devices || []).length
      ? `<div class="card nightly-card" style="border-left:4px solid var(--border)">
           <div class="profiling-head">
             <span class="profiling-avatar">❓</span>
             <div class="profiling-title"><span class="profiling-name">Non assignés</span>
             <span class="profiling-sub">🌙 Sessions nocturnes 22h → 7h · 7 jours</span></div>
           </div>
           ${(data.unassigned.devices || []).map(d => `
             <div class="sess-dev"><div class="sess-dev-name">${d.device}</div>
             ${(d.services || []).map(s => `
               <div class="sess-svc"><span class="sess-svc-name">${SERVICE_ICONS[s.service] || '🌐'} ${SERVICE_LABELS[s.service] || s.service}</span>
               <span class="sess-req">${s.requests.toLocaleString('fr-FR')} req</span>
               <span class="sess-chips">${(s.sessions || []).slice(-3).map(x => `<span class="sess-chip">${x.date.slice(5)} · ${x.ranges.join(' + ')}</span>`).join('')}</span></div>`).join('')}
             </div>`).join('')}
         </div>` : '';
    container.innerHTML = blocks + un;
  } catch (e) {
    container.innerHTML = '';
  }
}

function renderUnassignedCard(u) {
  const maxSvc = Math.max(1, ...u.services.map(s => s.minutes));
  const maxDev = Math.max(1, ...u.devices.map(d => d.minutes));
  const svcRows = u.services.slice(0, 7).map(s => {
    const label = SERVICE_LABELS[s.service] || s.service || 'Autre';
    const icon = SERVICE_ICONS[s.service] || '🌐';
    return profileRow(icon, label, s.minutes, s.requests, maxSvc, colorForService(s.service), null);
  }).join('') || profileEmptyRow('—');
  const devRows = u.devices.slice(0, 5).map(d => {
    const icon = d.type ? (DEVICE_ICONS[d.type] || '📱') : '📱';
    return profileRow(icon, d.device, d.minutes, d.requests, maxDev, null, null);
  }).join('') || profileEmptyRow('—');
  return `
    <div class="card profiling-card profiling-unassigned" style="border-left:4px solid var(--border)">
      <div class="profiling-head">
        <span class="profiling-avatar">❓</span>
        <div class="profiling-title">
          <span class="profiling-name">Non assignés</span>
          <span class="profiling-sub">appareils sans profil — assignez-les dans Appareils</span>
        </div>
        <div class="profiling-total">
          <span class="profiling-total-label">24 h</span>
          <span class="profiling-total-value">${formatDuration(u.total_minutes)}</span>
        </div>
      </div>
      ${profileStackedBar(u.services, u.total_minutes)}
      <div class="profiling-cols">
        <div class="profiling-col">
          <div class="profiling-col-title">Par application</div>
          ${svcRows}
        </div>
        <div class="profiling-col">
          <div class="profiling-col-title">Par appareil</div>
          ${devRows}
        </div>
      </div>
    </div>`;
}

// ==================== Coupures WiFi planifiées ====================

const DAY_NAMES = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam', 'Dim'];

function ensureWifiProfileSelect() {
  const sel = document.getElementById('wifi-profile-select');
  if (!sel || sel.options.length || !profilesCache.length) return;
  sel.innerHTML = profilesCache.map(p => {
    const protectedProfile = (p.name || '').trim().toLowerCase() === 'aurel';
    return `<option value="${p.id}" ${protectedProfile ? 'disabled' : ''}>${escapeHtml(p.name)}${protectedProfile ? ' (protégé)' : ''}</option>`;
  }).join('');
  sel.onchange = renderWifiExclForm;
}

async function loadWifiSchedules() {
  const wrap = document.getElementById('wifi-schedules');
  if (!wrap) return;
  const profSel = document.getElementById('wifi-profile-select');
  ensureWifiProfileSelect();
  try {
    const data = await api('/api/wifi-schedule');
    if (!data.length) {
      wrap.innerHTML = '<p class="empty">Aucun plan de coupure. Crée-en un ci-dessus.</p>';
      return;
    }
    wrap.innerHTML = data.map(s => {
      const nameOf = m => {
        const dev = allDevices.find(d => (d.mac || '').toLowerCase() === (m || '').toLowerCase());
        return dev ? (dev.custom_name || dev.name) : m;
      };
      // liste d'appareils du plan = backend (devices non exclus + exclus)
      const macs = [
        ...((s.devices || []).map(m => ({mac: (m || '').toLowerCase(), ex: false}))),
        ...((s.excluded_macs || []).map(m => ({mac: (m || '').toLowerCase(), ex: true}))),
      ];
      const seen = new Set();
      const chips = macs.filter(x => !seen.has(x.mac) && seen.add(x.mac)).map(x => {
        return `<label class="wifi-chip ${x.ex ? 'wifi-chip-excluded' : ''}" title="${x.ex ? 'Garde le WiFi pendant la coupure' : 'WiFi coupé pendant la fenêtre'}">
          <input type="checkbox" ${x.ex ? 'checked' : ''} onchange="saveWifiExclusions(${s.id}, this)" data-mac="${escapeHtml(x.mac)}">🛡 ${escapeHtml(nameOf(x.mac))}</label>`;
      }).join('');
      const chipsHtml = chips || 'aucun appareil assigné à ce profil';
      return `
      <div class="card wifi-plan ${s.enabled ? '' : 'wifi-plan-disabled'}" data-profile="${s.profile_id}" data-days="${escapeHtml(s.days)}" data-start="${escapeHtml(s.start_time)}" data-end="${escapeHtml(s.end_time)}" data-enabled="${s.enabled ? 1 : 0}">
        <div class="wifi-plan-head">
          <span class="wifi-plan-state ${s.applied ? 'on' : 'off'}">${s.applied ? '🔴 Wifi coupé' : (s.active_now ? '⏳ fenêtre en cours' : '⚪ hors fenêtre')}</span>
          <strong>${escapeHtml(s.profile_name)}</strong>
          <span class="wifi-plan-window">⏰ ${s.start_time} → ${s.end_time}</span>
          <span class="wifi-plan-days">${(s.days_labels || []).join(' ') || 'aucun jour'}</span>
          <button class="btn btn-sm" onclick="toggleWifiSchedule(${s.id})" title="${s.enabled ? 'Désactiver' : 'Activer'}">${s.enabled ? '⏸' : '▶️'}</button>
          <button class="btn btn-sm btn-danger" onclick="deleteWifiSchedule(${s.id})">🗑️</button>
        </div>
        <div class="wifi-plan-devices">${chipsHtml}</div>
      </div>`;
    }).join('');
  } catch (e) {
    wrap.innerHTML = `<p class="empty">Erreur : ${e.message}</p>`;
  }
}

function wifiExclSelection(containerId) {
  return Array.from(document.querySelectorAll(`#${containerId} input:checked`)).map(i => i.dataset.mac);
}

function renderWifiExclForm() {
  const wrap = document.getElementById('wifi-excl');
  if (!wrap) return;
  const sel = document.getElementById('wifi-profile-select');
  const profileId = parseInt(sel?.value, 10);
  const profName = sel?.selectedOptions?.[0]?.textContent || '';
  const devs = allDevices.filter(d => d.profile_id === profileId);
  if (!profileId || !devs.length) {
    wrap.innerHTML = '<span class="wifi-excl-title">🛡 Garde le WiFi :</span> <span class="wifi-excl-hint">(choisis un profil pour voir ses appareils)</span>';
    return;
  }
  wrap.innerHTML = '<span class="wifi-excl-title">🛡 Garde le WiFi :</span> ' + devs.map(d =>
    `<label class="wifi-chip wifi-chip-form"><input type="checkbox" data-mac="${escapeHtml((d.mac || '').toLowerCase())}"> ${escapeHtml(d.custom_name || d.name || d.mac)}</label>`
  ).join('');
}

async function createWifiSchedule() {
  const profileId = parseInt(document.getElementById('wifi-profile-select').value, 10);
  const days = Array.from({length: 7}, (_, d) =>
    document.querySelector(`#wifi-days input[value="${d}"]`)?.checked ? '1' : '0'
  ).join('');
  const start = document.getElementById('wifi-start').value;
  const end = document.getElementById('wifi-end').value;
  if (!profileId || !start || !end || !days) {
    alert('Choisissez un profil, des jours et une fenêtre horaire.');
    return;
  }
  try {
    await api('/api/wifi-schedule', {
      method: 'POST',
      body: JSON.stringify({
        profile_id: profileId, days: days.padEnd(7, '0'), start_time: start, end_time: end, enabled: true,
        exclude_macs: wifiExclSelection('wifi-excl'),
      }),
    });
  } catch (e) {
    const wrap = document.getElementById('wifi-schedules');
    if (wrap) wrap.innerHTML = `<p class="empty">Erreur : ${e.message}</p>`;
    return;
  }
  loadWifiSchedules();
}

async function saveWifiExclusions(scheduleId, checkbox) {
  const card = checkbox.closest('.wifi-plan');
  const excluded = Array.from(card.querySelectorAll('.wifi-chip input:checked')).map(i => i.dataset.mac);
  await api(`/api/wifi-schedule/${scheduleId}`, {
    method: 'PUT',
    body: JSON.stringify({
      profile_id: parseInt(card.dataset.profile, 10),
      days: card.dataset.days,
      start_time: card.dataset.start,
      end_time: card.dataset.end,
      enabled: card.dataset.enabled === '1',
      exclude_macs: excluded,
    }),
  });
  loadWifiSchedules();
}

async function toggleWifiSchedule(id) {
  await api(`/api/wifi-schedule/${id}/toggle`, { method: 'POST' });
  loadWifiSchedules();
}

async function deleteWifiSchedule(id) {
  await api(`/api/wifi-schedule/${id}`, { method: 'DELETE' });
  loadWifiSchedules();
}

// ==================== Quotas parentaux (journalier + par service) ====================

async function loadQuotas() {
  const panel = document.getElementById('quotas-panel');
  if (!panel) return;
  try {
    const data = await api('/api/quotas');
    panel.innerHTML = data.profiles.map(p => renderQuotaCard(p, data.services_catalog || [])).join('')
      + '<p class="empty" style="margin-top:6px">Quota journalier = temps actif réel (trafic réseau, pings inactifs exclus). '
      + 'Quota service = minutes DNS (Steam/Jeu sous-compté : cache DNS local pendant les parties). Blocage service via DNS.</p>';
    bindQuotaEvents();
  } catch (e) {
    panel.innerHTML = `<p class="empty">Erreur quotas : ${e.message}</p>`;
  }
}

function quotaBar(used, limit, blocked) {
  const pct = limit ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  const col = pct >= 100 ? '#ef4444' : pct >= 80 ? '#f59e0b' : '#22c55e';
  return `<div style="background:#0f172a;border-radius:6px;height:10px;overflow:hidden;margin:4px 0 2px">
    <div style="width:${pct}%;height:100%;background:${col}"></div></div>`;
}

function renderQuotaCard(p, catalog) {
  const dailyLimit = p.daily_limit_minutes || 0;
  const daily = `
    <div class="quota-row">
      <span class="quota-label">⏱️ Total du jour</span>
      <b>${p.used_today} / ${dailyLimit ? dailyLimit + ' min' : 'illimité'}</b>
      ${p.daily_blocked ? '<span class="badge pub" style="background:#ef4444">COUPÉE</span>' : ''}
    </div>
    ${dailyLimit ? quotaBar(p.used_today, dailyLimit, p.daily_blocked) : ''}
    <div class="quota-row" style="margin-top:6px">
      <span class="quota-label">Limite journalière</span>
      <input type="number" min="0" step="15" class="quota-input" id="qd-${p.profile_id}" value="${dailyLimit}" ${!dailyLimit ? 'placeholder="illimité"' : ''} style="width:90px">
      <button class="btn btn-p" data-save-daily="${p.profile_id}" style="padding:4px 10px">💾</button>
    </div>`;
  const rows = (p.services || []).map(s => `
    <div class="quota-row" style="border-top:1px solid #334155;padding-top:6px;margin-top:6px">
      <span class="quota-label">${(SERVICE_ICONS[s.service] || '') + ' ' + (SERVICE_LABELS[s.service] || s.service)}</span>
      <b>${s.used_today} / ${s.limit_minutes} min</b>
      ${s.blocked ? '<span class="badge pub" style="background:#ef4444">BLOQUÉ</span>' : ''}
    </div>
    ${quotaBar(s.used_today, s.limit_minutes, s.blocked)}
    <div class="quota-row">
      <input type="number" min="0" step="15" class="quota-input" id="qs-${p.profile_id}-${s.id}" value="${s.limit_minutes}" style="width:90px">
      <button class="btn btn-p" data-save-svc="${p.profile_id}|${s.service}|${s.id}" style="padding:4px 10px">💾</button>
      <button class="btn btn-s" data-del-svc="${s.id}" style="padding:4px 10px" title="Supprimer">🗑️</button>
    </div>`).join('');
  const opts = catalog.map(c => `<option value="${c.key}">${(SERVICE_ICONS[c.key] || '') + ' ' + (c.label || c.key)}</option>`).join('');
  return `<div class="card" style="min-width:300px">
    <h3>${p.avatar || '👤'} ${p.name} — Quotas</h3>
    ${daily}
    ${rows}
    <div class="quota-row" style="border-top:1px solid #334155;padding-top:8px;margin-top:8px">
      <select id="qsel-${p.profile_id}" style="max-width:150px"><option value="web">🌐 Web (non classé)</option>${opts}</select>
      <input type="number" min="0" step="15" id="qnew-${p.profile_id}" placeholder="min" style="width:70px">
      <button class="btn btn-p" data-add-svc="${p.profile_id}" style="padding:4px 10px">➕</button>
    </div>
  </div>`;
}

function bindQuotaEvents() {
  document.querySelectorAll('[data-save-daily]').forEach(b => b.onclick = async () => {
    const pid = b.dataset.saveDaily;
    await api('/api/quotas', { method: 'POST', body: JSON.stringify({ profile_id: Number(pid), service: null, limit_minutes: Number(document.getElementById('qd-' + pid).value || 0) }) });
    loadQuotas();
  });
  document.querySelectorAll('[data-save-svc]').forEach(b => b.onclick = async () => {
    const [pid, svc, qid] = b.dataset.saveSvc.split('|');
    const val = Number(document.getElementById(`qs-${pid}-${qid}`).value || 0);
    await api('/api/quotas', { method: 'POST', body: JSON.stringify({ profile_id: Number(pid), service: svc, limit_minutes: val }) });
    loadQuotas();
  });
  document.querySelectorAll('[data-del-svc]').forEach(b => b.onclick = async () => {
    await api(`/api/quotas/service/${b.dataset.delSvc}`, { method: 'DELETE' });
    loadQuotas();
  });
  document.querySelectorAll('[data-add-svc]').forEach(b => b.onclick = async () => {
    const pid = b.dataset.addSvc;
    const svc = document.getElementById('qsel-' + pid).value;
    const val = Number(document.getElementById('qnew-' + pid).value || 0);
    if (!val) return;
    await api('/api/quotas', { method: 'POST', body: JSON.stringify({ profile_id: Number(pid), service: svc, limit_minutes: val }) });
    loadQuotas();
  });
}
