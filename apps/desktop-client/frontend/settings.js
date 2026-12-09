const invoke = (...args) => window.__TAURI__.core.invoke(...args);
const status = document.querySelector('#status');
const submit = document.querySelector('#submit');
const api = document.querySelector('#api');
const discovery = document.querySelector('#discovery');
const discoveryServers = document.querySelector('#discovery-servers');
let manualSelectionChanged = false;
async function refreshPreferences() {
  const preferences = await invoke('client_preferences');
  if (!manualSelectionChanged) api.value = preferences.api;
  const recent = document.querySelector('#recent');
  while (recent.options.length > 1) recent.remove(1);
  for (const address of preferences.recent ?? []) {
    const option = document.createElement('option'); option.value = address; option.textContent = address;
    document.querySelector('#recent').append(option);
  }
  return preferences;
}
function renderDiscoveredServers(result, preferences) {
  if (!result.enabled || !result.instances?.length) return;
  discovery.hidden = false;
  document.querySelector('#discovery-heading').textContent = result.name || 'Suggested servers';
  document.querySelector('#discovery-description').textContent = result.description || '';
  const notice = document.querySelector('#discovery-notice');
  notice.textContent = result.rejected ? `${result.rejected} unsupported server ${result.rejected === 1 ? 'entry was' : 'entries were'} ignored.` : '';
  discoveryServers.replaceChildren();
  for (const server of result.instances) {
    const card = document.createElement('article'); card.className = 'server-card';
    const title = document.createElement('h3'); title.textContent = server.default ? `${server.name} (default)` : server.name; card.append(title);
    if (server.description) { const description = document.createElement('p'); description.textContent = server.description; card.append(description); }
    const endpoint = document.createElement('code'); endpoint.textContent = server.url; card.append(endpoint);
    if (server.access?.length) { const access = document.createElement('p'); access.className = 'access'; access.textContent = server.access.join(' · '); card.append(access); }
    const use = document.createElement('button'); use.type = 'button'; use.textContent = `Use ${server.name}`;
    use.addEventListener('click', () => { api.value = server.url; manualSelectionChanged = true; api.focus(); });
    card.append(use); discoveryServers.append(card);
  }
  const advertisedDefault = result.instances.find((server) => server.default);
  if (preferences.isFresh && !manualSelectionChanged && advertisedDefault) api.value = advertisedDefault.url;
}
async function load() {
  const preferences = await refreshPreferences();
  try { renderDiscoveredServers(await invoke('discover_servers'), preferences); }
  catch (error) {
    discovery.hidden = false;
    document.querySelector('#discovery-heading').textContent = 'Server discovery';
    document.querySelector('#discovery-notice').textContent = `${String(error)} Manual connections remain available.`;
  }
}
load().catch((error) => { status.textContent = String(error); });
api.addEventListener('input', () => { manualSelectionChanged = true; });
document.querySelector('#recent').addEventListener('change', (event) => {
  if (event.target.value) { api.value = event.target.value; manualSelectionChanged = true; }
});
document.querySelector('#connect').addEventListener('submit', async (event) => {
  event.preventDefault(); manualSelectionChanged = true; submit.disabled = true; status.textContent = 'Opening the scientific workspace…';
  try {
    await invoke('connect', { api: api.value.trim() });
    await refreshPreferences();
    status.textContent = 'Workspace opened. You can change the connection from the application menu.';
  } catch (error) { status.textContent = String(error); }
  finally { submit.disabled = false; }
});
