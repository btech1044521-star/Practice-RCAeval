/* RCA Eval Agent — Dashboard */
const API = '';
const STRESS_FAULT_META = {
  cpu:    { label: 'CPU Hog',      icon: '🔥', color: '#f87171', category: 'resources' },
  mem:    { label: 'Memory Leak',  icon: '💾', color: '#a78bfa', category: 'resources' },
  disk:   { label: 'Disk I/O',     icon: '💿', color: '#fbbf24', category: 'resources' },
  io:     { label: 'I/O Storm',    icon: '📀', color: '#eab308', category: 'resources' },
  socket: { label: 'Socket Flood', icon: '🔌', color: '#22d3ee', category: 'network' },
  delay:  { label: 'Net Delay',    icon: '🐌', color: '#60a5fa', category: 'network' },
  fork:   { label: 'Process Fork', icon: '🌿', color: '#34d399', category: 'application' },
};
let FAULT_META = { ...STRESS_FAULT_META };
const CATEGORY_LABELS = {
  database: ['Database', '🗄'],
  cache: ['Cache', '🛑'],
  messaging: ['Messaging', '📨'],
  cloud: ['Cloud & Secrets', '☁'],
  network: ['Network / DNS / TLS', '🌐'],
  resources: ['CPU / Memory / Disk', '💀'],
  application: ['App / Config / Deploy', '⚙'],
};
let productionFaultsByCategory = {};
const SERVICES = ['frontend', 'checkoutservice', 'paymentservice', 'cartservice'];
const TOPO = ['frontend', '→', 'checkoutservice', '→', 'paymentservice', '/', 'cartservice'];
const PAGE_SUBS = {
  harness: 'Autonomous RCA — events trigger probes automatically',
  reports: 'Curated RCA findings after each harness run',
  services: 'Real-time CPU and memory per microservice',
  faults: 'Inject production faults and chaos mode',
  agents: 'Metrics, log, and trace agent status',
};

let telemetry = { metrics: {}, chaos: { running: false } };
let evtSource = null;
let reportsCache = [];
let selectedReportId = null;
let reportFilter = 'all';

// ------------------------------------------------------------------ //
// Utils
// ------------------------------------------------------------------ //
function toast(msg, type = '') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = `toast show ${type}`;
  setTimeout(() => el.classList.remove('show'), 3500);
}

