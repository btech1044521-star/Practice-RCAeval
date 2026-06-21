/**
 * RCA Harness — orbital control plane UI
 * Central agent with infra probe satellites (docker grep, network, AWS, DB, cache…)
 */
const HARNESS_LAYERS = {
  core: {
    id: 'rca-agent',
    label: 'RCA Harness',
    sub: 'SLM router · KG planner',
    icon: '⬡',
    kind: 'agent',
  },
  services: [
    { id: 'frontend', label: 'frontend', icon: '🌐', component: 'frontend' },
    { id: 'checkoutservice', label: 'checkout', icon: '🛒', component: 'checkoutservice' },
    { id: 'cartservice', label: 'cart', icon: '🛍', component: 'cartservice' },
    { id: 'paymentservice', label: 'payment', icon: '💳', component: 'paymentservice' },
  ],
  probes: [
    { id: 'docker-grep', label: 'Docker Grep', icon: '📋', kind: 'docker_logs_grep', ring: 'inner' },
    { id: 'docker-cli', label: 'Docker CLI', icon: '⌘', kind: 'docker_exec', ring: 'inner' },
    { id: 'network', label: 'Network', icon: '🌐', component: 'network', ring: 'mid' },
    { id: 'dns', label: 'DNS', icon: '🔍', component: 'dns', ring: 'mid' },
    { id: 'tls', label: 'TLS', icon: '🔐', component: 'tls', ring: 'mid' },
    { id: 'postgres', label: 'Postgres', icon: '🗄', component: 'postgres', ring: 'outer' },
    { id: 'redis', label: 'Redis', icon: '🛑', component: 'redis', ring: 'outer' },
    { id: 'rabbitmq', label: 'RabbitMQ', icon: '📨', component: 'rabbitmq', ring: 'outer' },
    { id: 'aws', label: 'AWS CLI', icon: '☁', component: 'aws', ring: 'outer' },
    { id: 'secrets', label: 'Secrets', icon: '🔑', component: 'secrets', ring: 'outer' },
    { id: 's3', label: 'S3', icon: '📦', component: 's3', ring: 'far' },
    { id: 'circuit', label: 'Circuit', icon: '⚡', component: 'circuit', ring: 'far' },
    { id: 'config', label: 'Config', icon: '⚙', component: 'config', ring: 'far' },
    { id: 'ratelimit', label: 'Rate Limit', icon: '🚦', component: 'ratelimit', ring: 'far' },
  ],
};

const RING_RADIUS = { inner: 118, mid: 168, outer: 218, far: 268 };

let harnessState = {
  mode: 'idle',
  activeFault: null,
  activeNode: null,
  probeResults: {},
  containerHealth: {},
  steps: [],
  fixes: [],
  slm: 'rules',
  pulsingNode: null,
};

function harnessEl(id) {
  return document.getElementById(id);
}

function setHarnessStatus(text, mode = 'idle') {
  const el = harnessEl('harnessStatus');
  if (el) {
    el.textContent = text;
    el.dataset.mode = mode;
  }
  const pill = harnessEl('harnessModePill');
  if (pill) {
    const labels = { investigating: 'Investigating', injecting: 'Fault active', complete: 'Complete' };
    pill.textContent = labels[mode] || 'Standby';
    pill.className = `badge badge-soft${mode === 'investigating' ? ' badge-blue' : ''}`;
  }
}

const _seenWatcherEvents = new Set();

