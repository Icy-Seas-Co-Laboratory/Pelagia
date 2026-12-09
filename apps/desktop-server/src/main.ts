import { newRequestId } from '@pelagia/desktop-ui/request-id';
import { invoke } from '@tauri-apps/api/core';
import { confirmAction } from '@pelagia/desktop-ui';
import './style.css';

type RuntimeStatus = {
  state?: string;
  api?: { url?: string; state?: string };
  workers?: Array<{ worker_id: string; profile: string; state: string }>;
  error?: string;
  message?: string;
  [key: string]: unknown;
};

type RuntimeCommandResponse = { state: string; message: string; details: RuntimeStatus };

type ServerSettings = {
  python: string;
  config: string;
  stateDirectory: string;
  pelagiaConfig: string;
  apiUrl: string;
  adminToken: string;
};

const storageKey = 'pelagia-desktop-server-settings-v1';
const defaults: ServerSettings = { python: '', config: '', stateDirectory: '', pelagiaConfig: '', apiUrl: 'http://127.0.0.1:8000', adminToken: '' };
let settings: ServerSettings = { ...defaults };
let status: RuntimeStatus = { state: 'unknown', message: 'Check the local runtime to begin.' };
let busy = false;
let notice = '';
let activeTab = 'overview';
const pendingWorkerRequestIds: Partial<Record<'cpu' | 'ml', string>> = {};

function escaped(value: unknown): string {
  return String(value ?? '').replace(/[&<>'"]/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;'
  }[character] ?? character));
}

function readSettings(): void {
  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) ?? '{}') as Partial<ServerSettings>;
    settings = { ...defaults, ...stored, adminToken: '' };
  } catch { settings = { ...defaults }; }
}

function saveNonSecretSettings(): void {
  const { adminToken: _discarded, ...nonSecret } = settings;
  localStorage.setItem(storageKey, JSON.stringify(nonSecret));
}

function render(): void {
  const root = document.querySelector<HTMLElement>('#app');
  if (!root) return;
  const workers = Array.isArray(status.workers) ? status.workers : [];
  root.innerHTML = `
    <header><div><p class="eyebrow">LOCAL SERVICE MANAGER</p><h1>Pelagia Server</h1></div>
      <span class="status ${escaped(status.state ?? 'unknown')}">${escaped(status.state ?? 'unknown')}</span></header>
    <p class="notice" aria-live="polite">${escaped(notice || status.message || status.error || '')}</p>
    <nav aria-label="Server administration"><button data-tab="overview" class="${activeTab === 'overview' ? 'active' : ''}">Overview</button><button data-tab="workers" class="${activeTab === 'workers' ? 'active' : ''}">Workers</button><button data-tab="configuration" class="${activeTab === 'configuration' ? 'active' : ''}">Configuration</button><button data-tab="diagnostics" class="${activeTab === 'diagnostics' ? 'active' : ''}">Diagnostics</button></nav>
    <section id="overview" class="panel tab-panel ${activeTab === 'overview' ? 'active' : ''}">
      <h2>Runtime</h2><dl><dt>API</dt><dd>${escaped(status.api?.url ?? settings.apiUrl)}</dd><dt>API state</dt><dd>${escaped(status.api?.state ?? 'unknown')}</dd><dt>Managed workers</dt><dd>${workers.length}</dd></dl>
      <div class="actions"><button data-action="preflight" ${busy ? 'disabled' : ''}>Check configuration</button><button data-action="start" ${busy ? 'disabled' : ''}>Start server</button><button data-action="drain" ${busy ? 'disabled' : ''}>Drain work</button><button class="danger" data-action="stop" ${busy ? 'disabled' : ''}>Stop server</button>${['draining', 'stopping', 'failed'].includes(status.state ?? '') ? `<button class="danger" data-action="force-stop" ${busy ? 'disabled' : ''}>Force stop…</button>` : ''}</div>
      <p class="hint">Stopping requests cooperative worker shutdown. It does not stop attached PostgreSQL, SkerryKV, Oracle Builder, or externally supervised services.</p>
    </section>
    <section id="workers" class="panel tab-panel ${activeTab === 'workers' ? 'active' : ''}"><h2>Worker administration</h2>
      <p>Start and stop calls require a current system-administrator bearer token. The token is held only in this window.</p><p>Worker administration API: ${escaped(settings.apiUrl)}</p>
      <div class="actions"><button data-action="workers" ${busy ? 'disabled' : ''}>Refresh workers</button><button data-action="start-cpu" ${busy ? 'disabled' : ''}>Start CPU worker</button><button data-action="start-ml" ${busy ? 'disabled' : ''}>Start ML dispatch worker</button></div>
      <table><thead><tr><th>Worker</th><th>Profile</th><th>State</th><th></th></tr></thead><tbody>${workers.length ? workers.map((worker) => `<tr><td>${escaped(worker.worker_id)}</td><td>${escaped(worker.profile)}</td><td>${escaped(worker.state)}</td><td><button data-stop-worker="${escaped(worker.worker_id)}">Request stop</button></td></tr>`).join('') : '<tr><td colspan="4">No managed worker data loaded.</td></tr>'}</tbody></table>
    </section>
    <section id="configuration" class="panel tab-panel ${activeTab === 'configuration' ? 'active' : ''}"><h2>Local runtime settings</h2>
      <p>Choose the Pelagia service settings and a separate runtime configuration for this server.</p>
      <label>Python runtime (optional) <input id="python" value="${escaped(settings.python)}" placeholder="Bundled runtime (default)" autocomplete="off"></label>
      <label>Runtime config <input id="config" value="${escaped(settings.config)}" placeholder="/absolute/path/to/pelagia-desktop.json" autocomplete="off"></label>
      <label>Runtime state directory <input id="state-directory" value="${escaped(settings.stateDirectory)}" placeholder="Must match the runtime config (optional)" autocomplete="off"></label>
      <label>Pelagia service configuration <input id="pelagia-config" value="${escaped(settings.pelagiaConfig)}" placeholder="/absolute/path/to/config.toml" autocomplete="off"></label>
      <label>API URL <input id="api-url" value="${escaped(settings.apiUrl)}" placeholder="https://server.example/api" autocomplete="url"></label>
      <label>System administrator token <input id="admin-token" type="password" value="${escaped(settings.adminToken)}" placeholder="Not saved" autocomplete="off"></label>
      <div class="actions"><button data-action="create-config">Create runtime configuration</button><button data-action="save-settings">Save local settings</button><button data-action="status">Refresh runtime</button><button data-action="install-service" ${busy ? 'disabled' : ''}>Run at sign-in</button><button class="danger" data-action="uninstall-service" ${busy ? 'disabled' : ''}>Remove sign-in service</button></div>
      <p class="hint">Run at sign-in explicitly installs a user-scoped launchd, systemd-user, or Task Scheduler entry for this fixed configuration. It is never installed automatically and it does not grant worker API privileges.</p>
      <p class="hint">Create only writes a new versioned runtime configuration and its state directory. It does not initialize storage, migrate a database, or modify the Pelagia service configuration. Keep credentials in the operating-system secret store or protected service files; this window never saves the bearer token.</p>
    </section>
    <section id="diagnostics" class="panel tab-panel ${activeTab === 'diagnostics' ? 'active' : ''}"><h2>Diagnostics</h2><pre>${escaped(JSON.stringify(status, null, 2))}</pre><div class="actions"><button data-action="copy-diagnostics">Copy redacted status</button><button data-action="logs">Open logs folder</button></div></section>`;
  bindEvents(root);
}