async function api(path, opts = {}) {
  const res = await fetch(API + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function fmtTime(ts) {
  if (!ts) return '—';
  const d = typeof ts === 'string' ? new Date(ts) : new Date(ts * 1000);
  return isNaN(d) ? '—' : d.toLocaleString();
}

function fmtPct(v) {
  if (v == null || isNaN(v)) return '—';
  return `${(v * 100).toFixed(0)}%`;
}

function svcCpu(svc) {
  return telemetry.metrics?.[`${svc}_cpu`] ?? 0;
}

function hitBadge(hit) {
  if (hit === true) return '<span class="hit-badge hit">Hit@1</span>';
  if (hit === false) return '<span class="hit-badge miss">Miss</span>';
  return '<span class="hit-badge unknown">—</span>';
}

function navigateTo(page, sub = null) {
  const nav = document.querySelector(`[data-page="${page}"]`);
  if (nav) nav.click();
  if (sub) document.getElementById('pageSub').textContent = sub;
}

// ------------------------------------------------------------------ //
// Navigation
// ------------------------------------------------------------------ //
document.querySelectorAll('.nav-item').forEach(el => {
  el.addEventListener('click', e => {
    e.preventDefault();
    const page = el.dataset.page;
    document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
    el.classList.add('active');
    document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
    document.getElementById(`page-${page}`).classList.add('active');
    document.getElementById('pageTitle').textContent =
      page === 'harness' ? 'Harness' : page.charAt(0).toUpperCase() + page.slice(1);
    document.getElementById('pageSub').textContent = PAGE_SUBS[page] || '';
    if (page === 'reports') loadReports();
    if (page === 'agents') refreshAgents();
    if (page === 'harness') {
      renderOrbitalHarness?.();
      renderHarnessFaultRail?.();
    }
  });
});

async function refreshAgents() {
  try {
    const data = await api('/api/agents/status');
    telemetry.agents = data.agents;
    renderAgents();
  } catch (_) {}
}

// ------------------------------------------------------------------ //
// SSE
// ------------------------------------------------------------------ //
function startSSE() {
  if (evtSource) evtSource.close();
  evtSource = new EventSource('/api/stream/telemetry');
  evtSource.onmessage = e => {
    try {
      telemetry = { ...telemetry, ...JSON.parse(e.data) };
      renderAll();
    } catch (_) {}
  };
  evtSource.onerror = () => {
    document.getElementById('liveDot').style.background = '#64748b';
  };
}

// ------------------------------------------------------------------ //
// Render — live panels
// ------------------------------------------------------------------ //
function renderAll() {
  renderStats();
  renderTopology();
  renderFaultFeed();
  renderServiceGrid();
  renderAgents();
  updateChaosBadge();
  renderOrbitalHarness?.();
  renderWatcherEvents?.(telemetry.watcher_events);
  updateWatcherPill?.(telemetry.watcher);
}

function renderAgents() {
  const agents = telemetry.agents || {};
  ['metrics', 'log', 'trace'].forEach(name => {
    const s = agents[name] || { state: 'offline', message: 'no data', progress: 0 };
    const el = document.getElementById(`agent-${name}`);
    const prog = document.getElementById(`prog-${name}`);
    if (!el) return;
    el.textContent = s.state || 'idle';
    el.className = `agent-status ${s.state || 'idle'}`;
    el.title = s.message || '';
    if (prog) prog.style.width = `${(s.progress || 0) * 100}%`;
  });
}

function renderStats() {
  const cpus = SERVICES.map(s => svcCpu(s));
  const maxCpu = Math.max(...cpus, 0);
  const hotSvc = SERVICES[cpus.indexOf(maxCpu)] || '—';
  const chaosOn = telemetry.chaos?.running;

  document.getElementById('statsRow').innerHTML = `
    <div class="stat-card">
      <div class="stat-label">Peak CPU</div>
      <div class="stat-value ${maxCpu > 50 ? 'danger' : 'accent'}">${maxCpu.toFixed(1)}%</div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Hottest Service</div>
      <div class="stat-value">${hotSvc}</div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Chaos Injections</div>
      <div class="stat-value ${chaosOn ? 'danger' : ''}">${telemetry.chaos?.injections ?? 0}</div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Chaos Mode</div>
      <div class="stat-value ${chaosOn ? 'danger' : 'success'}">${chaosOn ? 'ON' : 'OFF'}</div>
    </div>`;
}

function renderTopology() {
  const el = document.getElementById('topology');
  el.innerHTML = TOPO.map(item => {
    if (item === '→' || item === '/') return `<span class="topo-arrow">${item}</span>`;
    const cpu = svcCpu(item);
    const cls = cpu > 80 ? 'hot' : cpu > 30 ? 'warm' : '';
    return `<div class="topo-node ${cls}" title="CPU ${cpu.toFixed(1)}%">${item}<br><small>${cpu.toFixed(0)}% CPU</small></div>`;
  }).join('');
}

function renderFaultFeed() {
  const feed = telemetry.fault_feed || [];
  document.getElementById('faultCount').textContent = feed.length;
  const el = document.getElementById('faultFeed');
  if (!feed.length) {
    el.innerHTML = '<p class="muted" style="padding:.5rem">No faults injected yet.</p>';
    return;
  }
  el.innerHTML = feed.map(f => {
    const meta = FAULT_META[f.fault] || { icon: '⚡', label: f.fault };
    return `<div class="fault-item">
      <span class="fault-icon">${meta.icon}</span>
      <span class="fault-svc">${f.service}</span>
      <span class="fault-type">${meta.label}</span>
      <span class="fault-time">${fmtTime(f.ts)}</span>
    </div>`;
  }).join('');
}

function renderServiceGrid() {
  const m = telemetry.metrics || {};
  document.getElementById('serviceGrid').innerHTML = SERVICES.map(svc => {
    const cpu = m[`${svc}_cpu`] ?? 0;
    const mem = m[`${svc}_mem`] ?? 0;
    const alert = cpu > 50;
    return `<div class="service-card ${alert ? 'alert' : ''}">
      <div class="service-name">${svc}</div>
      <div class="metric-row"><span class="metric-label">CPU</span><span class="metric-val">${cpu.toFixed(1)}%</span></div>
      <div class="metric-row"><span class="metric-label">Memory</span><span class="metric-val">${mem.toFixed(1)} MiB</span></div>
      <div class="bar-track"><div class="bar-fill ${alert ? 'hot' : ''}" style="width:${Math.min(cpu, 100)}%"></div></div>
    </div>`;
  }).join('');
}

function updateChaosBadge() {
  const on = telemetry.chaos?.running;
  const el = document.getElementById('chaosBadge');
  el.textContent = on ? `Chaos: ON (${telemetry.chaos.injections} faults)` : 'Chaos: OFF';
  el.className = `chaos-badge ${on ? 'active' : ''}`;
}

// ------------------------------------------------------------------ //
// Reports
// ------------------------------------------------------------------ //
async function fetchReportSummaries() {
  try {
    return await api('/api/reports?limit=40');
  } catch (e) {
    // Older dashboard builds only expose /api/runs — synthesize summaries.
    if (!String(e.message).includes('Not Found')) throw e;
    const rows = await api('/api/runs?limit=40');
    return rows.map(r => ({
      run_id: r.run_id,
      case_id: r.case_id,
      verdict: r.predicted_top1,
      ground_truth: r.root_cause_gt,
      suspected_fault: r.suspected_fault,
      hit_at_1: r.hit_at_1,
      confidence: null,
      latency_sec: r.latency_sec,
      created_at: r.created_at,
      mode: (r.case_id || '').startsWith('live_') ? 'live' : 'replay',
    }));
  }
}

async function loadReports(selectId = null) {
  try {
    reportsCache = await fetchReportSummaries();
    document.getElementById('reportCount').textContent = reportsCache.length;
    renderReportList();
    if (selectId) {
      openReport(selectId);
    } else if (selectedReportId) {
      openReport(selectedReportId);
    }
    renderLatestPreview();
  } catch (e) {
    document.getElementById('reportList').innerHTML =
      `<p class="empty-state">Failed to load reports: ${e.message}<br><small>Restart dashboard: make dashboard</small></p>`;
  }
}

function filteredReports() {
  if (reportFilter === 'hit') return reportsCache.filter(r => r.hit_at_1 === true);
  if (reportFilter === 'miss') return reportsCache.filter(r => r.hit_at_1 === false);
  return reportsCache;
}

function renderReportList() {
  const list = filteredReports();
  const el = document.getElementById('reportList');
  if (!list.length) {
    el.innerHTML = '<p class="empty-state">No reports yet. Run an RCA job to generate one.</p>';
    return;
  }
  el.innerHTML = list.map(r => `
    <div class="report-card-item ${r.run_id === selectedReportId ? 'active' : ''}" data-id="${r.run_id}">
      <div class="report-card-top">
        <span class="report-verdict">${r.verdict || '—'}</span>
        ${hitBadge(r.hit_at_1)}
      </div>
      <div class="report-card-meta">
        <span>${r.suspected_fault || '—'}</span>
        <span>·</span>
        <span>${r.latency_sec ? r.latency_sec.toFixed(1) + 's' : '—'}</span>
        <span>·</span>
        <span>${fmtTime(r.created_at)}</span>
      </div>
      <div class="report-card-id">${r.run_id}</div>
    </div>`).join('');

  el.querySelectorAll('.report-card-item').forEach(item => {
    item.addEventListener('click', () => openReport(item.dataset.id));
  });
}

async function fetchReportDetail(runId) {
  try {
    return await api(`/api/reports/${runId}`);
  } catch (e) {
    if (!String(e.message).includes('Not Found')) throw e;
    const raw = await api(`/api/runs/${runId}`);
    const topK = tryParseJson(raw.predicted_topk) || raw.result?.top_k || [];
    return {
      run_id: runId,
      case_id: raw.case_id,
      mode: 'replay',
      created_at: raw.created_at,
      summary: {
        verdict: raw.predicted_top1 || raw.result?.top_service,
        suspected_fault: raw.suspected_fault || raw.result?.suspected_fault,
        ground_truth: raw.root_cause_gt,
        fault_injected: raw.fault_type_gt,
        confidence: null,
        latency_sec: raw.latency_sec,
        hit_at_1: raw.hit_at_1,
        hit_at_3: raw.hit_at_3,
        hit_at_5: raw.hit_at_5,
      },
      explanation: raw.explanation || raw.result?.explanation || '',
      graph_url: graphUrlFromPath(raw.graph_path || raw.result?.graph_path),
      top_k: topK,
      ranked: raw.result?.ranked || tryParseJson(raw.merged_evidence)?.candidates || [],
      agents: buildAgentsFromRaw(raw),
      merged: tryParseJson(raw.merged_evidence) || {},
    };
  }
}

function tryParseJson(v) {
  if (!v) return null;
  if (typeof v === 'object') return v;
  try { return JSON.parse(v); } catch (_) { return null; }
}

function graphUrlFromPath(path) {
  if (!path) return null;
  const fname = String(path).split('/').pop();
  return fname ? `/artifacts/${fname}` : null;
}

function buildAgentsFromRaw(raw) {
  const findings = tryParseJson(raw.agent_findings) || {};
  const labels = { metrics: 'Metrics Agent', log: 'Log Agent', trace: 'Trace Agent' };
  const out = {};
  for (const [name, f] of Object.entries(findings)) {
    out[name] = {
      label: labels[name] || name,
      top_service: f?.top_service,
      suspected_fault: f?.suspected_fault,
      ranking: (f?.ranking || []).slice(0, 5),
      has_data: Boolean(f?.ranking?.length),
    };
  }
  return out;
}

async function openReport(runId) {
  selectedReportId = runId;
  renderReportList();
  const panel = document.getElementById('reportDetailPanel');
  panel.innerHTML = '<p class="empty-state">Loading report…</p>';
  try {
    const r = await fetchReportDetail(runId);
    panel.innerHTML = renderReportDetail(r);
  } catch (e) {
    panel.innerHTML = `<p class="empty-state">Error: ${e.message}</p>`;
  }
}

function renderReportDetail(r) {
  const s = r.summary || {};
  const heroCls = s.hit_at_1 === true ? 'hit' : s.hit_at_1 === false ? 'miss' : '';
  const verdictCls = s.hit_at_1 === true ? 'hit' : s.hit_at_1 === false ? 'miss' : 'neutral';
  const verdictText = s.hit_at_1 === true ? '✓ Root cause identified'
    : s.hit_at_1 === false ? '✗ Root cause missed' : 'Evaluation pending';

  const agentCards = Object.entries(r.agents || {}).map(([name, a]) => {
    const rankings = (a.ranking || []).slice(0, 4);
    const maxScore = rankings[0]?.score || rankings[0]?.evidence_score || 1;
    return `<div class="agent-finding-card ${name}">
      <div class="agent-finding-header">
        <span class="agent-finding-name">${a.label || name}</span>
        ${a.has_data ? '' : '<span class="hit-badge unknown">No data</span>'}
      </div>
      <div class="agent-finding-verdict">
        Top: <strong>${a.top_service || '—'}</strong>
        ${a.suspected_fault ? ` · ${a.suspected_fault}` : ''}
      </div>
      <ul class="ranking-list">
        ${rankings.length ? rankings.map((item, i) => {
          const score = item.score ?? item.evidence_score ?? 0;
          const pct = maxScore ? (score / maxScore) * 100 : 0;
          return `<li class="ranking-item">
            <span class="rank-num">#${i + 1}</span>
            <span class="rank-svc">${item.service || item.name || '—'}</span>
            <div class="score-bar-track"><div class="score-bar-fill" style="width:${pct}%"></div></div>
            <span class="rank-score">${typeof score === 'number' ? score.toFixed(2) : score}</span>
          </li>`;
        }).join('') : '<li class="ranking-item"><span class="rank-svc" style="color:var(--muted)">No ranking</span></li>'}
      </ul>
    </div>`;
  }).join('');

  const ranked = r.ranked || [];
  const hypothesisRows = ranked.map((c, i) => {
    const score = c.hypothesis_score ?? c.evidence_score ?? c.score ?? 0;
    const isTop = i === 0;
    const isGt = c.service === s.ground_truth;
    return `<tr class="${isTop ? 'top-candidate' : ''}">
      <td>#${i + 1}</td>
      <td>${c.service || '—'}${isGt ? ' <span class="hit-badge hit" style="font-size:.6rem">GT</span>' : ''}</td>
      <td>${c.fault || c.suspected_fault || '—'}</td>
      <td>${typeof score === 'number' ? score.toFixed(3) : score}</td>
    </tr>`;
  }).join('');

  const faultVotes = Object.entries(r.merged?.fault_votes || {})
    .map(([f, v]) => `<span class="fault-vote-chip">${f}: ${v}</span>`).join('') || '<span class="muted">—</span>';

  const graphBlock = r.graph_url
    ? `<div class="graph-wrap"><img class="graph-img" src="${r.graph_url}" alt="Hypothesis graph" /></div>`
    : '<p class="muted">No hypothesis graph generated for this run.</p>';

  const inv = r.investigation || {};
  const phases = inv.phases || [];
  const phaseIcons = { symptom: '⚠', correlation: '◎', drilldown: '🔍', root_cause: '✓' };
  const investigationHtml = phases.length ? `
    <div class="report-section">
      <h3>Investigation Timeline</h3>
      ${r.scenario_title ? `<p class="scenario-tag">${r.scenario_title}</p>` : ''}
      <div class="investigation-timeline">
        ${phases.map(p => `
          <div class="inv-phase ${p.stage} ${p.status}">
            <div class="inv-marker">${phaseIcons[p.stage] || p.phase}</div>
            <div class="inv-body">
              <div class="inv-head">
                <span class="inv-title">Phase ${p.phase}: ${p.title}</span>
                <span class="inv-status">${p.status}</span>
              </div>
              <div class="inv-summary">${p.summary}</div>
              <div class="inv-detail">${p.detail}</div>
              ${(p.evidence || []).length ? `<ul class="inv-evidence">${p.evidence.map(e => `<li>${e}</li>`).join('')}</ul>` : ''}
            </div>
          </div>`).join('')}
      </div>
      ${(inv.causal_chain || []).length ? `
        <div class="causal-chain">
          ${inv.causal_chain.map((n, i) => `
            <span class="chain-node ${n.type}">${n.label}</span>
            ${i < inv.causal_chain.length - 1 ? '<span class="chain-arrow">→</span>' : ''}`).join('')}
        </div>` : ''}
    </div>` : '';

  const rootComp = s.root_component
    ? `<span class="hit-badge hit" style="margin-left:.5rem">${s.root_component} infra</span>` : '';

  return `
    <div class="report-hero ${heroCls}">
      <div class="report-hero-top">
        <div>
          <h2>${s.verdict || 'Unknown'}${rootComp}</h2>
          <div class="run-meta">${r.run_id} · ${r.case_id || 'live'} · ${r.mode || 'replay'} · ${fmtTime(r.created_at)}</div>
        </div>
        <div class="verdict-banner ${verdictCls}">${verdictText}</div>
      </div>
      <div class="report-metrics-row">
        <div class="report-metric">
          <div class="report-metric-label">Ground Truth</div>
          <div class="report-metric-value">${s.ground_truth || '—'}</div>
        </div>
        <div class="report-metric">
          <div class="report-metric-label">Fault Type</div>
          <div class="report-metric-value">${s.suspected_fault || s.fault_injected || '—'}</div>
        </div>
        <div class="report-metric">
          <div class="report-metric-label">Confidence</div>
          <div class="report-metric-value">${s.confidence != null ? s.confidence : '—'}</div>
        </div>
        <div class="report-metric">
          <div class="report-metric-label">Latency</div>
          <div class="report-metric-value">${s.latency_sec ? s.latency_sec.toFixed(1) + 's' : '—'}</div>
        </div>
      </div>
      <div class="hit-pills" style="margin-top:1rem">
        <span class="hit-pill ${s.hit_at_1 ? 'yes' : 'no'}">Hit@1 ${s.hit_at_1 ? '✓' : '✗'}</span>
        <span class="hit-pill ${s.hit_at_3 ? 'yes' : 'no'}">Hit@3 ${s.hit_at_3 ? '✓' : '✗'}</span>
        <span class="hit-pill ${s.hit_at_5 ? 'yes' : 'no'}">Hit@5 ${s.hit_at_5 ? '✓' : '✗'}</span>
      </div>
    </div>
    <div class="report-body">
      <div class="report-section">
        <h3>Executive Summary</h3>
        <div class="explanation-box">${r.explanation || 'No explanation available.'}</div>
      </div>
      ${investigationHtml}
      ${renderKgSteps(r.kg_steps, r.kg_root)}
      <div class="report-section">
        <h3>Agent Findings</h3>
        <div class="agent-findings-grid">${agentCards}</div>
      </div>
      <div class="report-section">
        <h3>Hypothesis Ranking</h3>
        <table class="hypothesis-table">
          <thead><tr><th>Rank</th><th>Service</th><th>Fault</th><th>Score</th></tr></thead>
          <tbody>${hypothesisRows || '<tr><td colspan="4">No candidates</td></tr>'}</tbody>
        </table>
      </div>
      <div class="report-section">
        <h3>Fault Consensus</h3>
        <div class="fault-votes">${faultVotes}</div>
        ${r.merged?.consensus_fault ? `<p class="muted" style="margin-top:.5rem">Consensus: <strong>${r.merged.consensus_fault}</strong></p>` : ''}
      </div>
      <div class="report-section">
        <h3>Causal Graph</h3>
        ${graphBlock}
      </div>
    </div>`;
}

function renderLatestPreview() {
  const card = document.getElementById('latestReportCard');
  const preview = document.getElementById('latestReportPreview');
  if (!card || !preview) return;
  if (!reportsCache.length) {
    card.style.display = 'none';
    return;
  }
  const latest = reportsCache[0];
  card.style.display = 'block';
  preview.innerHTML = `
    <div style="display:flex;align-items:center;gap:1rem;flex-wrap:wrap">
      <div>
        <div style="font-weight:700;font-size:1.1rem">${latest.verdict || '—'}</div>
        <div style="font-size:.78rem;color:var(--muted);margin-top:.25rem">${latest.run_id} · ${fmtTime(latest.created_at)}</div>
      </div>
      ${hitBadge(latest.hit_at_1)}
      <div style="margin-left:auto;font-size:.8rem;color:var(--muted)">
        Fault: <strong style="color:var(--text)">${latest.suspected_fault || '—'}</strong>
        · Confidence: <strong style="color:var(--text)">${latest.confidence ?? '—'}</strong>
      </div>
    </div>`;
  const btnLatest = document.getElementById('btnViewLatest');
  if (btnLatest) btnLatest.onclick = () => {
    navigateTo('reports');
    openReport(latest.run_id);
  };
}

document.querySelectorAll('.filter-chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('.filter-chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    reportFilter = chip.dataset.filter;
    renderReportList();
  });
});

