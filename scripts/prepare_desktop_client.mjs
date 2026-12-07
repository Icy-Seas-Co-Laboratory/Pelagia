import { createHash } from 'node:crypto';
import { gunzipSync } from 'node:zlib';
import { spawnSync } from 'node:child_process';
import { chmod, cp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
export const NODE_VERSION = '24.23.0';

export function nodeArtifact(platform = process.platform, architecture = process.arch) {
  if (!['darwin', 'linux', 'win32'].includes(platform) || !['arm64', 'x64'].includes(architecture)) throw new Error(`Unqualified Node target: ${platform}/${architecture}`);
  return platform === 'win32' ? `win-${architecture}/node.exe` : `node-v${NODE_VERSION}-${platform}-${architecture}.tar.gz`;
}

export function verifyArtifact(bytes, checksums, name) {
  const expected = checksums.split(/\r?\n/).map((line) => line.trim().split(/\s+/, 2)).find(([, file]) => file === name)?.[0];
  if (!expected || !/^[a-f0-9]{64}$/.test(expected) || createHash('sha256').update(bytes).digest('hex') !== expected) throw new Error(`Node checksum verification failed: ${name}`);
}

export function tarFile(bytes, name) {
  const archive = gunzipSync(bytes);
  for (let offset = 0; offset + 512 <= archive.length;) {
    const header = archive.subarray(offset, offset + 512);
    const entry = header.subarray(0, 100).toString().replace(/\0.*$/, '');
    const length = Number.parseInt(header.subarray(124, 136).toString().replace(/\0.*$/, '').trim() || '0', 8);
    if (!Number.isSafeInteger(length) || length < 0 || offset + 512 + length > archive.length) throw new Error('Invalid Node archive.');
    if (entry === name && (header[156] === 0 || header[156] === 48)) return archive.subarray(offset + 512, offset + 512 + length);
    if (!entry) break;
    offset += 512 + Math.ceil(length / 512) * 512;
  }
  throw new Error(`Missing Node archive entry: ${name}`);
}

async function download(url) {
  const response = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(120000) });
  if (!response.ok) throw new Error(`Download failed (${response.status}): ${url}`);
  return Buffer.from(await response.arrayBuffer());
}

async function stage() {
  const development = process.argv.includes('--development');
  const destination = join(root, 'apps/desktop-client/src-tauri/resources');
  const cache = join(root, '.cache/desktop');
  await mkdir(cache, { recursive: true }); await mkdir(destination, { recursive: true });
  if (!process.argv.includes('--skip-web')) {
    const result = spawnSync(process.platform === 'win32' ? 'npm.cmd' : 'npm', ['run', 'build', '-w', '@pelagia/web'], { cwd: root, stdio: 'inherit', shell: process.platform === 'win32', env: { ...process.env, PELAGIA_DESKTOP_BUILD: '1' } });
    if (result.status !== 0) throw new Error('Web workspace build failed.');
  }
  const nodeName = process.platform === 'win32' ? 'node.exe' : 'node';
  let source = 'development host Node';
  let digest;
  if (development) {
    await cp(process.execPath, join(destination, nodeName));
  } else {
    const name = nodeArtifact(), base = `https://nodejs.org/dist/v${NODE_VERSION}/`;
    const checksums = (await download(`${base}SHASUMS256.txt`)).toString();
    const cached = join(cache, name.replaceAll('/', '-'));
    let bytes;
    try { bytes = await readFile(cached); verifyArtifact(bytes, checksums, name); }
    catch { bytes = await download(`${base}${name}`); verifyArtifact(bytes, checksums, name); await writeFile(cached, bytes); }
    const executable = process.platform === 'win32' ? bytes : tarFile(bytes, `node-v${NODE_VERSION}-${process.platform}-${process.arch}/bin/node`);
    await writeFile(join(destination, nodeName), executable);
    const license = process.platform === 'win32' ? await download(`https://raw.githubusercontent.com/nodejs/node/v${NODE_VERSION}/LICENSE`) : tarFile(bytes, `node-v${NODE_VERSION}-${process.platform}-${process.arch}/LICENSE`);
    await writeFile(join(destination, 'NODE-LICENSE'), license);
    source = `${base}${name}`; digest = createHash('sha256').update(bytes).digest('hex');
  }
  if (process.platform !== 'win32') await chmod(join(destination, nodeName), 0o755);
  await rm(join(destination, 'web'), { recursive: true, force: true });
  await cp(join(root, 'apps/web/build'), join(destination, 'web'), { recursive: true });
  await writeFile(join(destination, 'package.json'), JSON.stringify({ private: true, type: 'module' }));
  await cp(join(root, 'scripts/desktop_client_entry.mjs'), join(destination, 'desktop-entry.mjs'));
  await writeFile(join(destination, 'runtime-manifest.json'), JSON.stringify({ schema: 1, application: 'pelagia-client', platform: process.platform, architecture: process.arch, node: development ? process.version : NODE_VERSION, source, sha256: digest, development }, null, 2));
  console.log(`Staged Pelagia Client (${development ? 'development runtime' : `Node ${NODE_VERSION}`}) at apps/desktop-client/src-tauri/resources`);
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) stage().catch((error) => { console.error(error.message); process.exitCode = 1; });
