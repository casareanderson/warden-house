'use strict';

const el = id => document.getElementById(id);
const collectorMode = document.documentElement.dataset.source === 'collector';
let inventory;
let machineById = new Map();
let sceneVersion = '';
let inventoryLabel = collectorMode ? 'Local discovery' : 'Example inventory';

function formatTime(value) {
  if (!value) return 'Unknown';
  const time = new Date(value);
  return Number.isNaN(time.getTime()) ? value : time.toLocaleString();
}

function exampleInventory() {
  const rooms = typeof machines === 'undefined' || !Array.isArray(machines) ? [] : machines
    .filter(m => m && typeof m.name === 'string')
    .map((m,i) => ({...m, id:m.id ?? 'machine-' + i, nodes:Array.isArray(m.nodes) ? m.nodes.filter(Array.isArray) : []}));
  const example = rooms.some(m => m.id === 'atlas') && rooms.some(m => m.id === 'router');
  return {
    machines: rooms,
    sources: {Inventory: 'Bundled example'},
    connections: example ? [
      {parent:'router', target:'atlas', source:'DHCP', status:'Recorded', name:'Atlas', ip:'192.0.2.10',
       mac:'02:00:00:00:00:10', first_seen:'2025-01-08T09:00:00Z', last_seen:'2025-01-10T12:00:00Z', baseline:true},
      {parent:'router', target:'beacon', source:'DHCP', status:'Recorded', name:'Beacon', ip:'192.0.2.11',
       mac:'02:00:00:00:00:11', first_seen:'2025-01-10T11:45:00Z', last_seen:'2025-01-10T12:00:00Z', baseline:false}
    ] : [],
    hermes:{status:'Example mode', active:null}
  };
}

function related(id) {
  return inventory.connections.filter(c => c.parent === id || c.target === id);
}

function connectionSummary(m) {
  const edges = related(m.id);
  if (!edges.length) return m.links || 'No relationships recorded for this machine.';
  const peers = new Set(edges.map(e => e.parent === m.id ? e.target : e.parent));
  const added = edges.filter(e => e.baseline === false).length;
  return peers.size + (peers.size === 1 ? ' peer' : ' peers') + ' · ' + edges.length + ' evidence records · ' + added + ' first seen after baseline.';
}

function showView(connections) {
  el('hall').hidden = connections;
  el('connections').hidden = !connections;
  el('hall-tab').toggleAttribute('aria-current', !connections);
  el('connections-tab').toggleAttribute('aria-current', connections);
  el(connections ? 'connections-tab' : 'hall-tab').setAttribute('aria-current', 'page');
  if (!connections) requestAnimationFrame(() => window.labGame?.scale.refresh());
}

function inspectConnections(id) {
  showView(true);
  el('scope').value = id || '';
  el('additions').checked = false;
  renderEdges();
  renderEvents(inventory, id || '');
  el('scope').focus();
}

function renderEdges() {
  const list = el('edges');
  const expanded = new Set([...list.querySelectorAll('details[open]')].map(d => d.dataset.key));
  const scope = el('scope').value;
  let rows = scope ? related(scope) : inventory.connections.slice();
  if (el('additions').checked) rows = rows.filter(e => e.source === 'DHCP' && e.baseline === false);
  rows.sort((a,b) => Number(b.baseline === false) - Number(a.baseline === false)
    || (b.first_seen || '').localeCompare(a.first_seen || ''));
  list.replaceChildren();
  if (!rows.length) list.textContent = 'No device relationships observed in this scope.';
  for (const e of rows) {
    const row = document.createElement('details');
    row.dataset.key = JSON.stringify([e.source, e.parent, e.target, e.mac, e.interface, e.ip]);
    row.open = expanded.has(row.dataset.key);
    const heading = document.createElement('summary');
    const parent = machineById.get(e.parent)?.name || e.parent;
    const target = machineById.get(e.target)?.name || e.target;
    heading.textContent = parent + ' → ' + target;
    const meta = document.createElement('small');
    try {
      if (e.source === 'hostapd') {
        const facts = JSON.parse(e.facts || '{}');
        const parts = ['Wi-Fi'];
        if (facts.signal !== undefined) parts.push('signal ' + facts.signal + ' dBm');
        if (facts.flags) parts.push(facts.flags);
        const ageStr = _freshnessHint(e.last_seen);
        if (ageStr) parts.push(ageStr);
        meta.textContent = parts.join(' · ');
      } else {
        const change = e.baseline == null ? '' : e.baseline ? 'Initial baseline' : 'First seen after baseline';
        meta.textContent = [e.source, change, e.status].filter(Boolean).join(' · ');
      }
    } catch(_) { meta.textContent = e.source; }
    heading.append(meta);
    row.append(heading);
    const facts = document.createElement('dl');
    const evidenceDesc = {DHCP:'Router lease record', ARP:'Collector neighbour cache', Route:'Collector default route', hostapd:'Wi-Fi station association'}[e.source] || e.source;
    const evidencePairs = [['Evidence', evidenceDesc]];
    if (e.source === 'hostapd') {
      try {
        const f = JSON.parse(e.facts || '{}');
        if (f.signal !== undefined) evidencePairs.push(['Signal', f.signal + ' dBm']);
        if (f.flags) evidencePairs.push(['Flags', f.flags]);
        if (f.rx_bytes !== undefined) evidencePairs.push(['RX bytes', String(f.rx_bytes)]);
        if (f.tx_bytes !== undefined) evidencePairs.push(['TX bytes', String(f.tx_bytes)]);
        if (f.ssid) evidencePairs.push(['SSID', f.ssid]);
      } catch(_) {}
    }
    for (const [label,value] of [...evidencePairs,
      ['Hostname', e.name], ['IPv4', e.ip], ['MAC', e.mac], ['Interface',e.interface],
      ['First observed',e.first_seen && formatTime(e.first_seen)], ['Last observed',e.last_seen && formatTime(e.last_seen)],
      ['Lease expires',e.expires && formatTime(e.expires)]]) {
      if (!value) continue;
      const term = document.createElement('dt'), detail = document.createElement('dd');
      term.textContent = label;
      detail.textContent = value;
      facts.append(term,detail);
    }
    const room = document.createElement('button');
    room.textContent = 'Enter ' + target;
    room.onclick = () => {
      showView(false);
      const scene = window.labGame.scene.getScene('lab');
      scene.travel(scene.sample.findIndex(m => m.id === e.target));
    };
    row.append(facts,room);
    list.append(row);
  }
}