// ------------------------------------------------------------------ //
// Runs (history table)
// ------------------------------------------------------------------ //
async function loadRuns() {
  try {
    const rows = await api('/api/runs?limit=30');
    const tbody = document.getElementById('runsBody');
    if (!rows.length) {
      tbody.innerHTML = '<tr><td colspan="8" style="color:var(--muted)">No runs yet.</td></tr>';
      return;
    }
    tbody.innerHTML = rows.map(r => `<tr data-id="${r.run_id}">
      <td>${r.run_id}</td>
      <td>${r.case_id || '—'}</td>
      <td>${r.predicted_top1 || '—'}</td>
      <td>${r.root_cause_gt || '—'}</td>
      <td>${r.suspected_fault || '—'}</td>
      <td class="${r.hit_at_1 ? 'hit-yes' : 'hit-no'}">${r.hit_at_1 ? '✓' : '✗'}</td>
      <td>${r.latency_sec ? r.latency_sec.toFixed(1) + 's' : '—'}</td>
      <td>${fmtTime(r.created_at)}</td>
    </tr>`).join('');

    tbody.querySelectorAll('tr[data-id]').forEach(tr => {
      tr.addEventListener('click', () => {
        navigateTo('reports');
        openReport(tr.dataset.id);
      });
    });
  } catch (e) {
    toast('Failed to load runs: ' + e.message, 'error');
  }
}

