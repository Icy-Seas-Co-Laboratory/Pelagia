<script lang="ts">
  import { actions, shortcutKey, type Preferences, type ShortcutAction } from './profilePreferences';

  let { settings, labels, onchange }: { settings: Preferences; labels: string[]; onchange: (settings: Preferences) => void } = $props();
  let key = $state('');
  let label = $state('');

  function setAction(action: ShortcutAction, value: string) {
    const assigned = shortcutKey(value);
    const shortcuts = { ...settings.shortcuts };
    const label_shortcuts = { ...settings.label_shortcuts };
    if (assigned) {
      for (const name of Object.keys(actions) as ShortcutAction[]) {
        if (shortcuts[name] === assigned) shortcuts[name] = '';
      }
      delete label_shortcuts[assigned];
    }
    shortcuts[action] = assigned;
    onchange({ ...settings, shortcuts, label_shortcuts });
  }

  function assignLabel() {
    const assigned = shortcutKey(key);
    if (!assigned || !label) return;
    const shortcuts = { ...settings.shortcuts };
    for (const name of Object.keys(actions) as ShortcutAction[]) {
      if (shortcuts[name] === assigned) shortcuts[name] = '';
    }
    onchange({ ...settings, shortcuts, label_shortcuts: { ...settings.label_shortcuts, [assigned]: label } });
    key = '';
  }

  function remove(key: string) {
    const label_shortcuts = { ...settings.label_shortcuts };
    delete label_shortcuts[key];
    onchange({ ...settings, label_shortcuts });
  }
</script>

<div class="settings-grid shortcut-settings">
  {#each Object.entries(actions) as [action, title] (action)}
    <label>{title}<input maxlength="1" value={settings.shortcuts[action as ShortcutAction]}
      onchange={(event) => setAction(action as ShortcutAction, event.currentTarget.value)} /></label>
  {/each}
</div>
<p class="muted">Use arrow keys to move ROI focus, Shift-click to select a range, and Ctrl-click or Command-click to toggle a single ROI. Ctrl or Command+A selects all matches. Esc or Ctrl or Command+Shift+A deselects all. Ctrl or Command+Z undoes a classification edit. Ctrl or Command+Y and Command+Shift+Z redo it.</p>
<h2>Class labels</h2>
{#each Object.entries(settings.label_shortcuts) as [binding, name] (binding)}
  <div class="shortcut-entry"><kbd>{binding}</kbd><span>{name}</span><button onclick={() => remove(binding)} aria-label={`Remove shortcut ${binding}`}>Remove</button></div>
{/each}
<div class="settings-grid shortcut-add">
  <label>Key<input maxlength="1" bind:value={key} /></label>
  <label>Label<input list="shortcut-labels" bind:value={label} /></label>
  <datalist id="shortcut-labels">{#each labels as name}<option value={name}></option>{/each}</datalist>
  <button onclick={assignLabel} disabled={!shortcutKey(key) || !label.trim()}>Bind label</button>
</div>
<p class="muted">Use one letter or digit. Assigning an occupied key moves it to the new action.</p>