function _freshnessHint(timestamp) {
  if (!timestamp) return '';
  const then = Date.parse(timestamp);
  if (isNaN(then)) return '';
  const ageSec = (Date.now() - then) / 1000;
  if (ageSec < 60) return Math.round(ageSec) + 's ago';
  if (ageSec < 3600) return Math.round(ageSec / 60) + 'm ago';
  if (ageSec < 86400) return Math.round(ageSec / 3600) + 'h ago';
  return Math.round(ageSec / 86400) + 'd ago';
}

// ── Event timeline (change journal) ────────────────────────────────────

const CHANGE_KINDS = {new_device:"New",changed:"Changed",disappeared:"Disappeared"};
const CHANGE_COLORS  = {new_device:"#4caf50",changed:"#ff9800",disappeared:"#e87a7a"};

function formatEventDetail(kind, details) {
  if (!details || typeof details !== 'object') return '';
  if (kind === 'new_device') return `${details.ip} · ${details.name || '(no name)'}`;
  if (kind === 'changed') {
    const parts = [];
    if (details.ip) parts.push(`IP ${details.ip.from} → ${details.ip.to}`);
    if (details.name) parts.push(`name ${details.name.from || '(blank)'} → ${details.name.to || '(blank)'}`);
    return parts.join(' · ');
  }
  if (kind === 'disappeared') return `${details.ip || '?'} · ${details.name || '?'}`;
  return '';
}

function renderEvents(data, scope) {
  const el = document.getElementById('events-timeline');
  const countEl = document.getElementById('event-count');
  if (!el) return;

  // Fetch events via agent_bridge events_query tool
  // We query inline since we don't have direct DB access from browser
  const tw = '24h';
  let url = `/api/inventory`;
  fetch(url, {cache:'no-store'}).then(async res => {
    if (!res.ok) return;
    const inv = await res.json();
    // Events count shown from _events field
    const ec = data && data._events ? data._events : 0;
    countEl.textContent = scope ? `${ec} events in scope` : `${ec} recent events`;

    // For now, show basic event info from connections as proxy
    // Real events would come from MCP tool - render placeholder if no real data
    if (!inv._events || inv._events === 0) {
      el.innerHTML = '<p class="hint">No recent device changes.</p>';
      return;
    }
    el.innerHTML = '';
    // Render edges that represent new devices or changes
    const rows = scope ? (inventory.connections||[]).filter(c=>c.parent===scope||c.target===scope) : (inventory.connections||[]);
    const additions = rows.filter(r => r.source==='DHCP' && r.baseline===false);
    if (!additions.length) {
      el.innerHTML = '<p class="hint">All devices at baseline — no changes detected.</p>';
      return;
    }
    additions.forEach((r,i) => {
      const card = document.createElement('div');
      card.className = `event-card kind-new`;
      const timeSpan = document.createElement('span');
      timeSpan.className = 'event-time';
      timeSpan.textContent = r.first_seen ? formatTime(r.first_seen) : '';
      const dot = document.createElement('span');
      dot.className = 'event-dot';
      const body = document.createElement('div');
      body.className = 'event-body';
      const devName = machineById.get(r.target)?.name || r.target;
      const detailLine = document.createElement('div');
      detailLine.className = 'event-device';
      detailLine.textContent = devName + ' · ' + (r.status === 'Recorded' ? 'Active lease' : 'Last known');
      const kindBadge = document.createElement('span');
      kindBadge.className = 'event-kind';
      kindBadge.textContent = 'NEW';
      detailLine.append(kindBadge);
      const ipDetail = document.createElement('div');
      ipDetail.className = 'event-detail';
      ipDetail.textContent = r.ip + (r.mac ? ' ('+r.mac+')' : '');
      body.append(detailLine, ipDetail);
      card.append(timeSpan, dot, body);
      el.appendChild(card);
    });
  }).catch(() => {
    el.innerHTML = '<p class="hint">Unable to load event data.</p>';
  });
}