// ------------------------------------------------------------------ //
// Actions
// ------------------------------------------------------------------ //
async function injectFault() {
  const service = document.getElementById('faultService').value;
  const fault = document.getElementById('faultType').value;
  const duration_sec = parseInt(document.getElementById('faultDuration').value);
  try {
    await api('/api/faults/inject', {
      method: 'POST',
      body: JSON.stringify({ service, fault, duration_sec }),
    });
    toast(`${FAULT_META[fault]?.icon || '⚡'} ${fault.toUpperCase()} injected into ${service}`, 'success');
  } catch (e) {
    toast('Inject failed: ' + e.message, 'error');
  }
}

async function randomFault() {
  try {
    const r = await api('/api/faults/random', { method: 'POST' });
    toast(`🎲 Random: ${r.fault} on ${r.service}`, 'success');
  } catch (e) {
    toast('Random fault failed: ' + e.message, 'error');
  }
}

async function startChaos() {
  const interval = parseFloat(document.getElementById('chaosInterval')?.value || 25);
  const duration = parseInt(document.getElementById('chaosDuration')?.value || 35);
  try {
    await api('/api/chaos/start', {
      method: 'POST',
      body: JSON.stringify({ interval_sec: interval, fault_duration_sec: duration }),
    });
    toast('⚡ Chaos mode started', 'success');
  } catch (e) {
    toast('Chaos start failed: ' + e.message, 'error');
  }
}