function renderWatcherEvents(events) {
  const stream = harnessEl('watcherEventStream');
  const countEl = harnessEl('watcherEventCount');
  const pill = harnessEl('watcherPill');
  if (!stream) return;

  const list = events || [];
  if (countEl) countEl.textContent = String(list.length);

  if (!list.length) {
    stream.innerHTML = '<p class="muted compact">Watching logs &amp; fault feed — probes fire on match.</p>';
    return;
  }

  stream.innerHTML = list.map(ev => {
    const type = ev.type || 'event';
    const ts = ev.ts ? new Date(ev.ts * 1000).toLocaleTimeString() : '';
    const body = ev.message || ev.fault_id || ev.probe_ids?.join(', ') || type;
    const detail = ev.service ? `${ev.service} · ` : '';
    const auto = ev.auto ? ' auto' : '';
    return `<div class="watcher-event ${type}${auto}">
      <span class="watcher-event-type">${type.replace(/_/g, ' ')}</span>
      <div class="watcher-event-body">${escapeHtml(detail + body)}</div>
      <span class="watcher-event-ts">${ts}</span>
    </div>`;
  }).join('');

  list.forEach(ev => {
    const key = `${ev.type}:${ev.ts}:${ev.fault_id}`;
    if (_seenWatcherEvents.has(key)) return;
    _seenWatcherEvents.add(key);
    if (ev.type === 'probe_started') {
      appendTerminalLine(`[watcher] auto-probe → ${(ev.probe_ids || []).join(', ')}`, 'info');
      setHarnessStatus('Auto-probing…', 'investigating');
    } else if (ev.type === 'probe_done') {
      const st = ev.any_fail ? 'fail' : 'pass';
      appendTerminalLine(`[watcher] probes ${st} for ${ev.fault_id}`, st);
      if (ev.fault_id) {
        const node = mapStepToProbeNode({ component: ev.fault_id });
        if (node) harnessState.probeResults[node] = st;
        renderOrbitalHarness();
      }
    } else if (ev.type === 'error_detected' || ev.type === 'fault_injected') {
      appendTerminalLine(`[watcher] ${ev.type}: ${ev.fault_id || ev.message}`, 'info');
      setHarnessStatus(`Event: ${ev.fault_id || 'error'}`, 'injecting');
    } else if (ev.type === 'investigation_started') {
      appendTerminalLine(`[watcher] escalating → full investigation (${ev.fault_id})`, 'info');
      setHarnessStatus('Auto-investigating…', 'investigating');
    } else if (ev.type === 'investigation_done') {
      appendTerminalLine(`[watcher] root cause: ${ev.root_component || '?'}`, 'root');
      setHarnessStatus(`Root: ${ev.root_component || '?'}`, 'complete');
    }
  });
  if (_seenWatcherEvents.size > 200) {
    _seenWatcherEvents.clear();
  }
}

function updateWatcherPill(status) {
  const pill = harnessEl('watcherPill');
  if (!pill || !status) return;
  if (status.enabled) {
    pill.textContent = 'Watcher · listening';
    pill.className = 'mac-status-pill';
  } else {
    pill.textContent = 'Watcher · paused';
    pill.className = 'mac-status-pill off';
  }
}