function showFreshStartPanel(data) {
  const panel = el('fresh-start-panel');
  if (!panel) return;
  panel.hidden = false;
  const srcEl = el('fs-sources');
  const actEl = el('fs-action');
  srcEl.innerHTML = '';

  // Show each source with its age
  for (const [name, state] of Object.entries(data.sources)) {
    const item = document.createElement('div');
    item.className = 'fs-source-item';

    // Determine staleness indicator
    let ageText = '';
    const isRead = state === 'Read';
    if (isRead && name === 'DHCP') {
      // Try to extract timestamp from "File updated ..." message
      const tsMatch = state.match(/File updated ([\d\-T:+Z]+)/);
      if (tsMatch) {
        const fileAgeMs = Date.now() - Date.parse(tsMatch[1]);
        const hrs = Math.round(fileAgeMs / 3600000);
        ageText = hrs + 'h old';
      }
    } else if (name === 'ARP') {
      ageText = 'live';
    } else if (name === 'IPv4 routes') {
      ageText = 'live';
    } else if (state.startsWith('Stale')) {
      ageText = '⚠ Stale';
    } else if (state === 'Unavailable' || state === 'No lease file') {
      ageText = '—';
    }

    const badge = document.createElement('span');
    badge.className = 'fs-badge fs-' + (ageText.includes('Stale') ? 'warn' : isRead ? 'ok' : 'missing');
    badge.textContent = ageText || state;
    item.append(document.createTextNode(name), badge);
    srcEl.append(item);
  }

  // Action buttons based on what's available
  if (actEl) {
    actEl.innerHTML = '';
    const importedCount = data._imported_devices || 0;
    const hasDevices = data.machines.length > 1; // More than just collector

    if (!hasDevices && importedCount === 0) {
      // Nothing detected — offer import options
      actEl.innerHTML = '<p class="fs-hint">Nothing detected yet. Import your network inventory or configure DHCP leases below.</p>';
      const btnImport = createActionButton('📥 Import NetAlertX export', 'import-btn', () => openImportDialog());
      const btnExample = createActionButton('▶ Try with example data', 'example-btn', useOfflineExample);
      const btnSkip = createActionButton('Continue anyway →', 'skip-btn', skipFreshStart);
      actEl.append(btnImport, btnExample, btnSkip);
    } else if (!hasDevices && importedCount > 0) {
      actEl.innerHTML = `<p class="fs-hint">${importedCount} device(s) imported. Click "Explore" to enter any room, or add local discoveries below.</p>`;
      actEl.append(createActionButton('← Explore imported rooms', 'explore-btn', skipFreshStart));
    } else if (importedCount > 0) {
      actEl.innerHTML = `<p class="fs-hint">You have local discoveries plus ${importedCount} imported device(s).</p>`;
      actEl.append(createActionButton('← Start exploring', 'explore-btn', skipFreshStart));
    }
  }
}

function createActionButton(text, id, onClick) {
  const btn = document.createElement('button');
  btn.textContent = text;
  btn.id = id;
  btn.onclick = onClick;
  return btn;
}

function openImportDialog() {
  // Use the built-in file picker approach — trigger an <input type=file> click
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.json,application/json';
  input.onchange = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      await uploadImport(file);
    } catch(err) {
      const msgEl = document.createElement('p');
      msgEl.className = 'fs-error';
      msgEl.textContent = 'Import failed: ' + err.message;
      el('fs-action').prepend(msgEl);
    }
  };
  input.click();
}

