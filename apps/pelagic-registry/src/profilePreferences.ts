export const actions = { verify: 'Verify ROIs', review: 'Mark ROIs for review', flag: 'Toggle ROI flags', viewer: 'Open ROI viewer' };
export type ShortcutAction = keyof typeof actions;

export type Preferences = {
  theme: 'light' | 'dark';
  invert: boolean;
  show_evidence: boolean;
  text_scale: number;
  padding_scale: number;
  density: 'comfortable' | 'compact' | 'dense';
  pixel_tiles: boolean;
  tile_scale: number;
  table_thumbnail_scale: number;
  standard_left: number;
  standard_right: number;
  wide_left: number;
  wide_right: number;
  shortcuts: Record<ShortcutAction, string>;
  label_shortcuts: Record<string, string>;
};
export type Profile = { id: string; name: string; settings: Preferences };

export function shortcutKey(value: unknown): string {
  if (typeof value !== 'string') return '';
  const key = value.trim().toLowerCase();
  return /^[a-z0-9]$/.test(key) ? key : '';
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

export function normalizeSettings(value: unknown): Preferences {
  const settings = record(value);
  const numeric = (key: string, fallback: number, min: number, max: number) =>
    typeof settings[key] === 'number' && Number.isFinite(settings[key])
      ? Math.max(min, Math.min(max, Number(settings[key]))) : fallback;
  const supplied = record(settings.shortcuts);
  const defaults = { verify: 'v', review: 'f', flag: 'g', viewer: 'o' };
  const label_shortcuts: Record<string, string> = {};
  const used = new Set<string>();
  const shortcuts = { ...defaults };
  for (const action of Object.keys(actions) as ShortcutAction[]) {
    const key = Object.hasOwn(supplied, action) ? shortcutKey(supplied[action]) : defaults[action];
    shortcuts[action] = used.has(key) ? '' : key;
    if (key) used.add(key);
  }
  for (const [key, value] of Object.entries(record(settings.label_shortcuts))) {
    if (shortcutKey(key) === key && key && !used.has(key) && typeof value === 'string' && value.trim()) {
      label_shortcuts[key] = value.slice(0, 256);
    }
  }
  return {
    theme: settings.theme === 'light' ? 'light' : 'dark',
    invert: settings.invert === true,
    show_evidence: settings.show_evidence !== false,
    text_scale: numeric('text_scale', 1, 0.85, 1.3),
    padding_scale: numeric('padding_scale', 1, 0.75, 1.4),
    density: settings.density === 'compact' || settings.density === 'dense' ? settings.density : 'comfortable',
    pixel_tiles: settings.pixel_tiles === true,
    tile_scale: numeric('tile_scale', 1, 0.1, 10),
    table_thumbnail_scale: numeric('table_thumbnail_scale', 1, 0.5, 3),
    standard_left: numeric('standard_left', 210, 196, 360),
    standard_right: numeric('standard_right', 280, 252, 440),
    wide_left: numeric('wide_left', 224, 196, 360),
    wide_right: numeric('wide_right', 310, 252, 440),
    shortcuts, label_shortcuts,
  };
}

export function loadProfiles(): Profile[] {
  try {
    const saved = JSON.parse(localStorage.getItem('pelagic-registry.profiles') ?? '[]');
    if (!Array.isArray(saved)) return [];
    return saved.flatMap((value: unknown) => {
      const entry = record(value);
      return typeof entry.name === 'string' && entry.name.trim() && typeof entry.id === 'string'
        ? [{ id: entry.id, name: entry.name, settings: normalizeSettings(entry.settings) }] : [];
    });
  } catch { return []; }
}

export function importSettings(document: Record<string, unknown>): Preferences {
  return normalizeSettings({ ...record(document.display), shortcuts: document.shortcuts, label_shortcuts: document.label_shortcuts });
}
