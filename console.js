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
    const change = e.baseline == null ? '' : e.baseline ? 'Initial baseline' : 'First seen after baseline';
    meta.textContent = [e.source, change, e.status].filter(Boolean).join(' · ');
    heading.append(meta);
    row.append(heading);
    const facts = document.createElement('dl');
    for (const [label,value] of [['Evidence', {DHCP:'Router lease record', ARP:'Collector neighbour cache', Route:'Collector default route'}[e.source]],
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
      if (inventory?.observed_at !== data.observed_at) showSnapshot(data);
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