function renderOrbitalHarness() {
  const canvas = harnessEl('harnessOrbital');
  if (!canvas) return;

  const cx = 320;
  const cy = 280;
  const core = HARNESS_LAYERS.core;

  const rings = Object.entries(RING_RADIUS).map(([name, r]) =>
    `<circle class="harness-ring harness-ring-${name}" cx="${cx}" cy="${cy}" r="${r}" />`
  ).join('');

  const spokes = HARNESS_LAYERS.probes.map((node, i) => {
    const r = RING_RADIUS[node.ring] || 200;
    const angle = (i / HARNESS_LAYERS.probes.length) * Math.PI * 2 - Math.PI / 2;
    const x = cx + Math.cos(angle) * r;
    const y = cy + Math.sin(angle) * r;
    const st = harnessState.probeResults[node.id] || 'idle';
    return `<line class="harness-spoke ${st}" x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" data-node="${node.id}" />`;
  }).join('');

  const probeNodes = HARNESS_LAYERS.probes.map((node, i) => {
    const r = RING_RADIUS[node.ring] || 200;
    const angle = (i / HARNESS_LAYERS.probes.length) * Math.PI * 2 - Math.PI / 2;
    const x = cx + Math.cos(angle) * r;
    const y = cy + Math.sin(angle) * r;
    const st = harnessState.probeResults[node.id] || 'idle';
    const health = harnessState.containerHealth[node.id];
    const healthCls = health?.paused ? ' paused' : health?.running === false ? ' down' : health?.running ? ' up' : '';
    const pulse = harnessState.pulsingNode === node.id ? ' pulsing' : '';
    const active = harnessState.activeNode === node.id ? ' active' : '';
    return `<g class="harness-node probe ${st}${healthCls}${pulse}${active}" data-node="${node.id}" transform="translate(${x - 28},${y - 28})">
      <rect class="harness-node-bg" width="56" height="56" rx="14"/>
      <text class="harness-node-icon" x="28" y="24" text-anchor="middle">${node.icon}</text>
      <text class="harness-node-label" x="28" y="44" text-anchor="middle">${node.label}</text>
    </g>`;
  }).join('');

  const serviceNodes = HARNESS_LAYERS.services.map((svc, i) => {
    const r = 72;
    const angle = (i / HARNESS_LAYERS.services.length) * Math.PI * 2 - Math.PI / 4;
    const x = cx + Math.cos(angle) * r;
    const y = cy + Math.sin(angle) * r;
    const cpu = typeof svcCpu === 'function' ? svcCpu(svc.id) : 0;
    const health = harnessState.containerHealth[svc.id];
    const healthCls = health?.paused ? ' paused' : health?.running === false ? ' down' : '';
    const hot = cpu > 40 ? ' warn' : '';
    return `<g class="harness-node service${hot}${healthCls}" data-svc="${svc.id}" transform="translate(${x - 24},${y - 24})">
      <circle class="harness-svc-dot" cx="24" cy="24" r="22"/>
      <text class="harness-node-icon sm" x="24" y="22" text-anchor="middle">${svc.icon}</text>
      <text class="harness-svc-label" x="24" y="52" text-anchor="middle">${svc.label}</text>
    </g>`;
  }).join('');

  canvas.innerHTML = `
    <svg class="harness-svg" viewBox="0 0 640 560" role="img" aria-label="RCA harness orbital graph">
      <defs>
        <radialGradient id="coreGlow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stop-color="rgba(99,102,241,0.35)"/>
          <stop offset="100%" stop-color="rgba(99,102,241,0)"/>
        </radialGradient>
        <filter id="glow"><feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
      </defs>
      ${rings}
      ${spokes}
      ${serviceNodes}
      <circle class="harness-core-glow" cx="${cx}" cy="${cy}" r="58" fill="url(#coreGlow)"/>
      <g class="harness-node core ${harnessState.mode}" transform="translate(${cx - 44},${cy - 44})">
        <rect class="harness-core-bg" width="88" height="88" rx="22" filter="url(#glow)"/>
        <text class="harness-core-icon" x="44" y="38" text-anchor="middle">${core.icon}</text>
        <text class="harness-core-label" x="44" y="58" text-anchor="middle">${core.label}</text>
        <text class="harness-core-sub" x="44" y="72" text-anchor="middle">${core.sub}</text>
      </g>
      ${probeNodes}
    </svg>`;

  canvas.querySelectorAll('.harness-node.probe').forEach(node => {
    node.addEventListener('click', () => highlightProbeNode(node.dataset.node));
    node.addEventListener('dblclick', () => runOrbitProbe(node.dataset.node));
  });
}

async function fetchHarnessHealth() {
  try {
    const h = await api('/api/harness/health');
    harnessState.containerHealth = h.nodes || {};
    const badge = harnessEl('harnessHealthBadge');
    if (badge) {
      badge.textContent = h.overall || 'unknown';
      badge.className = `badge health-${h.overall || 'unknown'}`;
    }
    renderOrbitalHarness();
  } catch (_) {}
}

async function fetchNetworkHop() {
  try {
    const data = await api('/api/harness/network');
    renderNetworkHop(data);
  } catch (_) {}
}

function renderNetworkHop(data) {
  const el = harnessEl('harnessNetworkHop');
  const badge = harnessEl('networkPathBadge');
  if (!el || !data) return;
  const hops = data.hops || [];
  const broken = data.broken_hop;
  if (badge) {
    badge.textContent = data.path_healthy ? 'Healthy' : `Broken @ ${broken}`;
    badge.className = `badge ${data.path_healthy ? '' : 'health-degraded'}`;
  }
  el.innerHTML = hops.map((h, i) => {
    const st = h.state || 'unknown';
    const lat = h.probe?.latency_ms != null ? `${h.probe.latency_ms}ms` : '';
    return `${i > 0 ? '<span class="hop-arrow">→</span>' : ''}
      <div class="hop-node ${st}" title="${h.probe?.error || ''}">
        <span class="hop-label">${h.label}</span>
        <span class="hop-state">${st}${lat ? ' · ' + lat : ''}</span>
      </div>`;
  }).join('');
}

