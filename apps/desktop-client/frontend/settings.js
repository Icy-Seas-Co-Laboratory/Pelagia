const invoke = (...args) => window.__TAURI__.core.invoke(...args);
const status = document.querySelector('#status');
const submit = document.querySelector('#submit');
async function refreshPreferences() {
  const preferences = await invoke('client_preferences');
  document.querySelector('#api').value = preferences.api;
  const recent = document.querySelector('#recent');
  while (recent.options.length > 1) recent.remove(1);
  for (const address of preferences.recent ?? []) {
    const option = document.createElement('option'); option.value = address; option.textContent = address;
    document.querySelector('#recent').append(option);
  }
}
refreshPreferences().catch((error) => { status.textContent = String(error); });
document.querySelector('#recent').addEventListener('change', (event) => { if (event.target.value) document.querySelector('#api').value = event.target.value; });
document.querySelector('#connect').addEventListener('submit', async (event) => {
  event.preventDefault(); submit.disabled = true; status.textContent = 'Opening the scientific workspace…';
  try {
    await invoke('connect', { api: document.querySelector('#api').value.trim() });
    await refreshPreferences();
    status.textContent = 'Workspace opened. You can change the connection from the application menu.';
  } catch (error) { status.textContent = String(error); }
  finally { submit.disabled = false; }
});