function currentSettings(): void {
  settings.python = (document.querySelector<HTMLInputElement>('#python')?.value ?? settings.python).trim();
  settings.config = (document.querySelector<HTMLInputElement>('#config')?.value ?? settings.config).trim();
  settings.stateDirectory = (document.querySelector<HTMLInputElement>('#state-directory')?.value ?? settings.stateDirectory).trim();
  settings.pelagiaConfig = (document.querySelector<HTMLInputElement>('#pelagia-config')?.value ?? settings.pelagiaConfig).trim();
  settings.apiUrl = (document.querySelector<HTMLInputElement>('#api-url')?.value ?? settings.apiUrl).trim();
  const token = document.querySelector<HTMLInputElement>('#admin-token')?.value;
  if (token !== undefined) settings.adminToken = token;
}

function normalizedRuntime(response: RuntimeCommandResponse): RuntimeStatus {
  const details = response.details ?? {};
  const services = details.services && typeof details.services === 'object' ? details.services as Record<string, Record<string, unknown>> : {};
  const live = details.live && typeof details.live === 'object' ? details.live as Record<string, boolean> : {};
  const workers = Object.entries(services).flatMap(([name, service]) => name.startsWith('worker:') ? [{
    worker_id: String(service.worker_id ?? name.slice('worker:'.length)), profile: String(service.profile ?? 'configured'), state: live[name] ? (details.drain_requested ? 'draining' : 'running') : 'stopped',
  }] : []);
  return { ...details, state: response.state, message: response.message, workers, api: details.api ?? { url: settings.apiUrl, state: services.api ? (live.api ? 'unverified' : 'stopped') : 'unknown' } };
}

async function runtime(action: 'preflight' | 'start' | 'status' | 'drain' | 'stop' | 'force-stop' | 'logs', quiet = false): Promise<void> {
  currentSettings();
  if (action === 'force-stop' && !await confirmAction('Force-stop owned Pelagia processes? Current work may be interrupted without a new checkpoint. Durable jobs will require recovery.')) return;
  busy = true;
  if (!quiet) { notice = `${action[0].toUpperCase()}${action.slice(1)} requested…`; render(); }
  try {
    const response = await invoke<RuntimeCommandResponse>('runtime_action', { action, python: settings.python || null, config: settings.config, stateDirectory: settings.stateDirectory || null });
    const updated = normalizedRuntime(response);
    const changed = JSON.stringify(updated) !== JSON.stringify(status);
    status = updated;
    if (!quiet) notice = response.message || `${action[0].toUpperCase()}${action.slice(1)} completed.`;
    if (quiet && changed) { busy = false; render(); }
  } catch (error) { notice = String(error); if (quiet) { busy = false; render(); } }
  finally { busy = false; if (!quiet) render(); }
}