async function runOrbitProbe(nodeId) {
  if (!nodeId) return;
  harnessState.pulsingNode = nodeId;
  harnessState.probeResults[nodeId] = 'probe';
  harnessState.activeNode = nodeId;
  renderOrbitalHarness();
  appendTerminalLine(`[probe] Running orbit probes for ${nodeId}…`, 'info');
  setHarnessStatus(`Probing ${nodeId}`, 'investigating');
  try {
    const r = await api(`/api/harness/probe-node/${nodeId}`, { method: 'POST' });
    const probes = r.probes || [];
    let overall = 'pass';
    probes.forEach(p => {
      const st = p.status || (p.passed ? 'pass' : 'fail');
      if (st === 'fail') overall = 'fail';
      appendTerminalLine(`${p.probe_id || p.label}: ${st} (${p.latency_ms || '?'}ms)`, st);
      if (p.output) appendTerminalLine(p.output.slice(0, 400), 'output');
    });
    harnessState.probeResults[nodeId] = overall;
    appendTerminalLine(`[done] ${nodeId} → ${overall}`, overall === 'pass' ? 'pass' : 'fail');
  } catch (e) {
    harnessState.probeResults[nodeId] = 'fail';
    appendTerminalLine(`[error] ${e.message}`, 'fail');
  } finally {
    harnessState.pulsingNode = null;
    setHarnessStatus('Probe complete', 'idle');
    renderOrbitalHarness();
  }
}

function renderHarnessFixes(fixes) {
  const el = harnessEl('harnessFixes');
  if (!el) return;
  harnessState.fixes = fixes || [];
  if (!fixes?.length) {
    el.innerHTML = '<p class="muted">No fix suggestions yet.</p>';
    return;
  }
  el.innerHTML = fixes.map(f => `
    <div class="harness-fix-item">
      <div class="fix-label">${escapeHtml(f.label)}</div>
      <code class="fix-cmd">${escapeHtml(f.command)}</code>
      ${f.auto_safe ? '<span class="fix-safe">auto-safe</span>' : ''}
    </div>`).join('');
}

async function loadEvalScoreboard() {
  try {
    const sb = await api('/api/harness/eval/scoreboard');
    renderEvalScoreboard(sb);
  } catch (_) {}
}

function renderEvalScoreboard(sb) {
  const el = harnessEl('harnessEvalScoreboard');
  if (!el) return;
  const results = sb.results || [];
  if (!results.length) {
    el.innerHTML = '<p class="muted">No eval runs yet. Click Run eval.</p>';
    return;
  }
  el.innerHTML = `
    <div class="eval-summary">
      <span class="eval-hit">${sb.hits}/${sb.total} Hit@1</span>
      <span class="eval-rate">${((sb.hit_rate || 0) * 100).toFixed(0)}%</span>
      <span class="muted">${sb.latency_sec || '?'}s total</span>
    </div>
    <div class="eval-results">
      ${results.map(r => `
        <div class="eval-row ${r.hit ? 'hit' : 'miss'}">
          <span>${r.icon || '⚡'} ${escapeHtml(r.label || r.fault_id)}</span>
          <span>${r.predicted || '—'} → ${r.expected_component || '?'}</span>
          <span>${r.hit ? '✓' : '✗'}</span>
        </div>`).join('')}
    </div>`;
}

async function runEvalSuite() {
  appendTerminalLine('[eval] Starting harness eval (5 faults)…', 'info');
  try {
    const r = await api('/api/harness/eval?quick=true&max_faults=5', { method: 'POST' });
    const iv = setInterval(async () => {
      const j = await api(`/api/jobs/${r.job_id}`);
      if (j.status === 'done') {
        clearInterval(iv);
        renderEvalScoreboard(j.scoreboard || {});
        appendTerminalLine(`[eval] Complete: ${j.scoreboard?.hits}/${j.scoreboard?.total} hits`, 'pass');
        toast('Eval complete', 'success');
      } else if (j.status === 'error' || j.status === 'failed') {
        clearInterval(iv);
        toast('Eval failed', 'error');
      }
    }, 4000);
  } catch (e) {
    toast('Eval failed: ' + e.message, 'error');
  }
}