async function stopChaos() {
  try {
    await api('/api/chaos/stop', { method: 'POST' });
    toast('Chaos stopped', 'success');
  } catch (e) {
    toast('Chaos stop failed: ' + e.message, 'error');
  }
}

function renderKgSteps(steps, root) {
  if (!steps || !steps.length) return '';
  const rows = steps.map(s => `
    <div class="kg-step ${s.status || ''}">
      <div class="kg-step-head">
        <span>Step ${s.step}: ${s.label || s.node_id}</span>
        <span>${s.probe_id || '—'} · ${s.status}</span>
      </div>
      <div>${s.hypothesis || ''}</div>
      ${s.output ? `<pre class="kg-step-output">${escapeHtml(s.output.slice(0, 800))}</pre>` : ''}
    </div>`).join('');
  const terminal = root ? `<div class="kg-terminal"><strong>Terminal leaf:</strong> ${root.label || root.component}<br>${escapeHtml((root.fault_evidence || '').slice(0, 300))}</div>` : '';
  return `<div class="report-section"><h3>KG Probe Execution Log</h3>${rows}${terminal}</div>`;
}

function escapeHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function renderKgInvestigatorLog(inv) {
  if (typeof applyInvestigationResult === 'function' && inv) {
    applyInvestigationResult(inv);
    return;
  }
  const steps = inv?.steps || [];
  const root = inv?.root_cause;
  const el = document.getElementById('kgInvestigatorLog');
  if (!el) return;
  if (!steps.length) {
    el.innerHTML = '<p class="muted">No investigation data.</p>';
    return;
  }
  el.innerHTML = renderKgSteps(steps, root).replace('report-section', 'div').replace(/<h3>.*?<\/h3>/, '');
}