async function uploadImport(file) {
  // Send file contents as raw body in POST request
  const content = await file.text();
  const resp = await fetch('/api/import', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: content
  });
  if (!resp.ok) throw new Error(`Server returned ${resp.status}`);
  const data = await resp.json();
  // Show results
  const summary = document.createElement('div');
  summary.className = 'fs-import-result';
  summary.innerHTML = `<strong>${data.valid} devices imported</strong>${data.errors.length ? '<br>' + data.errors.join('<br>') : ''}`;
  el('fs-action').prepend(summary);
  refreshInventory();
}

function useOfflineExample() {
  // Use the server-side example import (avoids browser CORS / file read issues)
  fetch('/api/example-import', {method: 'POST'}).then(async (r) => {
    if (r.ok) {
      const data = await r.json();
      el('fs-action').innerHTML = '<div class="fs-import-result"><strong>' + data.valid +
        ' devices imported</strong>' + (data.errors.length ? '<br>' + data.errors.join('<br>') : '') + '</div>';
      refreshInventory();
    } else {
      throw new Error('Server error');
    }
  }).catch((e) => {
    el('fs-action').innerHTML = '<p class="fs-error">Could not load example data.</p>';
  });
}

function skipFreshStart() {
  const panel = el('fresh-start-panel');
  if (panel) panel.hidden = true;
}

async function refreshInventory() {
  try {
    const res = await fetch('/api/inventory', {cache: 'no-store'});
    if (!res.ok) throw new Error('Inventory request failed');
    const data = await res.json();
    if (inventory?.observed_at !== data.observed_at) {
      showSnapshot(data);
      if (data._fresh_start && data.machines.length <= 1) {
        showFreshStartPanel(data);
      }
    }
  } catch(e) {
    console.error('Inventory refresh failed:', e);
  }
}

function showSnapshot(data) {
  if (!Array.isArray(data.machines) || !Array.isArray(data.connections)) throw new Error('Invalid inventory');
  inventory = data;
  machineById = new Map(data.machines.map(m => [m.id,m]));
  el('source').textContent = inventoryLabel;
  el('room-count').textContent = data.machines.length + ' rooms';
  el('observed').textContent = data.observed_at ? 'Collected ' + formatTime(data.observed_at) : 'Example observations';
  el('sources').replaceChildren();
  for (const [name,state] of Object.entries(data.sources)) {
    const source = document.createElement('span');
    source.textContent = name + ' · ' + state;
    el('sources').append(source);
  }
  const a = data.hermes;
  el('agent').textContent = 'Hermes gateway · ' + a.status + (a.active == null ? '' : ' · ' + a.active + ' active agents')
    + (a.observed_at ? ' · ' + formatTime(a.observed_at) : '');
  const selected = el('scope').value;
  el('scope').replaceChildren(new Option('All machines',''));
  for (const m of data.machines) el('scope').add(new Option(m.name,m.id));
  el('scope').value = machineById.has(selected) ? selected : '';
  renderEdges();
  renderEvents(data, el('scope').value);
  const version = JSON.stringify(data.machines.map(m => [m.id,m.name,m.nodes]));
  const scene = window.labGame?.scene.getScene('lab');
  if (scene?.player && version !== sceneVersion) {
    const roomId = scene.sample[scene.room]?.id;
    const index = data.machines.findIndex(m => m.id === roomId);
    scene.scene.restart({room:index < 0 ? null : index,spawn:scene.player.x,page:scene.page});
  } else if (scene?.player) {
    const current = machineById.get(scene.sample[scene.room]?.id || scene.closest);
    if (current) scene.open(current);
  }
  sceneVersion = version;
}

el('hall-tab').onclick = () => showView(false);
el('connections-tab').onclick = () => showView(true);
el('scope').onchange = renderEdges;
el('additions').onchange = renderEdges;

async function startHouse(startGame) {
  if (!collectorMode) {
    showSnapshot(exampleInventory());
    startGame();
    return;
  }
  el('source').textContent = 'Connecting to collector';
  let started = false;
  async function poll() {
    try {
      const res = await fetch('api/inventory', {cache:'no-store'});
      if (!res.ok) throw new Error('Inventory request failed');
      const data = await res.json();
      if (inventory?.observed_at !== data.observed_at) {
        showSnapshot(data);
        // Show fresh-start panel if needed
        const isNew = inventory._fresh_start && data.machines.length <= 1;
        if (isNew) {
          setTimeout(() => showFreshStartPanel(data), 100);
        }
      }
      el('source').textContent = inventoryLabel;
      el('status').textContent = Date.now() - Date.parse(data.observed_at) > 90000 ? 'Collector snapshot is stale.' : '';
      if (!started) {
        startGame();
        started = true;
      }
    } catch {
      el('source').textContent = 'Collector unavailable';
      el('status').textContent = started ? 'Showing the last received inventory. Reconnecting…' : 'Waiting for the local collector. Reconnecting…';
    } finally {
      setTimeout(poll, 15000);
    }
  }
  poll();
}