function highlightProbeNode(nodeId) {
  harnessState.activeNode = nodeId;
  renderOrbitalHarness();
  const node = HARNESS_LAYERS.probes.find(n => n.id === nodeId);
  const log = harnessEl('harnessTerminal');
  if (log && node) {
    appendTerminalLine(`[select] ${node.label} — click Run Probe or start investigation`, 'info');
  }
}

function appendTerminalLine(text, type = '') {
  const term = harnessEl('harnessTerminal');
  if (!term) return;
  const line = document.createElement('div');
  line.className = `term-line ${type}`;
  const ts = new Date().toLocaleTimeString();
  line.innerHTML = `<span class="term-ts">${ts}</span><span class="term-text">${escapeHtml(text)}</span>`;
  term.appendChild(line);
  term.scrollTop = term.scrollHeight;
}

function clearTerminal() {
  const term = harnessEl('harnessTerminal');
  if (term) term.innerHTML = '';
}

function mapStepToProbeNode(step) {
  const comp = (step.component || '').toLowerCase();
  const probe = (step.probe_id || '').toLowerCase();
  if (probe.includes('grep') || probe.includes('logs')) return 'docker-grep';
  if (probe.includes('inspect') || probe.includes('exec') || probe.includes('ping')) return 'docker-cli';
  if (comp === 'dns' || probe.includes('dns')) return 'dns';
  if (comp === 'tls' || probe.includes('tls')) return 'tls';
  if (comp === 'network' || probe.includes('timeout')) return 'network';
  if (comp === 'postgres') return 'postgres';
  if (comp === 'redis') return 'redis';
  if (comp === 'rabbitmq') return 'rabbitmq';
  if (comp === 'secrets') return 'secrets';
  if (comp === 'aws' || probe.includes('iam') || probe.includes('sts')) return 'aws';
  if (comp === 's3') return 's3';
  if (comp === 'circuit') return 'circuit';
  if (comp === 'config') return 'config';
  if (comp === 'ratelimit') return 'ratelimit';
  return null;
}

function applyInvestigationSteps(steps, root) {
  harnessState.steps = steps || [];
  harnessState.probeResults = {};
  harnessState.mode = steps?.length ? 'complete' : 'idle';

  (steps || []).forEach((step, i) => {
    const nodeId = mapStepToProbeNode(step);
    if (nodeId) {
      harnessState.probeResults[nodeId] = step.status === 'fail' ? 'fail' : step.status === 'pass' ? 'pass' : 'probe';
    }
    appendTerminalLine(
      `step ${step.step || i + 1} │ ${step.label || step.node_id} │ ${step.probe_id || '—'} │ ${step.status}`,
      step.status === 'fail' ? 'fail' : step.status === 'pass' ? 'pass' : ''
    );
    if (step.output) {
      appendTerminalLine(step.output.slice(0, 600), 'output');
    }
  });

  if (root) {
    harnessState.mode = 'complete';
    appendTerminalLine(`✓ TERMINAL LEAF: ${root.label || root.component} — ${root.fault_evidence || ''}`, 'root');
    setHarnessStatus(`Root cause: ${root.label || root.component}`, 'complete');
  }
  renderOrbitalHarness();
  renderHarnessStepCards(steps, root);
}

function applyInvestigationResult(inv) {
  applyInvestigationSteps(inv?.steps, inv?.root_cause);
  if (inv?.fixes) renderHarnessFixes(inv.fixes);
  if (inv?.network) renderNetworkHop(inv.network);
}

