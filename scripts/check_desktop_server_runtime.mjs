import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve, relative, isAbsolute } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const resources = resolve(root, 'apps/desktop-server/src-tauri/resources');
if (process.env.PELAGIA_DESKTOP_ALLOW_EXTERNAL_RUNTIME === '1' && !process.env.CI) {
  console.warn('Development bundle: an explicitly selected external Python environment is required.');
} else {
  try {
    const manifest = JSON.parse(readFileSync(resolve(resources, 'runtime-manifest.json'), 'utf8'));
    const python = resolve(resources, manifest.python ?? '');
    if (!manifest.python || isAbsolute(manifest.python) || relative(resources, python).startsWith('..') || !existsSync(python)) throw new Error('The private Python interpreter is missing or outside the bundle.');
    const result = spawnSync(python, ['-I', '-c', 'import Pelagia.desktop, uvicorn, oracle_data_contracts, psycopg'], {
      cwd: resources, timeout: 30000, stdio: 'pipe', encoding: 'utf8', env: { ...process.env, PYTHONPATH: '', PYTHONHOME: '' }
    });
    if (result.status !== 0) throw new Error(`Private runtime import check failed: ${result.stderr || result.error || result.status}`);
    console.log('Private Pelagia Server runtime verified.');
  } catch (error) {
    console.error(`${error.message}\nRun scripts/assemble_desktop_runtime.py with a compatible contracts wheel before building a beta installer. Development-only external runtimes require PELAGIA_DESKTOP_ALLOW_EXTERNAL_RUNTIME=1.`);
    process.exitCode = 1;
  }
}