async function runInvestigation(injectFault = null) {
  try {
    startHarnessInvestigation?.(injectFault);
    navigateTo('harness');
    const r = await api('/api/investigate', {
      method: 'POST',
      body: JSON.stringify({ inject_fault: injectFault, scenario: 'checkout_failure' }),
    });
    toast(`Harness investigation: ${r.job_id}`, 'success');
    pollInvestigationJob(r.job_id);
  } catch (e) {
    toast('Investigation failed: ' + e.message, 'error');
    setHarnessStatus?.('Investigation failed', 'idle');
  }
}

async function pollInvestigationJob(jobId) {
  const log = document.getElementById('harnessTerminal');
  if (log) appendTerminalLine?.(`job ${jobId} queued…`, 'info');
  const iv = setInterval(async () => {
    try {
      const j = await api(`/api/jobs/${jobId}`);
      if (j.status === 'done') {
        clearInterval(iv);
        const m = (j.stdout || '').match(/run_id\s*:\s*(\S+)/);
        const runId = j.run_id || (m ? m[1] : null);
        if (runId) {
          const rep = await api(`/api/reports/${runId}`);
          const inv = rep.investigation || { steps: rep.kg_steps, root_cause: rep.kg_root, fixes: rep.fixes, network: rep.investigation?.network };
          renderKgInvestigatorLog(inv);
          loadReports(runId);
        } else {
          const prev = await api('/api/investigate/preview');
          renderKgInvestigatorLog(prev);
        }
        toast('Harness investigation complete', 'success');
      } else if (j.status === 'failed' || j.status === 'error') {
        clearInterval(iv);
        appendTerminalLine?.((j.stderr || j.stdout || 'failed').slice(0, 500), 'fail');
        setHarnessStatus?.('Investigation failed', 'idle');
        toast('Investigation failed', 'error');
      }
    } catch (_) {}
  }, 2500);
}