function renderHarnessStepCards(steps, root) {
  const el = harnessEl('harnessStepCards');
  if (!el) return;
  if (!steps?.length) {
    el.innerHTML = '<p class="muted">Probe execution steps appear here during investigation.</p>';
    return;
  }
  el.innerHTML = steps.map(s => `
    <div class="harness-step-card ${s.status || ''}">
      <div class="h-step-num">${s.step}</div>
      <div class="h-step-body">
        <div class="h-step-title">${escapeHtml(s.label || s.node_id || '')}</div>
        <div class="h-step-meta">${escapeHtml(s.probe_id || '')} · ${s.status}</div>
        ${s.hypothesis ? `<div class="h-step-hyp">${escapeHtml(s.hypothesis)}</div>` : ''}
      </div>
    </div>`).join('') +
    (root ? `<div class="harness-root-card">
      <span class="h-root-icon">✓</span>
      <div><strong>${escapeHtml(root.label || root.component)}</strong>
      <div class="muted">${escapeHtml((root.fault_evidence || '').slice(0, 120))}</div></div>
    </div>` : '');
}

function startHarnessInvestigation(faultId) {
  harnessState.mode = 'investigating';
  harnessState.activeFault = faultId;
  harnessState.probeResults = {};
  harnessState.activeNode = null;
  clearTerminal();
  appendTerminalLine(faultId ? `Injecting production fault: ${faultId}` : 'Probe-only walk (no fault injection)', 'info');
  appendTerminalLine('SLM planner routing KG nodes → docker grep / CLI / HTTP probes…', 'info');
  setHarnessStatus(faultId ? `Fault: ${faultId}` : 'Probe walk', 'investigating');
  renderOrbitalHarness();
  renderHarnessStepCards([], null);
}

function renderHarnessFaultRail() {
  const rail = harnessEl('harnessFaultRail');
  if (!rail || !productionFaultsByCategory) return;
  const cats = Object.keys(productionFaultsByCategory);
  rail.innerHTML = cats.map(cat => {
    const faults = productionFaultsByCategory[cat] || [];
    const [title, icon] = CATEGORY_LABELS[cat] || [cat, '⚡'];
    return `<div class="harness-rail-group">
      <div class="harness-rail-title">${icon} ${title}</div>
      <div class="harness-rail-chips">
        ${faults.map(f => `<button class="harness-fault-chip" data-fault="${f.id}" title="${escapeHtml(f.description || '')}">
          <span>${f.icon}</span> ${f.label}
        </button>`).join('')}
      </div>
    </div>`;
  }).join('');

  rail.querySelectorAll('.harness-fault-chip').forEach(btn => {
    btn.addEventListener('click', () => {
      if (typeof runInvestigation === 'function') runInvestigation(btn.dataset.fault);
    });
  });
}

function initHarness() {
  renderOrbitalHarness();
  renderHarnessFaultRail();
  fetchHarnessHealth();
  fetchNetworkHop();
  loadEvalScoreboard();
  setHarnessStatus('Ready — select a fault, click probe nodes, or run eval', 'idle');

  harnessEl('btnHarnessProbeOnly')?.addEventListener('click', () => {
    if (typeof runInvestigation === 'function') runInvestigation(null);
  });
  harnessEl('btnRunActiveProbe')?.addEventListener('click', () => {
    if (harnessState.activeNode) runOrbitProbe(harnessState.activeNode);
    else toast('Select a probe node first', 'error');
  });
  harnessEl('btnRunEval')?.addEventListener('click', runEvalSuite);
  harnessEl('btnHarnessClear')?.addEventListener('click', () => {
    harnessState = { mode: 'idle', activeFault: null, activeNode: null, probeResults: {}, containerHealth: harnessState.containerHealth, steps: [], fixes: [], slm: 'rules', pulsingNode: null };
    clearTerminal();
    setHarnessStatus('Terminal cleared', 'idle');
    renderOrbitalHarness();
    renderHarnessStepCards([], null);
    renderHarnessFixes([]);
  });
  setInterval(fetchHarnessHealth, 8000);
  setInterval(fetchNetworkHop, 12000);

  document.querySelectorAll('#watcherToggle .seg-btn').forEach(btn => {
    btn.addEventListener('click', async () => {
      document.querySelectorAll('#watcherToggle .seg-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const enabled = btn.dataset.watcher === 'on';
      try {
        const st = await api('/api/watcher/toggle', {
          method: 'POST',
          body: JSON.stringify({ enabled }),
        });
        updateWatcherPill(st);
        toast(enabled ? 'Auto-probe enabled' : 'Manual mode', 'success');
      } catch (e) {
        toast('Watcher toggle failed', 'error');
      }
    });
  });
}