function apiBase(): string {
  const input = settings.apiUrl.replace(/\/+$/, '');
  if (!/^https:\/\//.test(input) && !/^http:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:\/|$)/.test(input)) throw new Error('Use HTTPS or a loopback HTTP API URL.');
  return input;
}

function requestId(profile: 'cpu' | 'ml'): string {
  return pendingWorkerRequestIds[profile] ??= `desktop-${profile}-${newRequestId()}`;
}

async function createRuntimeConfig(): Promise<void> {
  currentSettings(); busy = true; notice = 'Creating a new runtime configuration…'; render();
  try {
    const result = await invoke<{ config: string; stateDirectory: string }>('write_runtime_config', {
      python: settings.python || null, config: settings.config, stateDirectory: settings.stateDirectory, pelagiaConfig: settings.pelagiaConfig,
    });
    settings.config = result.config; settings.stateDirectory = result.stateDirectory; saveNonSecretSettings();
    notice = 'Created the runtime configuration. Review it, then run configuration check.';
  } catch (error) { notice = String(error); }
  finally { busy = false; render(); }
}

async function service(action: 'install' | 'uninstall'): Promise<void> {
  currentSettings();
  if (action === 'uninstall' && !await confirmAction('Remove the Pelagia Server sign-in service for this user?')) return;
  busy = true; notice = action === 'install' ? 'Installing the user sign-in service…' : 'Removing the user sign-in service…'; render();
  try {
    const result = await invoke<{ state: string; definition: string }>('service_action', {
      action, python: settings.python || null, config: settings.config,
    });
    notice = result.state === 'installed' ? `Installed user service: ${result.definition}` : `Removed user service: ${result.definition}`;
  } catch (error) { notice = String(error); }
  finally { busy = false; render(); }
}

async function workers(action?: 'cpu' | 'ml', workerId?: string): Promise<void> {
  currentSettings(); busy = true; notice = 'Contacting the authenticated worker API…'; render();
  try {
    const workersResponse = await invoke<{ workers: RuntimeStatus['workers'] }>('worker_action', {
      apiUrl: apiBase(), token: settings.adminToken, action: action ? 'start' : workerId ? 'stop' : 'list', profile: action ?? null, workerId: workerId ?? null, requestId: action ? requestId(action) : null,
    });
    status = { ...status, workers: workersResponse.workers ?? [] }; notice = 'Worker state refreshed.';
    if (action) delete pendingWorkerRequestIds[action];
  } catch (error) { notice = String(error); }
  finally { busy = false; render(); }
}

function bindEvents(root: HTMLElement): void {
  root.querySelectorAll<HTMLButtonElement>('nav button').forEach((button) => button.addEventListener('click', () => {
    currentSettings();
    root.querySelectorAll('nav button,.tab-panel').forEach((element) => element.classList.remove('active'));
    activeTab = button.dataset.tab ?? 'overview'; button.classList.add('active'); root.querySelector(`#${activeTab}`)?.classList.add('active');
  }));
  root.querySelectorAll<HTMLButtonElement>('[data-action]').forEach((button) => button.addEventListener('click', async () => {
    const action = button.dataset.action ?? '';
    if (action === 'create-config') return createRuntimeConfig();
    if (action === 'install-service') return service('install');
    if (action === 'uninstall-service') return service('uninstall');
    if (action === 'save-settings') { currentSettings(); saveNonSecretSettings(); notice = 'Saved local paths and API address. The administrator token was not saved.'; render(); return; }
    if (action === 'start-cpu') return workers('cpu'); if (action === 'start-ml') return workers('ml'); if (action === 'workers') return workers();
    if (action === 'copy-diagnostics') { await navigator.clipboard.writeText(JSON.stringify(status, null, 2)); notice = 'Copied runtime status.'; render(); return; }
    if (action === 'logs') {
      currentSettings(); busy = true; notice = 'Opening the runtime log directory…'; render();
      try { await invoke('open_log_directory', { python: settings.python || null, config: settings.config, stateDirectory: settings.stateDirectory || null }); notice = 'Opened the runtime log directory.'; }
      catch (error) { notice = String(error); } finally { busy = false; render(); } return;
    }
    if (['preflight', 'start', 'status', 'drain', 'stop', 'force-stop'].includes(action)) return runtime(action as 'preflight' | 'start' | 'status' | 'drain' | 'stop' | 'force-stop');
  }));
  root.querySelectorAll<HTMLButtonElement>('[data-stop-worker]').forEach((button) => button.addEventListener('click', () => workers(undefined, button.dataset.stopWorker)));
}

readSettings();
if (!settings.config) notice = 'Open Configuration to select your Pelagia settings and create a runtime configuration.';
render();
if (settings.config) void runtime('status');
setInterval(() => {
  if (!busy && settings.config && activeTab === 'overview' && document.visibilityState === 'visible') void runtime('status', true);
}, 10000);