async function runScenario(scenario) {
  try {
    const r = await api('/api/rca/scenario', {
      method: 'POST',
      body: JSON.stringify({ scenario, offline: true }),
    });
    toast(`Scenario started: ${scenario}`, 'success');
    navigateTo('agents');
    pollJob(r.job_id);
  } catch (e) {
    toast('Scenario failed: ' + e.message, 'error');
  }
}

async function runLiveRca(service = 'checkoutservice', fault = 'cpu') {
  try {
    const r = await api('/api/rca/live', {
      method: 'POST',
      body: JSON.stringify({ service, fault }),
    });
    toast(`RCA job started: ${r.job_id}`, 'success');
    navigateTo('agents');
    pollJob(r.job_id);
  } catch (e) {
    toast('RCA failed: ' + e.message, 'error');
  }
}

async function pollJob(jobId) {
  const log = document.getElementById('jobLog');
  log.textContent = `Polling job ${jobId}...`;
  const iv = setInterval(async () => {
    try {
      const j = await api(`/api/jobs/${jobId}`);
      log.textContent = (j.stdout || '') + (j.stderr || '') || `Status: ${j.status}`;
      if (j.status === 'done') {
        clearInterval(iv);
        toast('RCA complete — opening report', 'success');
        await loadReports();
        const runId = j.run_id || extractRunIdFromStdout(j.stdout);
        if (runId) {
          navigateTo('reports');
          openReport(runId);
        } else if (reportsCache.length) {
          navigateTo('reports');
          openReport(reportsCache[0].run_id);
        }
        loadRuns();
      } else if (j.status === 'failed' || j.status === 'error') {
        clearInterval(iv);
        toast('RCA failed', 'error');
      }
    } catch (_) {}
  }, 3000);
}

function extractRunIdFromStdout(stdout) {
  const m = (stdout || '').match(/run_id\s*:\s*(\S+)/);
  return m ? m[1] : null;
}

// ------------------------------------------------------------------ //
// Production fault catalog (all on-call error classes)
// ------------------------------------------------------------------ //
async function loadProductionFaults() {
  try {
    const data = await api('/api/production-faults');
    productionFaultsByCategory = data.by_category || {};
    for (const f of data.faults || []) {
      FAULT_META[f.id] = {
        label: f.label,
        icon: f.icon,
        color: '#ef4444',
        category: f.category,
        description: f.description,
        owner_service: f.owner_service,
      };
    }
    const n = (data.faults || []).length;
    const badge = document.getElementById('faultCatalogBadge');
    if (badge && n) badge.textContent = `${n} production faults`;
    renderProductionFaultGrid('productionFaultLab', 'inject');
    renderHarnessFaultRail?.();
    refreshFaultSelectors();
  } catch (e) {
    const el = document.getElementById('productionFaultGrid') || document.getElementById('harnessFaultRail');
    if (el) el.innerHTML = `<p class="muted">Could not load faults: ${e.message}</p>`;
  }
}

function renderProductionFaultGrid(containerId, mode) {
  const el = document.getElementById(containerId);
  if (!el) return;
  const cats = Object.keys(productionFaultsByCategory);
  if (!cats.length) {
    el.innerHTML = '<p class="muted">No production faults loaded.</p>';
    return;
  }
  el.innerHTML = cats.map(cat => {
    const faults = productionFaultsByCategory[cat] || [];
    if (!faults.length) return '';
    const [title, icon] = CATEGORY_LABELS[cat] || [cat, '⚡'];
    const cards = faults.map(f => `
      <button class="prod-fault-btn" data-fault="${f.id}" data-mode="${mode}" title="${escapeHtml(f.description || '')}">
        <span class="scenario-icon">${f.icon}</span>
        <span class="scenario-name">${f.label}</span>
        <span class="scenario-desc">${escapeHtml((f.description || '').slice(0, 72))}</span>
      </button>`).join('');
    return `<div class="prod-fault-category">
      <h3 class="prod-fault-cat-title">${icon} ${title}</h3>
      <div class="scenario-grid">${cards}</div>
    </div>`;
  }).join('');

  el.querySelectorAll('.prod-fault-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const faultId = btn.dataset.fault;
      if (btn.dataset.mode === 'investigate') {
        runInvestigation(faultId);
      } else {
        document.getElementById('faultType').value = faultId;
        injectFault();
      }
    });
  });
}

function refreshFaultSelectors() {
  const faultSel = document.getElementById('faultType');
  if (!faultSel) return;
  const current = faultSel.value;
  faultSel.innerHTML = '';
  const prod = Object.entries(FAULT_META).filter(([k]) => !STRESS_FAULT_META[k]);
  const stress = Object.entries(STRESS_FAULT_META);
  [...prod, ...stress].forEach(([k, v]) => {
    faultSel.innerHTML += `<option value="${k}">${v.icon} ${v.label}</option>`;
  });
  if (current && FAULT_META[current]) faultSel.value = current;

  document.getElementById('faultTypeGrid').innerHTML = Object.entries(FAULT_META).map(([k, v]) =>
    `<div class="fault-chip" data-fault="${k}">
      <div class="chip-icon">${v.icon}</div>
      <div class="chip-label">${v.label}</div>
    </div>`
  ).join('');
  document.querySelectorAll('.fault-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      document.getElementById('faultType').value = chip.dataset.fault;
      navigateTo('faults');
    });
  });
}

// ------------------------------------------------------------------ //
// Init
// ------------------------------------------------------------------ //
function initSelectors() {
  const svcSel = document.getElementById('faultService');
  SERVICES.forEach(s => { svcSel.innerHTML += `<option value="${s}">${s}</option>`; });
  refreshFaultSelectors();
}

document.getElementById('btnInject')?.addEventListener('click', injectFault);
document.getElementById('btnRandomFault')?.addEventListener('click', randomFault);
document.getElementById('btnChaosStart')?.addEventListener('click', startChaos);
document.getElementById('btnChaosStart2')?.addEventListener('click', startChaos);
document.getElementById('btnChaosStop')?.addEventListener('click', stopChaos);
document.getElementById('btnChaosStop2')?.addEventListener('click', stopChaos);
document.getElementById('btnInvProbeOnly')?.addEventListener('click', () => runInvestigation(null));
document.querySelectorAll('.scenario-btn').forEach(btn => {
  btn.addEventListener('click', () => runScenario(btn.dataset.scenario));
});
document.getElementById('btnRcaLive')?.addEventListener('click', () => runLiveRca());
document.getElementById('btnNewRun')?.addEventListener('click', () => runLiveRca());
document.getElementById('refreshBtn').addEventListener('click', async () => {
  try {
    telemetry = await api('/api/telemetry');
    renderAll();
    await loadReports();
    toast('Refreshed', 'success');
  } catch (e) {
    toast('Refresh failed', 'error');
  }
});

initSelectors();
initHarness?.();
loadProductionFaults();
startSSE();
api('/api/telemetry').then(d => {
  telemetry = d;
  if (d.fault_meta) FAULT_META = { ...d.fault_meta, ...STRESS_FAULT_META };
  renderAll();
  refreshFaultSelectors();
  renderOrbitalHarness?.();
}).catch(() => {});
loadReports();
refreshAgents();
setInterval(refreshAgents, 5000);
setInterval(() => renderOrbitalHarness?.(), 8000);
